"""任务调度模块建表迁移（v5 计划表 + v10 模块定时开关表）。只追加，不改任何既有迁移。"""
from __future__ import annotations

from typing import List

from database.migration_runner import Migration, exec_script


def _up_v5(conn):
    exec_script(
        conn,
        """
        CREATE TABLE IF NOT EXISTS schedules (
          id              INTEGER PRIMARY KEY AUTOINCREMENT,
          name            TEXT NOT NULL,
          task_type       TEXT NOT NULL DEFAULT 'custom',
          weekdays        TEXT NOT NULL DEFAULT '*',
          start_time      TEXT NOT NULL,
          end_time        TEXT,
          enabled         INTEGER NOT NULL DEFAULT 1,
          config_json     TEXT NOT NULL DEFAULT '{}',
          last_fired_date TEXT,
          meta            TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS ix_schedules_enabled ON schedules(enabled);
        """
    )


def _up_v10(conn):
    """模块定时开关：到点自动启动/停止某个模块（与 schedules 的会话计划相互独立）。"""
    exec_script(
        conn,
        """
        CREATE TABLE IF NOT EXISTS module_timers (
          id              INTEGER PRIMARY KEY AUTOINCREMENT,
          name            TEXT NOT NULL,
          module_id       TEXT NOT NULL,
          weekdays        TEXT NOT NULL DEFAULT '*',
          start_time      TEXT NOT NULL,
          end_time        TEXT,
          enabled         INTEGER NOT NULL DEFAULT 1,
          last_start_date TEXT,
          last_stop_date  TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_module_timers_enabled ON module_timers(enabled);
        """
    )


MIGRATIONS = [Migration(5, "scheduler", _up_v5),
              Migration(10, "scheduler", _up_v10)]
