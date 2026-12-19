"""全天历史：数据加载、降采样、保留清理、CSV 导出（阶段二规范 §7.3 / §9）。

纯逻辑、无 Qt，可离线单测。"全天"按**本机时区**的日历日切分，再换算成 UTC 区间查询，
避免跨时区把同一天切到两天。
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

PAUSE_TYPES = ("pause", "resume")


def _z(dt: datetime) -> str:
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def day_bounds_utc(date_str: str) -> tuple[str, str]:
    """本机日历日 YYYY-MM-DD -> (UTC 起始, UTC 结束) ISO 字符串。"""
    start_local = datetime.fromisoformat(f"{date_str}T00:00:00").astimezone()
    return _z(start_local), _z(start_local + timedelta(days=1))


def epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def load_points(repo, date_str: str, offset_db: float) -> list:
    """当日音量点：[(ts, 显示分贝)]，按时间升序。"""
    lo, hi = day_bounds_utc(date_str)
    rows = repo.db.fetchall(
        "SELECT ts, volume FROM audio_records WHERE ts >= ? AND ts < ? ORDER BY ts",
        (lo, hi))
    return [(r["ts"], round(r["volume"] + offset_db, 1)) for r in rows]


def load_events(repo, date_str: str) -> list:
    lo, hi = day_bounds_utc(date_str)
    rows = repo.db.fetchall(
        "SELECT * FROM audio_events WHERE start_at >= ? AND start_at < ? ORDER BY start_at",
        (lo, hi))
    return [dict(zip(r.keys(), tuple(r))) for r in rows]


def load_pauses(repo, date_str: str) -> list:
    """当日暂停区间 [(开始, 结束)]；未闭合的暂停截到当日结束。"""
    lo, hi = day_bounds_utc(date_str)
    rows = repo.db.fetchall(
        "SELECT event_type, timestamp FROM state_events "
        "WHERE timestamp >= ? AND timestamp < ? AND event_type IN (?,?) ORDER BY timestamp",
        (lo, hi, PAUSE_TYPES[0], PAUSE_TYPES[1]))
    out: list = []
    open_at = None
    for r in rows:
        if r["event_type"] == "pause" and open_at is None:
            open_at = r["timestamp"]
        elif r["event_type"] == "resume" and open_at is not None:
            out.append((open_at, r["timestamp"]))
            open_at = None
    if open_at is not None:
        out.append((open_at, hi))
    return out


def bucket_series(points: list, date_str: str, bucket_s: int = 60) -> list:
    """降采样：[(桶起始 epoch, 桶内平均显示分贝)]，用于全天曲线绘制。"""
    if not points:
        return []
    lo, _ = day_bounds_utc(date_str)
    start = epoch(lo)
    acc: dict = {}
    for ts, db in points:
        b = int((epoch(ts) - start) // bucket_s)
        acc.setdefault(b, []).append(db)
    return [(start + b * bucket_s, round(sum(v) / len(v), 1))
            for b, v in sorted(acc.items())]


def prune_records(repo, days: int) -> int:
    """删除 N 天前的 audio_records（事件表保留，因其体量小且是结论性数据）。"""
    cutoff = _z(datetime.now(timezone.utc) - timedelta(days=int(days)))
    cur = repo.db.execute("DELETE FROM audio_records WHERE ts < ?", (cutoff,))
    return int(cur.rowcount or 0)


def export_points_csv(points: list, path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["ts", "display_db"])
        for ts, db in points:
            w.writerow([ts, db])
    return path
