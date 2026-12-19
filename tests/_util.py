"""测试辅助：快速构建 repo/bus/假编排器，不依赖 Qt。"""
from __future__ import annotations

from pathlib import Path

from database.connection import open_connection
from database.migration_runner import run_migrations
from database.migrations.v1_core import MIGRATIONS
from database.repositories import Repositories
from core.event_bus import EventBus


def fresh_db(tmp_path):
    conn = open_connection(Path(tmp_path) / "db.sqlite")
    run_migrations(conn, MIGRATIONS)
    return conn, Repositories(conn)


def make_bus(**kw):
    return EventBus(maxsize=kw.pop("maxsize", 1000), **kw)


class FakeOrchestrator:
    def __init__(self):
        self.calls = []

    def any_enabled(self):
        return True

    def start_all(self, sid, cfg):
        self.calls.append(("start", sid))

    def pause_all(self, sid, reason=""):
        self.calls.append(("pause", sid))

    def resume_all(self, sid):
        self.calls.append(("resume", sid))

    def stop_all(self, sid, reason=""):
        self.calls.append(("stop", sid))
