"""阶段一核心建表迁移（技术规范 §6.3）。仅核心 6 表，不含任何业务模块专属表。

业务模块（如阶段二音频、演示模块）通过追加更高版本的 Migration 建自己的表，
不得修改本文件——这正是 §12 无侵入接入的验证点。
"""
from __future__ import annotations

from database.migration_runner import Migration, exec_script


def _up_v1(conn):
    exec_script(
        conn,
        """
        -- 会话：每次学习任务
        CREATE TABLE IF NOT EXISTS sessions (
          id              TEXT PRIMARY KEY,
          type            TEXT NOT NULL,
          name            TEXT NOT NULL,
          status          TEXT NOT NULL,
          planned_start   TEXT,
          planned_end     TEXT,
          start_at        TEXT,
          end_at          TEXT,
          end_reason      TEXT,
          schedule_id     TEXT,
          config_snapshot TEXT NOT NULL,
          tz              TEXT NOT NULL DEFAULT 'UTC',
          created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );

        -- 状态事件：驱动暂停/有效时长/恢复判定
        CREATE TABLE IF NOT EXISTS state_events (
          id          INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
          event_type  TEXT NOT NULL,
          timestamp   TEXT NOT NULL,
          reason      TEXT,
          meta        TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_state_events_session
          ON state_events(session_id, timestamp);

        -- 模块配置与启用状态
        CREATE TABLE IF NOT EXISTS module_configs (
          module_id   TEXT PRIMARY KEY,
          config_json TEXT NOT NULL DEFAULT '{}',
          enabled     INTEGER NOT NULL DEFAULT 0,
          updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );

        -- 运行日志（结构化镜像；明细仍以文件为主）
        CREATE TABLE IF NOT EXISTS system_logs (
          id         INTEGER PRIMARY KEY AUTOINCREMENT,
          level      TEXT NOT NULL,
          module     TEXT,
          message    TEXT NOT NULL,
          session_id TEXT,
          timestamp  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );
        CREATE INDEX IF NOT EXISTS ix_system_logs_ts ON system_logs(timestamp);

        -- 错误报告
        CREATE TABLE IF NOT EXISTS error_reports (
          id         INTEGER PRIMARY KEY AUTOINCREMENT,
          code       TEXT NOT NULL,
          module     TEXT,
          severity   TEXT NOT NULL,
          message    TEXT NOT NULL,
          details    TEXT,
          stack      TEXT,
          session_id TEXT,
          resolved   INTEGER NOT NULL DEFAULT 0,
          timestamp  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );

        -- 报告索引（文件本体存磁盘，此表仅索引）
        CREATE TABLE IF NOT EXISTS reports (
          id          INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id  TEXT REFERENCES sessions(id) ON DELETE SET NULL,
          report_path TEXT NOT NULL,
          created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );
        """
    )


MIGRATIONS = [Migration(1, "core", _up_v1)]
