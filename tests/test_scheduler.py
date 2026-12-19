"""阶段三：任务调度模块测试（纯逻辑 + 迁移 + CRUD + 端到端触发）。"""
import json
from datetime import datetime
from pathlib import Path

import pytest

from core.application import Application

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {
    "app": {"version": "t"},
    "log": {"level": "INFO", "db_min_level": "CRITICAL"},
    "event_bus": {"queue_maxsize": 1000},
    "scheduler": {"poll_interval_s": 0.2, "start_tolerance_min": 3,
                  "stop_tolerance_min": 3, "auto_start": True, "auto_stop": True},
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDYPILOT_SIMULATE", "1")
    a = Application(tmp_path, defaults=DEFAULTS, module_search_paths=[ROOT / "modules"])
    yield a
    a.shutdown()


def _row(**kw):
    base = {"enabled": 1, "weekdays": "*", "start_time": "08:00", "end_time": None}
    base.update(kw)
    return base


# ---------- 纯逻辑 ----------
def test_parse_hhmm_and_weekdays():
    from modules.scheduler import plans
    assert plans.parse_hhmm("08:05") == (8, 5)
    assert plans.parse_weekdays("*") == tuple(range(7))
    assert plans.parse_weekdays("0,2,6") == (0, 2, 6)
    with pytest.raises(ValueError):
        plans.parse_hhmm("25:00")


def test_validate_plan_rejects_bad_range():
    from modules.scheduler import plans
    ok, _ = plans.validate_plan(_row(start_time="07:00", end_time="08:00"))
    assert ok
    ok, reason = plans.validate_plan(_row(start_time="08:00", end_time="07:00"))
    assert not ok and "end_time" in reason


def test_should_start_and_stop_windows():
    from modules.scheduler import plans
    now = datetime(2026, 12, 18, 8, 2)      # 2026-12-18 是周五(4)
    assert plans.should_start(_row(), now, 3)
    assert not plans.should_start(_row(), datetime(2026, 12, 18, 8, 10), 3)
    assert not plans.should_start(_row(weekdays="0"), now, 3)   # 周五不匹配周一
    stop_row = _row(start_time="08:00", end_time="08:30")
    assert plans.should_stop(stop_row, datetime(2026, 12, 18, 8, 31), 3)
    assert not plans.should_stop(_row(), now, 3)                 # 无 end_time


def test_next_fire_respects_weekday():
    from modules.scheduler import plans
    now = datetime(2026, 12, 18, 9, 0)      # 周五 09:00，08:00 已过
    nxt = plans.next_fire(_row(weekdays="4"), now)
    assert nxt.weekday() == 4 and nxt.hour == 8


# ---------- 迁移 + CRUD ----------
def test_schema_created_and_crud(app):
    cols = {r["name"] for r in app.repo.db.fetchall("PRAGMA table_info(schedules)")}
    assert {"name", "task_type", "weekdays", "start_time", "end_time",
            "enabled", "config_json", "last_fired_date"} <= cols
    inst = app.modules._registry["scheduler"].instance
    sid = inst.add_schedule({"name": "早读", "task_type": "morning_read",
                             "weekdays": "0,1,2,3,4", "start_time": "07:30",
                             "end_time": "08:00", "config": {"audio": {"window_s": 0.2}}})
    rows = inst.list_schedules()
    assert any(r["id"] == sid and r["name"] == "早读" for r in rows)
    inst.toggle_schedule(sid, False)
    assert not next(r["enabled"] for r in inst.list_schedules() if r["id"] == sid)
    inst.delete_schedule(sid)
    assert all(r["id"] != sid for r in inst.list_schedules())


def test_add_schedule_validates_time(app):
    inst = app.modules._registry["scheduler"].instance
    with pytest.raises(ValueError):
        inst.add_schedule({"name": "x", "start_time": "99:99"})


# ---------- 端到端：到点经事件请求启动会话 ----------
def test_due_plan_requests_session_start(app):
    """注入一条“此刻应启动”的计划，验证 scheduler 经通用事件驱动门面启动会话。"""
    inst = app.modules._registry["scheduler"].instance
    now = datetime.now().astimezone()
    hhmm = now.strftime("%H:%M")
    # 用当前星期 + 当前时刻（容差窗口内）构造计划
    inst.add_schedule({"name": "即时计划", "task_type": "self_study",
                       "weekdays": str(now.weekday()), "start_time": hhmm,
                       "end_time": None, "config": {}})
    fired = []
    app.bus.subscribe("schedule.fired", lambda e: fired.append(e))
    # 直接触发一次 tick（不依赖后台线程时序）
    inst._tick(now)
    app.bus.wait_idle(1.5)
    assert fired, "到点计划应发 schedule.fired"
    sess = app.repo.sessions.list_all()
    assert any(s.name == "即时计划" for s in sess), "门面应经 session.control.request 启动会话"
    app.stop()
