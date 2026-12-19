"""定时运行模块建表迁移（版本 v9）。只追加，不改既有迁移。"""
from __future__ import annotations

from typing import List

from database.migration_runner import Migration, exec_script


def _up_v9(conn):
    exec_script(
        conn,
        """
        CREATE TABLE IF NOT EXISTS launch_tasks (
          id              INTEGER PRIMARY KEY AUTOINCREMENT,
          name            TEXT NOT NULL,
          weekdays        TEXT NOT NULL DEFAULT '*',
          start_time      TEXT NOT NULL,
          end_time        TEXT,
          target          TEXT NOT NULL DEFAULT 'self',
          args            TEXT NOT NULL DEFAULT '',
          kill_at_end     INTEGER NOT NULL DEFAULT 0,
          enabled         INTEGER NOT NULL DEFAULT 1,
          last_fired_date TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_launch_tasks_enabled ON launch_tasks(enabled);
        """
    )


MIGRATIONS = [Migration(9, "launcher", _up_v9)]
