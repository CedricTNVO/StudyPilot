"""任务调度面板：按计划自动启动/结束学习任务 + 模块定时开关。

清单声明、框架动态加载；CRUD 走模块自身的通用 SQL。
"""
from __future__ import annotations

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QMessageBox, QPushButton, QTimeEdit,
                               QVBoxLayout, QWidget)

from modules.scheduler.plans import weekday_zh

WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

# 任务类型：界面显示中文，底层存英文标识
TASK_TYPES = [("早读", "morning_read"), ("晚诵", "evening_recite"),
              ("自习", "self_study"), ("自定义", "custom")]
TASK_TYPE_ZH = {value: label for label, value in TASK_TYPES}


class _DayPicker(QWidget):
    """星期选择：7 个可勾选按钮 + 快捷按钮。"""

    def __init__(self):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.btns: list = []
        for label in WEEKDAY_NAMES:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(True)
            b.setFixedWidth(50)
            self.btns.append(b)
            lay.addWidget(b)
        lay.addStretch(1)
        b_all = QPushButton("每天")
        b_all.setFixedWidth(58)
        b_all.clicked.connect(self.select_all)
        lay.addWidget(b_all)
        b_work = QPushButton("工作日")
        b_work.setFixedWidth(66)
        b_work.clicked.connect(self.select_workdays)
        lay.addWidget(b_work)

    def select_all(self) -> None:
        for b in self.btns:
            b.setChecked(True)

    def select_workdays(self) -> None:
        for i, b in enumerate(self.btns):
            b.setChecked(i < 5)

    def value(self) -> str:
        picked = [str(i) for i, b in enumerate(self.btns) if b.isChecked()]
        if not picked:
            return ""
        return "*" if len(picked) == 7 else ",".join(picked)


class SchedulerPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self._inst = app.modules._registry["scheduler"].instance
        lay = QVBoxLayout(self)

        lay.addWidget(QLabel("按计划自动开始和结束学习任务（软件需要保持运行；关窗口会缩到托盘继续跑）。"))

        # ============ 学习任务计划 ============
        gb1 = QGroupBox("学习任务计划")
        v1 = QVBoxLayout(gb1)
        self.list = QListWidget()
        self.list.setMaximumHeight(130)
        v1.addWidget(self.list)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("名称："))
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如：早读")
        r1.addWidget(self.name, 1)
        r1.addWidget(QLabel("类型："))
        self.type = QComboBox()
        for label, value in TASK_TYPES:
            self.type.addItem(label, value)
        r1.addWidget(self.type)
        v1.addLayout(r1)

        v1.addWidget(QLabel("星期："))
        self.days = _DayPicker()
        v1.addWidget(self.days)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("开始："))
        self.start = QTimeEdit(QTime(8, 0))
        self.start.setDisplayFormat("HH:mm")
        self.start.setFixedWidth(110)
        r2.addWidget(self.start)
        r2.addSpacing(12)
        self.has_end = QCheckBox("结束时间")
        self.has_end.setChecked(True)
        self.has_end.toggled.connect(lambda on: self.end.setEnabled(on))
        r2.addWidget(self.has_end)
        self.end = QTimeEdit(QTime(8, 30))
        self.end.setDisplayFormat("HH:mm")
        self.end.setFixedWidth(110)
        r2.addWidget(self.end)
        r2.addStretch(1)
        v1.addLayout(r2)

        r3 = QHBoxLayout()
        b_add = QPushButton("添加计划")
        b_add.clicked.connect(self.add)
        b_del = QPushButton("删除计划")
        b_del.clicked.connect(self.delete)
        b_toggle = QPushButton("启用/停用")
        b_toggle.clicked.connect(self.toggle)
        b_refresh = QPushButton("刷新")
        b_refresh.clicked.connect(self.refresh)
        for b in (b_add, b_del, b_toggle, b_refresh):
            r3.addWidget(b)
        r3.addStretch(1)
        v1.addLayout(r3)
        self.hint = QLabel("")
        self.hint.setStyleSheet("color:#78909c;")
        v1.addWidget(self.hint)
        lay.addWidget(gb1)

        # ============ 模块定时开关 ============
        gb = QGroupBox("模块定时开关：到点自动开启 / 关闭某个功能")
        gv = QVBoxLayout(gb)
        gv.addWidget(QLabel("例如：晚自习 19:00 自动开启音频监测，21:00 自动关闭。"))

        self.tlist = QListWidget()
        self.tlist.setMaximumHeight(110)
        gv.addWidget(self.tlist)

        t1 = QHBoxLayout()
        t1.addWidget(QLabel("功能："))
        self.tmodule = QComboBox()
        for m in app.list_modules():
            self.tmodule.addItem(m["title"], m["module_id"])
        t1.addWidget(self.tmodule, 1)
        self.tname = QLineEdit()
        self.tname.setPlaceholderText("名称（可空）")
        t1.addWidget(self.tname, 1)
        gv.addLayout(t1)

        gv.addWidget(QLabel("星期："))
        self.tdays = _DayPicker()
        gv.addWidget(self.tdays)

        t3 = QHBoxLayout()
        t3.addWidget(QLabel("开启："))
        self.tstart = QTimeEdit(QTime(19, 0))
        self.tstart.setDisplayFormat("HH:mm")
        self.tstart.setFixedWidth(110)
        t3.addWidget(self.tstart)
        t3.addSpacing(12)
        self.thas_end = QCheckBox("关闭时间")
        self.thas_end.setChecked(True)
        self.thas_end.toggled.connect(lambda on: self.tend.setEnabled(on))
        t3.addWidget(self.thas_end)
        self.tend = QTimeEdit(QTime(21, 0))
        self.tend.setDisplayFormat("HH:mm")
        self.tend.setFixedWidth(110)
        t3.addWidget(self.tend)
        t3.addStretch(1)
        gv.addLayout(t3)

        t4 = QHBoxLayout()
        b_tadd = QPushButton("添加定时")
        b_tadd.clicked.connect(self.add_timer)
        b_tdel = QPushButton("删除定时")
        b_tdel.clicked.connect(self.delete_timer)
        b_ttoggle = QPushButton("启用/停用")
        b_ttoggle.clicked.connect(self.toggle_timer)
        for b in (b_tadd, b_tdel, b_ttoggle):
            t4.addWidget(b)
        t4.addStretch(1)
        gv.addLayout(t4)
        lay.addWidget(gb)
        lay.addStretch(1)

        self._current: dict = {}
        self._tcurrent: dict = {}
        self._rows: list = []
        self._trows: list = []
        self.list.currentRowChanged.connect(self._select)
        self.tlist.currentRowChanged.connect(self._tselect)
        self.refresh()

    # ---------------- 学习任务计划 ----------------
    def refresh(self):
        self.list.clear()
        self._rows = self._inst.list_schedules()
        for r in self._rows:
            flag = "启用" if r["enabled"] else "停用"
            tzh = TASK_TYPE_ZH.get(r["task_type"], r["task_type"])
            self.list.addItem(
                f"{r['name']}（{tzh}）｜{weekday_zh(r['weekdays'])} "
                f"{r['start_time']}-{r['end_time'] or '不自动结束'}｜{flag}")
        self.hint.setText(f"共 {len(self._rows)} 条计划")

        self.tlist.clear()
        self._trows = self._inst.list_timers()
        titles = {m["module_id"]: m["title"] for m in self._app.list_modules()}
        for r in self._trows:
            flag = "启用" if r["enabled"] else "停用"
            tail = f"，{r['end_time']} 关闭" if r["end_time"] else "（不自动关）"
            self.tlist.addItem(
                f"{titles.get(r['module_id'], r['module_id'])}｜"
                f"{weekday_zh(r['weekdays'])} {r['start_time']} 开启{tail}｜{flag}")

    def _select(self, row: int):
        self._current = self._rows[row] if 0 <= row < len(self._rows) else {}

    def add(self):
        weekdays = self.days.value()
        if not weekdays:
            QMessageBox.warning(self, "填得不对", "请至少勾选一天。")
            return
        try:
            data = {"name": self.name.text().strip() or "计划",
                    "task_type": self.type.currentData(),
                    "weekdays": weekdays,
                    "start_time": self.start.time().toString("HH:mm"),
                    "end_time": self.end.time().toString("HH:mm") if self.has_end.isChecked() else "",
                    "enabled": 1, "config": {}}
            self._inst.add_schedule(data)
            self.refresh()
        except ValueError as exc:
            QMessageBox.warning(self, "计划无效", str(exc))

    def delete(self):
        sid = self._current.get("id")
        if not sid:
            return
        self._inst.delete_schedule(int(sid))
        self.refresh()

    def toggle(self):
        sid = self._current.get("id")
        if not sid:
            return
        self._inst.toggle_schedule(int(sid), not bool(self._current.get("enabled")))
        self.refresh()

    # ---------------- 模块定时开关 ----------------
    def _tselect(self, row: int):
        self._tcurrent = self._trows[row] if 0 <= row < len(self._trows) else {}

    def add_timer(self):
        weekdays = self.tdays.value()
        if not weekdays:
            QMessageBox.warning(self, "填得不对", "请至少勾选一天。")
            return
        title = self.tmodule.currentText()
        try:
            self._inst.add_timer({
                "name": self.tname.text().strip() or title,
                "module_id": self.tmodule.currentData(),
                "weekdays": weekdays,
                "start_time": self.tstart.time().toString("HH:mm"),
                "end_time": self.tend.time().toString("HH:mm") if self.thas_end.isChecked() else "",
            })
            self.refresh()
        except ValueError as exc:
            QMessageBox.warning(self, "填得不对", str(exc))

    def delete_timer(self):
        tid = self._tcurrent.get("id")
        if not tid:
            return
        self._inst.delete_timer(int(tid))
        self.refresh()

    def toggle_timer(self):
        tid = self._tcurrent.get("id")
        if not tid:
            return
        self._inst.toggle_timer(int(tid), not bool(self._tcurrent.get("enabled")))
        self.refresh()
