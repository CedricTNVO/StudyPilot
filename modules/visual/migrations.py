"""视觉辅助模块建表迁移（版本 v7）。只追加，不改既有迁移。"""
from __future__ import annotations

from typing import List

from database.migration_runner import Migration, exec_script


def _up_v7(conn):
    exec_script(
        conn,
        """
        CREATE TABLE IF NOT EXISTS visual_events (
          id          INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id  TEXT,
          kind        TEXT NOT NULL,
          level       TEXT,
          label       TEXT NOT NULL DEFAULT '疑似/待复核',
          start_at    TEXT NOT NULL,
          end_at      TEXT,
          duration_s  REAL NOT NULL DEFAULT 0,
          snapshot    TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_visual_events_at ON visual_events(start_at);
        """
    )


MIGRATIONS = [Migration(7, "visual", _up_v7)]
