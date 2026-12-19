"""视觉辅助总览卡片。默认关闭；未授权时明确提示，不做采集。

含实时画面预览（低分辨率灰度，仅本机显示、不保存），让用户看得见"摄像头在看什么"。
"""
from __future__ import annotations

from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class FrameView(QWidget):
    """把 visual.frame 事件的灰度像素画出来（等比放大）。"""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(110)
        self._w = 0
        self._h = 0
        self._img: QImage | None = None

    def set_frame(self, w: int, h: int, data) -> None:
        """显示一帧灰度画面。data 可以是 bytes（快）或 int 列表（兼容旧路径）。"""
        try:
            if w <= 0 or h <= 0 or len(data) != w * h:
                return
            if isinstance(data, (bytes, bytearray, memoryview)):
                buf = bytes(data)
            else:
                buf = bytes(max(0, min(255, int(v))) for v in data)
            self._img = QImage(buf, w, h, w, QImage.Format.Format_Grayscale8).copy()
            self._w, self._h = w, h
            self.update()
        except Exception:  # noqa: BLE001
            pass

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(0, 0, self.width(), self.height(), self.palette().window())
        if self._img is None:
            p.setPen(self.palette().mid().color())
            p.drawText(0, self.height() // 2 - 8, self.width(), 20,
                       0x0084, "未在采集（未启动或未授权）")
            p.end()
            return
        p.drawImage(self.rect(), self._img)
        p.end()


class VisualCard(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self._inst = app.modules._registry["visual"].instance
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)

        self.consent = QLabel("未授权（默认关闭）")
        self.view = FrameView()
        self.note = QLabel("判断画面里有没有人：没人记离席；有人但 5/10 分钟不动记睡着。\n"
                           "不认人、不记录是谁。")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#78909c;font-size:11px;")
        lay.addWidget(self.consent)
        lay.addWidget(self.view, 1)
        lay.addWidget(self.note)

        app.bus.subscribe("visual.frame", self._on_frame, mode="ui", owner="card-visual")
        app.bus.subscribe("visual.away_started", self._on_away, mode="ui", owner="card-visual")
        app.bus.subscribe("visual.away_ended", self._on_away_end, mode="ui", owner="card-visual")
        app.bus.subscribe("visual.sleep_suspect", self._on_suspect, mode="ui", owner="card-visual")
        app.bus.subscribe("visual.sleep_confirmed", self._on_confirmed, mode="ui",
                          owner="card-visual")
        app.bus.subscribe("visual.sleep_ended", self._on_end, mode="ui", owner="card-visual")
        self.refresh()

    def _on_frame(self, ev) -> None:
        """事件只是"有新画面"的通知；像素直接从模块取，避免大数据走总线。"""
        try:
            pv = getattr(self._inst, "latest_preview", lambda: None)()
            if pv:
                self.view.set_frame(pv[0], pv[1], pv[2])
                return
            data = ev.payload.get("data") or []
            self.view.set_frame(int(ev.payload.get("w", 0)), int(ev.payload.get("h", 0)), data)
        except Exception:  # noqa: BLE001
            pass

    def _on_away(self, _ev) -> None:
        self.consent.setText("画面里没人（离席）")

    def _on_away_end(self, ev) -> None:
        self.consent.setText(f"人回来了（离开 {ev.payload.get('duration_s')} 秒）")

    def _on_suspect(self, _ev) -> None:
        self.consent.setText("很久没动静，疑似睡着（供参考）")

    def _on_confirmed(self, ev) -> None:
        snap = "，已拍照" if ev.payload.get("snapshot") else ""
        self.consent.setText(f"确认睡着{snap}（供参考）")

    def _on_end(self, ev) -> None:
        self.consent.setText(f"动了，这一觉 {ev.payload.get('duration_s')} 秒")

    def refresh(self) -> None:
        try:
            if self._inst._consent:
                self.consent.setText("已授权，正在工作")
            else:
                self.consent.setText("未授权（默认关闭，摄像头没在工作）")
        except Exception:  # noqa: BLE001
            self.consent.setText("—")
