"""分析报告模块建表迁移（版本 v8）。只追加，不改既有迁移。"""
from __future__ import annotations

from typing import List

from database.migration_runner import Migration, exec_script


def _up_v8(conn):
    exec_script(
        conn,
        """
        CREATE TABLE IF NOT EXISTS report_rules (
          id          INTEGER PRIMARY KEY CHECK (id = 1),
          rules_json  TEXT NOT NULL,
          updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        );
        """
    )


MIGRATIONS = [Migration(8, "report", _up_v8)]
