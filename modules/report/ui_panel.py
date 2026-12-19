"""数据报告面板（阶段五）。生成客观统计报告，同时展示规则结论（可关闭）。"""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QTextEdit, QVBoxLayout, QWidget)


# 事件类型中文名（统计里出现的是内部标识，这里翻译成看得懂的词）
EVENT_ZH = {
    "quiet": "安静",
    "tolerance": "耳语/翻书",
    "whisper": "低声说话",
    "talk": "明显交谈",
    "loud": "严重吵闹",
    "low_volume": "音量过低",
    "pause": "暂停",
    "away": "离席",
    "sleep_suspect": "疑似睡着",
    "sleep_confirmed": "确认睡着",
    "unknown": "未知",
}


class ReportPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self._inst = app.modules._registry["report"].instance
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "报告同时展示客观统计与可解释的规则结论；评分规则默认关闭，不把推断包装成事实。"))

        bar = QHBoxLayout()
        b_gen = QPushButton("生成当日报告")
        b_gen.clicked.connect(self.generate)
        b_trend = QPushButton("刷新趋势")
        b_trend.clicked.connect(self.show_metrics)
        self.rules_chk = QCheckBox("启用规则结论")
        self.rules_chk.setChecked(bool(self._inst._cfg.get("include_rules", False)))
        self.rules_chk.stateChanged.connect(self._toggle_rules)
        for w in (b_gen, b_trend, self.rules_chk):
            bar.addWidget(w)
        lay.addLayout(bar)

        self.view = QTextEdit()
        self.view.setReadOnly(True)
        lay.addWidget(self.view, 1)
        self.show_metrics()

    def _toggle_rules(self, _state):
        self._inst._cfg["include_rules"] = self.rules_chk.isChecked()

    def show_metrics(self):
        try:
            m = self._inst.compute()
            if not m:
                self.view.setPlainText("暂无数据")
                return
            lines = [
                f"会话数：{m.get('session_count', 0)}",
                f"计划时长：{m.get('planned_duration_s', 0):.0f} 秒",
                f"有效监测时长：{m.get('valid_duration_s', 0):.0f} 秒（排除暂停/异常）",
                f"暂停次数：{m.get('pause_count', 0)}",
                f"样本数：{m.get('sample_count', 0)}",
                f"平均音量：{m.get('mean_volume', 0)} dBFS；峰值：{m.get('peak_volume', 0)} dBFS",
                "事件：" + "、".join(
                    f"{EVENT_ZH.get(k, k)} {v} 次"
                    for k, v in (m.get('event_counts') or {}).items()) or "事件：无",
                "",
                "趋势（按日）：",
            ]
            for t in m.get("trend", []):
                lines.append(f"  {t['day']}  样本 {t['samples']}  均值 {t['mean']}  峰值 {t['peak']}")
            self.view.setPlainText("\n".join(lines))
        except Exception as exc:  # noqa: BLE001
            self.view.setPlainText(f"统计失败：{exc}")

    def generate(self):
        try:
            result = self._inst.generate()
            self.view.setPlainText(
                f"报告已生成：\n  CSV：{result.get('csv')}\n  JSON：{result.get('json')}\n"
                f"  规则版本：{result.get('rules', {}).get('version')}"
                f"（{'只出客观统计，不打分' if not result.get('rules', {}).get('enabled') else '含评分'}）")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "生成失败", str(exc))
