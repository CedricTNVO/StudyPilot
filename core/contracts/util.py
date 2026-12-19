"""公共工具：标识符与时间。核心层统一时间基准为 UTC（技术规范 §1.2）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone


def new_id() -> str:
    """UUIDv4 字符串，用于 session_id / event_id。"""
    return str(uuid.uuid4())


def now_utc() -> datetime:
    """带时区的当前 UTC 时间。"""
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime | None = None) -> str:
    """UTC ISO-8601（带 Z，毫秒），用于持久化与事件时间戳。"""
    if dt is None:
        dt = now_utc()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_utc(s: str | None) -> datetime | None:
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)
