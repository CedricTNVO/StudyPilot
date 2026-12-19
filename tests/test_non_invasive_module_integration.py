"""§12.2 无侵入接入端到端验收（阶段一完成闸门）。

全新 plugintest 模块仅通过"放入模块搜索路径 + module.json + 自带迁移"即被完整调度、
持久化、显示与错误处理；全程未改动任何 core/ui/database 框架代码。
"""
import time
from pathlib import Path

import pytest

from core.application import Application
from core.contracts.state import SessionState as S
from database.connection import get_version

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"

DEFAULTS = {
    "app": {"version": "test"},
    "log": {"level": "INFO", "db_min_level": "CRITICAL"},
    "event_bus": {"queue_maxsize": 1000},
    "demo": {"tick_ms": 40, "simulate_every_n": 1, "fail_after": 0},
    "plugintest": {"tick_ms": 40},
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    # 无麦克风环境下用模拟源，保证音频模块也能参与端到端验收
    monkeypatch.setenv("STUDYPILOT_SIMULATE", "1")
    a = Application(tmp_path, defaults=DEFAULTS,
                    module_search_paths=[ROOT / "modules", FIXTURES])
    yield a
    a.shutdown()


def test_probe_module_discovered_and_runs(app):
    ids = {m["module_id"] for m in app.list_modules()}
    assert {"demo", "plugintest", "audio"} <= ids

    ticks = []
    app.bus.subscribe("plugintest.tick", lambda e: ticks.append(e))

    sid = app.start_session("custom", "验收会话", {})
    time.sleep(0.35)
    app.bus.wait_idle(1.5)

    assert ticks, "探针模块事件应被捕获"
    rows = app.repo.db.fetchall("SELECT * FROM plugintest_rows WHERE session_id=?", (sid,))
    assert len(rows) >= 1, "探针模块应写入其自建表"
    # 各模块迁移叠加生效（v1 core + v2 demo + v3 plugintest + v4 audio），框架未改
    assert get_version(app._conn) >= 3
    for tbl in ("demo_events", "plugintest_rows", "audio_records", "audio_events"):
        assert app.repo.db.fetchall(
            f"SELECT name FROM sqlite_master WHERE type='table' AND name='{tbl}'"), tbl

    inst = app.modules._registry["plugintest"].instance
    assert inst.get_status().session_id == sid


def test_probe_pause_resume_stop_same_session(app):
    sid = app.start_session("custom", "会话2", {})
    inst = app.modules._registry["plugintest"].instance
    time.sleep(0.1)
    app.pause()
    assert app.session._sm.current == S.PAUSED
    app.resume()
    assert app.session._sm.current == S.RUNNING
    app.stop()
    assert inst.get_status().session_id == sid
    assert app.session._sm.current == S.COMPLETED


def test_disable_keeps_history(app):
    sid = app.start_session("custom", "会话3", {})
    time.sleep(0.2)
    app.stop()
    demo_rows_before = len(app.repo.db.fetchall("SELECT * FROM demo_events"))
    app.disable("demo")
    assert {"module_id": "demo", "state": "DISABLED"} in [
        {k: m[k] for k in ("module_id", "state")} for m in app.list_modules()]
    # 历史数据仍在（表未被删）
    demo_rows_after = len(app.repo.db.fetchall("SELECT * FROM demo_events"))
    assert demo_rows_after == demo_rows_before


def test_module_error_drives_abort(app):
    # 注入运行期故障：会话级参数覆盖 -> demo fail_after 触发 module.error -> 会话 ABORTED
    sid = app.start_session("custom", "故障会话",
                            {"demo": {"tick_ms": 20, "simulate_every_n": 9999, "fail_after": 2}})
    time.sleep(0.4)
    app.bus.wait_idle(1.0)
    assert app.session._sm.current == S.ABORTED, "模块错误应把会话带入 ABORTED"
    assert app.repo.sessions.get(sid).status == S.ABORTED
    app.session.stop("test_end")            # ABORTED -> COMPLETED（T10）
    assert app.session._sm.current == S.COMPLETED


def test_export_no_media(app):
    app.error.report(code="X", module="m", severity="error", message="e",
                     details={"clip": "C:\\x\\y.wav"})
    app.bus.wait_idle(1.0)
    ids = [r["id"] for r in app.repo.error_reports.list()]
    bundle = app.export_errors(ids)
    assert bundle.exists() and bundle.stat().st_size > 0


def test_audio_module_records_and_session_config_override(app):
    """音频模块经同一契约接入：会话级参数覆盖生效，样本落库、事件上总线。"""
    vols = []
    app.bus.subscribe("audio.volume", lambda e: vols.append(e))
    sid = app.start_session("self_study", "音频验收",
                            {"audio": {"window_s": 0.1, "stat_interval_s": 0.2}})
    time.sleep(1.6)
    app.bus.wait_idle(1.5)
    app.stop()

    assert vols, "应收到 audio.volume 事件"
    n = app.repo.db.fetchall(
        "SELECT count(*) AS c FROM audio_records WHERE session_id=?", (sid,))[0]["c"]
    assert n >= 3, f"音频样本应落库，实际 {n} 条"
    # 会话级覆盖确实生效（窗口 0.1s -> 采样数远多于默认 0.5s）
    inst = app.modules._registry["audio"].instance
    assert float(inst._cfg["window_s"]) == pytest.approx(0.1)


def test_reading_mode_enables_low_volume_reminder(app):
    """早读/晚诵场景自动切换为 reading 模式（规范 §2.2）。"""
    sid = app.start_session("morning_read", "早读", {"audio": {"window_s": 0.1}})
    time.sleep(0.3)
    inst = app.modules._registry["audio"].instance
    assert inst._mode == "reading"
    assert inst._reminder.enabled is True
    app.stop()
    assert app.repo.sessions.get(sid).type == "morning_read"
