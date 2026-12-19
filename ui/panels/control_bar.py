"""全局控制条面板（技术规范 §11.2）。常驻可见，只调用 IApplication 门面方法。"""
from __future__ import annotations

from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel, QPushButton

from ui.labels import session_state_zh


class ControlBar(QWidget):
    def __init__(self, app, on_start):
        super().__init__()
        self._app = app
        self.badge = QLabel("状态: 未开始")
        self.badge.setStyleSheet("font-weight:bold; padding:4px 8px;")
        self.btn_start = QPushButton("启动")
        self.btn_pause = QPushButton("暂停")
        self.btn_resume = QPushButton("恢复")
        self.btn_stop = QPushButton("停止")

        self.btn_start.clicked.connect(lambda: on_start())
        self.btn_pause.clicked.connect(app.pause)
        self.btn_resume.clicked.connect(app.resume)
        self.btn_stop.clicked.connect(app.stop)

        bar = QHBoxLayout(self)
        bar.setContentsMargins(8, 8, 8, 8)
        for w in (self.badge, self.btn_start, self.btn_pause,
                  self.btn_resume, self.btn_stop):
            bar.addWidget(w)
        bar.addStretch(1)

        # 事件驱动状态刷新（不轮询、不持有业务对象）
        app.bus.subscribe("session.state_changed", self._on_state, mode="ui", owner="ui")
        app.bus.subscribe("session.paused", lambda e: self.set_state("PAUSED"),
                          mode="ui", owner="ui")
        app.bus.subscribe("session.resumed", lambda e: self.set_state("RUNNING"),
                          mode="ui", owner="ui")
        app.bus.subscribe("session.stopped", lambda e: self.set_state("COMPLETED"),
                          mode="ui", owner="ui")

    def set_state(self, text) -> None:
        self.badge.setText(f"状态: {session_state_zh(text)}")

    def _on_state(self, ev) -> None:
        self.set_state(ev.payload.get("to"))
