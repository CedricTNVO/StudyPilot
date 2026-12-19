"""状态机实现（技术规范 §4.2 转换表）。确定型 FSM，无 I/O、无 UI，可离线表驱动测试。

transition() 只做校验 + 计算动作清单；实际副作用（写 state_events、发事件）由
SessionManager 执行，从而保持状态机本身可测且纯净。
"""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from core.contracts.state import (IStateMachine, SessionState, StateTransitionError,
                                  TransitionCtx, TransitionResult)

S = SessionState

# (from, to) -> (guard(ctx)->bool, actions)
_TABLE: dict[tuple[str, str], tuple[Callable[[TransitionCtx], bool], tuple]] = {
    (S.NOT_STARTED.value, S.PENDING.value):   (lambda c: c.schedule_valid,
                                               ("create_session", "publish:session.created")),
    (S.NOT_STARTED.value, S.RUNNING.value):   (lambda c: c.has_enabled_modules,
                                               ("ensure_session", "record:start", "start_modules",
                                                "publish:session.state_changed")),
    (S.PENDING.value, S.RUNNING.value):       (lambda c: c.planned_start is None or c.now >= c.planned_start,
                                               ("start_modules", "record:start",
                                                "publish:session.state_changed")),
    (S.RUNNING.value, S.PAUSED.value):        (lambda c: True,
                                               ("record:pause", "pause_modules",
                                                "publish:session.paused")),
    (S.PAUSED.value, S.RUNNING.value):        (lambda c: True,
                                               ("record:resume", "resume_modules",
                                                "publish:session.resumed")),
    (S.RUNNING.value, S.COMPLETED.value):     (lambda c: True,
                                               ("stop_modules", "record:stop", "finalize:completed",
                                                "publish:session.stopped", "emit:report.generate")),
    (S.PAUSED.value, S.COMPLETED.value):      (lambda c: True,
                                               ("stop_modules", "record:stop", "finalize:stopped_while_paused",
                                                "publish:session.stopped", "emit:report.generate")),
    (S.RUNNING.value, S.ABORTED.value):       (lambda c: True,
                                               ("record:aborted", "pause_modules",
                                                "publish:session.state_changed")),
    (S.PAUSED.value, S.ABORTED.value):        (lambda c: True,
                                               ("record:aborted", "publish:session.state_changed")),
    (S.ABORTED.value, S.RUNNING.value):       (lambda c: c.module_reconnectable,
                                               ("resume_modules", "record:resume",
                                                "publish:session.state_changed")),
    (S.ABORTED.value, S.COMPLETED.value):     (lambda c: True,
                                               ("stop_modules", "record:stop", "finalize:error",
                                                "publish:session.stopped", "emit:report.generate")),
}


def evaluate(frm: SessionState, to: SessionState, ctx: TransitionCtx):
    """纯函数：返回 (actions) 或 None（非法/守卫失败）。"""
    entry = _TABLE.get((frm.value, to.value))
    if entry is None:
        return None
    guard, actions = entry
    try:
        ok = guard(ctx)
    except Exception:  # noqa: BLE001  守卫异常视为不可转换
        ok = False
    return actions if ok else None


class StateManager(IStateMachine):
    def __init__(self, session_id: Optional[str] = None,
                 initial: SessionState = SessionState.NOT_STARTED):
        self._current = initial
        self._session_id = session_id

    @property
    def current(self) -> SessionState:
        return self._current

    @current.setter
    def current(self, value: SessionState):  # 供恢复悬挂会话时初始化
        self._current = value

    def can(self, to: SessionState, *, now: datetime, ctx: TransitionCtx) -> bool:
        return evaluate(self._current, to, ctx) is not None

    def transition(self, to: SessionState, *, trigger: str,
                   ctx: TransitionCtx) -> TransitionResult:
        actions = evaluate(self._current, to, ctx)
        if actions is None:
            raise StateTransitionError(self._current, to)
        result = TransitionResult(self._current, to, actions, reason=trigger)
        self._current = to
        return result
