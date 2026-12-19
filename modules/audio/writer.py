"""批量写库（阶段二规范 §3.2）。采集/分析线程绝不直接做磁盘写。"""
from __future__ import annotations

import queue
import threading
from typing import Optional


class BatchWriter:
    """收集 (session_id, sample) 与事件行，按 flush_interval 批量 executemany 落库。"""

    def __init__(self, repo, *, flush_interval: float = 1.0, max_queue: int = 5000):
        self._repo = repo
        self._interval = flush_interval
        self._q: "queue.Queue[Optional[tuple]]" = queue.Queue(maxsize=max_queue)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.written_records = 0
        self.written_events = 0
        self.dropped = 0

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="audio-writer", daemon=True)
        self._thread.start()

    def submit_record(self, session_id: str, ts: str, dbfs: float, rms: float, peak: float) -> bool:
        return self._put(("rec", session_id, ts, dbfs, rms, peak))

    def submit_event(self, session_id: str, tier: str, start_at: str, end_at: Optional[str],
                     duration_s: Optional[float], max_db: Optional[float],
                     mean_db: Optional[float], snapshot: str) -> bool:
        return self._put(("evt", session_id, tier, start_at, end_at, duration_s,
                          max_db, mean_db, snapshot))

    def _put(self, item: tuple) -> bool:
        try:
            self._q.put_nowait(item)
            return True
        except queue.Full:
            self.dropped += 1
            return False

    def _loop(self) -> None:
        recs: list = []
        evts: list = []
        while not self._stop.is_set():
            try:
                item = self._q.get(timeout=self._interval)
            except queue.Empty:
                item = None
            if item is not None:
                (recs if item[0] == "rec" else evts).append(item[1:])
            if recs or evts:
                self._flush(recs, evts)

    def _flush(self, recs: list, evts: list) -> None:
        try:
            if recs:
                self._repo.db.executemany(
                    "INSERT INTO audio_records(session_id,ts,volume,rms,peak) VALUES(?,?,?,?,?)",
                    recs)
                self.written_records += len(recs)
                recs.clear()
            if evts:
                self._repo.db.executemany(
                    "INSERT INTO audio_events(session_id,type,start_at,end_at,duration_s,"
                    "max_db,mean_db,threshold_snapshot) VALUES(?,?,?,?,?,?,?,?)", evts)
                self.written_events += len(evts)
                evts.clear()
        except Exception:  # noqa: BLE001  写库失败不得拖垮采集
            recs.clear()
            evts.clear()

    def flush_now(self) -> None:
        """会话结束前强制清空（保证数据不丢）。"""
        recs, evts = [], []
        while True:
            try:
                item = self._q.get_nowait()
            except queue.Empty:
                break
            if item is None:
                continue
            (recs if item[0] == "rec" else evts).append(item[1:])
        self._flush(recs, evts)

    def stop(self) -> None:
        self.flush_now()
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
