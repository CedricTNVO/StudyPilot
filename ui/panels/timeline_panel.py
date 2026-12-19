"""事件时间轴面板（技术规范 §11.2）。订阅通用事件，按时间列出会话/模块/错误动作。

不绑定任何具体业务模块 id —— 通过通配 + 末段名过滤实现（保持 §12 无侵入不变量）。

- 顶部「总览」：当前会话状态 + 各模块状态 + 本次事件计数（无数据时也看得见内容）
- 列表：无事件时显示提示文字，而不是一片空白
- 所有订阅使用 mode="ui"：必须投递到 Qt 主线程，否则在 Dispatcher 线程改控件会崩溃
"""
from __future__ import annotations

from PySide6.QtWidgets import QLabel, QListWidget, QVBoxLayout, QWidget

from ui.labels import fmt_time, module_state_zh, session_state_zh

EMPTY_HINT = "暂无事件 —— 点击顶部「启动」开始监测"

_EVENT_ZH = {
    "session.created": "会话已创建",
    "session.state_changed": "会话状态变更",
    "session.paused": "会话已暂停",
    "session.resumed": "会话已恢复",
    "session.stopped": "会话已结束",
    "module.state_changed": "模块状态变更",
    "module.error": "模块出错",
}
# 末段名 -> 中文（覆盖各模块自己的事件命名，如 "<模块>.event_started"）
_LAST_ZH = {
    "event_started": "事件开始",
    "event_ended": "事件结束",
    "device_error": "设备异常",
    "simulated_event": "模拟事件",
}


def _is_activity(ev_type: str) -> bool:
    """通用判定：核心事件 + 任意模块的事件/错误类事件，不绑定具体模块 id。

    注意：不能只判断 endswith(".event")，否则 "<模块>.event_started" 这类
    "事件开始/结束"会被整体漏掉（曾导致运行期间时间轴一片空白）。
    """
    if ev_type.startswith(("session.", "module.", "error.")):
        return True
    last = ev_type.rsplit(".", 1)[-1]
    return last.endswith(("error", "tick")) or "event" in last


def _describe(ev) -> str:
    """把事件转成一句人话。"""
    p = ev.payload
    if ev.type.startswith("error."):
        return f"错误 {p.get('code')}（{p.get('module')}）"
    zh = _EVENT_ZH.get(ev.type)
    if zh is None:
        last = ev.type.rsplit(".", 1)[-1]
        zh = _LAST_ZH.get(last, ev.type)
    to = p.get("to")
    if to is not None:
        target = session_state_zh(to) if ev.type.startswith("session.") else module_state_zh(to)
        return f"{zh} → {target}"
    if p.get("label"):
        return f"{zh} [{p.get('label')}]"
    return zh


class TimelinePanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self._app = app
        self._count = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        self.overview = QLabel()
        self.overview.setWordWrap(True)
        self.overview.setStyleSheet("padding:6px 8px;background:#1b2127;color:#cfd8dc;")
        lay.addWidget(self.overview)

        self.list = QListWidget()
        lay.addWidget(self.list, 1)

        app.bus.subscribe("*", self._on_event, mode="ui", owner="ui",
                          predicate=lambda e: _is_activity(e.type))

        self._show_empty_if_needed()
        self.refresh_overview()

    # ---------------- 总览 ----------------
    def refresh_overview(self) -> None:
        try:
            mods = self._app.list_modules()
            mod_txt = "　".join(f"{m.get('title')}（{module_state_zh(m.get('state'))}）"
                               for m in mods) or "无"
            self.overview.setText(
                f"会话：{self._session_text()}　|　模块：{mod_txt}　|　本次事件：{self._count} 条")
        except Exception as exc:  # noqa: BLE001 总览失败不影响时间轴
            self.overview.setText(f"总览暂不可用：{exc}")

    def _session_text(self) -> str:
        sess = getattr(self._app, "session", None)
        state = getattr(getattr(sess, "_sm", None), "current", None)
        if state is None:
            return "未开始（点顶部「启动」）"
        return session_state_zh(state)

    # ---------------- 时间轴 ----------------
    def _show_empty_if_needed(self) -> None:
        if self.list.count() == 0:
            self.list.addItem(EMPTY_HINT)

    def _clear_empty_hint(self) -> None:
        if self.list.count() == 1:
            item = self.list.item(0)
            if item is not None and item.text() == EMPTY_HINT:
                self.list.clear()

    def _on_event(self, ev) -> None:
        try:
            self._clear_empty_hint()
            self.list.addItem(f"[{fmt_time(ev.timestamp)}] {_describe(ev)}")
            self.list.scrollToBottom()          # QListWidget 有此方法（QPlainTextEdit 没有）
            self._count += 1
            self.refresh_overview()
        except Exception:  # noqa: BLE001 面板回调不得反噬总线
            pass
