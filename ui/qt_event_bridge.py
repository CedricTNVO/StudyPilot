"""EventBus -> Qt 信号桥（技术规范 §3.6 / §11）。

核心不 import Qt；本桥仅在 UI 层把任意可调用投递到主线程执行。
"""
from __future__ import annotations

from typing import Callable


def install_marshaller(bus) -> "QtEventBridge":
    """把 UI 模式事件投递到 Qt 主线程。需在 QApplication 存在后调用。"""
    bridge = QtEventBridge()
    bus.set_ui_marshaller(bridge.post)
    return bridge


class QtEventBridge:
    def __init__(self):
        from PySide6.QtCore import QObject, Signal, Slot

        class _Dispatcher(QObject):
            invoked = Signal(object)

            @Slot(object)
            def _run(self, fn):
                try:
                    fn()
                except Exception:  # noqa: BLE001  界面回调不得反噬核心
                    pass

        self._d = _Dispatcher()
        # 必须显式连接：PySide6 的 Signal/Slot 装饰器不会自动绑定。
        # 缺这一行时 emit() 发出的事件会被静默丢弃，界面永远收不到更新。
        self._d.invoked.connect(self._d._run)

    def post(self, fn: Callable[[], None]) -> None:
        self._d.invoked.emit(fn)
