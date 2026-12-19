"""数据库连接（技术规范 §6.1）。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

_PRAGMAS = (
    "PRAGMA journal_mode = WAL;",
    "PRAGMA foreign_keys = ON;",
    "PRAGMA busy_timeout = 5000;",
)


def open_connection(db_path: str | Path, *, check_same_thread: bool = False) -> sqlite3.Connection:
    """打开 SQLite 连接并应用全局 pragma。

    默认 check_same_thread=False：连接由 Repository 内部加锁串行化访问，
    允许核心线程持有同一连接（写操作在锁内）。
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    for p in _PRAGMAS:
        conn.execute(p)
    conn.commit()
    return conn


def get_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def set_version(conn: sqlite3.Connection, v: int) -> None:
    conn.execute(f"PRAGMA user_version = {int(v)}")
