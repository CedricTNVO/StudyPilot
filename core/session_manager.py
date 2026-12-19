"""SessionManager 实现（技术规范 §5）。session 的唯一权威源，协调状态机 + 模块编排 + 落库 + 发事件。"""
from __future__ import annotations

from datetime import datetime
from typing import Mapping, Optional, Sequence

from core.contracts.events import Event
from core.contracts.session import Session
from core.contracts.state import SessionState, TransitionCtx
from core.contracts.util import iso_utc, now_utc, parse_utc

S = SessionState


def compute_valid_duration(events: Sequence, now=None) -> float:
    """由 state_events 推导有效监测秒数：配对 (start/run -> pause/stop/abort)。

    规则（§5.3）：只累计 RUNNING 区间；PAUSED/ABORTED/终态结束当前区间。
    events: 具备 .__getitem__ 或 dict/Row，含 event_type / timestamp。
    """
    total = 0.0
    running_from: Optional[datetime] = None
    for e in events:
        et = e["event_type"] if not isinstance(e, dict) else e["event_type"]
        ts = parse_utc(e["timestamp"])
        if et in ("start", "resume") and running_from is None:
            running_from = ts
        elif et in ("pause", "aborted") and running_from is not None:
            total += (ts - running_from).total_seconds()
            running_from = None
        elif et in ("stop",) and running_from is not None:
            total += (ts - running_from).total_seconds()
            running_from = None
    if running_from is not None and now is not None:
        total += (now - running_from).total_seconds()
    return max(0.0, total)


