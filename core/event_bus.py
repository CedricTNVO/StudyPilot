"""EventBus 实现（技术规范 §3）。纯 Python、无 Qt 依赖，单 Dispatcher 线程。

- 至多一次；每会话有序；handler 隔离；有界队列 + 分级背压。
- UI 模式经 set_ui_marshaller 注册的回调投递主线程；未注册则退回 Dispatcher。
"""
from __future__ import annotations

import queue
import threading
from typing import Callable, Optional

from core.contracts.events import (DeliveryMode, Event, IEventBus, Subscription)

_CRITICAL_PREFIXES = ("session.", "module.", "error.")


def _matcher(pattern: str) -> Callable[[str], bool]:
    if pattern == "*":
        return lambda t: True
    if pattern.endswith(".*"):
        prefix = pattern[:-1]  # 保留末尾点，"session."
        return lambda t: t.startswith(prefix)
    return lambda t: t == pattern


class EventBus(IEventBus):
    def __init__(self, *, maxsize: int = 10000, on_handler_error: Optional[Callable] = None):
        self._subs: list[Subscription] = []
        self._lock = threading.RLock()
        self._queue: "queue.Queue[Optional[Event]]" = queue.Queue(maxsize=maxsize)
        self._on_handler_error = on_handler_error
        self._marshaller: Optional[Callable[[Callable], None]] = None
        self._seq = 0
        self._stop = threading.Event()
        self._idle = threading.Condition()
        self._pending = 0
        self._thread = threading.Thread(target=self._dispatch_loop, name="event-bus", daemon=True)
        self._thread.start()

    # ---- 订阅 ----
    def subscribe(self, type_pattern, handler, *, mode=DeliveryMode.ASYNC,
                  predicate=None, owner="anonymous") -> Subscription:
        # 调用方可能传字符串（mode="ui"）；统一转成枚举，避免模式判断失效
        if isinstance(mode, str) and not isinstance(mode, DeliveryMode):
            try:
                mode = DeliveryMode(mode)
            except ValueError:
                pass
        sub = Subscription(key=self._next_key(), pattern=_matcher(type_pattern),
                           handler=handler, mode=mode, predicate=predicate, owner=owner)
        with self._lock:
            self._subs.append(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            self._subs = [s for s in self._subs if s.key != sub.key]

    def unsubscribe_all(self, owner: str) -> None:
        with self._lock:
            self._subs = [s for s in self._subs if s.owner != owner]

    def set_ui_marshaller(self, fn: Callable[[Callable], None]) -> None:
        self._marshaller = fn

    def set_error_handler(self, fn: Optional[Callable]) -> None:
        self._on_handler_error = fn

    def _next_key(self):
        with self._lock:
            self._seq += 1
            return self._seq

    # ---- 发布 ----
    def publish(self, event: Event) -> None:
        with self._lock:
            synced = [s for s in self._subs
                      if s.pattern(event.type) and s.mode == DeliveryMode.SYNC
                      and (not s.predicate or s.predicate(event))]
        for sub in synced:
            self._safe_call(sub, event)

        async_subs = self._has_async_or_ui()
        if not async_subs:
            return
        self._enqueue(event)

    def _has_async_or_ui(self) -> bool:
        with self._lock:
            return any(s.mode != DeliveryMode.SYNC for s in self._subs)

    def _enqueue(self, event: Event) -> None:
        critical = event.type.startswith(_CRITICAL_PREFIXES)
        with self._idle:
            self._pending += 1
        try:
            if critical:
                self._queue.put(event)  # BLOCK，保序
            else:
                try:
                    self._queue.put_nowait(event)
                except queue.Full:
                    self._drop_oldest(event)
        except Exception:
            with self._idle:
                self._pending -= 1
                self._idle.notify_all()
            raise

    def _drop_oldest(self, event: Event) -> None:
        try:
            self._queue.get_nowait()
        except queue.Empty:
            pass
        self._queue.put_nowait(event)
        self._report_overflow()

    def _report_overflow(self) -> None:
        if self._on_handler_error:
            self._on_handler_error(None, None, "BUS_OVERFLOW")

    # ---- Dispatcher ----
    def _dispatch_loop(self) -> None:
        while not self._stop.is_set():
            try:
                event = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if event is None:  # 仅用于唤醒，不计入 pending
                break
            try:
                self._deliver(event)
            finally:
                with self._idle:
                    self._pending -= 1
                    self._idle.notify_all()

    def _deliver(self, event: Event) -> None:
        with self._lock:
            subs = [s for s in self._subs
                    if s.pattern(event.type) and s.mode != DeliveryMode.SYNC
                    and (not s.predicate or s.predicate(event))]
        for sub in subs:
            if sub.mode == DeliveryMode.UI and self._marshaller:
                self._marshaller(lambda e=event, s=sub: self._safe_call(s, e))
            else:
                self._safe_call(sub, event)

    def _safe_call(self, sub: Subscription, event: Optional[Event]) -> None:
        try:
            if event is None:  # overflow 哨兵
                return
            sub.handler(event)
        except Exception as exc:  # noqa: BLE001  handler 隔离（§3.4）
            if self._on_handler_error:
                try:
                    self._on_handler_error(exc, event, getattr(sub, "owner", "unknown"))
                except Exception:  # noqa: BLE001
                    pass

    # ---- 生命周期 ----
    def wait_idle(self, timeout: float = 5.0) -> bool:
        """阻塞直到已入队事件全部分发完毕（测试/优雅退出用）。"""
        deadline = timeout
        with self._idle:
            while self._pending > 0 and deadline > 0:
                self._idle.wait(deadline)
                deadline = 0
            return self._pending == 0

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._queue.put(None)  # 唤醒
        self._thread.join(timeout=timeout)
