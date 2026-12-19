import sqlite3

from services.storage_service import StorageService
from core.contracts.session import Session
from core.contracts.state import SessionState as S
from core.contracts.util import iso_utc
from tests._util import fresh_db


def _mk_session(repo, sid="x1"):
    repo.sessions.create(Session(id=sid, type="self_study", name="n", status=S.RUNNING,
                                 config_snapshot={"a": 1}, tz="UTC", created_at=iso_utc()))


def test_validate_ok(tmp_path):
    assert StorageService.validate(tmp_path / "newdir").ok


def test_validate_file_conflict(tmp_path):
    f = tmp_path / "afile"
    f.write_text("x", encoding="utf-8")
    assert not StorageService.validate(f).ok


def test_backup_and_restore_roundtrip(tmp_path):
    conn, repo = fresh_db(tmp_path)
    st = StorageService(conn, tmp_path / "db.sqlite", tmp_path)

    _mk_session(repo, "keep")
    b = st.backup()
    assert b.exists()
    assert "studypilot_manual" in b.name

    repo.sessions.delete("keep")
    assert repo.sessions.get("keep") is None

    st.restore(b)                       # 恢复前自动备份当前
    assert repo.sessions.get("keep") is not None
    assert len(st.list_backups()) >= 2
    conn.close()


def test_restore_rejects_corrupt(tmp_path):
    conn, repo = fresh_db(tmp_path)
    st = StorageService(conn, tmp_path / "db.sqlite", tmp_path)
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a sqlite file")
    import pytest
    with pytest.raises(Exception):
        st.restore(bad)
    conn.close()


def test_relocate_migrates_data(tmp_path):
    conn, repo = fresh_db(tmp_path)
    st = StorageService(conn, tmp_path / "db.sqlite", tmp_path)
    _mk_session(repo, "rel")
    d2 = tmp_path / "migrated"
    new_db = st.relocate(d2)
    assert (d2 / "Database" / "studypilot.db").exists()
    # 迁移后连接已指向新库，数据仍在（用 st.conn 直接验证，避免深层临时路径再开连接）
    got = st.conn.execute("SELECT id FROM sessions WHERE id='rel'").fetchone()
    assert got is not None
    assert st.count_tables() >= 6
