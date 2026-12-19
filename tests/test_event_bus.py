import threading

from core.event_bus import EventBus
from core.contracts.events import Event, DeliveryMode


def test_handler_isolation():
    bus = EventBus()
    seen, errs = [], []
    bus.set_error_handler(lambda e, ev, o: errs.append(e))

    def bad(e):
        raise RuntimeError("boom")

    bus.subscribe("t.a", bad, owner="b")
    bus.subscribe("t.a", lambda e: seen.append(e), owner="g")
    bus.publish(Event.make("t.a", "core"))
    assert bus.wait_idle(2.0)
    assert len(seen) == 1          # 正常 handler 仍收到
    assert len(errs) == 1          # 异常 handler 被隔离上报
    bus.stop()


def test_wildcard_and_per_session_ordering():
    bus = EventBus()
    seq = []
    bus.subscribe("s.*", lambda e: seq.append(e.payload["i"]))
    for i in range(5):
        bus.publish(Event.make("s.{}".format(i), "core", {"i": i}, session_id="x"))
    assert bus.wait_idle(2.0)
    assert seq == [0, 1, 2, 3, 4]
    bus.stop()


def test_publish_from_worker_thread():
    bus = EventBus()
    got = []
    bus.subscribe("w.x", lambda e: got.append(e))
    t = threading.Thread(target=lambda: bus.publish(Event.make("w.x", "core")))
    t.start()
    t.join()
    assert bus.wait_idle(2.0)
    assert len(got) == 1
    bus.stop()


def test_unsubscribe_all_owner():
    bus = EventBus()
    got = []
    bus.subscribe("u.*", lambda e: got.append(1), owner="x")
    bus.unsubscribe_all("x")
    bus.publish(Event.make("u.1", "core"))
    bus.wait_idle(2.0)
    assert got == []
    bus.stop()


def test_predicate_filter():
    bus = EventBus()
    got = []
    bus.subscribe("p.*", lambda e: got.append(e), predicate=lambda e: e.payload.get("keep"))
    bus.publish(Event.make("p.1", "core", {"keep": False}))
    bus.publish(Event.make("p.1", "core", {"keep": True}))
    bus.wait_idle(2.0)
    assert len(got) == 1
    bus.stop()


def test_backpressure_drop_oldest_with_error():
    errs = []
    bus = EventBus(maxsize=1, on_handler_error=lambda e, ev, o: errs.append(e))
    bus.stop()  # 停 dispatcher，令队列状态可控，专测溢出逻辑
    bus._queue.put_nowait(Event.make("a", "core"))
    bus._drop_oldest(Event.make("b", "core"))
    assert bus._queue.qsize() == 1
    assert errs and errs[-1] is None  # 溢出以 None 异常上报


def test_sync_mode_inline():
    bus = EventBus()
    order = []
    bus.subscribe("y.*", lambda e: order.append("sync"), mode=DeliveryMode.SYNC)
    bus.publish(Event.make("y.1", "core"))
    assert order == ["sync"]  # 发布线程内联立即执行
    bus.stop()
