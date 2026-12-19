"""设置面板：按模块分类的参数与开关 + 存储/备份。

布局（用户反馈"设置要更详细、按模块分类"）：
- 左侧：系统（存储/备份）+ 每个模块一个条目（模块名 + 启用勾选）
- 右侧：选中模块的详细参数，按"基础/阈值/高级"等语义分组，附中文说明
参数编辑器仍是**通用**的：按清单 config_defaults 渲染，不绑定任何具体模块，
新增模块自动获得可调参数（保持一期 §12 无侵入不变量）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt

from ui.labels import module_state_zh
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QScrollArea, QSlider, QSplitter,
                               QVBoxLayout, QWidget)


def _slider_range(key: str):
    """分贝类阈值用拖动滑块。返回 (最小, 最大)；不是分贝类返回 None。

    规则只看参数名，不绑定具体模块：名字里带 _db 的数值参数即视为分贝阈值。
    """
    if key == "spl_offset_db":
        return 40, 140          # 校准偏移量，取值范围与其它阈值不同
    if key.endswith("_db") or "_db_" in key:
        return 0, 120
    return None


# 参数分组：按 key 前缀/语义归类，让右侧不再是一长串平铺项。
# 未命中的参数归入"其他"，因此新模块/新参数无需改这里也能正常显示。
_GROUP_RULES = [
    ("采集与设备", ("device", "sample_rate", "window_s", "stat_interval_s", "recursive",
                "library_dir", "formats", "poll_interval_s", "simulate")),
    ("阈值与档位", ("quiet_max_db", "tolerance_max_db", "whisper_max_db", "talk_max_db",
                "read_target_db", "hysteresis_db", "min_duration_s", "spl_offset_db",
                "still_diff", "resume_diff", "still_min_duration_s")),
    ("提醒与通知", ("low_remind_enabled", "low_remind_min_duration_s",
                "low_remind_interval_s", "low_remind_max_per_event")),
    ("隐私与保留", ("consent_granted", "save_snapshots", "retention_days", "record_playback",
                "export_dir_name")),
    ("调度与自动化", ("auto_start", "auto_stop", "start_tolerance_min", "stop_tolerance_min",
                 "include_rules", "rules_version")),
    ("外观与其他", ("volume", "tick_ms", "simulate_every_n", "fail_after")),
]


def _group_of(key: str) -> str:
    for name, keys in _GROUP_RULES:
        if key in keys:
            return name
    return "其他"


class SettingsPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        root = QVBoxLayout(self)

        split = QSplitter(Qt.Orientation.Horizontal)

        # —— 左：模块/系统列表 ——
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(QLabel("设置项"))
        self.module_list = QListWidget()
        self._populate_modules()
        self.module_list.currentRowChanged.connect(self._on_select)
        lv.addWidget(self.module_list, 1)
        split.addWidget(left)

        # —— 右：详情（可滚动）——
        self.detail = QScrollArea()
        self.detail.setWidgetResizable(True)
        self._detail_body = QWidget()
        self._detail_layout = QVBoxLayout(self._detail_body)   # 唯一布局，全程复用
        self.detail.setWidget(self._detail_body)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        root.addWidget(split, 1)

        self._editors: dict = {}
        self._current = None
        if self.module_list.count():
            self.module_list.setCurrentRow(0)

    # ---------------- 左侧列表 ----------------
    def _populate_modules(self) -> None:
        self.module_list.blockSignals(True)
        self.module_list.clear()
        # 第一项：系统（存储/备份）
        sys_item = QListWidgetItem("系统 · 存储与备份")
        sys_item.setData(Qt.ItemDataRole.UserRole, "__system__")
        self.module_list.addItem(sys_item)
        for m in self._app.list_modules():
            item = QListWidgetItem(f"{m['title']}")
            item.setData(Qt.ItemDataRole.UserRole, m["module_id"])
            item.setCheckState(Qt.CheckState.Checked if m["enabled"] else Qt.CheckState.Unchecked)
            item.setToolTip(f"{m['module_id']} · {m['state']}（勾选=启用；隐藏≠卸载，不删历史数据）")
            self.module_list.addItem(item)
        self.module_list.blockSignals(False)
        self.module_list.itemChanged.connect(self._on_toggle)

    def _on_toggle(self, item: QListWidgetItem) -> None:
        mid = item.data(Qt.ItemDataRole.UserRole)
        if not mid or mid == "__system__":
            return
        if item.checkState() == Qt.CheckState.Checked:
            self._app.enable(mid)
        else:
            self._app.disable(mid)
        # 启用可能因 validate 失败被拒（模块会发状态事件），这里同步真实状态
        state = next((m for m in self._app.list_modules() if m["module_id"] == mid), None)
        if state:
            self.module_list.blockSignals(True)
            item.setCheckState(Qt.CheckState.Checked if state["enabled"]
                               else Qt.CheckState.Unchecked)
            self.module_list.blockSignals(False)
            item.setToolTip(f"{mid} · {state['state']}")

    def _on_select(self, _row: int) -> None:
        item = self.module_list.currentItem()
        if item is None:
            return
        mid = item.data(Qt.ItemDataRole.UserRole)
        self._current = mid
        if mid == "__system__":
            self._build_system()
        else:
            self._build_module(mid)

    # ---------------- 右侧详情 ----------------
    def _reset_detail(self) -> QVBoxLayout:
        """清空并返回详情区布局。

        必须复用 __init__ 里建好的那个布局：Qt 一个 QWidget 只能有一个布局，
        每次 new QVBoxLayout(body) 会让后续控件挂到"孤儿布局"上、永不显示
        （曾导致"点系统能看到、点其他模块一片空白"）。
        """
        lay = self._detail_layout
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._editors = {}
        return lay

    def _build_system(self) -> None:
        app = self._app
        lay = self._reset_detail()
        title = QLabel("系统 · 存储与备份")
        title.setStyleSheet("font-size:15px;font-weight:bold;")
        lay.addWidget(title)

        gb = QGroupBox("数据目录")
        v = QVBoxLayout(gb)
        row = QHBoxLayout()
        self.dir_edit = QLineEdit(str(app.get_data_dir()))
        self.dir_edit.setReadOnly(True)
        row.addWidget(self.dir_edit, 1)
        btn_move = QPushButton("迁移数据目录…")
        btn_move.clicked.connect(self._choose_dir)
        row.addWidget(btn_move)
        v.addLayout(row)
        v.addWidget(QLabel("数据不写死在程序目录；迁移时会校验完整性并记住新位置。"))
        lay.addWidget(gb)

        gb2 = QGroupBox("备份与恢复")
        v2 = QVBoxLayout(gb2)
        row2 = QHBoxLayout()
        b_backup = QPushButton("立即备份")
        b_backup.clicked.connect(self._backup)
        b_restore = QPushButton("从备份恢复…")
        b_restore.clicked.connect(self._restore)
        row2.addWidget(b_backup)
        row2.addWidget(b_restore)
        row2.addStretch(1)
        v2.addLayout(row2)
        v2.addWidget(QLabel("恢复前会自动备份当前数据。"))
        lay.addWidget(gb2)

        gb3 = QGroupBox("后台常驻")
        v3 = QVBoxLayout(gb3)
        self.chk_tray = QCheckBox("关闭窗口时缩到托盘继续后台运行（推荐）")
        try:
            self.chk_tray.setChecked(bool(app.config.get("app.minimize_to_tray", True)))
        except Exception:  # noqa: BLE001
            self.chk_tray.setChecked(True)
        self.chk_tray.toggled.connect(self._on_tray_toggle)
        v3.addWidget(self.chk_tray)
        v3.addWidget(QLabel("关闭后监测与定时任务不会中断。右键托盘图标 →「退出 StudyPilot」才会真正关闭。"))
        self.chk_autostart = QCheckBox("开机时自动启动 StudyPilot")
        try:
            from services import autostart
            self.chk_autostart.setChecked(bool(autostart.is_enabled()))
            self.chk_autostart.setEnabled(autostart.is_supported())
            if not autostart.is_supported():
                self.chk_autostart.setToolTip("仅 Windows 支持")
        except Exception:  # noqa: BLE001
            self.chk_autostart.setChecked(False)
        self.chk_autostart.toggled.connect(self._on_autostart_toggle)
        v3.addWidget(self.chk_autostart)
        v3.addWidget(QLabel("开机后自动在后台运行，定时运行和模块定时开关才会真正生效（电脑关机期间不会触发）。"))
        lay.addWidget(gb3)
        lay.addStretch(1)

    def _on_autostart_toggle(self, checked: bool) -> None:
        try:
            from services import autostart
            ok, detail = autostart.enable() if checked else autostart.disable()
            if not ok:
                QMessageBox.warning(self, "设置失败", detail)
                self.chk_autostart.blockSignals(True)
                self.chk_autostart.setChecked(not checked)
                self.chk_autostart.blockSignals(False)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "设置失败", str(exc))

    def _on_tray_toggle(self, checked: bool) -> None:
        try:
            self._app.config.set("app.minimize_to_tray", bool(checked))
        except Exception:  # noqa: BLE001
            pass

    def _build_module(self, mid: str) -> None:
        lay = self._reset_detail()
        getter = getattr(self._app, "get_module_config", None)
        cfg = getter(mid) if callable(getter) else self._app.config.module_config(mid)
        mod = next((m for m in self._app.list_modules() if m["module_id"] == mid), {})

        labels = {}
        try:
            getter_l = getattr(self._app, "get_param_labels", None)
            if callable(getter_l):
                labels = getter_l(mid) or {}
        except Exception:  # noqa: BLE001
            labels = {}
        head = QLabel(f"{mod.get('title', mid)}  ·  {module_state_zh(mod.get('state'))}")
        head.setStyleSheet("font-size:15px;font-weight:bold;")
        lay.addWidget(head)
        tip = QLabel("勾选左侧复选框启用/停用该模块（停用不删历史数据）。")
        tip.setStyleSheet("color:#78909c;")
        lay.addWidget(tip)

        if not cfg:
            lay.addWidget(QLabel("该模块没有可调参数。"))
            lay.addStretch(1)
            return

        # 按语义分组渲染
        groups: dict = {}
        for key, val in sorted(cfg.items()):
            if isinstance(val, (dict, list)):
                continue
            groups.setdefault(_group_of(key), []).append((key, val))

        for gname in [g[0] for g in _GROUP_RULES] + ["其他"]:
            items = groups.get(gname)
            if not items:
                continue
            gb = QGroupBox(gname)
            form = QFormLayout(gb)
            for key, val in items:
                rng = (None if isinstance(val, bool) or not isinstance(val, (int, float))
                       else _slider_range(key))
                if rng:
                    lo, hi = rng
                    ed = QSlider(Qt.Orientation.Horizontal)
                    ed.setRange(lo, hi)
                    ed.setValue(int(round(float(val))))
                    ed.setSingleStep(1)
                    ed.setPageStep(5)
                    val_lbl = QLabel(str(int(round(float(val)))))
                    val_lbl.setFixedWidth(40)
                    ed.valueChanged.connect(lambda v, l=val_lbl: l.setText(str(v)))
                    holder = QWidget()
                    hl = QHBoxLayout(holder)
                    hl.setContentsMargins(0, 0, 0, 0)
                    hl.addWidget(ed, 1)
                    hl.addWidget(val_lbl)
                    info = labels.get(key) or {}
                    name = info.get("label") or key
                    ed.setToolTip(f"{name}（{key}）：拖动调整，范围 {lo}~{hi} dB\n{info.get('desc', '')}")
                    form.addRow(self._name_widget(name, key, info.get("desc", "")), holder)
                    self._editors[key] = (ed, type(val))
                    continue
                if isinstance(val, bool):
                    ed = QCheckBox()
                    ed.setChecked(bool(val))
                else:
                    ed = QLineEdit(str(val))
                info = labels.get(key) or {}
                name = info.get("label") or key
                ed.setToolTip(f"{name}（{key}）\n{info.get('desc', '')}")
                form.addRow(self._name_widget(name, key, info.get("desc", "")), ed)
                self._editors[key] = (ed, type(val))
            lay.addWidget(gb)

        b_save = QPushButton("保存该模块参数")
        b_save.clicked.connect(lambda: self._save_params(mid))
        lay.addWidget(b_save)
        lay.addStretch(1)

    @staticmethod
    def _name_widget(name: str, key: str, desc: str):
        """参数名控件：中文名为主，英文原名与说明用小字附在下面。"""
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        top = QLabel(name)
        top.setStyleSheet("font-weight:bold;")
        v.addWidget(top)
        sub = QLabel(key if not desc else f"{key} · {desc}")
        sub.setStyleSheet("color:#78909c;font-size:11px;")
        sub.setWordWrap(True)
        v.addWidget(sub)
        return box

    def _save_params(self, mid: str) -> None:
        bad = []
        for key, (ed, typ) in self._editors.items():
            if isinstance(ed, QCheckBox):
                self._app.config.set_module(mid, key, ed.isChecked())
                continue
            if isinstance(ed, QSlider):
                v = ed.value()
                self._app.config.set_module(mid, key, float(v) if typ is float else int(v))
                continue
            raw = ed.text().strip()
            try:
                if typ is bool:
                    val = raw.lower() in ("1", "true", "yes", "on")
                elif typ is int:
                    val = int(float(raw))
                elif typ is float:
                    val = float(raw)
                else:
                    val = raw
            except ValueError:
                bad.append(key)
                continue
            self._app.config.set_module(mid, key, val)
        if bad:
            QMessageBox.warning(self, "部分参数无效", "以下参数格式不正确，已跳过：\n" + "\n".join(bad))
        else:
            QMessageBox.information(self, "已保存", f"模块 [{mid}] 参数已保存。")

    # ---------------- 存储 ----------------
    def _choose_dir(self) -> None:
        new = QFileDialog.getExistingDirectory(self, "选择新的数据目录",
                                               str(self._app.get_data_dir()))
        if not new:
            return
        vr = self._app.validate_data_dir(new)
        if not vr.ok:
            QMessageBox.warning(self, "目录不可用", "\n".join(vr.reasons))
            return
        try:
            self._app.relocate_data(new)
            self.dir_edit.setText(str(self._app.get_data_dir()))
            QMessageBox.information(self, "完成",
                                    f"数据已迁移至:\n{new}\n下次启动将默认使用此目录。")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "迁移失败", str(exc))

    def _backup(self) -> None:
        try:
            p = self._app.backup()
            QMessageBox.information(self, "备份完成", f"已备份到:\n{p.name}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "备份失败", str(exc))

    def _restore(self) -> None:
        backups = self._app.list_backups()
        if not backups:
            QMessageBox.information(self, "无备份", "尚无可用的备份文件。")
            return
        names = [b.name for b in backups]
        choice, ok = QInputDialog.getItem(self, "选择备份", "恢复自:", names, 0, False)
        if not ok:
            return
        target = backups[names.index(choice)]
        if QMessageBox.question(self, "确认恢复",
                                f"将用 [{choice}] 覆盖当前数据（恢复前会自动备份当前）。继续？") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            pre = self._app.restore(target)
            QMessageBox.information(self, "恢复完成",
                                    f"已恢复。恢复前快照: {pre.name}\n建议重启以刷新视图。")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "恢复失败", str(exc))
