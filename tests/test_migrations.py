import pytest

from database.connection import open_connection, get_version
from database.migration_runner import run_migrations, Migration, exec_script
from database.migrations.v1_core import MIGRATIONS
from core.contracts.state import MigrationError

CORE_TABLES = {"sessions", "state_events", "module_configs", "system_logs",
               "error_reports", "reports"}


def _tables(conn):
    return {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def test_empty_to_latest(tmp_path):
    conn = open_connection(tmp_path / "a.db")
    assert run_migrations(conn, MIGRATIONS) == 1
    assert CORE_TABLES <= _tables(conn)
    conn.close()


def test_replay_idempotent(tmp_path):
    conn = open_connection(tmp_path / "b.db")
    run_migrations(conn, MIGRATIONS)
    assert run_migrations(conn, MIGRATIONS) == 1   # 重放不报错、不回退
    conn.close()


def test_additive_v2_does_not_touch_v1(tmp_path):
    conn = open_connection(tmp_path / "c.db")
    run_migrations(conn, MIGRATIONS)

    def up2(c):
        exec_script(c, "CREATE TABLE IF NOT EXISTS demo_events(id INTEGER PRIMARY KEY, session_id TEXT)")

    assert run_migrations(conn, MIGRATIONS + [Migration(2, "demo", up2)]) == 2
    assert "demo_events" in _tables(conn) and "sessions" in _tables(conn)
    conn.close()


def test_failure_rolls_back_and_keeps_version(tmp_path):
    conn = open_connection(tmp_path / "d.db")
    run_migrations(conn, MIGRATIONS)

    def up_bad(c):
        exec_script(c, "CREATE TABLE IF NOT EXISTS vfail(id INTEGER)")
        c.execute("INSERT INTO no_such_table VALUES (1)")   # 触发异常

    with pytest.raises(MigrationError):
        run_migrations(conn, MIGRATIONS + [Migration(2, "bad", up_bad)])
    assert get_version(conn) == 1
    assert "vfail" not in _tables(conn)   # 半升级被回滚
    conn.close()


def test_sequence_validation(tmp_path):
    conn = open_connection(tmp_path / "e.db")
    dup = [Migration(1, "a", lambda c: None), Migration(1, "b", lambda c: None)]
    with pytest.raises(MigrationError):
        run_migrations(conn, dup)
    conn.close()
