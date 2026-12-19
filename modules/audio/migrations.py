"""音频模块建表迁移（阶段二规范 §7.2，版本 v4）。

一期实际占用 v1=core、v2=demo、v3=plugintest（测试探针）。音频用 v4，
不修改任何既有迁移 —— 这是一期 §12 无侵入接入的直接体现。
"""
from __future__ import annotations

from database.migration_runner import Migration, exec_script


def _up_v4(conn):
    exec_script(
        conn,
        """
        CREATE TABLE IF NOT EXISTS audio_records (
          id         INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
          ts         TEXT NOT NULL,
          volume     REAL NOT NULL,
          rms        REAL NOT NULL,
          peak       REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_audio_records_session
          ON audio_records(session_id, ts);

        CREATE TABLE IF NOT EXISTS audio_events (
          id                 INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id         TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
          type               TEXT NOT NULL,
          start_at           TEXT NOT NULL,
          end_at             TEXT,
          duration_s         REAL,
          max_db             REAL,
          mean_db            REAL,
          threshold_snapshot TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_audio_events_session
          ON audio_events(session_id, start_at);
        """
    )


MIGRATIONS = [Migration(4, "audio", _up_v4)]
