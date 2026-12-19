"""调度规则纯逻辑（阶段三，PRD §4.3 / §8.1）。

不依赖任何框架/Qt，可离线表驱动测试。职责：
- 解析 weekdays（0=周一..6=周日）与 HH:MM 时间；
- 判断某计划在同一天内是否“到点应启动”与“到点应停止”；
- 防重复触发（同一天同一计划只触发一次）由 module.py 结合 last_fired_date 实现。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

WEEKDAY_ZH = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def parse_hhmm(value: str) -> tuple[int, int]:
    """解析 'HH:MM'，返回 (hour, minute)；非法抛 ValueError。"""
    text = str(value).strip()
    if len(text) != 5 or text[2] != ":":
        raise ValueError(f"时间格式应为 HH:MM：{value!r}")
    h, m = int(text[:2]), int(text[3:])
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"时间超出范围：{value!r}")
    return h, m


def parse_weekdays(value) -> tuple[int, ...]:
    """解析 weekdays：逗号分隔的 0-6；'*' 或空表示每天。"""
    if value in (None, "", "*", "daily", "每天"):
        return tuple(range(7))
    if isinstance(value, (list, tuple)):
        return tuple(sorted({int(x) for x in value}))
    parts = [p.strip() for p in str(value).split(",") if p.strip()]
    days = sorted({int(p) for p in parts})
    for d in days:
        if not 0 <= d <= 6:
            raise ValueError(f"weekday 超出 0-6：{d}")
    return tuple(days)


def weekday_zh(days) -> str:
    return "、".join(WEEKDAY_ZH[d] for d in parse_weekdays(days))


def validate_plan(row: Mapping[str, Any]) -> tuple[bool, str]:
    """校验一条计划，返回 (是否合法, 原因)。"""
    try:
        start_h, start_m = parse_hhmm(row.get("start_time", ""))
    except (ValueError, TypeError) as exc:
        return False, f"start_time: {exc}"
    end_raw = row.get("end_time")
    if end_raw not in (None, ""):
        try:
            end_h, end_m = parse_hhmm(end_raw)
        except (ValueError, TypeError) as exc:
            return False, f"end_time: {exc}"
        if (end_h, end_m) <= (start_h, start_m):
            return False, "end_time 必须晚于 start_time（不跨天）"
    try:
        parse_weekdays(row.get("weekdays"))
    except (ValueError, TypeError) as exc:
        return False, f"weekdays: {exc}"
    return True, "ok"


def _minutes(dt: datetime) -> int:
    return dt.hour * 60 + dt.minute


def is_weekday_match(row: Mapping[str, Any], now: datetime) -> bool:
    """Python weekday(): 周一=0，与 weekdays 存储约定一致。"""
    return now.weekday() in parse_weekdays(row.get("weekdays"))


def should_start(row: Mapping[str, Any], now: datetime, tolerance_min: int = 1) -> bool:
    """在计划开始时刻的容差窗口内且星期匹配 -> 应启动。

    tolerance_min 表示“从 start_time 起多少分钟内仍算命中”，
    用于容忍应用并非精确在整点运行（如开机晚了几分钟）的补触发。
    """
    if not bool(row.get("enabled", 1)):
        return False
    if not is_weekday_match(row, now):
        return False
    sh, sm = parse_hhmm(row.get("start_time", ""))
    cur, target = _minutes(now), sh * 60 + sm
    return target <= cur <= target + tolerance_min


def should_stop(row: Mapping[str, Any], now: datetime, tolerance_min: int = 1) -> bool:
    """到计划结束时刻（容差窗口内）且星期匹配 -> 应停止。无 end_time 返回 False。"""
    if not bool(row.get("enabled", 1)):
        return False
    end_raw = row.get("end_time")
    if end_raw in (None, ""):
        return False
    if not is_weekday_match(row, now):
        return False
    eh, em = parse_hhmm(end_raw)
    cur, target = _minutes(now), eh * 60 + em
    return target <= cur <= target + tolerance_min


def next_fire(row: Mapping[str, Any], now: Optional[datetime] = None) -> Optional[datetime]:
    """计算下一次开始时间（用于 UI 展示“下次运行”）。"""
    now = now or datetime.now(timezone.utc).astimezone()
    days = parse_weekdays(row.get("weekdays"))
    sh, sm = parse_hhmm(row.get("start_time", ""))
    for offset in range(8):
        day = now.date() + timedelta(days=offset)
        if day.weekday() not in days:
            continue
        candidate = datetime(day.year, day.month, day.day, sh, sm,
                             tzinfo=now.tzinfo)
        if offset == 0 and candidate < now:
            continue
        return candidate
    return None


@dataclass
class Schedule:
    """计划记录（与 DB 行一一对应）。"""
    id: Optional[int] = None
    name: str = ""
    task_type: str = "custom"
    weekdays: str = "*"
    start_time: str = "08:00"
    end_time: Optional[str] = None
    enabled: bool = True
    config_json: str = "{}"
    last_fired_date: Optional[str] = None
    meta: str = "{}"

    @staticmethod
    def from_row(row: Mapping[str, Any]) -> "Schedule":
        def g(key, default=None):
            try:
                val = row[key]
            except (KeyError, IndexError):
                return default
            return val if val is not None else default

        return Schedule(
            id=g("id"), name=g("name", ""), task_type=g("task_type", "custom"),
            weekdays=g("weekdays", "*"), start_time=g("start_time", "08:00"),
            end_time=g("end_time"), enabled=bool(g("enabled", 1)),
            config_json=g("config_json", "{}"),
            last_fired_date=g("last_fired_date"),
            meta=g("meta", "{}"))

    def as_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "task_type": self.task_type,
            "weekdays": self.weekdays, "start_time": self.start_time,
            "end_time": self.end_time, "enabled": int(self.enabled),
            "config_json": self.config_json, "last_fired_date": self.last_fired_date,
            "meta": self.meta,
        }

    def as_row(self) -> dict:
        """供 should_start/should_stop 使用的行视图。"""
        return {"enabled": int(self.enabled), "weekdays": self.weekdays,
                "start_time": self.start_time, "end_time": self.end_time}
