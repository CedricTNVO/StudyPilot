"""数据报告总览卡片。显示会话数与最近一次报告。"""
from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class ReportCard(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self._inst = app.modules._registry["report"].instance
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.summary = QLabel("会话：—")
        self.last = QLabel("最近报告：暂无")
        self.last.setWordWrap(True)
        self.last.setStyleSheet("color:#78909c;")
        lay.addWidget(self.summary)
        lay.addWidget(self.last)
        app.bus.subscribe("report.generated", self._on_generated, mode="ui", owner="card-report")
        app.bus.subscribe("session.stopped", lambda e: self.refresh(), mode="ui",
                          owner="card-report")
        self.refresh()

    def _on_generated(self, ev) -> None:
        self.last.setText(f"最近报告：{ev.payload.get('date')} "
                          f"（{ev.payload.get('sessions', 0)} 个会话）")

    def refresh(self) -> None:
        try:
            m = self._inst.compute()
            if not m:
                self.summary.setText("会话：暂无")
                return
            self.summary.setText(
                f"会话 {m.get('session_count', 0)} 个 · 有效 {m.get('valid_duration_s', 0):.0f}s")
        except Exception as exc:  # noqa: BLE001
            self.summary.setText(f"统计失败：{exc}")
