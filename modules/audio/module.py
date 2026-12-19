"""AudioModule（阶段二规范 §2）。实现一期 IModule 契约，无侵入接入。

线程模型（规范 §3.2）：
  采集源 -> 分析线程(RMS/dBFS/档位判定) -> 事件总线(UI) + 批量写库线程(磁盘)
采集/分析线程绝不直接写磁盘；pause 释放设备，resume 复用同一 session。
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import List, Optional

from core.contracts.events import Event
from core.contracts.module import (IModule, ModuleContext, ModuleRuntimeState, ModuleStatus,
                                   ValidationResult)
from core.contracts.util import iso_utc
from modules.audio.capture import CaptureError, MicSource, SimulatedSource
from modules.audio.dsp import Sample, display_db, make_sample
from modules.audio.tiers import (EVENT_TIERS, TIER_LABELS, LowVolumeReminder, TierBounds,
                                 TierEvaluator)
from modules.audio.writer import BatchWriter

READING_TYPES = ("morning_read", "evening_recite")
SIM_ENV = "STUDYPILOT_SIMULATE"


class AudioModule(IModule):
    module_id = "audio"
    title = "音频监测"
    version = "1.0.0"

    @staticmethod
    def migrations() -> List:
        from modules.audio.migrations import MIGRATIONS
        return list(MIGRATIONS)

    def __init__(self):
        self._cfg: dict = {}
        self._ctx: Optional[ModuleContext] = None
        self._state = ModuleRuntimeState.REGISTERED
        self._source = None
        self._writer: Optional[BatchWriter] = None
        self._eval: Optional[TierEvaluator] = None
        self._reminder: Optional[LowVolumeReminder] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._t = 0.0
        self._mode = "monitor"
        self._open_wall: dict = {}
        self._read_ok = False
        self._read_ok_since = 0.0
        self._last_db: float = 0.0
        self._last_tier: str = ""
        self._records = 0
        self._events = 0
        self._drops = 0

    # ---------------- 装配期 ----------------
    def configure(self, config) -> None:
        self._cfg = dict(config or {})

    def validate(self) -> ValidationResult:
        c = self._cfg
        problems: List[str] = []
        try:
            if not (0.2 <= float(c.get("window_s", 0.5)) <= 2.0):
                problems.append("window_s 需在 0.2–2 秒之间")
            if not (0.5 <= float(c.get("stat_interval_s", 1.0)) <= 5.0):
                problems.append("stat_interval_s 需在 0.5–5 秒之间")
            bounds = self._bounds()
            problems.extend(bounds.validate())
            if float(c.get("hysteresis_db", 3.0)) < 1.0:
                problems.append("hysteresis_db 建议 >= 1dB")
            if float(c.get("min_duration_s", 3.0)) < 1.0:
                problems.append("min_duration_s 需 >= 1 秒（防瞬时噪声误报）")
        except (TypeError, ValueError) as exc:
            problems.append(f"音频参数格式错误: {exc}")
        return ValidationResult.failure(*problems) if problems else ValidationResult.success()

    def _bounds(self) -> TierBounds:
        c = self._cfg
        return TierBounds(quiet_max=float(c.get("quiet_max_db", 40.0)),
                          tolerance_max=float(c.get("tolerance_max_db", 50.0)),
                          whisper_max=float(c.get("whisper_max_db", 60.0)),
                          talk_max=float(c.get("talk_max_db", 70.0)))

    def _offset(self) -> float:
        return float(self._cfg.get("spl_offset_db", 100.0))

    # ---------------- 运行期 ----------------
    def start(self, ctx: ModuleContext) -> ModuleStatus:
        self._ctx = ctx
        sess = ctx.repo.sessions.get(ctx.session_id)
        self._mode = "reading" if (sess and sess.type in READING_TYPES) else "monitor"

        self._eval = TierEvaluator(self._bounds(), offset_db=self._offset(),
                                   hysteresis_db=float(self._cfg.get("hysteresis_db", 3.0)),
                                   min_duration_s=float(self._cfg.get("min_duration_s", 3.0)))
        self._reminder = LowVolumeReminder(
            enabled=bool(self._cfg.get("low_remind_enabled", True)) and self._mode == "reading",
            target_db=float(self._cfg.get("read_target_db", 80.0)),
            min_duration_s=float(self._cfg.get("low_remind_min_duration_s", 10.0)),
            interval_s=float(self._cfg.get("low_remind_interval_s", 60.0)),
            max_per_event=int(self._cfg.get("low_remind_max_per_event", 3)))

        self._t = 0.0
        self._open_wall = {}
        self._read_ok = False
        self._records = self._events = self._drops = 0
        self._state = ModuleRuntimeState.RUNNING

        self._writer = BatchWriter(ctx.repo)
        self._writer.start()
        self._open_source()
        self._stop.clear()
        self._paused.clear()
        self._thread = threading.Thread(target=self._loop, name="audio-analyzer", daemon=True)
        self._thread.start()
        ctx.logger.info(f"音频监测启动 mode={self._mode} source={self._source.description}",
                        session_id=ctx.session_id)
        return self.get_status()

    def _open_source(self) -> None:
        simulate = bool(self._cfg.get("simulate", False)) or os.environ.get(SIM_ENV) == "1"
        window = float(self._cfg.get("window_s", 0.5))
        rate = int(self._cfg.get("sample_rate", 0) or 0)
        if simulate:
            self._source = SimulatedSource(sample_rate=rate or 48000, block_s=window)
        else:
            dev = self._cfg.get("device", "default")
            self._source = MicSource(device=None if dev in (None, "", "default") else dev,
                                     sample_rate=rate, block_s=window)
        try:
            self._source.open()
        except CaptureError as exc:
            self._publish("audio.device_error", {"reason": str(exc)})
            self._publish("module.error", {"module_id": self.module_id,
                                           "code": "MODULE_AUDIO_DEVICE"})
            self._state = ModuleRuntimeState.ERROR
            raise

    def _loop(self) -> None:
        window = float(self._cfg.get("window_s", 0.5))
        interval = float(self._cfg.get("stat_interval_s", 1.0))
        acc: List[Sample] = []
        acc_since = 0.0
        while not self._stop.is_set():
            if self._paused.is_set():
                time.sleep(0.1)
                continue
            try:
                frames = self._source.read_block()
            except CaptureError as exc:
                self._ctx.logger.error(f"采集中断: {exc}", session_id=self._ctx.session_id)
                self._publish("audio.device_error", {"reason": str(exc)})
                self._publish("module.error", {"module_id": self.module_id,
                                               "code": "MODULE_AUDIO_DEVICE"})
                self._state = ModuleRuntimeState.ERROR
                return
            if frames is None:
                time.sleep(0.02)
                continue

            s = make_sample(self._t, frames)
            self._t += window
            self._last_db = s.display(self._offset())
            self._publish("audio.volume", {"db": round(self._last_db, 1),
                                           "dbfs": round(s.dbfs, 1),
                                           "tier": self._last_tier,
                                           "mode": self._mode})

            acc.append(s)
            if (self._t - acc_since) >= interval:
                self._write_record(acc)
                acc, acc_since = [], self._t

            for d in self._eval.feed(s):
                self._on_decision(d)
            if self._last_tier:
                pass
            rem = self._reminder.feed(s, self._offset()) if self._reminder else None
            if rem:
                self._publish("audio.reminder", {"db": round(rem.value_db, 1),
                                                 "target_db": self._cfg.get("read_target_db")})
                self._insert_event("low_volume", rem.at, rem.at, 0.0,
                                   rem.value_db, rem.value_db)
            self._track_reading(s)

    def _write_record(self, acc: List[Sample]) -> None:
        if not acc or not self._ctx:
            return
        mean_dbfs = sum(a.dbfs for a in acc) / len(acc)
        peak = max(a.peak for a in acc)
        rms = sum(a.rms for a in acc) / len(acc)
        ok = self._writer.submit_record(self._ctx.session_id, iso_utc(), round(mean_dbfs, 2),
                                        round(rms, 6), round(peak, 6))
        if ok:
            self._records += 1
        else:
            self._drops += 1
            self._publish("audio.quality_drop", {"dropped": self._drops})

    def _on_decision(self, d) -> None:
        self._last_tier = d.tier if d.kind == "start" else ""
        if d.kind == "start":
            self._open_wall[d.tier] = iso_utc()
            self._publish("audio.event_started", {"tier": d.tier, "label": d.label,
                                                  "db": round(d.value_db, 1)})
        else:
            ev = next((e for e in reversed(self._eval.events)
                       if e.tier == d.tier and e.end is not None), None)
            start_wall = self._open_wall.pop(d.tier, iso_utc())
            self._publish("audio.event_ended",
                          {"tier": d.tier, "label": d.label,
                           "duration_s": round(ev.duration_s, 1) if ev else None,
                           "max_db": round(ev.max_db, 1) if ev else None})
            if ev:
                self._insert_event(d.tier, start_wall, iso_utc(), ev.duration_s,
                                   ev.max_db, ev.mean_db)

    def _track_reading(self, s: Sample) -> None:
        if self._mode != "reading":
            return
        target = float(self._cfg.get("read_target_db", 80.0))
        db = s.display(self._offset())
        if db >= target and not self._read_ok:
            self._read_ok, self._read_ok_since = True, s.t
            self._open_wall["read_ok"] = iso_utc()
        elif db < target - float(self._cfg.get("hysteresis_db", 3.0)) and self._read_ok:
            dur = s.t - self._read_ok_since
            if dur >= float(self._cfg.get("min_duration_s", 3.0)):
                self._publish("audio.read_ok", {"duration_s": round(dur, 1)})
                self._insert_event("read_ok", self._open_wall.pop("read_ok", iso_utc()),
                                   iso_utc(), dur, db, db)
            self._read_ok = False

    def _insert_event(self, tier: str, start_at: str, end_at: str, duration_s: float,
                      max_db: float, mean_db: float) -> None:
        if not self._writer or not self._ctx:
            return
        snap = json.dumps({k: self._cfg.get(k) for k in
                           ("spl_offset_db", "quiet_max_db", "tolerance_max_db",
                            "whisper_max_db", "talk_max_db", "read_target_db",
                            "hysteresis_db", "min_duration_s")}, ensure_ascii=False)
        if self._writer.submit_event(self._ctx.session_id, tier, start_at, end_at,
                                     round(duration_s, 2), round(max_db, 2),
                                     round(mean_db, 2), snap):
            self._events += 1

    def _publish(self, etype: str, payload: dict) -> None:
        if self._ctx:
            self._ctx.bus.publish(Event.make(etype, self.module_id, payload,
                                             session_id=self._ctx.session_id))

    def pause(self, reason: str = "") -> ModuleStatus:
        self._paused.set()
        if self._source:
            self._source.close()          # 释放设备，让录音软件可复用（规范 §2.2）
        self._state = ModuleRuntimeState.PAUSED
        return self.get_status()

    def resume(self) -> ModuleStatus:
        try:
            self._open_source()
        except CaptureError:
            return self.get_status()
        self._paused.clear()
        self._state = ModuleRuntimeState.RUNNING   # 复用同一 session，不清计数
        return self.get_status()

    def stop(self, reason: str = "user") -> ModuleStatus:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
        if self._source:
            self._source.close()
        if self._eval:
            for d in self._eval.close(self._t):
                start_wall = self._open_wall.pop(d.tier, iso_utc())
                ev = next((e for e in reversed(self._eval.events)
                           if e.tier == d.tier and e.end is not None), None)
                if ev:
                    self._insert_event(d.tier, start_wall, iso_utc(), ev.duration_s,
                                       ev.max_db, ev.mean_db)
        if self._writer:
            self._writer.stop()
        self._state = ModuleRuntimeState.STOPPED
        if self._ctx:
            self._ctx.logger.info(f"音频监测结束 records={self._records} events={self._events}",
                                  session_id=self._ctx.session_id)
        return self.get_status()

    def dispose(self) -> None:
        self._stop.set()
        if self._source:
            self._source.close()

    def get_status(self) -> ModuleStatus:
        return ModuleStatus(
            self.module_id, self._state,
            self._ctx.session_id if self._ctx else None,
            message=f"mode={self._mode}",
            metrics={"db": round(self._last_db, 1), "tier": self._last_tier,
                     "records": self._records, "events": self._events,
                     "drops": self._drops, "mode": self._mode,
                     "source": self._source.description if self._source else ""})
