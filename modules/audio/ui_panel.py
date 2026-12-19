"""音频监测面板（阶段二规范 §9）。由模块清单声明、框架动态加载，不改任何既有 UI 文件。

两个视图：
- 实时：仪表 + 最近曲线 + 事件列表（事件驱动）
- 全天：按日加载 audio_records/audio_events/state_events，降采样绘制，
        带档位色带、事件覆盖层、暂停灰带；支持导出 PNG + 原始 CSV、清理旧数据。
曲线用 QPainter 自绘，不引入 pyqtgraph，降低安装与打包风险。
"""
from __future__ import annotations

import math
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QDateEdit, QHBoxLayout, QLabel, QListWidget, QMessageBox,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

from modules.audio import history

TIER_COLORS = {
    "quiet": "#2e7d32", "tolerance": "#7cb342", "whisper": "#f9a825",
    "talk": "#ef6c00", "loud": "#c62828", "": "#546e7a",
}
TIER_LABELS = {"quiet": "安静自习", "tolerance": "耳语/翻书", "whisper": "低声说话",
               "talk": "明显交谈", "loud": "严重吵闹", "": "—"}
EVENT_COLORS = {"whisper": "#f9a825", "talk": "#ef6c00", "loud": "#c62828",
                "read_ok": "#2e7d32", "low_volume": "#1565c0"}
Y_LO, Y_HI = 20.0, 100.0


