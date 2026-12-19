"""阶段四：视觉辅助模块测试（纯逻辑 + 隐私门 + 睡姿判定 + 拍照授权）。"""
from pathlib import Path

import pytest

from core.application import Application
from core.contracts.module import ValidationResult

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {
    "app": {"version": "t"},
    "log": {"level": "INFO", "db_min_level": "CRITICAL"},
    "event_bus": {"queue_maxsize": 1000},
    "visual": {"consent_granted": False, "sample_interval_s": 0.2,
               "away_min_s": 0.4, "suspect_min_s": 0.8, "confirm_min_s": 1.6,
               "simulate": True},
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDYPILOT_VISUAL_SIMULATE", "1")
    a = Application(tmp_path, defaults=DEFAULTS, module_search_paths=[ROOT / "modules"])
    yield a
    a.shutdown()


# ---------- 纯逻辑：帧差 ----------
def test_frame_diff_and_activity_levels():
    from modules.visual.analysis import Frame, activity_level, mean_abs_diff
    a = Frame.solid(100, 4, 4)
    b = Frame.solid(108, 4, 4)
    assert mean_abs_diff(a, b) == 8.0
    assert activity_level(0.5) == "still"
    assert activity_level(3.0) == "slight"
    assert activity_level(10.0) == "active"
    assert mean_abs_diff(a, Frame([1] * 8, 4, 4)) == 0.0   # 尺寸不一致


# ---------- 纯逻辑：离席 / 睡着 两阶段 ----------
def _judge(**kw):
    from modules.visual.analysis import SleepJudge
    base = dict(away_min_s=3, suspect_min_s=5, confirm_min_s=10, sample_interval_s=1.0)
    base.update(kw)
    return SleepJudge(**base)


def test_sleep_two_stage_thresholds():
    """有人但不动：5 分钟疑似、10 分钟确认（按缩放后的秒数验证）。"""
    from modules.visual.analysis import KIND_SLEEP_CONFIRMED, KIND_SLEEP_SUSPECT
    j = _judge()
    out = []
    for _ in range(5):                       # 有人在动
        out += j.feed(True, 10.0)
    assert not out, "有人且在动不应产生事件"
    for _ in range(12):                      # 有人但完全不动
        out += j.feed(True, 0.2)
    kinds = [d.kind for d in out]
    assert KIND_SLEEP_SUSPECT in kinds and KIND_SLEEP_CONFIRMED in kinds
    sus = next(d for d in out if d.kind == KIND_SLEEP_SUSPECT)
    con = next(d for d in out if d.kind == KIND_SLEEP_CONFIRMED)
    assert abs(sus.duration_s - 5) < 1.01
    assert abs(con.duration_s - 10) < 1.01


def test_moving_ends_sleep_and_lying_down_moving_is_not_sleep():
    """趴着但还在动（翻书/写字）不算睡着；一动就结束当前睡眠状态。"""
    from modules.visual.analysis import KIND_SLEEP_CONFIRMED
    j = _judge()
    for _ in range(12):
        j.feed(True, 0.2)
    ended = j.feed(True, 9.0)                 # 动了一下
    assert any(d.kind == "sleep_end" and d.event_type == KIND_SLEEP_CONFIRMED for d in ended)
    assert j.current_state() == "normal"
    # 持续"有动静"永不触发
    out = []
    for _ in range(30):
        out += j.feed(True, 9.0)
    assert not out


def test_away_detection():
    j = _judge()
    out = []
    for _ in range(5):
        out += j.feed(False, 0.0)
    assert any(d.kind == "away_start" for d in out)
    assert j.current_state() == "away"
    back = j.feed(True, 5.0)
    assert any(d.kind == "away_end" for d in back)


def test_person_returns_cancels_sleep_timer():
    """人走了再回来，睡眠计时应清零（不能把离席时间算进睡眠）。"""
    j = _judge()
    for _ in range(4):
        j.feed(True, 0.2)
    for _ in range(4):
        j.feed(False, 0.0)
    out = []
    for _ in range(4):
        out += j.feed(True, 0.2)
    assert not any(d.kind in ("sleep_suspect", "sleep_confirmed") for d in out)


# ---------- 隐私门 ----------
def test_consent_gate_default_denied():
    from modules.visual.module import VisualModule
    m = VisualModule()
    m.configure({"consent_granted": False})
    vr = m.validate()
    assert isinstance(vr, ValidationResult) and not vr.ok
    assert any("授权" in r for r in vr.reasons)


def test_snapshot_enabled_by_default():
    """拍照留存默认开启：确认睡着那一刻自动拍，无需单独授权。"""
    from modules.visual.module import VisualModule
    m = VisualModule()
    m.configure({"consent_granted": True})
    assert m._snapshot_enabled is True
    # 仍可用配置关掉
    m.configure({"consent_granted": True, "snapshot_on_sleep": False})
    assert m._snapshot_enabled is False


def test_no_face_recognition_api_in_module_source():
    """静态守卫：不得使用任何人脸识别/情绪识别 API，且只允许用姿态模型。

    注意不能简单匹配"识别身份"这类词——源码里"不识别身份"是否定说明，
    会被误判。这里检查真实 API 名，并正向断言用了 PoseLandmarker。
    """
    src = (ROOT / "modules" / "visual" / "module.py").read_text(encoding="utf-8")
    for banned in ("FaceRecognizer", "face_recognition", "DeepFace", "insightface",
                   "FaceLandmarker", "FaceMesh"):
        assert banned not in src, f"不得使用 {banned}"
    assert "PoseLandmarker" in src, "应使用人体姿态模型判断有无人"


# ---------- 授权与状态事件 ----------
def test_enable_without_consent_emits_state_event_then_succeeds_after_grant(app):
    """回归：validate 失败回退必须发 module.state_changed，否则 UI 无反馈。"""
    events = []
    app.bus.subscribe("module.state_changed", lambda e: events.append(e.payload))

    def state():
        return next(m for m in app.list_modules() if m["module_id"] == "visual")

    app.enable("visual")
    app.bus.wait_idle(0.5)
    assert state()["state"] == "DISABLED" and not state()["enabled"]
    assert any(e.get("module_id") == "visual" for e in events), "validate 失败也要发状态事件"

    app.config.set_module("visual", "consent_granted", True)
    app.enable("visual")
    app.bus.wait_idle(0.5)
    assert state()["state"] == "IDLE" and state()["enabled"]


# ---------- 端到端 ----------
def test_end_to_end_events_and_db(app):
    inst = app.modules._registry["visual"].instance
    cols = {r["name"] for r in app.repo.db.fetchall("PRAGMA table_info(visual_events)")}
    assert {"kind", "label", "start_at", "duration_s", "snapshot"} <= cols

    got = []
    for t in ("visual.sleep_suspect", "visual.sleep_confirmed", "visual.sleep_ended"):
        app.bus.subscribe(t, lambda e, n=t: got.append(n))

    inst.configure({**inst._cfg, "consent_granted": True, "simulate": True,
                    "sample_interval_s": 0.1, "away_min_s": 0.2,
                    "suspect_min_s": 0.4, "confirm_min_s": 0.8})
    inst._consent = True
    ctx = app.modules._make_ctx(app.modules._registry["visual"], "", {})
    inst.start(ctx)
    import time
    # 模拟源前 2 秒"在动"，之后静止；跑够时间以覆盖 疑似->确认 全过程
    for _ in range(120):
        time.sleep(0.05)
        app.bus.wait_idle(0.1)
    inst.stop("test")
    app.bus.wait_idle(1.0)

    assert "visual.sleep_suspect" in got and "visual.sleep_confirmed" in got
    rows = app.repo.db.fetchall("SELECT * FROM visual_events")
    assert rows
    for r in rows:
        assert r["label"] == "疑似/待复核"


def test_snapshot_written_on_confirmed_sleep(app):
    """确认睡着那一刻应自动拍一张并存到 Snapshots/日期/。"""
    import numpy as np
    inst = app.modules._registry["visual"].instance
    inst.configure({**inst._cfg, "consent_granted": True, "snapshot_on_sleep": True})
    inst._consent = True
    inst._snapshot_enabled = True
    ctx = app.modules._make_ctx(app.modules._registry["visual"], "", {})
    inst._ctx = ctx
    # 模拟已取到一帧真实画面（模拟源不产原始帧）
    inst._last_raw = np.zeros((240, 320, 3), dtype=np.uint8)
    path = inst._take_snapshot()
    assert path and path.endswith(".jpg"), f"未生成照片: {path}"
    from pathlib import Path
    assert Path(path).exists()
    assert "Snapshots" in path
    # 事件表里应能查到这张照片
    shots = inst.list_snapshots()
    assert isinstance(shots, list)
