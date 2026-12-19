import pytest
from datetime import datetime, timezone, timedelta

from core.state_manager import StateManager, evaluate
from core.contracts.state import SessionState as S, TransitionCtx, StateTransitionError


def ctx(**kw):
    kw.setdefault("now", datetime(2026, 1, 1, tzinfo=timezone.utc))
    return TransitionCtx(**kw)


def test_t1_to_t6_happy_path():
    sm = StateManager(initial=S.NOT_STARTED)
    r = sm.transition(S.PENDING, trigger="sched", ctx=ctx(schedule_valid=True))
    assert r.actions and sm.current == S.PENDING
    sm.transition(S.RUNNING, trigger="time", ctx=ctx())       # T3 (planned_start None)
    sm.transition(S.PAUSED, trigger="pause", ctx=ctx())       # T4
    sm.transition(S.RUNNING, trigger="resume", ctx=ctx())     # T5
    sm.transition(S.COMPLETED, trigger="stop", ctx=ctx())     # T6
    assert sm.current == S.COMPLETED


def test_t7_paused_to_completed():
    sm = StateManager(initial=S.PAUSED)
    r = sm.transition(S.COMPLETED, trigger="stop", ctx=ctx())
    assert any("stopped_while_paused" in a for a in r.actions)


def test_t2_guard_blocks_when_no_module():
    sm = StateManager(initial=S.NOT_STARTED)
    with pytest.raises(StateTransitionError):
        sm.transition(S.RUNNING, trigger="start", ctx=ctx(has_enabled_modules=False))


def test_illegal_transition_raises():
    sm = StateManager(initial=S.NOT_STARTED)
    with pytest.raises(StateTransitionError):
        sm.transition(S.COMPLETED, trigger="x", ctx=ctx())
    sm2 = StateManager(initial=S.COMPLETED)
    with pytest.raises(StateTransitionError):
        sm2.transition(S.RUNNING, trigger="x", ctx=ctx())


def test_abort_then_recover_reuses_session():
    sm = StateManager(initial=S.RUNNING)
    sm.transition(S.ABORTED, trigger="err", ctx=ctx())
    assert sm.current == S.ABORTED
    sm.transition(S.RUNNING, trigger="recover", ctx=ctx(module_reconnectable=True))  # T9
    assert sm.current == S.RUNNING


def test_abort_recover_blocked_when_not_reconnectable():
    sm = StateManager(initial=S.ABORTED)
    with pytest.raises(StateTransitionError):
        sm.transition(S.RUNNING, trigger="recover", ctx=ctx(module_reconnectable=False))


def test_pending_time_guard():
    now = datetime(2026, 1, 2, tzinfo=timezone.utc)
    sm = StateManager(initial=S.PENDING)
    with pytest.raises(StateTransitionError):
        sm.transition(S.RUNNING, trigger="early",
                      ctx=ctx(now=now, planned_start=now + timedelta(hours=1)))
    sm.transition(S.RUNNING, trigger="ontime",
                  ctx=ctx(now=now, planned_start=now - timedelta(hours=1)))
