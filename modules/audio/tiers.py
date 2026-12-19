"""档位判定器（阶段二规范 §5.1.1 / §6）。纯函数式状态机，可离线表驱动单测。

档位阶梯（产品决策）：
    ≤40 安静(达标) | 40–50 容忍带(不记) | 50–60 低声说话 whisper
    60–70 明显交谈 talk | >70 严重吵闹 loud | 早读 ≥80 read_ok

抗抖动：档位切换需 ① 越过边界 hysteresis_db ② 新档位稳定 min_duration_s 才确认；
事件起点取"连续段首"（pending_since），不是确认时刻。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from modules.audio.dsp import Sample

QUIET = "quiet"
TOLERANCE = "tolerance"
WHISPER = "whisper"
TALK = "talk"
LOUD = "loud"

EVENT_TIERS = (WHISPER, TALK, LOUD)
TIER_LABELS = {QUIET: "安静自习", TOLERANCE: "耳语/翻书", WHISPER: "低声说话",
               TALK: "明显交谈", LOUD: "严重吵闹"}


@dataclass(frozen=True)
class TierBounds:
    """档位上界（显示分贝）。quiet_max < tolerance_max < whisper_max < talk_max。"""
    quiet_max: float = 40.0
    tolerance_max: float = 50.0
    whisper_max: float = 60.0
    talk_max: float = 70.0

    def upper(self, tier: str) -> float:
        return {QUIET: self.quiet_max, TOLERANCE: self.tolerance_max,
                WHISPER: self.whisper_max, TALK: self.talk_max,
                LOUD: float("inf")}[tier]

    def order(self) -> tuple:
        return (QUIET, TOLERANCE, WHISPER, TALK, LOUD)

    def validate(self) -> list[str]:
        problems = []
        seq = [self.quiet_max, self.tolerance_max, self.whisper_max, self.talk_max]
        if any(seq[i] >= seq[i + 1] for i in range(len(seq) - 1)):
            problems.append("档位上界必须严格递增：安静<容忍<低声<交谈")
        if self.tolerance_max - self.quiet_max < 3.0:
            problems.append("安静与容忍带间隔过小（<3dB），易误报")
        return problems


def band_of(db: float, bounds: TierBounds) -> str:
    if db <= bounds.quiet_max:
        return QUIET
    if db <= bounds.tolerance_max:
        return TOLERANCE
    if db <= bounds.whisper_max:
        return WHISPER
    if db <= bounds.talk_max:
        return TALK
    return LOUD


@dataclass
class Decision:
    kind: str            # "start" | "end"
    tier: str
    at: float
    value_db: float
    label: str = ""


@dataclass
class TierEvent:
    tier: str
    start: float
    end: Optional[float] = None
    values: list = field(default_factory=list)

    @property
    def duration_s(self) -> float:
        return (self.end if self.end is not None else 0.0) - self.start

    @property
    def max_db(self) -> float:
        return max(self.values) if self.values else 0.0

    @property
    def mean_db(self) -> float:
        return sum(self.values) / len(self.values) if self.values else 0.0


class TierEvaluator:
    def __init__(self, bounds: TierBounds, *, offset_db: float = 100.0,
                 hysteresis_db: float = 3.0, min_duration_s: float = 3.0):
        self.bounds = bounds
        self.offset = offset_db
        self.hyst = hysteresis_db
        self.min_dur = min_duration_s
        self.current: Optional[str] = None
        self.pending: Optional[str] = None
        self.pending_since: float = 0.0
        self.open_event: Optional[TierEvent] = None
        self.events: list[TierEvent] = []

    def feed(self, sample: Sample) -> list[Decision]:
        db = sample.display(self.offset)
        raw = band_of(db, self.bounds)
        out: list[Decision] = []

        if self.current is None:                     # 首个样本：确立基线档位
            self.current = self.pending = raw
            self.pending_since = sample.t
            if raw in EVENT_TIERS:
                self.open_event = TierEvent(tier=raw, start=sample.t)
                self.events.append(self.open_event)
                out.append(Decision("start", raw, sample.t, db, TIER_LABELS[raw]))
            return out

        # 滞回：跨边界幅度不足则维持当前档位
        target = raw
        if raw != self.current:
            order = self.bounds.order()
            lo, hi = sorted((order.index(raw), order.index(self.current)))
            boundary = self.bounds.upper(order[lo])     # 两档之间的边界
            if boundary != float("inf") and abs(db - boundary) < self.hyst:
                target = self.current

        if target != self.pending:
            self.pending = target
            self.pending_since = sample.t
        elif target != self.current and (sample.t - self.pending_since) >= self.min_dur:
            prev, self.current = self.current, target
            if prev in EVENT_TIERS and self.open_event is not None:
                self.open_event.end = self.pending_since
                out.append(Decision("end", prev, self.pending_since, db, TIER_LABELS[prev]))
                self.open_event = None
            if target in EVENT_TIERS:
                self.open_event = TierEvent(tier=target, start=self.pending_since)
                self.events.append(self.open_event)
                out.append(Decision("start", target, self.pending_since, db, TIER_LABELS[target]))

        # 仅在档位稳定（无待确认切换）时累计，避免把回落段算进事件统计
        if self.open_event is not None and self.pending == self.current:
            self.open_event.values.append(db)
        return out

    def close(self, at: float) -> list[Decision]:
        """会话结束时截尾未闭合事件。"""
        out = []
        if self.open_event is not None and self.open_event.end is None:
            self.open_event.end = at
            out.append(Decision("end", self.open_event.tier, at,
                                self.open_event.max_db, TIER_LABELS[self.open_event.tier]))
            self.open_event = None
        return out


class LowVolumeReminder:
    """早读/晚诵低音量提醒（规范 §6.2）。温和、可关、限次，绝不判定"未学习"。"""

    def __init__(self, *, enabled: bool, target_db: float, min_duration_s: float,
                 interval_s: float, max_per_event: int):
        self.enabled = enabled
        self.target = target_db
        self.min_dur = min_duration_s
        self.interval = interval_s
        self.max_per = max_per_event
        self._low_since: Optional[float] = None
        self._last_remind: Optional[float] = None
        self._count = 0

    def feed(self, sample: Sample, offset: float) -> Optional[Decision]:
        if not self.enabled:
            return None
        db = sample.display(offset)
        if db >= self.target:
            self._low_since = None
            self._last_remind = None
            self._count = 0
            return None
        if self._low_since is None:
            self._low_since = sample.t
            return None
        if (sample.t - self._low_since) < self.min_dur:
            return None
        if self._count >= self.max_per:
            return None
        if self._last_remind is not None and (sample.t - self._last_remind) < self.interval:
            return None
        self._last_remind = sample.t
        self._count += 1
        return Decision("start", "low_volume", sample.t, db, "音量偏低提醒")
