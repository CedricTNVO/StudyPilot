"""档位判定器与音频数值核心的单元测试（阶段二规范 §5.1.1 / §6 / §12-B）。"""
import math

import pytest

from modules.audio.dsp import (DISPLAY_MAX, DISPLAY_MIN, Sample, amplitude_for_dbfs,
                               dbfs_for_display, display_db, make_sample, percentile,
                               rms_of, to_dbfs)
from modules.audio.tiers import (LOUD, QUIET, TALK, TOLERANCE, WHISPER, LowVolumeReminder,
                                 TierBounds, TierEvaluator, band_of)

OFFSET = 100.0


def S(t, db):  # noqa: N802  显示分贝 -> Sample（offset=100）
    return Sample(t=float(t), dbfs=db - OFFSET)


# ---------------- dsp ----------------
def test_dbfs_of_sine():
    frames = [0.1 * math.sin(2 * math.pi * 100 * i / 16000) for i in range(16000)]
    expected = 20 * math.log10(0.1 / math.sqrt(2))
    assert abs(to_dbfs(rms_of(frames)) - expected) < 0.01


def test_display_db_offset_and_clamp():
    assert display_db(-62.0, OFFSET) == pytest.approx(38.0)
    assert display_db(-20.0, OFFSET) == pytest.approx(80.0)
    assert display_db(-200.0, OFFSET) == DISPLAY_MIN
    assert display_db(200.0, OFFSET) == DISPLAY_MAX


def test_offset_inverse():
    assert dbfs_for_display(40.0, OFFSET) == pytest.approx(-60.0)


def test_amplitude_roundtrip():
    amp = amplitude_for_dbfs(-20.0)
    frames = [amp * math.sin(2 * math.pi * 440 * i / 48000) for i in range(48000)]
    assert to_dbfs(rms_of(frames)) == pytest.approx(-20.0, abs=0.05)


def test_make_sample_peak():
    s = make_sample(0.0, [0.0, 0.5, -0.25])
    assert s.peak == pytest.approx(0.5)
    assert s.dbfs == to_dbfs(rms_of([0.0, 0.5, -0.25]))


def test_percentile():
    assert percentile([0, 10, 20, 30], 50) == pytest.approx(15.0)


# ---------------- 档位划分 ----------------
@pytest.mark.parametrize("db,expected", [
    (30, QUIET), (40, QUIET), (40.1, TOLERANCE), (50, TOLERANCE),
    (50.1, WHISPER), (60, WHISPER), (60.1, TALK), (70, TALK), (70.1, LOUD), (95, LOUD),
])
def test_band_of(db, expected):
    assert band_of(db, TierBounds()) == expected


def test_bounds_validate_rejects_bad_order():
    assert TierBounds(quiet_max=60, tolerance_max=50).validate()
    assert TierBounds().validate() == []


# ---------------- 滞回判定 ----------------
def _eval(**kw):
    kw.setdefault("offset_db", OFFSET)
    return TierEvaluator(TierBounds(), **kw)


def test_quiet_produces_no_events():
    ev = _eval(min_duration_s=1.0)
    for i in range(30):
        ev.feed(S(i, 35))
    assert ev.events == []


def test_whisper_event_start_and_end():
    ev = _eval(min_duration_s=3.0, hysteresis_db=3.0)
    decisions = []
    for i in range(10):
        decisions += ev.feed(S(i, 38))          # 安静
    for i in range(10, 25):
        decisions += ev.feed(S(i, 55))          # 低声说话
    for i in range(25, 40):
        decisions += ev.feed(S(i, 35))          # 充分回落（越过 40 边界 + 滞回带）
    starts = [d for d in decisions if d.kind == "start"]
    ends = [d for d in decisions if d.kind == "end"]
    assert len(starts) == 1 and starts[0].tier == WHISPER
    assert starts[0].at == 10.0, "事件起点应取连续段首，而非确认时刻"
    assert len(ends) == 1 and ends[0].at == 25.0
    assert ev.events[0].duration_s == pytest.approx(15.0)
    assert ev.events[0].max_db == pytest.approx(55.0)


def test_short_blip_below_min_duration_is_ignored():
    ev = _eval(min_duration_s=5.0)
    decisions = []
    for i in range(20):
        db = 75 if 5 <= i < 8 else 35           # 仅 3 秒吵闹
        decisions += ev.feed(S(i, db))
    assert [d for d in decisions if d.kind == "start"] == []


def test_hysteresis_prevents_flapping():
    """边界附近 20 次穿越不得产生事件碎片（规范 §12-B）。"""
    ev = _eval(min_duration_s=1.0, hysteresis_db=3.0)
    decisions = []
    for i in range(10):
        decisions += ev.feed(S(i, 55))          # 先进入 whisper
    for i in range(10, 40):
        decisions += ev.feed(S(i, 58 if i % 2 else 62))   # 在 60 边界 ±2dB 抖动
    starts = [d for d in decisions if d.kind == "start"]
    assert len(starts) == 1, f"边界抖动应只产生 1 个事件，实际 {len(starts)}"


def test_tier_escalation_switches_events():
    ev = _eval(min_duration_s=2.0)
    decisions = []
    for i in range(6):
        decisions += ev.feed(S(i, 55))          # whisper
    for i in range(6, 14):
        decisions += ev.feed(S(i, 75))          # 升级到 loud
    kinds = [(d.kind, d.tier) for d in decisions]
    assert ("start", WHISPER) in kinds
    assert ("end", WHISPER) in kinds
    assert ("start", LOUD) in kinds


def test_close_truncates_open_event():
    ev = _eval(min_duration_s=1.0)
    for i in range(10):
        ev.feed(S(i, 65))
    out = ev.close(10.0)
    assert out and out[0].kind == "end"
    assert ev.events[0].end == 10.0


# ---------------- 低音量提醒 ----------------
def _rem(**kw):
    kw.setdefault("enabled", True)
    kw.setdefault("target_db", 80.0)
    kw.setdefault("min_duration_s", 5.0)
    kw.setdefault("interval_s", 10.0)
    kw.setdefault("max_per_event", 2)
    return LowVolumeReminder(**kw)


def test_low_volume_reminder_fires_and_limits():
    r = _rem()
    got = [r.feed(S(i, 60), OFFSET) for i in range(60)]
    fired = [g for g in got if g]
    assert len(fired) == 2, "受 max_per_event 限制"
    assert fired[0].tier == "low_volume"


def test_low_volume_reminder_resets_when_loud_enough():
    r = _rem()
    for i in range(10):
        r.feed(S(i, 60), OFFSET)
    assert r.feed(S(10, 85), OFFSET) is None     # 达标 -> 复位
    assert r._count == 0


def test_low_volume_reminder_disabled():
    r = _rem(enabled=False)
    assert all(r.feed(S(i, 30), OFFSET) is None for i in range(30))
