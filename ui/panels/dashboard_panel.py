"""图形化总览面板（用户需求：把音频/任务/视觉等做成可增删的卡片）。

- 卡片由各模块自带的 card 类提供（清单声明，框架动态加载），本面板不含任何
  业务模块 id 字面量（满足 §12 静态守卫）。
- 右键空白处：添加卡片；右键卡片：删除该卡片；布局持久化到数据目录。
- 卡片可点击跳转到对应模块详情页（on_open 回调由主窗口注入）。
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QMessageBox,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

LAYOUT_FILE = "dashboard_layout.json"
COLUMNS = 3


class ResizeGrip(QWidget):
    """卡片右下角拖拽手柄：按住拖动可调整卡片大小。"""

    SIZE = 24

    def __init__(self, card):
        super().__init__(card)
        self._card = card
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        self.setToolTip("按住这里拖动可调整卡片大小")
        self._start = None

    def paintEvent(self, _event) -> None:  # noqa: N802
        from PySide6.QtGui import QPainter, QPen, QColor
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n = self.SIZE
        # 三道斜纹 + 角标，颜色提亮，暗色背景下也一眼能找到
        p.setPen(QPen(QColor("#cfd8dc"), 2))
        for i in (6, 12, 18):
            p.drawLine(i, n - 2, n - 2, i)
        p.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = (event.globalPosition().toPoint(),
                           self._card.width(), self._card.height())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._start is None:
            return
        gp, w0, h0 = self._start
        d = event.globalPosition().toPoint() - gp
        self._card.apply_size(w0 + d.x(), h0 + d.y())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._start is not None:
            self._start = None
            self._card.commit_size()
        super().mouseReleaseEvent(event)


class CardFrame(QFrame):
    """卡片外框：标题 + 打开按钮 + 模块自带内容 + 右下角缩放手柄。"""

    MIN_W, MIN_H = 240, 140

    def __init__(self, dashboard, module_id: str, title: str, content: QWidget):
        super().__init__()
        self._dashboard = dashboard
        self.module_id = module_id
        self._custom_size: tuple | None = None
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            "QFrame{border:1px solid #37474f;border-radius:6px;background:#1b2127;}")
        self.setMinimumSize(self.MIN_W, self.MIN_H)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        head = QHBoxLayout()
        t = QLabel(title)
        t.setStyleSheet("font-weight:bold;font-size:13px;border:none;")
        t.setToolTip("按住标题可拖动卡片换位置")
        head.addWidget(t, 1)

        # 卡片级控制：按钮按模块状态显示，避免"没开启却摆着停止"
        #   运行中   -> 暂停 + 停止
        #   未运行   -> 只有"启动"
        #   已停用   -> 不显示任何启停按钮
        self.btn_start = QPushButton("启动")
        self.btn_pause = QPushButton("暂停")
        self.btn_stop = QPushButton("停止")
        self.btn_open = QPushButton("详情")
        for b in (self.btn_start, self.btn_pause, self.btn_stop, self.btn_open):
            b.setFixedHeight(22)
            b.setStyleSheet("font-size:11px;padding:0 6px;")
            head.addWidget(b)
        self.btn_open.clicked.connect(lambda: self._dashboard.open_module(self.module_id))
        self.btn_start.clicked.connect(self._start)
        self.btn_pause.clicked.connect(self._toggle_pause)
        self.btn_stop.clicked.connect(lambda: self._dashboard.stop_card(self.module_id))
        lay.addLayout(head)
        lay.addWidget(content, 1)

        self.grip = ResizeGrip(self)
        self._drag_offset = None
        self._resize_edge = None
        self._resize_start = None
        self.setMouseTracking(True)
        self.refresh_buttons()

    # ---------------- 卡片控制 ----------------
    def refresh_buttons(self) -> None:
        """按模块真实状态决定显示哪些按钮（不显示与当前状态不符的按钮）。"""
        try:
            m = self._dashboard.module_state(self.module_id)
        except Exception:  # noqa: BLE001
            return
        if not m:
            return
        state = m.get("state")
        enabled = bool(m.get("enabled"))
        running = state in ("RUNNING", "PAUSED")
        # 运行中才给"暂停/停止"；没在跑就只给"启动"；停用的模块不给任何启停按钮
        self.btn_pause.setVisible(running)
        self.btn_stop.setVisible(running)
        self.btn_start.setVisible(enabled and not running)
        self.btn_pause.setText("恢复" if state == "PAUSED" else "暂停")

    def _start(self) -> None:
        self._dashboard.start_card(self.module_id)
        self.refresh_buttons()

    def _toggle_pause(self) -> None:
        m = self._dashboard.module_state(self.module_id) or {}
        if m.get("state") == "PAUSED":
            self._dashboard.resume_card(self.module_id)
        else:
            self._dashboard.pause_card(self.module_id)
        self.refresh_buttons()

    # ---------------- 拖拽换位置 ----------------
    EDGE = 8      # 右/下边缘的拖拽热区宽度

    def _edge_at(self, pos) -> str:
        """判断鼠标是否落在右边缘 / 下边缘 / 右下角。"""
        w, h = self.width(), self.height()
        right = pos.x() >= w - self.EDGE
        bottom = pos.y() >= h - self.EDGE
        if right and bottom:
            return "corner"
        if right:
            return "right"
        if bottom:
            return "bottom"
        return ""

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            edge = self._edge_at(event.position().toPoint())
            if edge:
                self._resize_edge = edge
                self._resize_start = (event.globalPosition().toPoint(),
                                      self.width(), self.height())
                return
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 30:
            self._drag_offset = event.position().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and \
                (event.buttons() & Qt.MouseButton.LeftButton):
            self._dashboard.drag_card(self.module_id, event.globalPosition().toPoint())
        super().mouseMoveEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if getattr(self, "_resize_edge", None):
            gp, w0, h0 = self._resize_start
            d = event.globalPosition().toPoint() - gp
            edge = self._resize_edge
            w = w0 + (d.x() if edge in ("right", "corner") else 0)
            h = h0 + (d.y() if edge in ("bottom", "corner") else 0)
            self.apply_size(w, h)
            return
        # 悬停提示：移到边缘时换成缩放光标
        if not getattr(self, "_drag_offset", None):
            edge = self._edge_at(event.position().toPoint())
            cur = {"right": Qt.CursorShape.SizeHorCursor,
                   "bottom": Qt.CursorShape.SizeVerCursor,
                   "corner": Qt.CursorShape.SizeFDiagCursor}.get(edge)
            if cur:
                self.setCursor(cur)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if getattr(self, "_resize_edge", None):
            self._resize_edge = None
            self.commit_size()
            return
        if self._drag_offset is not None:
            self._drag_offset = None
            self.unsetCursor()
            self._dashboard.drop_card(self.module_id)
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        self.grip.move(self.width() - self.grip.width(), self.height() - self.grip.height())
        super().resizeEvent(event)

    def apply_size(self, w: int, h: int) -> None:
        """拖拽过程中实时应用大小（带最小值约束）。"""
        self.setFixedSize(max(self.MIN_W, int(w)), max(self.MIN_H, int(h)))

    def commit_size(self) -> None:
        self._custom_size = (self.width(), self.height())
        self._dashboard.save_size(self.module_id, self._custom_size)

    def set_saved_size(self, size) -> None:
        if size and len(size) == 2:
            self._custom_size = (int(size[0]), int(size[1]))
            self.setFixedSize(*self._custom_size)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu(self)
        act_open = menu.addAction("打开详情")
        act_reset = menu.addAction("恢复默认大小")
        act_del = menu.addAction("删除此卡片")
        chosen = menu.exec(event.globalPos())
        if chosen == act_del:
            self._dashboard.remove_card(self.module_id)
        elif chosen == act_open:
            self._dashboard.open_module(self.module_id)
        elif chosen == act_reset:
            self._custom_size = None
            self.setMinimumSize(self.MIN_W, self.MIN_H)
            self.setMaximumSize(16777215, 16777215)
            self._dashboard.save_size(self.module_id, None)


class DashboardPanel(QWidget):
    def __init__(self, app, on_open=None):
        super().__init__()
        self._app = app
        self._on_open = on_open
        self._cards: dict = {}          # module_id -> CardFrame
        self._instances: dict = {}      # module_id -> 卡片内容实例

        root = QVBoxLayout(self)
        top = QLabel("右键空白处可添加卡片；右键卡片可删除。卡片布局会自动保存。")
        top.setStyleSheet("color:#78909c;padding:4px;")
        root.addWidget(top)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self._body = QWidget()
        self._grid = QGridLayout(self._body)
        self._grid.setSpacing(10)
        self.scroll.setWidget(self._body)
        root.addWidget(self.scroll, 1)

        self._empty = QLabel("还没有卡片 —— 在此处点右键添加模块卡片")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setStyleSheet("color:#607d8b;font-size:13px;")
        self._grid.addWidget(self._empty, 0, 0)

        self._restore_layout()
        # 模块状态变化 -> 刷新卡片按钮（暂停/恢复/停止 可用性）
        app.bus.subscribe("module.state_changed", lambda e: self._refresh_buttons(),
                          mode="ui", owner="dashboard")

    # ---------------- 布局持久化 ----------------
    def _layout_path(self) -> Path:
        return Path(str(self._app.get_data_dir())) / LAYOUT_FILE

    def _read_state(self) -> dict:
        """读布局：{"cards": [...], "sizes": {module_id: [w, h]}}（兼容旧的纯列表）。"""
        try:
            p = self._layout_path()
            if p.exists():
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, list):          # 旧格式：只有卡片列表
                    return {"cards": [str(x) for x in data], "sizes": {}}
                if isinstance(data, dict):
                    cards = [str(x) for x in (data.get("cards") or [])]
                    sizes = data.get("sizes") or {}
                    return {"cards": cards,
                            "sizes": sizes if isinstance(sizes, dict) else {}}
        except Exception:  # noqa: BLE001
            pass
        return {"cards": [], "sizes": {}}

    def _read_layout(self) -> list:
        return self._read_state()["cards"]

    def _save_layout(self) -> None:
        try:
            sizes = {mid: list(f._custom_size) for mid, f in self._cards.items()
                     if getattr(f, "_custom_size", None)}
            self._layout_path().write_text(
                json.dumps({"cards": list(self._cards.keys()), "sizes": sizes},
                           ensure_ascii=False, indent=2),
                encoding="utf-8")
        except Exception:  # noqa: BLE001 布局保存失败不阻断使用
            pass

    def save_size(self, module_id: str, size) -> None:
        """由卡片在拖拽结束时调用，持久化尺寸。"""
        frame = self._cards.get(module_id)
        if frame is not None:
            frame._custom_size = tuple(size) if size else None
        self._save_layout()

    def _restore_layout(self) -> None:
        state = self._read_state()
        saved = state["cards"]
        if not saved:
            # 首次使用：默认放上所有带卡片的模块，开箱即用
            saved = [m["module_id"] for m in self._app.list_modules() if m.get("has_card")]
        sizes = state.get("sizes") or {}
        for mid in saved:
            self.add_card(mid, save=False)
            frame = self._cards.get(mid)
            if frame is not None and mid in sizes:
                frame.set_saved_size(sizes[mid])
        self._relayout()

    # ---------------- 卡片增删 ----------------
    def _addable(self) -> list:
        return [m for m in self._app.list_modules()
                if m.get("has_card") and m["module_id"] not in self._cards]

    def add_card(self, module_id: str, *, save: bool = True) -> bool:
        if module_id in self._cards:
            return False
        try:
            cls = self._app.modules.load_card_class(module_id)
            if cls is None:
                return False
            content = cls(self._app)
        except Exception as exc:  # noqa: BLE001 单卡片失败不影响其余
            QMessageBox.warning(self, "卡片加载失败", f"{module_id}: {exc}")
            return False
        title = next((m["title"] for m in self._app.list_modules()
                      if m["module_id"] == module_id), module_id)
        frame = CardFrame(self, module_id, title, content)
        self._cards[module_id] = frame
        self._instances[module_id] = content
        self._relayout()
        if save:
            self._save_layout()
        return True

    def remove_card(self, module_id: str) -> None:
        frame = self._cards.pop(module_id, None)
        self._instances.pop(module_id, None)
        if frame is not None:
            frame.setParent(None)
            frame.deleteLater()
        self._relayout()
        self._save_layout()

    def _relayout(self) -> None:
        while self._grid.count():
            it = self._grid.takeAt(0)
            w = it.widget()
            if w is not None and w is not self._empty:
                w.setParent(None)
        if not self._cards:
            self._grid.addWidget(self._empty, 0, 0)
            self._empty.show()
            return
        self._empty.hide()
        for i, frame in enumerate(self._cards.values()):
            self._grid.addWidget(frame, i // COLUMNS, i % COLUMNS)
        for c in range(COLUMNS):
            self._grid.setColumnStretch(c, 1)

    # ---------------- 卡片状态与控制（暂停/恢复/停止）----------------
    def module_state(self, module_id: str) -> dict | None:
        return next((m for m in self._app.list_modules()
                     if m["module_id"] == module_id), None)

    def pause_card(self, module_id: str) -> None:
        self._app.pause_module(module_id)
        self._refresh_buttons()

    def resume_card(self, module_id: str) -> None:
        self._app.resume_module(module_id)
        self._refresh_buttons()

    def start_card(self, module_id: str) -> None:
        """单独启动某个模块（卡片上的"启动"按钮）。"""
        try:
            self._app.start_module(module_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "启动失败", f"{module_id}: {exc}")
        self._refresh_buttons()

    def stop_card(self, module_id: str) -> None:
        self._app.stop_module(module_id)
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        for f in self._cards.values():
            fn = getattr(f, "refresh_buttons", None)
            if callable(fn):
                fn()

    # ---------------- 拖拽换位置 ----------------
    def drag_card(self, module_id: str, global_pos) -> None:
        """拖动中：记录目标位置（按卡片中心点落在哪个格子上算）。"""
        if not hasattr(self, "_drag_target"):
            self._drag_target = module_id
        frame = self._cards.get(module_id)
        if frame is None:
            return
        # 找到鼠标下方最近的卡片作为交换对象
        best, best_d = None, None
        for mid, f in self._cards.items():
            if mid == module_id:
                continue
            c = f.mapToGlobal(f.rect().center())
            d = (c.x() - global_pos.x()) ** 2 + (c.y() - global_pos.y()) ** 2
            if best_d is None or d < best_d:
                best, best_d = mid, d
        self._drag_swap = best if best_d is not None and best_d < 160 ** 2 else None

    def drop_card(self, module_id: str) -> None:
        """松开：与目标卡片交换顺序并持久化。"""
        target = getattr(self, "_drag_swap", None)
        self._drag_swap = None
        if not target or target == module_id:
            return
        ids = list(self._cards.keys())
        if module_id not in ids or target not in ids:
            return
        i, j = ids.index(module_id), ids.index(target)
        ids[i], ids[j] = ids[j], ids[i]
        # 按新顺序重建字典（dict 保持插入顺序）
        reordered = {mid: self._cards[mid] for mid in ids}
        self._cards = reordered
        self._relayout()
        self._save_layout()

    # ---------------- 右键菜单 ----------------
    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu(self)
        addable = self._addable()
        if addable:
            sub = menu.addMenu("添加卡片")
            actions = {}
            for m in addable:
                actions[sub.addAction(m["title"])] = m["module_id"]
        else:
            act = menu.addAction("没有可添加的卡片了")
            act.setEnabled(False)
        chosen = menu.exec(event.globalPos())
        if chosen in locals().get("actions", {}):
            self.add_card(actions[chosen])

    def open_module(self, module_id: str) -> None:
        if callable(self._on_open):
            self._on_open(module_id)

    def refresh_cards(self) -> None:
        for inst in self._instances.values():
            fn = getattr(inst, "refresh", None)
            if callable(fn):
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
