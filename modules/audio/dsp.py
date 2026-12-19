"""音频数值核心（阶段二规范 §3/§4）。纯标准库、无 Qt、无第三方依赖，可离线单测。

显示分贝定义（产品决策 §5.1）：display = clamp(dBFS + spl_offset_db, 0, 140)，
界面须标注"估算分贝（未校准）"，不得宣称真实 dB SPL。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

EPS = 1e-9
FLOOR_DBFS = -120.0
DISPLAY_MIN = 0.0
DISPLAY_MAX = 140.0


def rms_of(frames) -> float:
    """RMS = sqrt((1/N) * Σ x_i²)。接受任意可迭代浮点序列。"""
    n = 0
    acc = 0.0
    for x in frames:
        acc += x * x
        n += 1
    if n == 0:
        return 0.0
    return math.sqrt(acc / n)


def to_dbfs(rms: float) -> float:
    """L_dBFS = 20*log10(RMS + ε)，钳制到 FLOOR_DBFS。"""
    return max(FLOOR_DBFS, 20.0 * math.log10(rms + EPS))


def display_db(dbfs: float, offset: float) -> float:
    """dBFS -> 界面显示分贝（估算，未校准）。"""
    return max(DISPLAY_MIN, min(DISPLAY_MAX, dbfs + offset))


def dbfs_for_display(target_db: float, offset: float) -> float:
    """反向：给定目标显示分贝，求对应 dBFS 阈值（用于配置校验/提示）。"""
    return target_db - offset


def percentile(sorted_vals, p: float) -> float:
    """线性插值百分位（p: 0..100），输入须已升序。"""
    vals = list(sorted_vals)
    if not vals:
        return FLOOR_DBFS
    if len(vals) == 1:
        return vals[0]
    k = (len(vals) - 1) * (p / 100.0)
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return vals[int(k)]
    return vals[lo] * (hi - k) + vals[hi] * (k - lo)


def amplitude_for_dbfs(dbfs: float) -> float:
    """由目标 dBFS 反推正弦峰值幅度（RMS = A/√2），供模拟采集使用。"""
    rms = 10.0 ** (dbfs / 20.0)
    return rms * math.sqrt(2.0)


@dataclass(frozen=True)
class Sample:
    """全模块唯一基础数据结构（规范 §3.3）。t 为相对秒，由帧计数推导，不用墙钟。"""
    t: float
    dbfs: float
    rms: float = 0.0
    peak: float = 0.0

    def display(self, offset: float) -> float:
        return display_db(self.dbfs, offset)


def make_sample(t: float, frames) -> Sample:
    r = rms_of(frames)
    peak = 0.0
    for x in frames:
        a = x if x >= 0 else -x
        if a > peak:
            peak = a
    return Sample(t=t, dbfs=to_dbfs(r), rms=r, peak=peak)
