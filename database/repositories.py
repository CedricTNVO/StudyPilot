"""Repository 层（技术规范 §6.4）。统一连接 + 写锁，事务由调用方控制。

模块经 ModuleContext.repo 访问；本层不含任何业务模块专属表访问（无侵入）。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any, List, Mapping, Optional

from core.contracts.session import Session
from core.contracts.state import SessionState


class _BaseRepo:
    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock):
        self._conn = conn
        self._lock = lock


class SessionRepository(_BaseRepo):
    def create(self, s: Session) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (id,type,name,status,planned_start,planned_end,"
                "start_at,end_at,end_reason,schedule_id,config_snapshot,tz,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (s.id, s.type, s.name, s.status.value, s.planned_start, s.planned_end,
                 s.start_at, s.end_at, s.end_reason, s.schedule_id,
                 json.dumps(s.config_snapshot, ensure_ascii=False), s.tz, s.created_at),
            )
            self._conn.commit()

    def set_status(self, session_id: str, status: SessionState) -> None:
        with self._lock:
            self._conn.execute("UPDATE sessions SET status=? WHERE id=?",
                               (status.value, session_id))
            self._conn.commit()

    def set_start(self, session_id: str, start_at: str, status: SessionState) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET start_at=?, status=? WHERE id=?",
                (start_at, status.value, session_id))
            self._conn.commit()

    def finalize(self, session_id: str, end_at: str, end_reason: str,
                 status: SessionState) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET end_at=?, end_reason=?, status=? WHERE id=?",
                (end_at, end_reason, status.value, session_id))
            self._conn.commit()

    def get(self, session_id: str) -> Optional[Session]:
        row = self._conn.execute("SELECT * FROM sessions WHERE id=?",
                                 (session_id,)).fetchone()
        return _row_to_session(row) if row else None

    def list_dangling(self) -> List[Session]:
        rows = self._conn.execute(
            "SELECT * FROM sessions WHERE status IN ('PENDING','RUNNING','PAUSED','ABORTED') "
            "ORDER BY created_at").fetchall()
        return [_row_to_session(r) for r in rows]

    def list_by_date(self, date: str) -> List[Session]:
        rows = self._conn.execute(
            "SELECT * FROM sessions WHERE substr(created_at,1,10)=? ORDER BY created_at",
            (date,)).fetchall()
        return [_row_to_session(r) for r in rows]

    def list_all(self) -> List[Session]:
        rows = self._conn.execute("SELECT * FROM sessions ORDER BY created_at DESC").fetchall()
        return [_row_to_session(r) for r in rows]

    def delete(self, session_id: str) -> None:
        # state_events / reports 通过外键 ON DELETE CASCADE 一并清理
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self._conn.commit()


class StateEventRepository(_BaseRepo):
    def add(self, session_id: str, event_type: str, timestamp: str,
            reason: str = "", meta: Optional[Mapping[str, Any]] = None) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO state_events (session_id,event_type,timestamp,reason,meta) "
                "VALUES (?,?,?,?,?)",
                (session_id, event_type, timestamp, reason,
                 json.dumps(meta or {}, ensure_ascii=False)))
            self._conn.commit()
            return int(cur.lastrowid)

    def list(self, session_id: str) -> List[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM state_events WHERE session_id=? ORDER BY id",
            (session_id,)).fetchall()


class ModuleConfigRepository(_BaseRepo):
    def get(self, module_id: str) -> Optional[dict]:
        row = self._conn.execute(
            "SELECT * FROM module_configs WHERE module_id=?", (module_id,)).fetchone()
        if not row:
            return None
        return {"config": json.loads(row["config_json"]), "enabled": bool(row["enabled"])}

    def upsert(self, module_id: str, config: Mapping[str, Any], enabled: bool) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO module_configs (module_id,config_json,enabled,updated_at) "
                "VALUES (?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now')) "
                "ON CONFLICT(module_id) DO UPDATE SET config_json=excluded.config_json, "
                "enabled=excluded.enabled, updated_at=excluded.updated_at",
                (module_id, json.dumps(config, ensure_ascii=False), int(enabled)))
            self._conn.commit()


class LogRepository(_BaseRepo):
    def add(self, level: str, message: str, module: Optional[str] = None,
            session_id: Optional[str] = None, timestamp: Optional[str] = None) -> int:
        with self._lock:
            if timestamp:
                cur = self._conn.execute(
                    "INSERT INTO system_logs (level,module,message,session_id,timestamp) "
                    "VALUES (?,?,?,?,?)", (level, module, message, session_id, timestamp))
            else:
                cur = self._conn.execute(
                    "INSERT INTO system_logs (level,module,message,session_id) "
                    "VALUES (?,?,?,?)", (level, module, message, session_id))
            self._conn.commit()
            return int(cur.lastrowid)

    def tail(self, limit: int = 200) -> List[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM system_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


class ErrorRepository(_BaseRepo):
    def add(self, code: str, module: Optional[str], severity: str, message: str,
            details: Optional[Mapping[str, Any]] = None, stack: str = "",
            session_id: Optional[str] = None) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO error_reports (code,module,severity,message,details,stack,session_id) "
                "VALUES (?,?,?,?,?,?,?)",
                (code, module, severity, message,
                 json.dumps(details or {}, ensure_ascii=False), stack, session_id))
            self._conn.commit()
            return int(cur.lastrowid)

    def get(self, report_id: int) -> Optional[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM error_reports WHERE id=?", (report_id,)).fetchone()

    def list(self, resolved: Optional[bool] = None) -> List[sqlite3.Row]:
        if resolved is None:
            return self._conn.execute(
                "SELECT * FROM error_reports ORDER BY id DESC").fetchall()
        return self._conn.execute(
            "SELECT * FROM error_reports WHERE resolved=? ORDER BY id DESC",
            (int(resolved),)).fetchall()


class ReportRepository(_BaseRepo):
    def add(self, session_id: Optional[str], report_path: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO reports (session_id,report_path) VALUES (?,?)",
                (session_id, report_path))
            self._conn.commit()
            return int(cur.lastrowid)


class _DbRepo(_BaseRepo):
    """通用受控 SQL 入口：供模块访问其自建表，仍走统一连接与写锁。"""

    def execute(self, sql: str, params: tuple = ()):
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def executemany(self, sql: str, seq_params) -> int:
        """批量写入（单事务），供高频模块落库使用。"""
        rows = list(seq_params)
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(sql, rows)
            self._conn.commit()
        return len(rows)

    def executescript(self, sql: str) -> None:
        with self._lock:
            self._conn.executescript(sql)

    def fetchall(self, sql: str, params: tuple = ()) -> List[sqlite3.Row]:
        return self._conn.execute(sql, params).fetchall()


def _row_to_session(row: sqlite3.Row) -> Session:
    return Session(
        id=row["id"], type=row["type"], name=row["name"],
        status=SessionState(row["status"]),
        planned_start=row["planned_start"], planned_end=row["planned_end"],
        start_at=row["start_at"], end_at=row["end_at"], end_reason=row["end_reason"],
        schedule_id=row["schedule_id"],
        config_snapshot=json.loads(row["config_snapshot"] or "{}"),
        tz=row["tz"], created_at=row["created_at"],
    )


class Repositories:
    """IRepositories：会话作用域数据访问句柄集合（§6.4）。"""

    def __init__(self, conn: sqlite3.Connection):
        lock = threading.RLock()
        self.db = _DbRepo(conn, lock)
        self.sessions = SessionRepository(conn, lock)
        self.state_events = StateEventRepository(conn, lock)
        self.module_configs = ModuleConfigRepository(conn, lock)
        self.system_logs = LogRepository(conn, lock)
        self.error_reports = ErrorRepository(conn, lock)
        self.reports = ReportRepository(conn, lock)
        self._lock = lock
        self._repos = (self.db, self.sessions, self.state_events, self.module_configs,
                       self.system_logs, self.error_reports, self.reports)

    def set_connection(self, conn: sqlite3.Connection) -> None:
        """迁移数据目录后热替换底层连接（保持同一实例引用不变）。"""
        for r in self._repos:
            r._conn = conn
