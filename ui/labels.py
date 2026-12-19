"""界面文案映射：把内部枚举值/时间戳转成人话。

集中一处，避免各面板各写一份映射导致不一致。
本模块只依赖标准库，可在无 Qt 环境下导入。
"""
from __future__ import annotations

from datetime import datetime

SESSION_STATE_ZH = {
    "NOT_STARTED": "未开始",
    "PENDING": "等待中",
    "RUNNING": "进行中",
    "PAUSED": "已暂停",
    "COMPLETED": "已结束",
    "ABORTED": "异常中止",
}

MODULE_STATE_ZH = {
    "ENABLED": "已启用",
    "DISABLED": "已停用",
    "IDLE": "待机",
    "RUNNING": "运行中",
    "PAUSED": "已暂停",
    "STOPPED": "已停止",
    "ERROR": "出错",
}


def _norm(value) -> str:
    """把枚举 / 'SessionState.RUNNING' / 'RUNNING' 统一成 'RUNNING'。"""
    raw = getattr(value, "value", value)
    text = str(raw)
    if "." in text:                      # str(Enum) 可能是 "SessionState.RUNNING"
        head, _, tail = text.rpartition(".")
        if head and tail.isupper():
            return tail
    return text


def session_state_zh(value) -> str:
    """会话状态 -> 中文；未知值原样返回，不吞信息。"""
    if value is None:
        return "—"
    text = _norm(value)
    return SESSION_STATE_ZH.get(text, text)


def module_state_zh(value) -> str:
    """模块运行状态 -> 中文；未知值原样返回。"""
    if value is None:
        return "—"
    text = _norm(value)
    return MODULE_STATE_ZH.get(text, text)


def fmt_time(value) -> str:
    """ISO 字符串 / datetime -> 本机时间 'YYYY-MM-DD HH:MM'；解析失败原样返回。"""
    if value is None:
        return "—"
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return "—"
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return text
    if dt.tzinfo is not None:
        dt = dt.astimezone()            # UTC -> 本机时区
    return dt.strftime("%Y-%m-%d %H:%M")
