from services.export_service import ExportService
from core.contracts.session import Session
from core.contracts.state import SessionState as S
from core.contracts.util import iso_utc
from tests._util import fresh_db


def _mk(repo, sid):
    repo.sessions.create(Session(id=sid, type="evening_recite", name="晚诵", status=S.COMPLETED,
                                 start_at=iso_utc(), end_at=iso_utc(), end_reason="user_stop",
                                 config_snapshot={}, tz="UTC", created_at=iso_utc()))


def test_export_sessions_csv(tmp_path):
    conn, repo = fresh_db(tmp_path)
    _mk(repo, "e1")
    ex = ExportService(repo, tmp_path)
    p = ex.export_sessions()
    assert p.exists() and p.suffix == ".csv"
    text = p.read_text(encoding="utf-8-sig")
    assert "id,type,name" in text.splitlines()[0]
    assert "e1" in text and "evening_recite" in text
    conn.close()


def test_export_state_events(tmp_path):
    conn, repo = fresh_db(tmp_path)
    _mk(repo, "e2")
    repo.state_events.add("e2", "start", iso_utc())
    repo.state_events.add("e2", "stop", iso_utc())
    p = ExportService(repo, tmp_path).export_state_events("e2")
    lines = p.read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 3  # header + 2 events
    conn.close()


def test_export_empty(tmp_path):
    conn, repo = fresh_db(tmp_path)
    p = ExportService(repo, tmp_path).export_state_events("none")
    assert "无数据" in p.read_text(encoding="utf-8-sig")
    conn.close()
