"""契约二：EventBus（技术规范 §3）。核心层不依赖 Qt。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Mapping, Optional

from .util import iso_utc, new_id


@dataclass(frozen=True)
class Event:
    event_id: str
    type: str                       # "domain.action"
    timestamp: str                  # UTC ISO-8601
    source: str                     # module_id 或 "core"
    payload: Mapping[str, Any] = field(default_factory=dict)
    session_id: Optional[str] = None
    schema_version: int = 1

    @staticmethod
    def make(type: str, source: str, payload: Optional[Mapping[str, Any]] = None,
             session_id: Optional[str] = None) -> "Event":
        return Event(event_id=new_id(), type=type, timestamp=iso_utc(),
                     source=source, payload=dict(payload or {}), session_id=session_id)


class DeliveryMode(str, Enum):
    """投递模式。

    继承 str 是有意的：调用方常写 mode="ui"（字符串），而总线内部用
    `sub.mode == DeliveryMode.UI` 判断。普通 Enum 下两者恒不相等，会导致
    界面回调悄悄退回 Dispatcher 线程执行（在非 GUI 线程改 Qt 控件 -> 崩溃）。
    """
    ASYNC = "async"   # 经 Dispatcher 线程
    SYNC = "sync"     # 发布线程内联（仅核心内部快速路径）
    UI = "ui"         # 投递到 UI 主线程（需注册 ui marshaller，见 EventBus.set_ui_marshaller）


class Subscription:
    __slots__ = ("key", "pattern", "handler", "mode", "predicate", "owner")

    def __init__(self, key, pattern, handler, mode, predicate, owner):
        self.key = key
        self.pattern = pattern
        self.handler = handler
        self.mode = mode
        self.predicate = predicate
        self.owner = owner


class IEventBus(ABC):
    @abstractmethod
    def publish(self, event: Event) -> None:
        """非阻塞（ASYNC 入队即返回）。"""

    @abstractmethod
    def subscribe(self, type_pattern: str, handler: Callable[[Event], None], *,
                  mode: DeliveryMode = DeliveryMode.ASYNC,
                  predicate: Optional[Callable[[Event], bool]] = None,
                  owner: str = "anonymous") -> Subscription:
        """type_pattern 支持 'session.*' 与 '*'。"""

    @abstractmethod
    def unsubscribe(self, sub: Subscription) -> None: ...

    @abstractmethod
    def unsubscribe_all(self, owner: str) -> None: ...
