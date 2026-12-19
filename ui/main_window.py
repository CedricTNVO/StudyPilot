"""桌面主界面外壳（技术规范 §11）。UI 是 Application 门面的薄客户端。

- build_window(app) 只负责装配窗口，不进入事件循环 -> 可被 offscreen 自检脚本复用。
- run_ui(app) 负责 QApplication 与 exec()。
- 顶部常驻控制条；左侧**可展开的功能中心树**；右侧按需显示被点开的功能面板。
- 模块面板按清单动态加载；界面更新全部事件驱动。
- 导入本模块不需要 PySide6（Qt 仅在函数内导入）。
"""
from __future__ import annotations

from ui.labels import module_state_zh


def build_window(app):
    """创建并返回主窗口。调用前需已存在 QApplication 实例。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
                                   QTreeWidget, QTreeWidgetItem, QLabel, QTabWidget,
                                   QPushButton)

    from ui.qt_event_bridge import install_marshaller
    from ui.panels.control_bar import ControlBar
    from ui.panels.dashboard_panel import DashboardPanel
    from ui.panels.timeline_panel import TimelinePanel
    from ui.panels.log_panel import LogPanel
    from ui.panels.settings_panel import SettingsPanel

    install_marshaller(app.bus)

    class Window(QMainWindow):
        def __init__(self, app):
            super().__init__()
            self._app = app
            self.setWindowTitle("StudyPilot")
            self.resize(1180, 720)

            central = QWidget()
            outer = QVBoxLayout(central)

            # 顶部常驻控制条
            self.control = ControlBar(app, self._start)
            outer.addWidget(self.control)

            # 主体：左功能中心树 + 右按需显示的面板
            body = QHBoxLayout()
            nav_col = QVBoxLayout()
            # 整体开启/关闭（所有已启用模块）
            gbar = QHBoxLayout()
            self.btn_all_on = QPushButton("整体开启")
            self.btn_all_off = QPushButton("整体关闭")
            self.btn_all_on.setToolTip("启动所有已启用的模块")
            self.btn_all_off.setToolTip("停止所有正在运行的模块（不删除历史数据）")
            self.btn_all_on.clicked.connect(self._all_on)
            self.btn_all_off.clicked.connect(self._all_off)
            gbar.addWidget(self.btn_all_on)
            gbar.addWidget(self.btn_all_off)
            nav_col.addLayout(gbar)

            self.nav = QTreeWidget()
            self.nav.setHeaderHidden(True)
            self.nav.setRootIsDecorated(True)      # 展开/折叠三角
            self.nav.setMinimumWidth(210)
            self.nav.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.nav.customContextMenuRequested.connect(self._nav_menu)
            nav_col.addWidget(self.nav, 1)
            body.addLayout(nav_col, 1)

            # self.tabs 保留为 QTabWidget（隐藏标签栏）：点击树节点切换当前页。
            # 这样既实现"点开才显示"，又保持 tabs.count()/widget()/panels 等既有接口兼容。
            self.tabs = QTabWidget()
            self.tabs.tabBar().hide()
            self._tab_index: dict = {}            # key -> tab 序号
            self._module_items: dict = {}         # module_id -> QTreeWidgetItem
            self._module_keys: dict = {}          # module_id -> 清单 key（用于导航文案）

            def add_page(key, widget, title):
                idx = self.tabs.addTab(widget, title)
                self._tab_index[key] = idx
                return idx

            add_page("overview", DashboardPanel(app, on_open=lambda mid: self._select(mid)),
                     "总览")

            # 模块自带面板：按清单动态加载（新增模块自动出现，无侵入）
            self.panels = {}
            for m in app.list_modules():
                if not m.get("has_panel"):
                    continue
                try:
                    panel_cls = app.modules.load_panel_class(m["module_id"])
                    if panel_cls:
                        inst = panel_cls(app)
                        self.panels[m["module_id"]] = inst
                        add_page(m["module_id"], inst, m["title"])
                except Exception as exc:  # noqa: BLE001 单模块面板失败不影响主界面
                    app.error.report(code="UI_PANEL_LOAD", module=m["module_id"],
                                     severity="warning", message=f"面板加载失败: {exc}")

            add_page("timeline", TimelinePanel(app), "事件时间轴")
            add_page("settings", SettingsPanel(app), "设置")
            add_page("logs", LogPanel(app), "日志")

            body.addWidget(self.tabs, 4)
            outer.addLayout(body, 1)
            self.setCentralWidget(central)

            # —— 构建功能中心树 ——
            self._build_nav()
            self.nav.currentItemChanged.connect(self._on_nav)
            self._select("overview")

            # 模块状态变化 -> 刷新树节点文案（含启用/待机/运行中）
            app.bus.subscribe("module.state_changed", lambda e: self._refresh_nav(),
                              mode="ui", owner="ui")
            app.bus.subscribe("session.created", lambda e: self._refresh_nav(),
                              mode="ui", owner="ui")

            self._pending_dialog = None
            if app.pending_recovery():
                from ui.panels.recovery_dialog import RecoveryDialog
                self._pending_dialog = RecoveryDialog(app)   # 由调用方决定何时 exec

            self._setup_tray()

        # ---------------- 后台常驻（系统托盘）----------------
        def _setup_tray(self) -> None:
            """系统托盘：关闭窗口时缩到托盘继续在后台工作，而不是直接退出。"""
            from PySide6.QtGui import QAction, QIcon, QPixmap, QColor
            from PySide6.QtWidgets import QMenu, QSystemTrayIcon
            self._really_quit = False
            self._tray = None
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            pm = QPixmap(32, 32)
            pm.fill(QColor("#1e88e5"))
            self._tray = QSystemTrayIcon(QIcon(pm), self)
            self._tray.setToolTip("StudyPilot — 后台运行中")
            menu = QMenu()
            act_show = QAction("显示主窗口", self)
            act_show.triggered.connect(self._restore_from_tray)
            act_quit = QAction("退出 StudyPilot", self)
            act_quit.triggered.connect(self._quit_app)
            menu.addAction(act_show)
            menu.addSeparator()
            menu.addAction(act_quit)
            self._tray.setContextMenu(menu)
            self._tray.activated.connect(self._on_tray_activated)
            self._tray.show()

        def minimize_to_tray_enabled(self) -> bool:
            try:
                return bool(self._app.config.get("app.minimize_to_tray", True))
            except Exception:  # noqa: BLE001
                return True

        def _on_tray_activated(self, reason) -> None:
            from PySide6.QtWidgets import QSystemTrayIcon
            if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                          QSystemTrayIcon.ActivationReason.DoubleClick):
                self._restore_from_tray()

        def _restore_from_tray(self) -> None:
            self.showNormal()
            self.raise_()
            self.activateWindow()

        def _quit_app(self) -> None:
            self._really_quit = True
            from PySide6.QtWidgets import QApplication
            QApplication.instance().quit()

        def closeEvent(self, event) -> None:  # noqa: N802
            """关闭窗口：默认缩到托盘继续后台运行；托盘不可用或已选择退出时才真退出。"""
            if self._tray is not None and not self._really_quit and self.minimize_to_tray_enabled():
                event.ignore()
                self.hide()
                try:
                    self._tray.showMessage(
                        "StudyPilot 仍在后台运行",
                        "点击托盘图标可重新打开窗口；右键托盘图标选择「退出 StudyPilot」才会真正关闭。",
                        self._tray.icon(), 4000)
                except Exception:  # noqa: BLE001 托盘气泡失败不影响隐藏
                    pass
                return
            super().closeEvent(event)

        # ---------------- 功能中心树 ----------------
        def _build_nav(self) -> None:
            """分组可展开树：功能中心 / 后台服务（清单 nav_group）/ 系统管理。

            后台服务（数据报告、任务调度）是常驻服务，不显示"启用/运行中"，
            避免"一打开就显示运行中"造成困惑。
            """
            self.nav.clear()
            self._module_items.clear()

            def group(name: str):
                g = QTreeWidgetItem([name])
                g.setFlags(g.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                g.setExpanded(True)
                self.nav.addTopLevelItem(g)
                return g

            def child(parent, key, text):
                it = QTreeWidgetItem([text])
                it.setData(0, Qt.ItemDataRole.UserRole, key)
                parent.addChild(it)
                return it

            func = group("功能中心")
            child(func, "overview", "总览")
            child(func, "timeline", "事件时间轴")

            # 模块按清单 nav_group 归入不同大栏（无 nav_group 的进功能中心）
            mods = [m for m in self._app.list_modules() if m["module_id"] in self._tab_index]
            default_group = func
            groups: dict = {}
            for m in mods:
                gname = (m.get("nav_group") or "").strip()
                if gname:
                    if gname not in groups:
                        groups[gname] = group(gname)
                    parent = groups[gname]
                else:
                    parent = default_group
                it = child(parent, m["module_id"], self._module_label(m))
                self._module_items[m["module_id"]] = it

            sysroot = group("系统管理")
            child(sysroot, "settings", "设置")
            child(sysroot, "logs", "日志")

        def _module_label(self, m: dict) -> str:
            """常驻模块标"常驻"；停用的（含未授权）标"停用"；普通模块标 [启用/状态]。"""
            if not m.get("enabled"):
                # 停用/未授权优先，避免把没启用的模块显示成"常驻"
                return f"{m['title']}  [停用]"
            if m.get("app_scoped"):
                # 常驻服务：始终在工作，不显示易误解的"运行中"
                return f"{m['title']}  [常驻]"
            state = module_state_zh(m.get("state"))
            return f"{m['title']}  [启用/{state}]"

        def _refresh_nav(self) -> None:
            """只更新模块节点文案，不重建整棵树（保留展开/选中状态）。"""
            mods = {m["module_id"]: m for m in self._app.list_modules()}
            for mid, item in self._module_items.items():
                m = mods.get(mid)
                if m:
                    item.setText(0, self._module_label(m))

        # ---------------- 单模块 / 整体 启停（右键菜单 + 按钮）----------------
        def _nav_menu(self, pos) -> None:
            from PySide6.QtWidgets import QMenu
            item = self.nav.itemAt(pos)
            if item is None:
                return
            mid = item.data(0, Qt.ItemDataRole.UserRole)
            if not mid or mid not in self._module_items:
                return
            m = next((x for x in self._app.list_modules() if x["module_id"] == mid), None)
            if not m:
                return
            menu = QMenu(self.nav)
            act_run = menu.addAction("单独运行")
            act_stop = menu.addAction("单独停止")
            menu.addSeparator()
            act_en = menu.addAction("启用")
            act_dis = menu.addAction("停用（不删数据）")
            running = m.get("state") == "RUNNING"
            act_run.setEnabled(m.get("enabled") and not running)
            act_stop.setEnabled(running or m.get("state") == "PAUSED")
            act_en.setEnabled(not m.get("enabled"))
            act_dis.setEnabled(bool(m.get("enabled")))
            chosen = menu.exec(self.nav.viewport().mapToGlobal(pos))
            if chosen is None:
                return
            if chosen == act_run:
                self._app.start_module(mid)
            elif chosen == act_stop:
                self._app.stop_module(mid)
            elif chosen == act_en:
                self._app.enable(mid)
            elif chosen == act_dis:
                self._app.disable(mid)
            self._refresh_nav()

        def _all_on(self) -> None:
            """整体开启：启动所有已启用模块（未授权/停用的不会启动）。"""
            self._app.start_all_modules()
            self._refresh_nav()

        def _all_off(self) -> None:
            """整体关闭：停止所有运行中模块（不删历史数据）。"""
            self._app.stop_all_modules()
            self._refresh_nav()

        def _select(self, key: str) -> None:
            idx = self._tab_index.get(key)
            if idx is None:
                return
            self.tabs.setCurrentIndex(idx)
            # 同步树选中
            it = self._find_item(key)
            if it is not None:
                self.nav.setCurrentItem(it)

        def _find_item(self, key: str):
            """在树中按 UserRole 找 key 对应节点。"""
            def walk(parent):
                for i in range(parent.childCount()):
                    it = parent.child(i)
                    if it.data(0, Qt.ItemDataRole.UserRole) == key:
                        return it
                    found = walk(it)
                    if found is not None:
                        return found
                return None
            return walk(self.nav.invisibleRootItem())

        def _on_nav(self, item, _prev) -> None:
            if item is None:
                return
            key = item.data(0, Qt.ItemDataRole.UserRole)
            if key is None:                       # 顶层分组节点
                return
            idx = self._tab_index.get(key)
            if idx is not None:
                self.tabs.setCurrentIndex(idx)

        def _start(self):
            self._app.start_session("self_study", "晚自习", {})
            self._refresh_nav()

        def _panel_failed(self, title: str, exc) -> None:
            """面板加载失败时占位显示原因，并记一条警告（不静默消失）。"""
            idx = self.tabs.addTab(QLabel(f"「{title}」加载失败：\n{exc}"), title)
            self._tab_index[f"failed_{title}"] = idx
            try:
                self._app.error.report(code="UI_PANEL_LOAD", module=title,
                                       severity="warning", message=f"面板加载失败: {exc}")
            except Exception:  # noqa: BLE001
                pass

        def show_recovery(self):
            if self._pending_dialog is not None:
                self._pending_dialog.exec()
                self._pending_dialog = None

    return Window(app)


def run_ui(app) -> int:
    import sys
    from PySide6.QtWidgets import QApplication

    qapp = QApplication.instance() or QApplication(sys.argv)
    # 关闭窗口缩到托盘后进程要继续活着，不能因为"最后一个窗口关闭"就退出
    qapp.setQuitOnLastWindowClosed(False)
    win = build_window(app)
    win.show()
    win.show_recovery()
    code = qapp.exec()
    app.shutdown()
    return code