class SessionManager:
    def __init__(self, repo, bus, orchestrator, *, clock=now_utc):
        self._repo = repo
        self._bus = bus
        self._orch = orchestrator
        self._clock = clock
        self.active_session_id: Optional[str] = None
        self.active: Optional[Session] = None

    # ---- 会话创建 ----
    def create(self, type: str, name: str, config_snapshot: Mapping,
               status: SessionState = S.NOT_STARTED, planned_start=None,
               planned_end=None, schedule_id=None, tz: str = "UTC") -> Session:
        s = Session(id=_uuid(), type=type, name=name, status=status,
                    planned_start=planned_start, planned_end=planned_end,
                    schedule_id=schedule_id, config_snapshot=dict(config_snapshot),
                    tz=tz, created_at=iso_utc(self._clock()))
        self._repo.sessions.create(s)
        self._bus.publish(Event.make("session.created", "core",
                                     {"session_id": s.id, "type": type, "status": status.value},
                                     session_id=s.id))
        return s

    def get(self, session_id: str) -> Optional[Session]:
        return self._repo.sessions.get(session_id)

    def list_dangling(self) -> Sequence[Session]:
        return self._repo.sessions.list_dangling()

    # ---- 高层编排 ----
    def _require_active(self) -> None:
        if self.active is None or getattr(self, "_sm", None) is None:
            raise RuntimeError("当前没有活动会话")

    def start(self, type: str, name: str, config_snapshot: Mapping, *,
              planned_start=None, planned_end=None, schedule_id=None) -> Session:
        if self.active is not None:
            raise RuntimeError("已存在活动会话")
        s = self.create(type, name, config_snapshot, status=S.NOT_STARTED,
                        planned_start=planned_start, planned_end=planned_end,
                        schedule_id=schedule_id)
        self.active = s
        self.active_session_id = s.id
        self._sm = self._sm_cls(s.id, S.NOT_STARTED)
        ctx = self._ctx()
        res = self._sm.transition(S.RUNNING, trigger="user_start", ctx=ctx)
        start_at = iso_utc(self._clock())
        s.start_at = start_at
        self._repo.sessions.set_start(s.id, start_at, S.RUNNING)
        self._apply(res.actions, s.id, reason="user_start",
                    frm=res.from_state, to=res.to_state)
        return s

    def pause(self, reason: str = "user") -> None:
        self._require_active()
        res = self._sm.transition(S.PAUSED, trigger="user_pause", ctx=self._ctx())
        self._repo.sessions.set_status(self.active_session_id, S.PAUSED)
        self._apply(res.actions, self.active_session_id, reason=reason,
                    frm=res.from_state, to=res.to_state)

    def resume(self) -> None:
        self._require_active()
        res = self._sm.transition(S.RUNNING, trigger="user_resume", ctx=self._ctx())
        self._repo.sessions.set_status(self.active_session_id, S.RUNNING)
        self._apply(res.actions, self.active_session_id, reason="user_resume",
                    frm=res.from_state, to=res.to_state)

    def stop(self, reason: str = "user_stop") -> None:
        self._require_active()
        to = S.COMPLETED
        res = self._sm.transition(to, trigger="user_stop", ctx=self._ctx())
        end_at = iso_utc(self._clock())
        self._repo.sessions.finalize(self.active_session_id, end_at, reason, to)
        self._apply(res.actions, self.active_session_id, reason=reason, end_at=end_at,
                    frm=res.from_state, to=res.to_state)
        self.active = None
        self.active_session_id = None

    def abort(self, module_id: str, code: str) -> None:
        if getattr(self, "_sm", None) is None or self._sm.current not in (S.RUNNING, S.PAUSED):
            return
        res = self._sm.transition(S.ABORTED, trigger=f"module_error:{module_id}", ctx=self._ctx())
        self._repo.sessions.set_status(self.active_session_id, S.ABORTED)
        self._apply(res.actions, self.active_session_id, reason=code, module_id=module_id,
                    frm=res.from_state, to=res.to_state)

    def recover(self, session: Session, action: str) -> None:
        """处理悬挂会话：resume 复用同 session，或 end/abort 结束。"""
        self.active = session
        self.active_session_id = session.id
        self._sm = self._sm_cls(session.id, session.status)
        if action == "resume":
            if self._sm.current == S.ABORTED:
                self._sm.transition(S.RUNNING, trigger="recover", ctx=self._ctx(reconnectable=True))
            elif self._sm.current == S.PAUSED:
                self.resume()
            else:
                return
            self._repo.sessions.set_status(session.id, S.RUNNING)
            self._orch.start_all(session.id, session.config_snapshot)
            self._record(session.id, "resume", reason="recovered")
        elif action in ("end", "abort"):
            to = S.COMPLETED
            self._sm.transition(to, trigger="recover_end", ctx=self._ctx())
            end_at = iso_utc(self._clock())
            self._repo.sessions.finalize(session.id, end_at, f"recovered_{action}", to)
            self._apply(self._sm_actions_stop(), session.id, reason=action, end_at=end_at)
            self.active = None
            self.active_session_id = None

    # ---- 内部 ----
    def _sm_cls(self, sid, init):
        from core.state_manager import StateManager
        return StateManager(session_id=sid, initial=init)

    def _sm_actions_stop(self):
        return tuple()

    def _ctx(self, *, reconnectable=True):
        return TransitionCtx(now=self._clock(), has_enabled_modules=self._orch.any_enabled(),
                             module_reconnectable=reconnectable, schedule_valid=True,
                             planned_start=parse_utc(self.active.planned_start)
                             if (self.active and self.active.planned_start) else None)

    def _apply(self, actions, sid, *, reason="", end_at=None, module_id=None,
               frm=None, to=None):
        for a in actions:
            if a == "start_modules":
                cfg = self.active.config_snapshot if self.active else {}
                self._orch.start_all(sid, cfg)
            elif a == "pause_modules":
                self._orch.pause_all(sid, reason)
            elif a == "resume_modules":
                self._orch.resume_all(sid)
            elif a == "stop_modules":
                self._orch.stop_all(sid, reason)
            elif a.startswith("record:"):
                self._record(sid, a.split(":", 1)[1], reason=reason, module_id=module_id)
            elif a.startswith("publish:"):
                etype = a.split(":", 1)[1]
                payload = {"session_id": sid, "reason": reason}
                if etype.endswith("state_changed"):
                    # 订阅方（控制条等）依赖 from/to 显示状态，必须带上
                    payload["from"] = frm.value if frm is not None else ""
                    payload["to"] = to.value if to is not None else ""
                self._bus.publish(Event.make(etype, "core", payload, session_id=sid))
            elif a.startswith("emit:"):
                self._bus.publish(Event.make(a.split(":", 1)[1], "core",
                                             {"session_id": sid}, session_id=sid))
            # finalize:* / create_session 已由上层显式处理

    def _record(self, sid, event_type, *, reason="", module_id=None):
        self._repo.state_events.add(sid, event_type, iso_utc(self._clock()),
                                    reason=reason, meta={"module": module_id} if module_id else None)


def _uuid() -> str:
    import uuid
    return str(uuid.uuid4())
