"""视觉分析纯逻辑（无 Qt/OpenCV/mediapipe 依赖，可离线测试）。

三类判定（用户定稿）：
1. 离席        —— 画面里检测不到人
2. 疑似睡着    —— 有人 + 画面长时间完全不动（默认 5 分钟）
3. 确认睡着    —— 有人 + 静止超过 10 分钟（此时可按授权拍照留存）

边界与诚实性（PRD §1.3 / §4.2 / §9）：
- 只用人体骨架关键点判断"有没有人"，不做人脸识别、不认身份、不判断情绪；
- 趴着但还在动（翻书、写字）不算睡着 —— 只看"完全不动"的持续时长；
- 趴着且脸朝下检测不到人时会误判为离席，这是已知局限；
- 所有结论只作提示，不作为处罚依据。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence

LABEL_SUSPECT = "疑似/待复核"

# 事件类型
KIND_AWAY = "away"                  # 离席
KIND_SLEEP_SUSPECT = "sleep_suspect"  # 疑似睡着
KIND_SLEEP_CONFIRMED = "sleep_confirmed"  # 确认睡着


@dataclass(frozen=True)
class Frame:
    """极小灰度帧：width*height 个 0-255 亮度值。"""
    values: Sequence[int]
    width: int
    height: int

    @staticmethod
    def solid(value: int, width: int = 32, height: int = 24) -> "Frame":
        return Frame([value] * (width * height), width, height)


def mean_abs_diff(a: Frame, b: Frame) -> float:
    """两帧平均绝对差（0-255）。尺寸不一致返回 0。"""
    if a.width != b.width or a.height != b.height or len(a.values) != len(b.values):
        return 0.0
    if not a.values:
        return 0.0
    return sum(abs(int(x) - int(y)) for x, y in zip(a.values, b.values)) / len(a.values)


def activity_level(diff: float) -> str:
    """帧差 -> 活动等级。"""
    if diff < 1.5:
        return "still"
    if diff < 6.0:
        return "slight"
    return "active"


@dataclass
class Decision:
    """一次判定结果。"""
    kind: str                  # away_start/away_end/sleep_suspect/sleep_confirmed/sleep_end
    event_type: str            # 落库用：away / sleep_suspect / sleep_confirmed
    duration_s: float
    label: str = LABEL_SUSPECT

    @property
    def is_start(self) -> bool:
        return self.kind.endswith("_start") or self.kind in (
            KIND_SLEEP_SUSPECT, KIND_SLEEP_CONFIRMED)


class SleepJudge:
    """人在不在 + 静止多久 -> 离席 / 疑似睡着 / 确认睡着。

    - 无人持续 >= away_min_s        -> away_start
    - 有人且静止持续 >= suspect_min_s  -> sleep_suspect（只触发一次）
    - 有人且静止持续 >= confirm_min_s  -> sleep_confirmed（只触发一次，可拍照）
    - 一旦有人回来 / 画面动了        -> 结束当前状态，发 *_end
    """

    def __init__(self, *, still_diff: float = 1.5,
                 away_min_s: float = 30.0,
                 suspect_min_s: float = 300.0,
                 confirm_min_s: float = 600.0,
                 sample_interval_s: float = 1.0):
        self.still_diff = still_diff
        self.away_min_s = away_min_s
        self.suspect_min_s = suspect_min_s
        self.confirm_min_s = confirm_min_s
        self.sample_interval_s = sample_interval_s

        self._t = 0.0
        self._away_since: Optional[float] = None
        self._still_since: Optional[float] = None
        self._away_active = False
        self._suspect_fired = False
        self._confirmed_fired = False

    def feed(self, has_person: bool, diff: float) -> List[Decision]:
        self._t += self.sample_interval_s
        out: List[Decision] = []
        still = diff < self.still_diff

        if not has_person:
            # —— 无人：离席计时 ——
            if self._away_since is None:
                self._away_since = self._t
            if self._still_since is not None:
                out.extend(self._end_sleep())
            held = self._t - self._away_since
            if not self._away_active and held >= self.away_min_s:
                self._away_active = True
                out.append(Decision("away_start", KIND_AWAY, held))
            return out

        # —— 有人 ——
        if self._away_active or self._away_since is not None:
            if self._away_active:
                out.append(Decision("away_end", KIND_AWAY, self._t - self._away_since))
            self._away_active = False
            self._away_since = None

        if still:
            if self._still_since is None:
                self._still_since = self._t
            held = self._t - self._still_since
            if not self._confirmed_fired and held >= self.confirm_min_s:
                self._confirmed_fired = True
                self._suspect_fired = True
                out.append(Decision(KIND_SLEEP_CONFIRMED, KIND_SLEEP_CONFIRMED, held))
            elif not self._suspect_fired and held >= self.suspect_min_s:
                self._suspect_fired = True
                out.append(Decision(KIND_SLEEP_SUSPECT, KIND_SLEEP_SUSPECT, held))
        else:
            out.extend(self._end_sleep())
        return out

    def _end_sleep(self) -> List[Decision]:
        if self._still_since is None:
            return []
        held = self._t - self._still_since
        # 先取走"确认/疑似"再重置，否则下面判断时已经是 False
        was_confirmed = self._confirmed_fired
        fired = was_confirmed or self._suspect_fired
        self._still_since = None
        self._suspect_fired = False
        self._confirmed_fired = False
        if not fired:
            return []
        return [Decision("sleep_end",
                         KIND_SLEEP_CONFIRMED if was_confirmed else KIND_SLEEP_SUSPECT,
                         held)]

    def close(self) -> List[Decision]:
        out: List[Decision] = []
        if self._still_since is not None and (self._suspect_fired or self._confirmed_fired):
            out.extend(self._end_sleep())
        if self._away_active:
            out.append(Decision("away_end", KIND_AWAY, self._t - (self._away_since or self._t)))
        return out

    # 供界面展示当前状态
    def current_state(self) -> str:
        if self._away_active:
            return "away"
        if self._confirmed_fired:
            return "sleep_confirmed"
        if self._suspect_fired:
            return "sleep_suspect"
        return "normal"

    def still_duration(self) -> float:
        return (self._t - self._still_since) if self._still_since is not None else 0.0


def motion_summary(frames) -> dict:
    """对一段帧序列给出统计摘要（仅客观量）。"""
    diffs: List[float] = []
    prev: Optional[Frame] = None
    for f in frames:
        if prev is not None:
            diffs.append(mean_abs_diff(f, prev))
        prev = f
    if not diffs:
        return {"samples": 0, "mean_diff": 0.0, "max_diff": 0.0, "active_ratio": 0.0}
    return {
        "samples": len(diffs),
        "mean_diff": round(sum(diffs) / len(diffs), 3),
        "max_diff": round(max(diffs), 3),
        "active_ratio": round(sum(1 for d in diffs if activity_level(d) == "active")
                              / len(diffs), 3),
    }
