"""定时运行计划的纯逻辑（无框架/Qt 依赖，可离线测试）。

与调度模块的区别：调度器启动的是"学习任务会话"，
本模块启动的是"程序"（StudyPilot 自身或用户指定的任意 exe）。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Mapping, Optional

WEEKDAY_ZH = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
MODULE_PREFIX = "module:"     # 目标写成 module:<模块id> 表示启动软件内的某个功能
TARGET_SELF = "self"          # 启动 StudyPilot 自身


def parse_hhmm(value: str) -> tuple[int, int]:
    text = str(value).strip()
    if len(text) != 5 or text[2] != ":":
        raise ValueError(f"时间格式应为 HH:MM：{value!r}")
    h, m = int(text[:2]), int(text[3:])
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"时间超出范围：{value!r}")
    return h, m


def parse_weekdays(value) -> tuple[int, ...]:
    if value in (None, "", "*", "daily", "每天"):
        return tuple(range(7))
    if isinstance(value, (list, tuple)):
        return tuple(sorted({int(x) for x in value}))
    days = sorted({int(p.strip()) for p in str(value).split(",") if p.strip()})
    for d in days:
        if not 0 <= d <= 6:
            raise ValueError(f"weekday 超出 0-6：{d}")
    return tuple(days)


def weekday_zh(days) -> str:
    return "、".join(WEEKDAY_ZH[d] for d in parse_weekdays(days))


def validate_plan(row: Mapping[str, Any]) -> tuple[bool, str]:
    """校验一条定时运行计划。"""
    try:
        sh, sm = parse_hhmm(row.get("start_time", ""))
    except (ValueError, TypeError) as exc:
        return False, f"开始时间: {exc}"
    end_raw = row.get("end_time")
    if end_raw not in (None, ""):
        try:
            eh, em = parse_hhmm(end_raw)
        except (ValueError, TypeError) as exc:
            return False, f"结束时间: {exc}"
        if (eh, em) <= (sh, sm):
            return False, "结束时间必须晚于开始时间（暂不支持跨天）"
    try:
        parse_weekdays(row.get("weekdays"))
    except (ValueError, TypeError) as exc:
        return False, f"星期: {exc}"
    target = str(row.get("target", TARGET_SELF))
    if target != TARGET_SELF and not target.strip():
        return False, "请指定要运行的程序路径"
    if not str(row.get("name", "")).strip():
        return False, "请填写名称"
    return True, "ok"


def _minutes(dt: datetime) -> int:
    return dt.hour * 60 + dt.minute


def in_window(row: Mapping[str, Any], now: datetime) -> bool:
    """当前时刻是否落在计划的运行窗口内（含星期匹配）。"""
    if not bool(row.get("enabled", 1)):
        return False
    if now.weekday() not in parse_weekdays(row.get("weekdays")):
        return False
    sh, sm = parse_hhmm(row.get("start_time", ""))
    cur, start = _minutes(now), sh * 60 + sm
    end_raw = row.get("end_time")
    if end_raw in (None, ""):
        return start <= cur <= start + 1        # 无结束时间：只在开始那分钟触发
    eh, em = parse_hhmm(end_raw)
    return start <= cur <= eh * 60 + em


def should_launch(row: Mapping[str, Any], now: datetime, last_fired_date: Optional[str],
                  tolerance_min: int = 1) -> bool:
    """是否应启动：落在窗口内，且今天还没启动过（防重复拉起）。"""
    if not in_window(row, now):
        return False
    today = now.strftime("%Y-%m-%d")
    return last_fired_date != today


def should_stop(row: Mapping[str, Any], now: datetime, started_date: Optional[str]) -> bool:
    """是否到点应结束该程序（仅当配置了 end_time 且当天由本计划启动过）。"""
    end_raw = row.get("end_time")
    if end_raw in (None, "") or not bool(row.get("kill_at_end", 0)):
        return False
    if started_date != now.strftime("%Y-%m-%d"):
        return False
    if now.weekday() not in parse_weekdays(row.get("weekdays")):
        return False
    eh, em = parse_hhmm(end_raw)
    return _minutes(now) >= eh * 60 + em


def next_fire(row: Mapping[str, Any], now: Optional[datetime] = None) -> Optional[datetime]:
    now = now or datetime.now().astimezone()
    days = parse_weekdays(row.get("weekdays"))
    sh, sm = parse_hhmm(row.get("start_time", ""))
    for offset in range(8):
        day = now.date() + timedelta(days=offset)
        if day.weekday() not in days:
            continue
        cand = datetime(day.year, day.month, day.day, sh, sm, tzinfo=now.tzinfo)
        if offset == 0 and cand < now:
            continue
        return cand
    return None


@dataclass
class LaunchTask:
    """一条定时运行计划（与 DB 行一一对应）。"""
    id: Optional[int] = None
    name: str = ""
    weekdays: str = "*"
    start_time: str = "08:00"
    end_time: Optional[str] = None
    target: str = TARGET_SELF        # "self" 或可执行文件路径
    args: str = ""
    kill_at_end: bool = False
    enabled: bool = True
    last_fired_date: Optional[str] = None

    @staticmethod
    def from_row(row: Mapping[str, Any]) -> "LaunchTask":
        def g(key, default=None):
            try:
                v = row[key]
            except (KeyError, IndexError):
                return default
            return v if v is not None else default

        return LaunchTask(
            id=g("id"), name=g("name", ""), weekdays=g("weekdays", "*"),
            start_time=g("start_time", "08:00"), end_time=g("end_time"),
            target=g("target", TARGET_SELF), args=g("args", ""),
            kill_at_end=bool(g("kill_at_end", 0)), enabled=bool(g("enabled", 1)),
            last_fired_date=g("last_fired_date"))

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "weekdays": self.weekdays,
                "start_time": self.start_time, "end_time": self.end_time,
                "target": self.target, "args": self.args,
                "kill_at_end": int(self.kill_at_end), "enabled": int(self.enabled),
                "last_fired_date": self.last_fired_date}


def is_module_target(target: str) -> bool:
    """目标是否是"软件内的某个功能"。"""
    return bool(target) and str(target).startswith(MODULE_PREFIX)


def module_of(target: str) -> str:
    """从 module:<id> 里取出模块 id。"""
    return str(target)[len(MODULE_PREFIX):] if is_module_target(target) else ""
