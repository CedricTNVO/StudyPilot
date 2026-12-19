"""定时运行面板。配置"到点自动打开并运行某个程序"。"""
from __future__ import annotations

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QMessageBox, QPushButton, QTimeEdit,
                               QVBoxLayout, QWidget)

from modules.launcher.plans import TARGET_SELF, weekday_zh

WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


class LauncherPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self._inst = app.modules._registry["launcher"].instance
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("到点自动打开并运行程序。可以是 StudyPilot 自己，也可以是你指定的任何程序。"))

        self.list = QListWidget()
        lay.addWidget(self.list, 1)

        # —— 名称 ——
        row_name = QHBoxLayout()
        row_name.addWidget(QLabel("名称："))
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如：早上打开听写软件")
        row_name.addWidget(self.name, 1)
        lay.addLayout(row_name)

        # —— 星期：可勾选按钮 ——
        gb_w = QGroupBox("星期")
        vw = QVBoxLayout(gb_w)
        row_w = QHBoxLayout()
        self._day_btns: list = []
        for i, label in enumerate(WEEKDAY_NAMES):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(True)
            b.setFixedWidth(52)
            self._day_btns.append(b)
            row_w.addWidget(b)
        row_w.addStretch(1)
        b_all = QPushButton("每天")
        b_all.setFixedWidth(60)
        b_all.clicked.connect(self._select_all_days)
        row_w.addWidget(b_all)
        b_work = QPushButton("工作日")
        b_work.setFixedWidth(68)
        b_work.clicked.connect(self._select_workdays)
        row_w.addWidget(b_work)
        vw.addLayout(row_w)
        lay.addWidget(gb_w)

        # —— 时间：下拉/滚轮时间选择器 ——
        gb_t = QGroupBox("时间")
        vt = QHBoxLayout(gb_t)
        vt.addWidget(QLabel("开始："))
        self.start = QTimeEdit(QTime(8, 0))
        self.start.setDisplayFormat("HH:mm")
        self.start.setFixedWidth(110)
        vt.addWidget(self.start)
        vt.addSpacing(16)
        self.has_end = QCheckBox("结束时间")
        self.has_end.setChecked(False)
        self.has_end.toggled.connect(lambda on: self.end.setEnabled(on))
        vt.addWidget(self.has_end)
        self.end = QTimeEdit(QTime(9, 0))
        self.end.setDisplayFormat("HH:mm")
        self.end.setFixedWidth(110)
        self.end.setEnabled(False)
        vt.addWidget(self.end)
        vt.addStretch(1)
        lay.addWidget(gb_t)

        # —— 目标程序 ——
        tgt = QHBoxLayout()
        tgt.addWidget(QLabel("要运行的内容："))
        self.kind = QComboBox()
        self.kind.addItem("StudyPilot 自身", TARGET_SELF)
        for m in app.list_modules():
            self.kind.addItem(f"功能：{m['title']}", f"module:{m['module_id']}")
        self.kind.addItem("指定的程序…", "path")
        self.kind.currentIndexChanged.connect(self._on_kind)
        tgt.addWidget(self.kind, 1)
        self.target = QLineEdit()
        self.target.setPlaceholderText("点右边「选择程序…」挑一个 .exe")
        self.target.setEnabled(False)
        b_browse = QPushButton("选择程序…")
        b_browse.clicked.connect(self._browse)
        tgt.addWidget(self.target, 1)
        tgt.addWidget(b_browse)
        lay.addLayout(tgt)

        self.kill = QCheckBox("到结束时间自动关闭该程序")
        lay.addWidget(self.kill)

        bar = QHBoxLayout()
        b_add = QPushButton("添加")
        b_add.clicked.connect(self.add)
        b_del = QPushButton("删除")
        b_del.clicked.connect(self.delete)
        b_toggle = QPushButton("启用/停用")
        b_toggle.clicked.connect(self.toggle)
        b_run = QPushButton("立即运行一次")
        b_run.clicked.connect(self.run_now)
        b_refresh = QPushButton("刷新")
        b_refresh.clicked.connect(self.refresh)
        for b in (b_add, b_del, b_toggle, b_run, b_refresh):
            bar.addWidget(b)
        lay.addLayout(bar)

        self.hint = QLabel("")
        self.hint.setStyleSheet("color:#78909c;")
        lay.addWidget(self.hint)

        self._rows: list = []
        self.list.currentRowChanged.connect(self._select)
        self.refresh()

    # ---------------- 星期选择 ----------------
    def _select_all_days(self) -> None:
        for b in self._day_btns:
            b.setChecked(True)

    def _select_workdays(self) -> None:
        for i, b in enumerate(self._day_btns):
            b.setChecked(i < 5)

    def _weekdays_value(self) -> str:
        picked = [str(i) for i, b in enumerate(self._day_btns) if b.isChecked()]
        if not picked:
            return ""
        if len(picked) == 7:
            return "*"
        return ",".join(picked)

    def _set_weekdays_value(self, value: str) -> None:
        v = (value or "*").strip()
        if v == "*":
            self._select_all_days()
            return
        picked = {x.strip() for x in v.split(",") if x.strip().isdigit()}
        for i, b in enumerate(self._day_btns):
            b.setChecked(str(i) in picked)

    # ---------------- 其它 ----------------
    def _on_kind(self, _idx: int):
        """选了"指定的程序…"才允许填路径。"""
        is_path = self.kind.currentData() == "path"
        self.target.setEnabled(is_path)
        if not is_path:
            self.target.clear()

    def _target_value(self) -> str:
        data = self.kind.currentData()
        if data == "path":
            return self.target.text().strip()
        return str(data)

    def _browse(self):
        f, _ = QFileDialog.getOpenFileName(self, "选择要运行的程序", "",
                                           "可执行文件 (*.exe);;所有文件 (*)")
        if f:
            self.kind.setCurrentIndex(self.kind.count() - 1)   # 切到"指定的程序…"
            self.target.setText(f)

    def refresh(self):
        self.list.clear()
        self._rows = self._inst.list_tasks()
        for r in self._rows:
            if r["target"] == TARGET_SELF:
                tgt = "StudyPilot 自身"
            elif str(r["target"]).startswith("module:"):
                mid = str(r["target"])[len("module:"):]
                tgt = "功能：" + next((m["title"] for m in self._app.list_modules()
                                     if m["module_id"] == mid), mid)
            else:
                tgt = r["target"]
            flag = "启用" if r["enabled"] else "停用"
            self.list.addItem(
                f"#{r['id']} {r['name']}｜{weekday_zh(r['weekdays'])} "
                f"{r['start_time']}-{r['end_time'] or '不限'}｜{tgt}（{flag}）")
        self.hint.setText(f"共 {len(self._rows)} 条定时任务")

    def _select(self, row: int):
        self._cur = self._rows[row] if 0 <= row < len(self._rows) else None

    def _cur_row(self):
        row = self.list.currentRow()
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def add(self):
        weekdays = self._weekdays_value()
        if not weekdays:
            QMessageBox.warning(self, "填得不对", "请至少勾选一天。")
            return
        try:
            data = {"name": self.name.text().strip(),
                    "weekdays": weekdays,
                    "start_time": self.start.time().toString("HH:mm"),
                    "end_time": self.end.time().toString("HH:mm") if self.has_end.isChecked() else "",
                    "target": self._target_value() or TARGET_SELF,
                    "kill_at_end": self.kill.isChecked(), "enabled": 1, "args": ""}
            self._inst.add_task(data)
            self.refresh()
        except ValueError as exc:
            QMessageBox.warning(self, "填得不对", str(exc))

    def delete(self):
        r = self._cur_row()
        if not r:
            return
        self._inst.delete_task(int(r["id"]))
        self.refresh()

    def toggle(self):
        r = self._cur_row()
        if not r:
            return
        self._inst.toggle_task(int(r["id"]), not bool(r["enabled"]))
        self.refresh()

    def run_now(self):
        r = self._cur_row()
        if not r:
            return
        ok, detail = self._inst.run_now(int(r["id"]))
        QMessageBox.information(self, "运行结果", "已启动。" if ok else f"启动失败：{detail}")
