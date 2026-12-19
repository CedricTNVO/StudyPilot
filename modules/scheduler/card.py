"""任务调度总览卡片。显示计划数量与下一次运行时间。"""
from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from modules.scheduler.plans import next_fire, weekday_zh


class SchedulerCard(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self._inst = app.modules._registry["scheduler"].instance
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.count = QLabel("计划：0 条")
        self.next = QLabel("下次运行：—")
        self.next.setWordWrap(True)
        self.next.setStyleSheet("color:#78909c;")
        lay.addWidget(self.count)
        lay.addWidget(self.next)
        self.refresh()

    def refresh(self) -> None:
        try:
            rows = self._inst.list_schedules()
            enabled = [r for r in rows if r.get("enabled")]
            self.count.setText(f"计划：{len(enabled)} 条启用 / {len(rows)} 条")
            soon = None
            for r in enabled:
                try:
                    nxt = next_fire(r)
                except Exception:  # noqa: BLE001
                    nxt = None
                if nxt and (soon is None or nxt < soon[0]):
                    soon = (nxt, r)
            if soon:
                dt, r = soon
                self.next.setText(
                    f"下次：{dt.strftime('%m-%d %H:%M')} · {r.get('name', '')}\n"
                    f"（{weekday_zh(r.get('weekdays'))}）")
            else:
                self.next.setText("下次运行：暂无启用的计划")
        except Exception as exc:  # noqa: BLE001
            self.next.setText(f"读取计划失败：{exc}")