class CurveWidget(QWidget):
    """最近 N 个采样点的音量曲线 + 档位色带（实时视图）。"""

    def __init__(self, points: int = 100):
        super().__init__()
        self.setMinimumHeight(150)
        self._vals = deque(maxlen=points)
        self._bands = (40.0, 50.0, 60.0, 70.0)
        self._last_push = 0.0        # 节流：同帧多次 push 只重绘一次

    def set_bands(self, quiet, tolerance, whisper, talk) -> None:
        self._bands = (float(quiet), float(tolerance), float(whisper), float(talk))

    def push(self, db: float, *, repaint: bool = True) -> None:
        self._vals.append(float(db))
        if repaint:
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#101418"))
        edges = [Y_LO] + list(self._bands) + [Y_HI]
        colors = ["#1b5e20", "#33691e", "#8d6e00", "#a34700", "#8e1c1c"]
        for i in range(len(edges) - 1):
            y1 = h - (edges[i] - Y_LO) / (Y_HI - Y_LO) * h
            y2 = h - (edges[i + 1] - Y_LO) / (Y_HI - Y_LO) * h
            p.fillRect(0, int(min(y1, y2)), w, int(abs(y2 - y1)) + 1, QColor(colors[i]))
        p.setPen(QPen(QColor(255, 255, 255, 60), 1))
        for db in (40, 50, 60, 70, 80):
            y = int(h - (db - Y_LO) / (Y_HI - Y_LO) * h)
            p.drawLine(0, y, w, y)
            p.drawText(4, y - 2, f"{db}")
        if len(self._vals) >= 2:
            step = w / max(1, self._vals.maxlen - 1)
            p.setPen(QPen(QColor("#ffffff"), 2))
            prev = None
            for i, v in enumerate(self._vals):
                x = int(i * step)
                y = int(h - (max(Y_LO, min(Y_HI, v)) - Y_LO) / (Y_HI - Y_LO) * h)
                if prev:
                    p.drawLine(prev[0], prev[1], x, y)
                prev = (x, y)
        elif not self._vals:
            p.setPen(QColor("#eceff1"))
            p.drawText(w // 2 - 130, h // 2, "未启动 —— 点击顶部「启动」开始监测")
        p.end()


class DayChartWidget(QWidget):
    """全天曲线（标准坐标轴版）。

    布局：左侧 Y 轴刻度区 + 顶部留白 + 底部时间轴区，中间为绘图区，曲线不会压到刻度文字。
    - Y 轴：默认 20~100 dB；仅当数据越界时按 10 dB 取整扩展，每 10 dB 一条网格线并标注数值。
    - 档位色带按真实分贝边界绘制（不随 Y 范围拉伸），右侧标注档位名。
    - 相邻采样点间隔超过 _gap_s 视为"未监测"，折线断开；段起点画圆点。
    - 按住 Ctrl 滚动滚轮以鼠标所在时间为中心缩放，双击复位全天。
    """

    MARGIN_L, MARGIN_R, MARGIN_T, MARGIN_B = 48, 14, 12, 30
    BAND_COLORS = ("#1b5e20", "#33691e", "#8d6e00", "#a34700", "#8e1c1c")
    BAND_NAMES = ("安静", "耳语/翻书", "低声说话", "明显交谈", "严重吵闹")

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(240)
        self.setMouseTracking(True)
        self._series: list = []
        self._events: list = []
        self._pauses: list = []
        self._t0 = 0.0
        self._t1 = 1.0
        self._view_t0 = 0.0
        self._view_t1 = 1.0
        self._bands = (40.0, 50.0, 60.0, 70.0)
        self._zoom = 1.0
        self._y_lo = Y_LO
        self._y_hi = Y_HI
        self._gap_s = 180.0            # 相邻点间隔超过此值视为"未监测"，折线断开

    # ---------------- 数据与缩放 ----------------
    def set_data(self, series, events, pauses, t0, t1, bands) -> None:
        self._series, self._events, self._pauses = list(series), list(events), list(pauses)
        self._t0, self._t1 = float(t0), float(t1)
        self._bands = tuple(float(b) for b in bands)
        self.reset_zoom()

    def reset_zoom(self) -> None:
        """复位为全天视窗。"""
        self._view_t0, self._view_t1, self._zoom = self._t0, self._t1, 1.0
        self.update()

    def zoom_at(self, factor: float, anchor_epoch: float) -> None:
        """以 anchor_epoch 为锚点缩放；factor<1 放大，>1 缩小。"""
        full = max(1.0, self._t1 - self._t0)
        span = (self._view_t1 - self._view_t0) * factor
        span = max(120.0, min(full, span))      # 最小视窗 2 分钟，最大为全天
        ratio = (anchor_epoch - self._view_t0) / max(1.0, self._view_t1 - self._view_t0)
        ratio = max(0.0, min(1.0, ratio))
        self._view_t0 = anchor_epoch - ratio * span
        self._view_t1 = self._view_t0 + span
        if self._view_t0 < self._t0:
            self._view_t0, self._view_t1 = self._t0, self._t0 + span
        if self._view_t1 > self._t1:
            self._view_t1, self._view_t0 = self._t1, self._t1 - span
        self._zoom = full / max(1.0, span)
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.reset_zoom()
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        """按住 Ctrl 滚动滚轮才缩放；普通滚轮交给页面滚动。

        之前直接用滚轮缩放，页面滚动时鼠标划过图表就会误触发，
        把视窗放大到某一小段，看起来像"全天没录入"。
        """
        try:
            if not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                event.ignore()
                return
            x = event.position().x()
            px, _py, pw, _ph = self._plot(self.width(), self.height())
            ratio = (x - px) / max(1, pw)
            ratio = max(0.0, min(1.0, ratio))
            anchor = self._view_t0 + ratio * (self._view_t1 - self._view_t0)
            factor = 0.8 if event.angleDelta().y() > 0 else 1.25
            self.zoom_at(factor, anchor)
            event.accept()
        except Exception:  # noqa: BLE001
            pass

    # ---------------- 几何换算 ----------------
    def _plot(self, w: int, h: int):
        """绘图区矩形 (x, y, 宽, 高)，已扣除坐标轴边距。"""
        pw = max(10, w - self.MARGIN_L - self.MARGIN_R)
        ph = max(10, h - self.MARGIN_T - self.MARGIN_B)
        return self.MARGIN_L, self.MARGIN_T, pw, ph

    def _x(self, epoch_s: float, w: int, h: int) -> int:
        px, _py, pw, _ph = self._plot(w, h)
        span = max(1.0, self._view_t1 - self._view_t0)
        return int(px + (epoch_s - self._view_t0) / span * pw)

    def _y(self, db: float, w: int, h: int) -> int:
        _px, py, _pw, ph = self._plot(w, h)
        lo, hi = self._y_lo, self._y_hi
        return int(py + ph - (max(lo, min(hi, db)) - lo) / max(1.0, hi - lo) * ph)

    def _view_label(self) -> str:
        """当前视窗的时间范围文字（本机时区）。"""
        try:
            a = datetime.fromtimestamp(self._view_t0).strftime("%H:%M")
            b = datetime.fromtimestamp(self._view_t1).strftime("%H:%M")
            return f"{a}–{b}"
        except Exception:  # noqa: BLE001
            return "—"

    def _fit_y(self, visible) -> None:
        """Y 范围：默认 20~100；数据越界时按 10 dB 取整扩展（保证刻度整齐）。"""
        if visible:
            vals = [d for _, d in visible]
            self._y_lo = min(Y_LO, math.floor(min(vals) / 10.0) * 10.0)
            self._y_hi = max(Y_HI, math.ceil(max(vals) / 10.0) * 10.0)
        else:
            self._y_lo, self._y_hi = Y_LO, Y_HI

    # ---------------- 绘制 ----------------
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self._paint(p, self.width(), self.height())
        p.end()

    def render_pixmap(self, width: int = 2400, height: int = 900):
        """按指定分辨率离屏渲染（导出用），不改动当前显示尺寸。"""
        from PySide6.QtGui import QFont, QPixmap
        pm = QPixmap(width, height)
        pm.fill(QColor("#101418"))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        # 导出图显式指定中文字体，避免某些环境默认字体缺字变成方块
        for fam in ("Microsoft YaHei", "微软雅黑", "SimHei", "SimSun"):
            f = QFont(fam)
            if f.exactMatch():
                f.setPointSizeF(max(9.0, height / 60.0))
                p.setFont(f)
                break
        self._paint(p, width, height)
        p.end()
        return pm

    def _paint(self, p: QPainter, w: int, h: int) -> None:
        px, py, pw, ph = self._plot(w, h)
        p.fillRect(0, 0, w, h, QColor("#101418"))

        visible = [(e, d) for e, d in self._series
                   if self._view_t0 <= e <= self._view_t1]
        self._fit_y(visible)

        # —— 档位色带（按真实分贝边界，裁到绘图区内）——
        edges = [self._y_lo] + [b for b in self._bands if self._y_lo < b < self._y_hi]
        edges.append(self._y_hi)
        for i in range(len(edges) - 1):
            y1 = self._y(edges[i], w, h)
            y2 = self._y(edges[i + 1], w, h)
            p.fillRect(px, min(y1, y2), pw, max(1, abs(y2 - y1)), QColor(self.BAND_COLORS[i]))
            # 档位名标在右侧
            if ph > 120 and abs(y2 - y1) >= 14:
                p.setPen(QColor(255, 255, 255, 90))
                p.drawText(px + pw - 68, (y1 + y2) // 2 + 4, self.BAND_NAMES[i])

        # —— 暂停灰带 / 事件覆盖层（裁到绘图区）——
        p.save()
        p.setClipRect(px, py, pw, ph)
        for s_iso, e_iso in self._pauses:
            x1 = self._x(history.epoch(s_iso), w, h)
            x2 = self._x(history.epoch(e_iso), w, h)
            p.fillRect(x1, py, max(2, x2 - x1), ph, QColor(255, 255, 255, 45))
        for ev in self._events:
            col = QColor(EVENT_COLORS.get(ev.get("type"), "#ffffff"))
            col.setAlpha(110)
            x1 = self._x(history.epoch(ev["start_at"]), w, h)
            x2 = self._x(history.epoch(ev["end_at"] or ev["start_at"]), w, h)
            p.fillRect(x1, py, max(2, x2 - x1), ph, col)
        p.restore()

        # —— Y 轴：每 10 dB 一条网格线 + 左侧刻度数值 ——
        p.setPen(QPen(QColor(255, 255, 255, 55), 1))
        db = self._y_lo
        while db <= self._y_hi + 0.01:
            y = self._y(db, w, h)
            if py - 1 <= y <= py + ph + 1:
                p.drawLine(px, y, px + pw, y)
            db += 10.0
        p.setPen(QColor("#b0bec5"))
        db = self._y_lo
        while db <= self._y_hi + 0.01:
            y = self._y(db, w, h)
            if py - 1 <= y <= py + ph + 1:
                p.drawText(4, y + 4, f"{db:.0f}")
            db += 10.0
        p.drawText(4, py - 2, "dB")

        # —— 绘图区边框 ——
        p.setPen(QPen(QColor("#546e7a"), 1))
        p.drawRect(px, py, pw, ph)

        # —— X 轴：时间刻度（底部独立区域，不与曲线重叠）——
        span_h = (self._view_t1 - self._view_t0) / 3600.0
        step_h = 2 if span_h > 12 else (1 if span_h > 4 else (0.5 if span_h > 1 else 0.25))
        tick = step_h * 3600.0
        first = int(self._view_t0 / tick) * tick
        p.setPen(QPen(QColor("#b0bec5"), 1))
        last_label_x = -9999
        t = first
        while t <= self._view_t1:
            x = self._x(t, w, h)
            if px <= x <= px + pw:
                p.drawLine(x, py + ph, x, py + ph + 5)
                if x - last_label_x >= 52:          # 避免标签互相压住
                    p.drawText(x - 18, py + ph + 20, datetime.fromtimestamp(t).strftime("%H:%M"))
                    last_label_x = x
            t += tick

        # —— 折线：未监测时段断开 ——
        if len(visible) >= 1:
            p.save()
            p.setClipRect(px, py, pw, ph)
            p.setPen(QPen(QColor("#ffffff"), 2))
            prev = None
            for epoch_s, val in visible:
                x, y = self._x(epoch_s, w, h), self._y(val, w, h)
                if prev and (epoch_s - prev[2]) <= self._gap_s:
                    p.drawLine(prev[0], prev[1], x, y)
                else:
                    p.drawEllipse(x - 2, y - 2, 4, 4)
                prev = (x, y, epoch_s)
            p.restore()
        else:
            p.setPen(QColor("#eceff1"))
            f = p.font()
            f.setPointSize(13)
            p.setFont(f)
            if self._series:
                # 全天有数据，只是当前放大到的这一段没有 —— 说清楚，别让人以为没录入
                p.drawText(px + pw // 2 - 150, py + ph // 2, "这段时间没有监测记录")
                f.setPointSize(9)
                p.setFont(f)
                p.setPen(QColor("#90a4ae"))
                p.drawText(px + pw // 2 - 190, py + ph // 2 + 22,
                           f"当前只显示 {self._view_label()}；双击图表或点「复位缩放」看全天")
            else:
                p.drawText(px + pw // 2 - 110, py + ph // 2, "当天还没有监测记录")
                f.setPointSize(9)
                p.setFont(f)
                p.setPen(QColor("#90a4ae"))
                p.drawText(px + pw // 2 - 150, py + ph // 2 + 22,
                           "开始一次学习监测后，这里会显示全天的音量曲线")

        # —— 放大时在图内提示当前视窗，避免"看着像没数据" ——
        if self._zoom > 1.01:
            p.setPen(QColor("#ffe082"))
            f = p.font()
            f.setPointSize(9)
            p.setFont(f)
            p.drawText(px + 8, py + 16,
                       f"已放大：当前显示 {self._view_label()}（双击图表或点「复位缩放」看全天）")


class AudioPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        getter = getattr(app, "get_module_config", None)
        self._cfg = getter("audio") if callable(getter) else dict(app.config.module_config("audio"))
        self._last_ui_push = 0.0     # 实时视图节流时间戳
        root = QVBoxLayout(self)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_realtime(), "实时")
        self.tabs.addTab(self._build_day(), "全天曲线")
        root.addWidget(self.tabs)
        # 切到「全天曲线」时自动加载当天数据（原来必须手动点「加载」，看着就是空的）
        self.tabs.currentChanged.connect(self._on_tab_changed)

        bus = app.bus
        bus.subscribe("audio.volume", self._on_volume, mode="ui", owner="audio-panel")
        bus.subscribe("audio.event_started", self._on_started, mode="ui", owner="audio-panel")
        bus.subscribe("audio.event_ended", self._on_ended, mode="ui", owner="audio-panel")
        bus.subscribe("audio.reminder", self._on_remind, mode="ui", owner="audio-panel")
        bus.subscribe("audio.read_ok", self._on_read_ok, mode="ui", owner="audio-panel")
        bus.subscribe("audio.device_error", self._on_dev_err, mode="ui", owner="audio-panel")
        bus.subscribe("session.stopped", self._on_session_end, mode="ui", owner="audio-panel")
        bus.subscribe("session.state_changed", self._on_state_changed, mode="ui",
                      owner="audio-panel")

    # ---------------- 实时视图 ----------------
    def _build_realtime(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        head = QHBoxLayout()
        self.big = QLabel("—")
        self.big.setStyleSheet("font-size:34px;font-weight:bold;")
        self.tier = QLabel("档位：未启动")
        self.mode = QLabel("")
        head.addWidget(self.big)
        head.addWidget(self.tier)
        head.addStretch(1)
        head.addWidget(self.mode)
        lay.addLayout(head)

        note = QLabel("显示为估算分贝（未校准）：dBFS + 偏移量。"
                      "可在「设置 → 模块参数 → 音频监测」调整 spl_offset_db。")
        note.setStyleSheet("color:#78909c;")
        lay.addWidget(note)

        self.curve = CurveWidget()
        c = self._cfg
        self.curve.set_bands(c.get("quiet_max_db", 40), c.get("tolerance_max_db", 50),
                             c.get("whisper_max_db", 60), c.get("talk_max_db", 70))
        lay.addWidget(self.curve, 1)

        self.events = QListWidget()
        self.events.setMaximumHeight(150)
        lay.addWidget(self.events)
        return w

    # ---------------- 全天视图 ----------------
    def _build_day(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("日期："))
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        bar.addWidget(self.date_edit)
        b_load = QPushButton("加载")
        b_load.clicked.connect(self.load_day)
        b_png = QPushButton("导出 PNG")
        b_png.clicked.connect(self.export_png)
        b_csv = QPushButton("导出 CSV")
        b_csv.clicked.connect(self.export_csv)
        b_prune = QPushButton("清理旧数据…")
        b_prune.clicked.connect(self.prune)
        b_reset = QPushButton("复位缩放")
        b_reset.clicked.connect(lambda: self.day.reset_zoom())
        for b in (b_load, b_png, b_csv, b_prune, b_reset):
            bar.addWidget(b)
        bar.addStretch(1)
        lay.addLayout(bar)

        self.summary = QLabel("点击「加载」查看当日曲线")
        self.summary.setStyleSheet("color:#78909c;")
        lay.addWidget(self.summary)
        hint = QLabel("提示：按住 Ctrl 在曲线上滚动滚轮可放大查看细节；双击图表或点「复位缩放」回到全天。")
        hint.setStyleSheet("color:#607d8b;")
        lay.addWidget(hint)

        self.day = DayChartWidget()
        lay.addWidget(self.day, 1)
        self._day_points: list = []
        return w

    def _date_str(self) -> str:
        return self.date_edit.date().toString("yyyy-MM-dd")

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 1:
            self.load_day()

    def load_day(self) -> None:
        d = self._date_str()
        try:
            c = self._cfg
            offset = float(c.get("spl_offset_db", 100.0))
            points = history.load_points(self._app.repo, d, offset)
            events = history.load_events(self._app.repo, d)
            pauses = history.load_pauses(self._app.repo, d)
            self._day_points = points
            bucket_s = 60
            series = history.bucket_series(points, d, bucket_s=bucket_s)
            # 断点阈值：落库间隔的 3 倍（容忍偶发丢点），且不小于 3 个桶，
            # 保证"没监测的时段"折线断开而不是硬连成一条斜线。
            interval = float(c.get("stat_interval_s", 1.0))
            self.day._gap_s = max(interval * 3, bucket_s * 3)
            lo, hi = history.day_bounds_utc(d)
            self.day.set_data(series, events, pauses, history.epoch(lo), history.epoch(hi),
                              (c.get("quiet_max_db", 40), c.get("tolerance_max_db", 50),
                               c.get("whisper_max_db", 60), c.get("talk_max_db", 70)))
            if points:
                vals = [v for _, v in points]
                self.summary.setText(
                    f"{d}：采样 {len(points)} 点，事件 {len(events)} 个，暂停 {len(pauses)} 段，"
                    f"均值 {sum(vals)/len(vals):.1f} dB，峰值 {max(vals):.1f} dB")
            else:
                self.summary.setText(f"{d}：无数据（当天没有监测记录）")
        except Exception as exc:  # noqa: BLE001 读库失败不能拖垮界面
            self.summary.setText(f"{d}：加载失败：{exc}")

    def _chart_dir(self) -> Path:
        d = self._app.get_data_dir() / "Charts" / self._date_str()
        d.mkdir(parents=True, exist_ok=True)
        return d

    def render_day_png(self, path=None, width: int = 2400, height: int = 900) -> Path:
        """把全天图渲染为 PNG（无对话框，可被 offscreen 自检直接调用）。

        导出按高分辨率离屏渲染整段全天（默认 2400x900），刻度与曲线都清晰可读，
        而不是截取屏幕上那个小控件。
        """
        if not self._day_points:
            self.load_day()
        if path is None:
            stamp = datetime.now(timezone.utc).strftime("%H%M%S")
            path = self._chart_dir() / f"全天_{self._date_str()}_{stamp}.png"
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # 用独立副本渲染，避免改动界面上的缩放状态
        tmp = DayChartWidget()
        tmp._series, tmp._events, tmp._pauses = self.day._series, self.day._events, self.day._pauses
        tmp._t0, tmp._t1 = self.day._t0, self.day._t1
        tmp._bands, tmp._gap_s = self.day._bands, self.day._gap_s
        tmp.reset_zoom()
        pm = tmp.render_pixmap(width, height)
        if not pm.save(str(path), "PNG"):
            raise RuntimeError("PNG 写入失败")
        return path

    def save_day_csv(self, path=None) -> Path:
        """导出当日原始采样 CSV（无对话框）。"""
        if not self._day_points:
            self.load_day()
        if path is None:
            stamp = datetime.now(timezone.utc).strftime("%H%M%S")
            path = self._chart_dir() / f"全天_{self._date_str()}_{stamp}.csv"
        return history.export_points_csv(self._day_points, path)

    def export_png(self) -> None:
        try:
            path = self.render_day_png()
            QMessageBox.information(self, "导出完成", f"图表已保存：\n{path}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", f"{exc}\n请检查数据目录权限。")

    def export_csv(self) -> None:
        try:
            path = self.save_day_csv()
            QMessageBox.information(self, "导出完成",
                                    f"原始统计已保存（{len(self._day_points)} 行）：\n{path}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))

    def prune(self) -> None:
        days = int(self._cfg.get("retention_days", 90))
        if QMessageBox.question(
                self, "确认清理",
                f"将删除 {days} 天前的音量原始记录（事件与统计结论保留）。继续？") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            n = history.prune_records(self._app.repo, days)
            QMessageBox.information(self, "清理完成", f"已删除 {n} 条旧音量记录。")
            self.load_day()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "清理失败", str(exc))

    # ---------------- 事件回调 ----------------
    def _band(self, db: float) -> str:
        """按当前分贝实时判档。

        模块只在“有噪音事件进行中”时才给出 tier，安静时为空——而安静是常态，
        直接显示就会长期是“—”。这里按配置阈值即时判定，界面始终有档位可看。
        """
        c = self._cfg
        if db <= float(c.get("quiet_max_db", 40)):
            return "quiet"
        if db <= float(c.get("tolerance_max_db", 50)):
            return "tolerance"
        if db <= float(c.get("whisper_max_db", 60)):
            return "whisper"
        if db <= float(c.get("talk_max_db", 70)):
            return "talk"
        return "loud"

    def _on_volume(self, ev) -> None:
        """实时刷新节流：数据每次都入队，但重绘/文本/style 最多 ~10Hz。

        卡顿根因：audio.volume 高频事件里每次都 setStyleSheet（触发全量样式重算）
        + curve.update()（全窗口重绘）。改为按时间节流，视觉上依旧连贯，CPU 大幅下降。
        会话结束后忽略残留的排队事件（否则停止后界面还在跳数字）。
        """
        if getattr(self, "_stopped", False):
            return
        try:
            db = float(ev.payload.get("db", 0.0))
            tier = ev.payload.get("tier") or self._band(db)
            now = time.monotonic()
            # 数据始终入队（供全天/导出一致），但只在节流窗口到点时重绘曲线
            repaint = (now - self._last_ui_push) >= 0.1
            self.curve.push(db, repaint=repaint)
            if not repaint:
                return
            self._last_ui_push = now
            self.big.setText(f"{db:.0f}")
            # 仅当颜色真正变化时才 setStyleSheet，避免每次事件触发样式重算
            color = TIER_COLORS.get(tier, "#fff")
            if getattr(self, "_last_color", None) != color:
                self._last_color = color
                self.big.setStyleSheet(
                    f"font-size:34px;font-weight:bold;color:{color};")
            self.tier.setText(f"档位：{TIER_LABELS.get(tier, '—')}")
            self.mode.setText(
                f"模式：{'早读/晚诵' if ev.payload.get('mode') == 'reading' else '自习监测'}")
        except Exception:  # noqa: BLE001 面板回调不得反噬总线
            pass

    def _line(self, text: str) -> None:
        self.events.insertItem(0, text)
        while self.events.count() > 200:
            self.events.takeItem(self.events.count() - 1)

    def _on_started(self, ev) -> None:
        p = ev.payload
        self._line(f"▶ 开始 [{p.get('label')}] {p.get('db')} dB")

    def _on_ended(self, ev) -> None:
        p = ev.payload
        self._line(f"■ 结束 [{p.get('label')}] 时长 {p.get('duration_s')}s "
                   f"峰值 {p.get('max_db')} dB")

    def _on_remind(self, ev) -> None:
        self._line(f"♪ 音量偏低提醒（当前 {ev.payload.get('db')} dB，"
                   f"目标 {ev.payload.get('target_db')} dB）")

    def _on_read_ok(self, ev) -> None:
        self._line(f"✓ 朗读达标 {ev.payload.get('duration_s')}s")

    def _on_dev_err(self, ev) -> None:
        self._line(f"⚠ 设备异常：{ev.payload.get('reason')}")

    def _on_session_end(self, _ev) -> None:
        """会话结束：明确显示"已停止"，并忽略总线里残留的排队事件。"""
        self._stopped = True
        self.big.setText("—")
        self.tier.setText("档位：已停止")
        self.mode.setText("模式：—")
        self._line("— 已停止，可在「全天曲线」查看当日结果 —")
        try:
            self.load_day()          # 结束后自动刷新当天曲线
        except Exception:  # noqa: BLE001
            pass

    def _on_session_started(self, _ev) -> None:
        """新会话开始：解除停止态，恢复实时显示。"""
        self._stopped = False
        self.tier.setText("档位：—")
        self.mode.setText("")

    def _on_state_changed(self, ev) -> None:
        """会话进入 RUNNING 时解除停止态（覆盖再次启动的情形）。"""
        try:
            if str(ev.payload.get("to", "")).endswith("RUNNING"):
                self._on_session_started(ev)
        except Exception:  # noqa: BLE001
            pass
