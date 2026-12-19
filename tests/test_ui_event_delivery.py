"""回归测试：UI 事件投递与界面文案（曾导致界面不刷新/空白/闪退的两处根因）。

1. DeliveryMode 必须是 str 枚举 + subscribe 必须把字符串模式转成枚举，
   否则 `sub.mode == DeliveryMode.UI` 恒为假，界面回调会退回 Dispatcher 线程
   在非 GUI 线程里改 Qt 控件（崩溃、界面随机不刷新）。
2. QtEventBridge 必须把信号连到槽，否则 UI 模式事件被静默丢弃（界面永不更新）。
"""
from __future__ import annotations

import pytest

from core.contracts.events import DeliveryMode
from core.event_bus import EventBus
from ui.labels import fmt_time, module_state_zh, session_state_zh


def test_delivery_mode_accepts_string_comparison():
    assert DeliveryMode.UI == "ui"
    assert DeliveryMode.ASYNC == "async"
    assert DeliveryMode.SYNC == "sync"


def test_subscribe_coerces_string_mode_to_enum():
    bus = EventBus()
    try:
        sub = bus.subscribe("session.*", lambda e: None, mode="ui", owner="t")
        assert sub.mode is DeliveryMode.UI, "字符串模式必须转成枚举，否则 UI 投递失效"
        sub2 = bus.subscribe("session.*", lambda e: None, owner="t2")   # 默认 ASYNC
        assert sub2.mode is DeliveryMode.ASYNC
    finally:
        bus.stop()


def test_ui_mode_uses_marshaller_when_registered():
    """UI 模式必须走 marshaller（主线程），而不是在 Dispatcher 线程内联执行。"""
    bus = EventBus()
    try:
        posted = []
        bus.set_ui_marshaller(posted.append)
        bus.subscribe("session.stopped", lambda e: None, mode="ui", owner="ui")
        from core.contracts.events import Event
        bus.publish(Event.make("session.stopped", "test", {}))
        assert bus.wait_idle(2.0)
        assert len(posted) == 1, "UI 订阅未经过 marshaller，界面回调会在后台线程执行"
    finally:
        bus.stop()


def test_ui_bridge_connects_signal_to_slot():
    pytest.importorskip("PySide6")
    import inspect

    from ui import qt_event_bridge
    src = inspect.getsource(qt_event_bridge.QtEventBridge.__init__)
    assert ".connect(" in src, "QtEventBridge 必须把 invoked 信号连到槽，否则事件被丢弃"


def test_timeline_activity_filter_covers_module_events():
    pytest.importorskip("PySide6")
    from ui.panels.timeline_panel import _is_activity

    assert _is_activity("session.state_changed")
    assert _is_activity("module.state_changed")
    assert _is_activity("error.created")
    assert _is_activity("some_module.event_started")     # 曾被漏掉 -> 时间轴空白
    assert _is_activity("some_module.event_ended")
    assert _is_activity("some_module.device_error")
    assert not _is_activity("some_module.volume")        # 高频采样，不进时间轴


def test_labels_are_human_readable():
    assert session_state_zh("ABORTED") == "异常中止"
    assert session_state_zh("NOT_STARTED") == "未开始"
    assert module_state_zh("IDLE") == "待机"
    assert module_state_zh("RUNNING") == "运行中"
    # str(枚举) 形式也要能识别
    assert session_state_zh("SessionState.PAUSED") == "已暂停"
    # 未知值不吞信息
    assert session_state_zh("WEIRD") == "WEIRD"


def test_fmt_time_is_local_and_readable():
    ts = fmt_time("2026-12-18T18:48:39.504Z")
    assert "T" not in ts and "Z" not in ts and len(ts) == 16
    assert fmt_time("not-a-time") == "not-a-time"        # 解析失败原样返回
