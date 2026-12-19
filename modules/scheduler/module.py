"""任务调度模块（阶段三，PRD §4.3 / §8.1）。

作为常驻模块（清单 lifetime="app"）随应用启动：轮询 schedules 表，
到点经通用 `session.control.request` 事件请求门面启动/停止会话，绝不直接调用门面。
开机启动程序与按计划启动任务是两件事（§8.1）：本模块只负责后者。
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from typing import List, Optional

from core.contracts.events import Event
from core.contracts.module import (IModule, ModuleContext, ModuleRuntimeState, ModuleStatus,
                                   ValidationResult)
from modules.scheduler import plans
from modules.scheduler.plans import Schedule

_TABLE = "schedules"
_TIMER_TABLE = "module_timers"


class SchedulerModule(IModule):
    module_id = "scheduler"
    title = "任务调度"
    version = "1.0.0"

    @staticmethod
    def migrations() -> List:
        from modules.scheduler.migrations import MIGRATIONS
        return list(MIGRATIONS)

    def __init__(self):
        self._cfg: dict = {}
        self._ctx: Optional[ModuleContext] = None
        self._state = ModuleRuntimeState.REGISTERED
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._active_schedule_id: Optional[int] = None
        self._fired_today: dict = {}          # schedule_id -> 'YYYY-MM-DD'
        self._fired_count = 0

    # ---------------- 装配期 ----------------
    def configure(self, config) -> None:
        self._cfg = dict(config or {})

    def validate(self) -> ValidationResult:
        try:
            interval = float(self._cfg.get("poll_interval_s", 2.0))
            if interval < 0.2:
                return ValidationResult.failure("poll_interval_s 需 >= 0.2 秒")
        except (TypeError, ValueError) as exc:
            return ValidationResult.failure(f"poll_interval_s 非法: {exc}")
        return ValidationResult.success()

    # ---------------- 运行期 ----------------
    def start(self, ctx: ModuleContext) -> ModuleStatus:
        self._ctx = ctx
        self._stop.clear()
        self._paused.clear()
        self._state = ModuleRuntimeState.RUNNING
        self._thread = threading.Thread(target=self._loop, name="scheduler-poll", daemon=True)
        self._thread.start()
        ctx.logger.info("任务调度启动", session_id=ctx.session_id)
        return self.get_status()

    def _loop(self) -> None:
        interval = float(self._cfg.get("poll_interval_s", 2.0))
        while not self._stop.wait(interval):
            if self._paused.is_set():
                continue
            try:
                self._tick(datetime.now().astimezone())
            except Exception as exc:  # noqa: BLE001 单轮失败不致死
                self._publish("schedule.error", {"reason": str(exc)})

    def _tick(self, now: datetime) -> None:
        if not self._ctx:
            return
        today = now.strftime("%Y-%m-%d")
        rows = self._ctx.repo.db.fetchall(f"SELECT * FROM {_TABLE} WHERE enabled=1")
        start_tol = int(self._cfg.get("start_tolerance_min", 3))
        stop_tol = int(self._cfg.get("stop_tolerance_min", 3))

        for row in rows:
            s = Schedule.from_row(row)
            sid = s.id
            # 到点启动：同一天只触发一次
            if (bool(self._cfg.get("auto_start", True)) and self._active_schedule_id is None
                    and self._fired_today.get(sid) != today
                    and plans.should_start(s.as_row(), now, start_tol)):
                cfg = self._safe_config(s.config_json)
                self._publish("session.control.request", {
                    "action": "start", "type": s.task_type, "name": s.name,
                    "config": cfg, "schedule_id": sid})
                self._fired_today[sid] = today
                self._active_schedule_id = sid
                self._fired_count += 1
                self._publish("schedule.fired", {"schedule_id": sid, "name": s.name,
                                                 "type": s.task_type})
                self._mark_fired(sid, today)

            # 到点停止：仅停止由本调度器启动的那一个会话
            if (bool(self._cfg.get("auto_stop", True)) and self._active_schedule_id == sid
                    and plans.should_stop(s.as_row(), now, stop_tol)):
                self._publish("session.control.request", {
                    "action": "stop", "reason": "schedule_end", "schedule_id": sid})
                self._publish("schedule.due_stop", {"schedule_id": sid, "name": s.name})
                self._active_schedule_id = None

        self._tick_timers(now, today, start_tol, stop_tol)

    # ---------------- 模块定时开关 ----------------
    def _tick_timers(self, now: datetime, today: str,
                     start_tol: int, stop_tol: int) -> None:
        """到点启动/停止指定模块。经通用事件请求门面，模块自身不直接调用门面。"""
        try:
            rows = self._ctx.repo.db.fetchall(
                f"SELECT * FROM {_TIMER_TABLE} WHERE enabled=1")
        except Exception:  # noqa: BLE001 表未就绪时静默跳过
            return
        for raw in rows:
            # sqlite3.Row 没有 .get()，plans 里的判断按 Mapping 处理，这里统一转 dict
            row = dict(zip(raw.keys(), tuple(raw)))
            tid = row["id"]
            mid = row["module_id"]
            if (row["last_start_date"] != today
                    and plans.should_start(row, now, start_tol)):
                self._publish("module.control.request", {
                    "action": "start", "module_id": mid,
                    "timer_id": tid, "name": row["name"]})
                self._mark_timer(tid, "last_start_date", today)
                self._publish("timer.fired", {"timer_id": tid, "name": row["name"],
                                              "module_id": mid, "action": "start"})
            if (row["end_time"] and row["last_stop_date"] != today
                    and plans.should_stop(row, now, stop_tol)):
                self._publish("module.control.request", {
                    "action": "stop", "module_id": mid,
                    "timer_id": tid, "name": row["name"]})
                self._mark_timer(tid, "last_stop_date", today)
                self._publish("timer.fired", {"timer_id": tid, "name": row["name"],
                                              "module_id": mid, "action": "stop"})

    def _mark_timer(self, tid: int, column: str, value: str) -> None:
        if column not in ("last_start_date", "last_stop_date"):
            return
        try:
            self._ctx.repo.db.execute(
                f"UPDATE {_TIMER_TABLE} SET {column}=? WHERE id=?", (value, tid))
        except Exception:  # noqa: BLE001
            pass

    def list_timers(self) -> List[dict]:
        if not self._ctx:
            return []
        try:
            rows = self._ctx.repo.db.fetchall(
                f"SELECT * FROM {_TIMER_TABLE} ORDER BY id")
        except Exception:  # noqa: BLE001
            return []
        return [dict(zip(r.keys(), tuple(r))) for r in rows]

    def add_timer(self, data: dict) -> int:
        if not self._ctx:
            raise ValueError("模块尚未启动")
        name = (data.get("name") or "").strip()
        module_id = (data.get("module_id") or "").strip()
        if not name:
            raise ValueError("名称不能为空")
        if not module_id:
            raise ValueError("请选择要定时开关的模块")
        ok, reason = plans.validate_plan({
            "name": name,
            "weekdays": data.get("weekdays") or "*",
            "start_time": data.get("start_time") or "",
            "end_time": data.get("end_time") or "",
        })
        if not ok:
            raise ValueError(reason)
        cur = self._ctx.repo.db.execute(
            f"INSERT INTO {_TIMER_TABLE} (name, module_id, weekdays, start_time, end_time,"
            f" enabled) VALUES (?,?,?,?,?,1)",
            (name, module_id, data.get("weekdays") or "*",
             data.get("start_time"), data.get("end_time") or None))
        return int(getattr(cur, "lastrowid", 0) or 0)

    def delete_timer(self, tid: int) -> None:
        if self._ctx:
            self._ctx.repo.db.execute(f"DELETE FROM {_TIMER_TABLE} WHERE id=?", (tid,))

    def toggle_timer(self, tid: int, enabled: bool) -> None:
        if self._ctx:
            self._ctx.repo.db.execute(
                f"UPDATE {_TIMER_TABLE} SET enabled=? WHERE id=?", (1 if enabled else 0, tid))

    def _safe_config(self, raw: str) -> dict:
        try:
            obj = json.loads(raw or "{}")
            return obj if isinstance(obj, dict) else {}
        except (ValueError, TypeError):
            return {}

    def _mark_fired(self, sid: Optional[int], today: str) -> None:
        if sid is None or not self._ctx:
            return
        try:
            self._ctx.repo.db.execute(
                f"UPDATE {_TABLE} SET last_fired_date=? WHERE id=?", (today, sid))
        except Exception:  # noqa: BLE001
            pass

    def _publish(self, etype: str, payload: dict) -> None:
        if self._ctx:
            self._ctx.bus.publish(Event.make(etype, self.module_id, payload,
                                             session_id=self._ctx.session_id))

    # ---------------- CRUD（供 UI 面板调用，通用 SQL，不含框架改动）----------------
    def list_schedules(self) -> List[dict]:
        if not self._ctx:
            return []
        rows = self._ctx.repo.db.fetchall(f"SELECT * FROM {_TABLE} ORDER BY start_time, id")
        return [Schedule.from_row(r).as_dict() for r in rows]

    def add_schedule(self, data: dict) -> int:
        ok, reason = plans.validate_plan(data)
        if not ok:
            raise ValueError(reason)
        s = Schedule(
            name=str(data.get("name", "计划")), task_type=str(data.get("task_type", "custom")),
            weekdays=str(data.get("weekdays", "*")), start_time=str(data["start_time"]),
            end_time=data.get("end_time") or None, enabled=bool(data.get("enabled", 1)),
            config_json=json.dumps(data.get("config") or {}, ensure_ascii=False))
        return self._insert(s)

    def _insert(self, s: Schedule) -> int:
        d = s.as_dict()
        cur = self._ctx.repo.db.execute(
            f"INSERT INTO {_TABLE}(name,task_type,weekdays,start_time,end_time,enabled,"
            "config_json,meta) VALUES(?,?,?,?,?,?,?,?)",
            (d["name"], d["task_type"], d["weekdays"], d["start_time"], d["end_time"],
             int(d["enabled"]), d["config_json"], d["meta"]))
        return int(cur.lastrowid)

    def update_schedule(self, sid: int, data: dict) -> None:
        ok, reason = plans.validate_plan(data)
        if not ok:
            raise ValueError(reason)
        self._ctx.repo.db.execute(
            f"UPDATE {_TABLE} SET name=?,task_type=?,weekdays=?,start_time=?,end_time=?,"
            "enabled=?,config_json=? WHERE id=?",
            (str(data.get("name", "")), str(data.get("task_type", "custom")),
             str(data.get("weekdays", "*")), str(data["start_time"]),
             data.get("end_time") or None, int(bool(data.get("enabled", 1))),
             json.dumps(data.get("config") or {}, ensure_ascii=False), sid))

    def delete_schedule(self, sid: int) -> None:
        self._ctx.repo.db.execute(f"DELETE FROM {_TABLE} WHERE id=?", (sid,))

    def toggle_schedule(self, sid: int, enabled: bool) -> None:
        self._ctx.repo.db.execute(f"UPDATE {_TABLE} SET enabled=? WHERE id=?",
                                  (int(enabled), sid))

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
            metrics={"fired": self._fired_count,
                     "active_schedule_id": self._active_schedule_id,
                     "paused": self._paused.is_set()})
