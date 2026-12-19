"""日志面板（技术规范 §11.2）。展示 system_logs（WARNING+ 镜像）并随错误事件刷新。"""
from __future__ import annotations

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QPlainTextEdit, QLabel)


class LogPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(QLabel("系统日志 / 错误"))
        btn = QPushButton("刷新")
        btn.clicked.connect(self.refresh)
        head.addStretch(1)
        head.addWidget(btn)
        lay.addLayout(head)

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        lay.addWidget(self.view, 1)

        app.bus.subscribe("error.created", self._on_error, mode="ui", owner="ui")
        self.refresh()

    def refresh(self) -> None:
        try:
            rows = self._app.repo.system_logs.tail(300)
            lines = [f"{r['timestamp']} [{r['level']}] {r['module']}: {r['message']}"
                     for r in reversed(list(rows))]
            self.view.setPlainText("\n".join(lines) or "（暂无高价值日志）")
        except Exception as exc:  # noqa: BLE001 日志面板读库失败不能拖垮整个窗口
            self.view.setPlainText(f"（日志读取失败：{exc}）")

    def _on_error(self, ev) -> None:
        # 本处理器绝不能抛异常：错误上报会再次触发它，一旦这里抛异常就形成
        # “报错 → 写日志 → 再报错”的死循环（曾导致日志刷屏与闪退）。
        try:
            p = ev.payload
            self.view.appendPlainText(f"[{ev.timestamp[:19]}] [ERROR] "
                                      f"module={p.get('module')} code={p.get('code')}")
            bar = self.view.verticalScrollBar()   # QPlainTextEdit 没有 scrollToBottom()
            bar.setValue(bar.maximum())
        except Exception:  # noqa: BLE001
            pass
