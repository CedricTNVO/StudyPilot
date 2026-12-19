"""异常/悬挂会话恢复对话框（技术规范 §5.2 / §8.2）。

启动时检测未正常结束的 session，让用户选择：恢复(复用同一 session)/结束/标记异常。
不自动改写数据。
"""
from __future__ import annotations

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTableWidget,
                               QTableWidgetItem, QPushButton, QLabel, QHeaderView,
                               QMessageBox)

from ui.labels import fmt_time, session_state_zh


class RecoveryDialog(QDialog):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self.setWindowTitle("检测到未正常结束的任务")
        self.resize(860, 340)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "以下会话在异常退出前仍处于活动状态。请选择处理方式：\n"
            "· 恢复：复用同一 session 继续采集　· 结束：正常收尾并出报告　· 标记异常：保留记录但不恢复"))

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["类型 / 名称", "状态", "创建时间", "操作"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):          # 状态/时间/操作按内容自适应，避免被截断成 "2026-12-18T…"
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        for s in app.pending_recovery():
            r = self.table.rowCount()
            self.table.insertRow(r)
            name_item = QTableWidgetItem(f"{s.type} / {s.name}")
            name_item.setData(0x0100, s.id)               # Qt.UserRole 存 session_id
            self.table.setItem(r, 0, name_item)
            self.table.setItem(r, 1, QTableWidgetItem(session_state_zh(s.status)))
            self.table.setItem(r, 2, QTableWidgetItem(fmt_time(s.created_at)))
            self.table.setCellWidget(r, 3, self._row_actions(s))
        lay.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        later = QPushButton("稍后处理")
        later.clicked.connect(self.reject)
        bottom.addWidget(later)
        lay.addLayout(bottom)

    def _row_actions(self, session):
        w = QHBoxLayout()
        b_resume = QPushButton("恢复")
        b_end = QPushButton("结束")
        b_mark = QPushButton("标记异常")
        for b in (b_resume, b_end, b_mark):
            b.setMinimumWidth(72)      # 原先被挤成小圆点，文字看不见
            b.clicked.connect(lambda _=False, act=b.text(): self._act(session.id, act))
            w.addWidget(b)
        from PySide6.QtWidgets import QWidget
        holder = QWidget()
        holder.setLayout(w)
        return holder

    def _act(self, sid, action_zh) -> None:
        action = {"恢复": "resume", "结束": "end", "标记异常": "abort"}.get(action_zh)
        if not action:
            return
        try:
            self._app.resolve_recovery(sid, action)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "处理失败", str(exc))
            return
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it is not None and it.data(0x0100) == sid:
                self.table.removeRow(r)
                break
        self._refresh()

    def _refresh(self) -> None:
        if not self._app.pending_recovery():
            QMessageBox.information(self, "完成", "所有会话均已处理。")
            self.accept()
