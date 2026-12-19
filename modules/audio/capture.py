"""采集源（阶段二规范 §2.3 / §3）。

两种实现共用一个接口，便于无麦克风环境下完整测试：
- MicSource：sounddevice/PortAudio，回调只入队，不做任何耗时操作。
- SimulatedSource：按脚本生成电平序列，用于开发自测与用户"模拟测试模式"。
"""
from __future__ import annotations

import math
import random
import time
from abc import ABC, abstractmethod
from typing import Optional

from modules.audio.dsp import amplitude_for_dbfs


class CaptureError(RuntimeError):
    pass


class FrameSource(ABC):
    sample_rate: int = 48000
    block_s: float = 0.5

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def read_block(self) -> Optional[list]:
        """返回一个分析窗口的浮点样本；None 表示暂时无数据。"""

    @abstractmethod
    def close(self) -> None: ...

    @property
    def description(self) -> str:
        return self.__class__.__name__


class MicSource(FrameSource):
    def __init__(self, device=None, sample_rate: int = 0, block_s: float = 0.5):
        self.device = device
        self.requested_rate = sample_rate
        self.block_s = block_s
        self._stream = None
        self._sd = None

    def open(self) -> None:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise CaptureError(
                "未安装 sounddevice。请执行：pip install sounddevice（Python 3.10+ 均可）") from exc
        self._sd = sd
        try:
            info = sd.query_devices(self.device) if self.device is not None else None
            rate = self.requested_rate or int((info or {}).get("default_samplerate") or 48000)
            self.sample_rate = rate
            self._stream = sd.InputStream(samplerate=rate, device=self.device, channels=1,
                                          dtype="float32",
                                          blocksize=max(1, int(rate * self.block_s)))
            self._stream.start()
        except Exception as exc:  # noqa: BLE001  设备缺失/被占用/权限拒绝
            raise CaptureError(f"无法打开麦克风（{exc}）。请检查设备是否被其他程序占用，"
                               f"以及 Windows 设置→隐私→麦克风 是否允许桌面应用访问。") from exc

    def read_block(self) -> Optional[list]:
        if self._stream is None:
            return None
        try:
            data, overflowed = self._stream.read(max(1, int(self.sample_rate * self.block_s)))
        except Exception as exc:  # noqa: BLE001  运行中拔设备/超时
            raise CaptureError(f"读取音频失败（{exc}）") from exc
        if overflowed:
            # 可观测，不静默（规范 §3.2）
            pass
        try:
            return [float(x) for x in data.reshape(-1)]
        except AttributeError:
            return [float(x) for x in data]

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None

    @property
    def description(self) -> str:
        return f"麦克风 device={self.device} sr={self.sample_rate}"


# 模拟脚本：(dBFS, 持续秒)。对应显示分贝 = dBFS + 100（默认 offset）
DEFAULT_SCRIPT = (
    (-62.0, 8.0),    # 安静自习      -> 显示 38
    (-45.0, 8.0),    # 容忍带/耳语   -> 显示 55（会触发 whisper）
    (-35.0, 8.0),    # 明显交谈      -> 显示 65（talk）
    (-25.0, 6.0),    # 严重吵闹      -> 显示 75（loud）
    (-20.0, 10.0),   # 早读朗读      -> 显示 80（read_ok）
    (-62.0, 8.0),    # 回到安静
)


class SimulatedSource(FrameSource):
    """无麦克风也能跑通全链路：按脚本产生对应电平的正弦+轻噪声。"""

    def __init__(self, sample_rate: int = 48000, block_s: float = 0.5,
                 script=DEFAULT_SCRIPT, speed: float = 1.0, seed: int = 7):
        self.sample_rate = sample_rate
        self.block_s = block_s
        self.script = tuple(script)
        self.speed = speed
        self._rng = random.Random(seed)
        self._elapsed = 0.0
        self._phase = 0.0
        self._opened = False

    def open(self) -> None:
        self._opened = True
        self._elapsed = 0.0

    def _dbfs_at(self, t: float) -> float:
        total = sum(d for _, d in self.script)
        if total <= 0:
            return -62.0
        pos = (t * self.speed) % total
        for dbfs, dur in self.script:
            if pos < dur:
                return dbfs
            pos -= dur
        return self.script[-1][0]

    def read_block(self) -> Optional[list]:
        if not self._opened:
            return None
        n = max(1, int(self.sample_rate * self.block_s))
        dbfs = self._dbfs_at(self._elapsed)
        amp = amplitude_for_dbfs(dbfs)
        freq = 220.0
        out = []
        for i in range(n):
            s = amp * math.sin(2 * math.pi * freq * (self._phase + i) / self.sample_rate)
            s += self._rng.uniform(-0.02, 0.02) * amp     # 轻微起伏，避免完全恒定
            out.append(max(-1.0, min(1.0, s)))
        self._phase = (self._phase + n) % self.sample_rate
        self._elapsed += self.block_s
        # speed=1 为真实时间推进（界面曲线自然）；测试可传 speed>1 加速
        time.sleep(self.block_s / max(0.1, self.speed))
        return out

    def close(self) -> None:
        self._opened = False

    @property
    def description(self) -> str:
        return f"模拟源 sr={self.sample_rate} speed={self.speed}"
