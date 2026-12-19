"""DemoModule（技术规范 §10）。生命周期契约的参考实现与验收探针。

纯逻辑、无硬件：worker 线程定时发 demo.tick，周期性发 demo.simulated_event 写自建表，
pause 停发 tick、resume 沿用同一 session 计数不清零，支持注入故障验证错误链路。
"""
from __future__ import annotations

import threading
import time
from typing import Any, List, Mapping, Optional

from core.contracts.events import Event
from core.contracts.module import (IModule, ModuleContext, ModuleRuntimeState, ModuleStatus,
                                   ValidationResult)
from database.migration_runner import Migration, exec_script


def _up_demo(conn):
    exec_script(
        conn,
        """
        CREATE TABLE IF NOT EXISTS demo_events (
          id         INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id TEXT NOT NULL,
          at         TEXT NOT NULL,
          value      REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_demo_events_session ON demo_events(session_id);
        """
    )


class DemoModule(IModule):
    module_id = "demo"
    title = "演示模块"
    version = "1.0.0"

    @staticmethod
    def migrations() -> List[Migration]:
        return [Migration(2, "demo_events", _up_demo)]

    def __init__(self):
        self._cfg: Mapping[str, Any] = {}
        self._ctx: Optional[ModuleContext] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._state = ModuleRuntimeState.REGISTERED
        self._count = 0            # 跨 pause/resume 累计，验证 session 复用
        self.simulated = 0

    # 装配期
    def configure(self, config: Mapping[str, Any]) -> None:
        self._cfg = dict(config)

    def validate(self) -> ValidationResult:
        if int(self._cfg.get("tick_ms", 200)) <= 0:
            return ValidationResult.failure("tick_ms 必须为正")
        if self._cfg.get("fail_on_start"):
            return ValidationResult.failure("故障注入：拒绝启动")
        return ValidationResult.success()

    # 运行期
    def start(self, ctx: ModuleContext) -> ModuleStatus:
        self._ctx = ctx
        self._state = ModuleRuntimeState.RUNNING
        self._stop.clear()
        self._paused.clear()
        self._count = 0            # 新会话从 0 计
        self.simulated = 0
        self._thread = threading.Thread(target=self._loop, name="demo-worker", daemon=True)
        self._thread.start()
        return self.get_status()

    def _loop(self) -> None:
        tick_ms = int(self._cfg.get("tick_ms", 200)) / 1000.0
        every_n = max(1, int(self._cfg.get("simulate_every_n", 10)))
        fail_after = int(self._cfg.get("fail_after", 0))
        while not self._stop.is_set():
            if self._paused.is_set():
                time.sleep(tick_ms)
                continue
            time.sleep(tick_ms)
            self._count += 1
            if self._ctx:
                self._ctx.bus.publish(Event.make(
                    "demo.tick", self.module_id,
                    {"count": self._count}, session_id=self._ctx.session_id))
            if self._count % every_n == 0 and self._ctx:
                self.simulated += 1
                self._ctx.repo.db.execute(
                    "INSERT INTO demo_events(session_id,at,value) VALUES(?,?,?)",
                    (self._ctx.session_id, _now(), float(self._count)))
                self._ctx.bus.publish(Event.make(
                    "demo.simulated_event", self.module_id,
                    {"count": self._count}, session_id=self._ctx.session_id))
            if fail_after and self._count >= fail_after and self._ctx:
                self._ctx.bus.publish(Event.make(
                    "module.error", self.module_id,
                    {"module_id": self.module_id, "code": "DEMO_FAIL_AFTER"},
                    session_id=self._ctx.session_id))
                break

    def pause(self, reason: str = "") -> ModuleStatus:
        self._paused.set()
        self._state = ModuleRuntimeState.PAUSED
        return self.get_status()

    def resume(self) -> ModuleStatus:
        self._paused.clear()
        self._state = ModuleRuntimeState.RUNNING   # 计数不清零，沿用同一 session
        return self.get_status()

    def stop(self, reason: str = "user") -> ModuleStatus:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self._state = ModuleRuntimeState.STOPPED
        return self.get_status()

    def dispose(self) -> None:
        self._stop.set()

    def get_status(self) -> ModuleStatus:
        sid = self._ctx.session_id if self._ctx else None
        return ModuleStatus(self.module_id, self._state, sid,
                            metrics={"count": self._count, "simulated": self.simulated})


def _now():
    from core.contracts.util import iso_utc
    return iso_utc()
