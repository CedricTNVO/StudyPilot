from datetime import datetime, timezone, timedelta

from core.session_manager import SessionManager, compute_valid_duration
from core.contracts.state import SessionState as S
from core.contracts.util import iso_utc
from tests._util import fresh_db, make_bus, FakeOrchestrator


def test_valid_duration_excludes_pause():
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    events = [
        {"event_type": "start", "timestamp": iso_utc(t)},
        {"event_type": "pause", "timestamp": iso_utc(t + timedelta(seconds=10))},
        {"event_type": "resume", "timestamp": iso_utc(t + timedelta(seconds=20))},
        {"event_type": "stop", "timestamp": iso_utc(t + timedelta(seconds=30))},
    ]
    assert compute_valid_duration(events) == 20.0


def test_valid_duration_open_running_uses_now():
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    events = [{"event_type": "start", "timestamp": iso_utc(t)}]
    now = t + timedelta(seconds=7)
    assert compute_valid_duration(events, now=now) == 7.0


def test_session_lifecycle_and_dangling(tmp_path):
    conn, repo = fresh_db(tmp_path)
    bus = make_bus()
    orch = FakeOrchestrator()
    sm = SessionManager(repo, bus, orch)

    s = sm.start("self_study", "晚自习", {})
    assert sm.active_session_id == s.id
    assert sm._sm.current == S.RUNNING
    assert len(sm.list_dangling()) == 1          # 运行中 -> 悬挂

    sm.pause()
    assert sm._sm.current == S.PAUSED
    sm.resume()
    assert sm._sm.current == S.RUNNING
    sm.stop("user_stop")
    assert sm.active_session_id is None

    stored = repo.sessions.get(s.id)
    assert stored.status == S.COMPLETED
    assert stored.end_reason == "user_stop"
    assert sm.list_dangling() == []               # 结束 -> 无悬挂
    assert ("start", s.id) in orch.calls and ("stop", s.id) in orch.calls
    bus.stop()
    conn.close()


def test_start_rejects_second_active_session(tmp_path):
    conn, repo = fresh_db(tmp_path)
    bus = make_bus()
    sm = SessionManager(repo, bus, FakeOrchestrator())
    sm.start("a", "任务A", {})
    import pytest
    with pytest.raises(RuntimeError):
        sm.start("b", "任务B", {})
    bus.stop()
    conn.close()
