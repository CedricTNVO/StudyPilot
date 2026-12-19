import time

from modules.demo.module import DemoModule
from core.contracts.module import ModuleContext, ModuleRuntimeState
from tests._util import fresh_db, make_bus


class NoopLogger:
    def __getattr__(self, _):
        return lambda *a, **k: None


def _ctx(tmp, bus, repo):
    return ModuleContext(session_id="sess-A", module_id="demo", bus=bus,
                         config={}, logger=NoopLogger(), repo=repo, app_version="1.0")


def _ensure_demo_table(repo):
    repo.db.execute(
        "CREATE TABLE IF NOT EXISTS demo_events(id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " session_id TEXT, at TEXT, value REAL)")


def test_validate_rejects_bad_config():
    m = DemoModule()
    m.configure({"tick_ms": 0})
    assert not m.validate().ok
    m.configure({"tick_ms": 50, "fail_on_start": True})
    assert not m.validate().ok


def test_lifecycle_pause_resume_count(tmp_path):
    conn, repo = fresh_db(tmp_path)
    _ensure_demo_table(repo)
    bus = make_bus()
    m = DemoModule()
    m.configure({"tick_ms": 30, "simulate_every_n": 2, "fail_after": 0})
    assert m.validate().ok

    m.start(_ctx(tmp_path, bus, repo))
    assert m.get_status().state == ModuleRuntimeState.RUNNING
    time.sleep(0.18)
    c_running = m.get_status().metrics["count"]
    assert c_running > 0

    m.pause()
    assert m.get_status().state == ModuleRuntimeState.PAUSED
    time.sleep(0.15)                              # 等在途 tick 结束（> tick_ms）
    c_paused = m.get_status().metrics["count"]
    time.sleep(0.12)
    assert m.get_status().metrics["count"] == c_paused  # 暂停期间不再计数

    m.resume()
    time.sleep(0.12)
    assert m.get_status().metrics["count"] > c_paused   # 沿用同一 session 计数不清零
    assert m.get_status().session_id == "sess-A"

    m.stop()
    assert m.get_status().state == ModuleRuntimeState.STOPPED
    bus.wait_idle(1.0)
    rows = repo.db.fetchall("SELECT * FROM demo_events WHERE session_id=?", ("sess-A",))
    assert len(rows) >= 1                                # 已落库模拟事件
    bus.stop()
    conn.close()


def test_fail_after_emits_module_error(tmp_path):
    conn, repo = fresh_db(tmp_path)
    _ensure_demo_table(repo)
    bus = make_bus()
    errors = []
    bus.subscribe("module.error", lambda e: errors.append(e))
    m = DemoModule()
    m.configure({"tick_ms": 20, "simulate_every_n": 9999, "fail_after": 3})
    m.start(_ctx(tmp_path, bus, repo))
    time.sleep(0.2)
    bus.wait_idle(1.0)
    assert errors and errors[0].payload.get("module_id") == "demo"
    m.stop()
    bus.stop()
    conn.close()
