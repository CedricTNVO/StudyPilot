"""M0 spike 核心数学的常驻回归（阶段二规范 §12-B 量化判据）。

覆盖：dBFS 数值精度、静音钳制、滞回事件（抗瞬时噪声 / 带内抖动只 1 事件 /
起点取段首 / 终点取首次回落）、多事件有序、报告建议阈值合理性。
"""
import math

import pytest

from tools.audio_spike import (FLOOR_DBFS, HysteresisCfg, Sample, count_crossings,
                               evaluate_over, percentile, phase_stats, rms_of,
                               synth_phase, to_dbfs, build_report)


def test_dbfs_of_sine_matches_theory():
    frames = [0.1 * math.sin(2 * math.pi * 100 * i / 16000) for i in range(16000)]
    expected = 20 * math.log10(0.1 / math.sqrt(2))
    assert abs(to_dbfs(rms_of(frames)) - expected) < 0.01


def test_silence_clamped_to_floor():
    assert to_dbfs(rms_of([0.0] * 1000)) == pytest.approx(FLOOR_DBFS)


def test_percentile():
    assert percentile([0, 10, 20, 30], 50) == pytest.approx(15.0)
    assert percentile([5], 90) == pytest.approx(5.0)


CFG = HysteresisCfg(trigger_dbfs=-30.0, recover_dbfs=-36.0,
                    min_duration_s=5.0, recover_hold_s=2.0)


def _sig(pairs):
    return [Sample(t=float(i), dbfs=v) for i, v in pairs]


def test_short_spike_produces_no_event():
    """阶段二规范 §12-B：瞬时噪声不得误报。"""
    sig = _sig([(i, -25.0 if i in (3, 4) else -70.0) for i in range(20)])
    assert evaluate_over(sig, CFG) == []


def test_twenty_crossings_yield_single_event():
    """滞回带内 >=20 次穿越只产生 1 个事件（PRD §4.1.2 防碎片）。"""
    def db(i):
        if i < 5:
            return -70.0
        if i < 25:
            return -25.0 if i % 2 == 1 else -32.0
        return -50.0 if i < 32 else -70.0

    sig = _sig([(i, db(i)) for i in range(40)])
    ev = evaluate_over(sig, CFG)
    assert count_crossings(sig, CFG.trigger_dbfs) >= 20
    assert len(ev) == 1


def test_event_boundaries():
    sig = _sig([(i, (-25.0 if i % 2 == 1 else -32.0) if 5 <= i < 25
                 else (-50.0 if i < 32 else -70.0)) for i in range(40)])
    ev = evaluate_over(sig, CFG)
    assert len(ev) == 1
    # 起点取连续段首（非确认时刻）；误差 <= 1 个统计间隔
    assert abs(ev[0].start - 5.0) <= 1.0
    assert ev[0].end is not None and 25.0 <= ev[0].end <= 26.0
    assert ev[0].peak_dbfs == pytest.approx(-25.0)


def test_pending_abort_when_dropping_below_recover():
    sig = _sig([(i, -25.0 if i < 3 else -70.0) for i in range(10)])
    assert evaluate_over(sig, CFG) == []


def test_two_separate_events_ordered():
    def db(i):
        if i % 30 < 12:
            return -20.0
        return -28.0 if i % 30 < 20 else -55.0

    ev = evaluate_over(_sig([(i, db(i)) for i in range(60)]), CFG)
    assert len(ev) == 2
    assert ev[0].end <= ev[1].start


def test_report_recommends_sane_thresholds():
    phases = {k: phase_stats(k, synth_phase(k, 40, 0.5)) for k in ("silence", "read", "noise")}
    summary, notes = build_report(phases, "SYNTH", fake=True)
    rec = summary["recommended_defaults"]
    assert summary["separation_db"] > 12.0
    assert summary["verdict"] == "可用"
    assert rec["quiet_floor_dbfs"] < rec["over"]["recover_dbfs"] < rec["over"]["trigger_dbfs"]
    assert rec["over"]["trigger_dbfs"] - rec["over"]["recover_dbfs"] >= 1.0   # 滞回带宽
    assert rec["low"]["target_dbfs"] < rec["over"]["trigger_dbfs"]
