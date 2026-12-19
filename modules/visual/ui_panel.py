"""视觉辅助面板（阶段四）。

三类判定：离席 / 疑似睡着（5 分钟）/ 确认睡着（10 分钟）。
拍照留存需**单独授权**（默认关闭），仅在确认睡着那一刻拍一张，带保留期自动清理。
"""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QListWidget, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from modules.visual.card import FrameView

STATE_ZH = {
    "normal": "正常（有人在活动）",
    "away": "画面里没人（离席）",
    "sleep_suspect": "很久没动静了，疑似睡着",
    "sleep_confirmed": "确认睡着（长时间完全不动）",
}


class VisualPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self._inst = app.modules._registry["visual"].instance
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "功能：判断画面里有没有人。\n"
            "· 画面里没人 → 记一条「离席」\n"
            "· 有人但 5 分钟完全不动 → 记「疑似睡着」\n"
            "· 有人但 10 分钟完全不动 → 记「确认睡着」，并自动拍一张照片"))
        lay.addWidget(QLabel(
            "离席怎么判：摄像头每 1 秒取一帧，用本地人体骨架模型找人的肩膀、鼻子等关键点；"
            "连续 30 秒都找不到人，才算离席（避免你只是暂时低头或侧身就被误判）。\n"
            "睡着怎么判：画面里有人，并且画面连续 5 / 10 分钟没有任何变化。趴着但还在动（翻书、写字）不算。\n"
            "不认人、不记录是谁、不判断情绪。照片保留 7 天后自动删除，导出诊断包时不包含照片。"))

        bar = QHBoxLayout()
        self.consent = QCheckBox("我已知晓并同意开启摄像头")
        self.consent.setChecked(bool(self._inst._cfg.get("consent_granted", False)))
        self.consent.stateChanged.connect(self._on_consent)
        bar.addWidget(self.consent)
        self.snap = QCheckBox("确认睡着时自动拍照留存（默认开）")
        self.snap.setChecked(bool(self._inst._cfg.get("snapshot_on_sleep", True)))
        self.snap.stateChanged.connect(self._on_snapshot_toggle)
        bar.addWidget(self.snap)
        lay.addLayout(bar)

        self.status = QLabel("状态：未启用")
        lay.addWidget(self.status)
        self.now = QLabel("当前：—")
        self.now.setStyleSheet("font-weight:bold;")
        lay.addWidget(self.now)

        lay.addWidget(QLabel("摄像头当前画面（仅本机显示）："))
        self.view = FrameView()
        self.view.setMinimumHeight(240)
        lay.addWidget(self.view, 2)

        b_sim = QPushButton("模拟运行（无需摄像头）")
        b_sim.clicked.connect(self._simulate)
        b_stop = QPushButton("停止采集")
        b_stop.clicked.connect(self._stop)
        b_photos = QPushButton("查看睡着照片")
        b_photos.clicked.connect(self._show_photos)
        b_prune = QPushButton("清理旧记录")
        b_prune.clicked.connect(self._prune)
        row = QHBoxLayout()
        for b in (b_sim, b_stop, b_photos, b_prune):
            row.addWidget(b)
        lay.addLayout(row)

        lay.addWidget(QLabel("检测记录："))
        self.events = QListWidget()
        lay.addWidget(self.events, 1)

        app.bus.subscribe("visual.frame", self._on_frame, mode="ui", owner="visual-panel")
        app.bus.subscribe("visual.away_started", self._on_away, mode="ui", owner="visual-panel")
        app.bus.subscribe("visual.away_ended", self._on_away_end, mode="ui", owner="visual-panel")
        app.bus.subscribe("visual.sleep_suspect", self._on_suspect, mode="ui", owner="visual-panel")
        app.bus.subscribe("visual.sleep_confirmed", self._on_confirmed, mode="ui",
                          owner="visual-panel")
        app.bus.subscribe("visual.sleep_ended", self._on_sleep_end, mode="ui", owner="visual-panel")
        app.bus.subscribe("visual.error", self._on_error, mode="ui", owner="visual-panel")

    def _on_frame(self, ev) -> None:
        try:
            pv = getattr(self._inst, "latest_preview", lambda: None)()
            if pv:
                self.view.set_frame(pv[0], pv[1], pv[2])
            else:
                self.view.set_frame(int(ev.payload.get("w", 0)), int(ev.payload.get("h", 0)),
                                    ev.payload.get("data") or [])
        except Exception:  # noqa: BLE001
            pass

    def _on_consent(self, _state):
        granted = self.consent.isChecked()
        self._app.config.set_module("visual", "consent_granted", granted)
        self._inst._cfg["consent_granted"] = granted
        self._inst._consent = granted
        if granted:
            self._app.enable("visual")
            self.status.setText("状态：已授权，摄像头可以开始工作（点下面按钮启动）")
        else:
            if self._inst._state.value == "RUNNING":
                self._inst.stop("consent_revoked")
            self._app.disable("visual")
            self.status.setText("状态：未授权，摄像头没有在工作")

    def _on_snapshot_toggle(self, _state):
        """拍照留存开关（普通设置项，不需要授权）。"""
        on = self.snap.isChecked()
        self._app.config.set_module("visual", "snapshot_on_sleep", on)
        self._inst._cfg["snapshot_on_sleep"] = on
        self._inst._snapshot_enabled = on

    def _simulate(self):
        """启动采集。必须走门面，不能直接调模块实例。

        直接调 inst.start() 会绕过模块管理器：注册表状态不更新，
        结果是总览卡片显示"没启动"，但模块其实在跑、还在出画面，
        而且在卡片上点停止也停不掉。
        """
        if not self._inst._consent:
            QMessageBox.warning(self, "还没授权", "请先勾选上面的同意框。")
            return
        self._app.config.set_module("visual", "simulate", True)
        self._inst._cfg["simulate"] = True
        ok = self._app.start_module("visual")
        self.status.setText("状态：模拟运行中" if ok else "状态：启动失败（请查看日志）")

    def _stop(self):
        """停止采集。同样走门面，保证卡片与面板状态一致。"""
        self._app.stop_module("visual")
        self.status.setText("状态：已停止采集")
        self.now.setText("当前：—")

    def _make_ctx(self):
        return self._app.modules._make_ctx(
            self._app.modules._registry["visual"],
            getattr(self._app.session, "active_session_id", "") or "", {})

    def _show_photos(self):
        shots = self._inst.list_snapshots()
        if not shots:
            QMessageBox.information(self, "暂无照片", "还没有保存过睡着照片。")
            return
        text = "\n".join(f"{s['at']}  {s['path']}" for s in shots[:20])
        QMessageBox.information(self, f"睡着照片（共 {len(shots)} 张）",
                                f"以下路径可用图片查看器打开：\n\n{text}")

    def _prune(self):
        n = self._inst.prune()
        QMessageBox.information(self, "清理完成", f"已清理 {n} 条旧记录（含过期照片）。")

    # ---------------- 事件 ----------------
    def _on_away(self, ev):
        self.now.setText(STATE_ZH["away"])
        self.events.insertItem(0, "▶ 画面里没人了（离席）")

    def _on_away_end(self, ev):
        self.now.setText(STATE_ZH["normal"])
        self.events.insertItem(0, f"■ 人回来了（离开 {ev.payload.get('duration_s')} 秒）")

    def _on_suspect(self, ev):
        self.now.setText(STATE_ZH["sleep_suspect"])
        self.events.insertItem(0, "▶ 很久没动静，疑似睡着（仅供参考）")

    def _on_confirmed(self, ev):
        self.now.setText(STATE_ZH["sleep_confirmed"])
        snap = "，已拍照" if ev.payload.get("snapshot") else ""
        self.events.insertItem(0, f"▶ 确认睡着（长时间完全不动{snap}）")

    def _on_sleep_end(self, ev):
        self.now.setText(STATE_ZH["normal"])
        self.events.insertItem(0, f"■ 动了，这一觉睡了 {ev.payload.get('duration_s')} 秒")

    def _on_error(self, ev):
        self.events.insertItem(0, f"⚠ 出错：{ev.payload.get('reason')}")
