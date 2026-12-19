"""迁移框架（技术规范 §6.2）。本文件是"不再改动"的框架；新增版本只追加 Migration。

约定：
- 版本号来自 PRAGMA user_version，单调递增。
- 每条迁移包在一个事务里：BEGIN -> up(conn) -> user_version=v -> COMMIT；失败 ROLLBACK 并抛 MigrationError。
- 幂等：up() 使用 CREATE TABLE IF NOT EXISTS 等可重放语句。
- 禁止半升级：任一迁移失败即中止启动。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Callable, Iterable, List

from core.contracts.state import MigrationError
from database.connection import get_version, set_version


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    up: Callable[[sqlite3.Connection], None]


def exec_script(conn: sqlite3.Connection, script: str) -> None:
    """逐条执行 DDL/DML，保持在外层显式事务内（避免 executescript 的隐式提交破坏回滚）。"""
    for stmt in script.split(";"):
        s = stmt.strip()
        if s:
            conn.execute(s)


def _validate_sequence(migrations: List[Migration]) -> None:
    versions = [m.version for m in migrations]
    if len(set(versions)) != len(versions):
        raise MigrationError(0, "sequence", "存在重复迁移版本号")
    if versions != sorted(versions):
        raise MigrationError(0, "sequence", "迁移版本号未升序排列")


def run_migrations(conn: sqlite3.Connection, migrations: Iterable[Migration]) -> int:
    """执行待应用迁移，返回最终版本。失败时回滚并保持版本不变（不半升级）。"""
    ms = sorted(migrations, key=lambda m: m.version)
    _validate_sequence(ms)

    prev_isolation = conn.isolation_level
    conn.isolation_level = None  # 手动事务控制，避免隐式 BEGIN 冲突
    conn.execute("PRAGMA foreign_keys = OFF;")
    try:
        current = get_version(conn)
        for m in ms:
            if m.version <= current:
                continue
            conn.execute("BEGIN")
            try:
                m.up(conn)
                set_version(conn, m.version)
            except Exception as exc:  # noqa: BLE001
                _safe_rollback(conn)
                raise MigrationError(m.version, m.name, exc) from exc
            else:
                conn.execute("COMMIT")
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.isolation_level = prev_isolation
    return get_version(conn)


def _safe_rollback(conn: sqlite3.Connection) -> None:
    try:
        conn.execute("ROLLBACK")
    except sqlite3.Error:
        pass
