"""门面鲁棒性：非法状态转换不得把异常抛到界面（UI 按钮不应导致崩溃）。"""
from pathlib import Path

import pytest

from core.application import Application

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {"app": {"version": "t"}, "log": {"level": "INFO", "db_min_level": "CRITICAL"},
            "event_bus": {"queue_maxsize": 1000}}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDYPILOT_SIMULATE", "1")
    a = Application(tmp_path, defaults=DEFAULTS, module_search_paths=[ROOT / "modules"])
    yield a
    a.shutdown()


def test_control_without_active_session_is_rejected_not_crash(app):
    assert app.pause() is False
    assert app.resume() is False
    assert app.stop() is False
    codes = [r["code"] for r in app.repo.error_reports.list()]
    assert "STATE_BUSY" in codes


def test_double_start_rejected(app):
    sid = app.start_session("self_study", "任务A", {})
    assert sid
    assert app.start_session("self_study", "任务B", {}) == ""   # 不抛异常
    assert app.stop() is True


def test_start_rejected_when_no_module_enabled(app):
    for m in app.list_modules():
        app.disable(m["module_id"])
    assert app.start_session("self_study", "无模块", {}) == ""
    codes = [r["code"] for r in app.repo.error_reports.list()]
    assert "STATE_START_REJECTED" in codes


def test_normal_lifecycle_still_works(app):
    sid = app.start_session("self_study", "正常", {})
    assert sid
    assert app.pause() is True
    assert app.resume() is True
    assert app.stop() is True
    assert app.repo.sessions.get(sid).status.value == "COMPLETED"
