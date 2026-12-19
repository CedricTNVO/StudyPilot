"""plugintest —— §12.2 无侵入验收探针模块。

它是一个"后来者"模块，用于证明：把一个全新模块放入模块搜索路径，
无需改动 core/ui/database 框架即可被完整调度、持久化、显示与错误处理。
自带迁移（version=3）建自己的表 plugintest_rows。
"""
from __future__ import annotations

import threading
import time
from typing import List, Mapping, Optional

from core.contracts.events import Event
from core.contracts.module import (IModule, ModuleContext, ModuleRuntimeState, ModuleStatus,
                                   ValidationResult)
from core.contracts.util import iso_utc
from database.migration_runner import Migration, exec_script


def _up_plugin(conn):
    exec_script(
        conn,
        """
        CREATE TABLE IF NOT EXISTS plugintest_rows (
          id         INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id TEXT NOT NULL,
          at         TEXT NOT NULL,
          value      INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_plugintest_session ON plugintest_rows(session_id);
        """
    )


class PluginTestModule(IModule):
    module_id = "plugintest"
    title = "无侵入探针"
    version = "1.0.0"

    @staticmethod
    def migrations() -> List[Migration]:
        return [Migration(3, "plugintest_rows", _up_plugin)]

    def __init__(self):
        self._cfg: Mapping = {}
        self._ctx: Optional[ModuleContext] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._state = ModuleRuntimeState.REGISTERED
        self.count = 0

    def configure(self, config: Mapping) -> None:
        self._cfg = dict(config)

    def validate(self) -> ValidationResult:
        return ValidationResult.success()

    def start(self, ctx: ModuleContext) -> ModuleStatus:
        self._ctx = ctx
        self._state = ModuleRuntimeState.RUNNING
        self.count = 0
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="plugintest-worker", daemon=True)
        self._thread.start()
        return self.get_status()

    def _loop(self) -> None:
        while not self._stop.is_set():
            time.sleep(0.05)
            if not self._ctx:
                continue
            self.count += 1
            self._ctx.repo.db.execute(
                "INSERT INTO plugintest_rows(session_id,at,value) VALUES(?,?,?)",
                (self._ctx.session_id, iso_utc(), self.count))
            self._ctx.bus.publish(Event.make(
                "plugintest.tick", self.module_id,
                {"count": self.count}, session_id=self._ctx.session_id))

    def pause(self, reason: str = "") -> ModuleStatus:
        return self.get_status()

    def resume(self) -> ModuleStatus:
        return self.get_status()

    def stop(self, reason: str = "user") -> ModuleStatus:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self._state = ModuleRuntimeState.STOPPED
        return self.get_status()

    def get_status(self) -> ModuleStatus:
        return ModuleStatus(self.module_id, self._state,
                            self._ctx.session_id if self._ctx else None,
                            metrics={"count": self.count})
