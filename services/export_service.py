"""导出服务（技术规范 §7.3）。核心结构化数据导出为 CSV（utf-8-sig，Excel 友好）。

仅导出核心表数据；图表 PNG 属阶段二音频可视化范畴，此处不做。
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional


class ExportService:
    def __init__(self, repo, data_dir: str | Path):
        self._repo = repo
        self.data_dir = Path(data_dir)

    def _exports_dir(self) -> Path:
        d = self.data_dir / "Exports"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def _stamp() -> str:
        return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    def _write(self, name: str, rows: Iterable) -> Path:
        rows = [row_to_dict(r) for r in rows]
        path = self._exports_dir() / f"{name}_{self._stamp()}.csv"
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            if not rows:
                f.write("# 无数据\n")
                return path
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            for r in rows:
                writer.writerow({k: (v if v is not None else "") for k, v in r.items()})
        return path

    def export_sessions(self, date: Optional[str] = None) -> Path:
        rows = self._repo.sessions.list_by_date(date) if date else self._repo.sessions.list_all()
        return self._write("sessions", [s.to_row() for s in rows])

    def export_state_events(self, session_id: str) -> Path:
        return self._write(f"state_events_{session_id[:8]}", self._repo.state_events.list(session_id))

    def export_error_reports(self) -> Path:
        return self._write("error_reports", self._repo.error_reports.list())


def row_to_dict(r) -> dict:
    """兼容 sqlite3.Row 与 dict。"""
    if isinstance(r, dict):
        return r
    return dict(zip(r.keys(), tuple(r)))
