"""定时运行模块（常驻）。到点启动 StudyPilot 自身或用户指定的程序。

安全边界：只启动用户自己配置的目标；不收集、不上传任何信息；
目标路径与参数仅存本地数据库。
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from core.contracts.events import Event
from core.contracts.module import (IModule, ModuleContext, ModuleRuntimeState, ModuleStatus,
                                   ValidationResult)
from modules.launcher import plans
from modules.launcher.plans import LaunchTask, TARGET_SELF

_TABLE = "launch_tasks"


class LauncherModule(IModule):
    module_id = "launcher"
    title = "定时运行"
    version = "1.0.0"

    @staticmethod
    def migrations() -> List:
        from modules.launcher.migrations import MIGRATIONS
        return list(MIGRATIONS)

    def __init__(self):
        self._cfg: dict = {}
        self._ctx: Optional[ModuleContext] = None
        self._state = ModuleRuntimeState.REGISTERED
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._module_tasks: dict = {}
        self._procs: dict = {}          # task_id -> Popen
        self._launched = 0

    def configure(self, config) -> None:
        self._cfg = dict(config or {})

    def validate(self) -> ValidationResult:
        try:
            if float(self._cfg.get("poll_interval_s", 5.0)) < 1.0:
                return ValidationResult.failure("poll_interval_s 需 >= 1 秒")
        except (TypeError, ValueError) as exc:
            return ValidationResult.failure(f"poll_interval_s 非法: {exc}")
        return ValidationResult.success()

    def start(self, ctx: ModuleContext) -> ModuleStatus:
        self._ctx = ctx
        self._stop.clear()
        self._paused.clear()
        self._state = ModuleRuntimeState.RUNNING
        self._thread = threading.Thread(target=self._loop, name="launcher-poll", daemon=True)
        self._thread.start()
        ctx.logger.info("定时运行启动", session_id=ctx.session_id)
        return self.get_status()

    def _loop(self) -> None:
        interval = float(self._cfg.get("poll_interval_s", 5.0))
        while not self._stop.wait(interval):
            if self._paused.is_set():
                continue
            try:
                self._tick(datetime.now().astimezone())
            except Exception as exc:  # noqa: BLE001 单轮失败不致死
                self._publish("launcher.error", {"reason": str(exc)})

    def _tick(self, now: datetime) -> None:
        if not self._ctx:
            return
        today = now.strftime("%Y-%m-%d")
        rows = self._ctx.repo.db.fetchall(f"SELECT * FROM {_TABLE} WHERE enabled=1")
        for row in rows:
            t = LaunchTask.from_row(row)
            if t.id is None:
                continue
            if plans.should_launch(t.as_dict(), now, t.last_fired_date):
                ok, detail = self._launch(t)
                self._mark_fired(t.id, today)
                self._launched += 1
                self._publish("launcher.fired", {"id": t.id, "name": t.name,
                                                 "ok": ok, "detail": detail})
            elif plans.should_stop(t.as_dict(), now, t.last_fired_date):
                self._kill(t.id)

    # ---------------- 启动目标 ----------------
    def _self_command(self) -> List[str]:
        """StudyPilot 自身的启动命令（兼容冻结 exe 与源码运行）。"""
        if getattr(sys, "frozen", False):
            return [sys.executable]
        root = Path(__file__).resolve().parents[2]
        return [sys.executable, str(root / "main.py")]

    def _launch(self, t: LaunchTask) -> tuple:
        try:
            if plans.is_module_target(t.target):
                # 目标是软件内的某个功能：发通用事件，由门面统一启动
                mid = plans.module_of(t.target)
                self._publish("module.control.request",
                              {"action": "start", "module_id": mid, "name": t.name})
                if t.id is not None:
                    self._module_tasks[t.id] = mid
                return True, f"已启动功能：{mid}"
            if t.target == TARGET_SELF:
                cmd = self._self_command()
            else:
                exe = t.target.strip().strip('"')
                if not Path(exe).exists():
                    return False, f"找不到程序：{exe}"
                cmd = [exe]
            if t.args.strip():
                cmd.extend(t.args.split())
            proc = subprocess.Popen(cmd, cwd=str(Path(cmd[0]).parent)
                                    if t.target != TARGET_SELF else None)
            if t.id is not None:
                self._procs[t.id] = proc
            return True, "已启动"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)

    def _kill(self, task_id: int) -> None:
        mid = getattr(self, "_module_tasks", {}).pop(task_id, None)
        if mid:
            self._publish("module.control.request",
                          {"action": "stop", "module_id": mid})
            return
        proc = self._procs.pop(task_id, None)
        if proc is None:
            return
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass

    def _mark_fired(self, task_id: Optional[int], today: str) -> None:
        if task_id is None or not self._ctx:
            return
        try:
            self._ctx.repo.db.execute(f"UPDATE {_TABLE} SET last_fired_date=? WHERE id=?",
                                      (today, task_id))
        except Exception:  # noqa: BLE001
            pass

    def _publish(self, etype: str, payload: dict) -> None:
        if self._ctx:
            self._ctx.bus.publish(Event.make(etype, self.module_id, payload,
                                             session_id=self._ctx.session_id))

    # ---------------- CRUD（供面板调用）----------------
    def list_tasks(self) -> List[dict]:
        if not self._ctx:
            return []
        rows = self._ctx.repo.db.fetchall(f"SELECT * FROM {_TABLE} ORDER BY start_time, id")
        return [LaunchTask.from_row(r).as_dict() for r in rows]

    def add_task(self, data: dict) -> int:
        ok, reason = plans.validate_plan(data)
        if not ok:
            raise ValueError(reason)
        cur = self._ctx.repo.db.execute(
            f"INSERT INTO {_TABLE}(name,weekdays,start_time,end_time,target,args,"
            "kill_at_end,enabled) VALUES(?,?,?,?,?,?,?,?)",
            (str(data["name"]).strip(), str(data.get("weekdays", "*")),
             str(data["start_time"]), data.get("end_time") or None,
             str(data.get("target", TARGET_SELF)), str(data.get("args", "")),
             int(bool(data.get("kill_at_end", 0))), int(bool(data.get("enabled", 1)))))
        return int(cur.lastrowid)

    def delete_task(self, task_id: int) -> None:
        self._ctx.repo.db.execute(f"DELETE FROM {_TABLE} WHERE id=?", (task_id,))

    def toggle_task(self, task_id: int, enabled: bool) -> None:
        self._ctx.repo.db.execute(f"UPDATE {_TABLE} SET enabled=? WHERE id=?",
                                  (int(enabled), task_id))

    def run_now(self, task_id: int) -> tuple:
        """立即运行一次（用于测试/手动触发）。"""
        row = next((r for r in self._ctx.repo.db.fetchall(
            f"SELECT * FROM {_TABLE} WHERE id=?", (task_id,))), None)
        if row is None:
            return False, "任务不存在"
        return self._launch(LaunchTask.from_row(row))

    # ---------------- 生命周期 ----------------
    def pause(self, reason: str = "") -> ModuleStatus:
        self._paused.set()
        self._state = ModuleRuntimeState.PAUSED
        return self.get_status()

    def resume(self) -> ModuleStatus:
        self._paused.clear()
        self._state = ModuleRuntimeState.RUNNING
        return self.get_status()

    def stop(self, reason: str = "user") -> ModuleStatus:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
        self._state = ModuleRuntimeState.STOPPED
        return self.get_status()

    def dispose(self) -> None:
        self._stop.set()

    def get_status(self) -> ModuleStatus:
        return ModuleStatus(
            self.module_id, self._state,
            self._ctx.session_id if self._ctx else None,
            metrics={"launched": self._launched, "running": len(self._procs)})
