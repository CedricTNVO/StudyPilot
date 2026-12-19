"""音频监测总览卡片（模块自带，供图形化总览使用）。

包含迷你实时曲线（与音频页同款档位色带），只订阅事件刷新，不轮询数据库。
由清单 card 字段声明、框架动态加载。
"""
from __future__ import annotations

from collections import deque

from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ui.labels import module_state_zh

TIER_ZH = {"quiet": "安静自习", "tolerance": "耳语/翻书", "whisper": "低声说话",
           "talk": "明显交谈", "loud": "严重吵闹", "": "—"}
TIER_COLORS = {"quiet": "#2e7d32", "tolerance": "#7cb342", "whisper": "#f9a825",
               "talk": "#ef6c00", "loud": "#c62828", "": "#546e7a"}
Y_LO, Y_HI = 20.0, 100.0


class MiniCurve(QWidget):
    """迷你曲线：档位色带 + 最近采样折线。"""

    def __init__(self, points: int = 60):
        super().__init__()
        self.setMinimumHeight(70)
        self._vals = deque(maxlen=points)
        self._bands = (40.0, 50.0, 60.0, 70.0)

    def set_bands(self, quiet, tolerance, whisper, talk) -> None:
        self._bands = (float(quiet), float(tolerance), float(whisper), float(talk))
        self.update()

    def push(self, db: float) -> None:
        self._vals.append(float(db))
        self.update()

    def clear(self) -> None:
        self._vals.clear()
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
        if len(self._vals) >= 2:
            step = w / max(1, self._vals.maxlen - 1)
            p.setPen(QPen(QColor("#ffffff"), 1.5))
            prev = None
            for i, v in enumerate(self._vals):
                x = int(i * step)
                y = int(h - (max(Y_LO, min(Y_HI, v)) - Y_LO) / (Y_HI - Y_LO) * h)
                if prev:
                    p.drawLine(prev[0], prev[1], x, y)
                prev = (x, y)
        p.end()


class AudioCard(QWidget):
    """显示当前音量、档位、迷你曲线与模块状态。"""

    def __init__(self, app):
        super().__init__()
        self._app = app
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)

        self.big = QLabel("—")
        self.big.setStyleSheet("font-size:24px;font-weight:bold;")
        self.tier = QLabel("档位：未启动")
        self.state = QLabel("")
        self.state.setStyleSheet("color:#78909c;")
        lay.addWidget(self.big)
        lay.addWidget(self.tier)
        self.curve = MiniCurve()
        try:
            c = app.get_module_config("audio")
            self.curve.set_bands(c.get("quiet_max_db", 40), c.get("tolerance_max_db", 50),
                                 c.get("whisper_max_db", 60), c.get("talk_max_db", 70))
        except Exception:  # noqa: BLE001
            pass
        lay.addWidget(self.curve, 1)
        lay.addWidget(self.state)

        app.bus.subscribe("audio.volume", self._on_volume, mode="ui", owner="card-audio")
        app.bus.subscribe("session.stopped", self._on_end, mode="ui", owner="card-audio")
        app.bus.subscribe("module.state_changed", self._on_module_state, mode="ui",
                          owner="card-audio")
        self.refresh()

    def _on_volume(self, ev) -> None:
        try:
            db = float(ev.payload.get("db", 0.0))
            tier = ev.payload.get("tier") or ""
            self.big.setText(f"{db:.0f} dB")
            self.big.setStyleSheet(
                f"font-size:24px;font-weight:bold;color:{TIER_COLORS.get(tier, '#fff')};")
            self.tier.setText(f"档位：{TIER_ZH.get(tier, '—')}")
            self.curve.push(db)
        except Exception:  # noqa: BLE001
            pass

    def _on_end(self, _ev) -> None:
        self.big.setText("—")
        self.tier.setText("档位：已停止")

    def _on_module_state(self, ev) -> None:
        if ev.payload.get("module_id") == "audio":
            self.refresh()

    def refresh(self) -> None:
        m = next((x for x in self._app.list_modules() if x["module_id"] == "audio"), None)
        if m:
            self.state.setText(f"状态：{module_state_zh(m.get('state'))}")
