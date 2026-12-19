"""无头界面自检：真实构造全部 Qt 界面并驱动事件循环，验证 UI 代码可用 + PNG/CSV 能渲染。

这是打包前的关键一步：PySide6 界面此前只能做语法检查，本脚本让它真正跑起来。

用法：
    python scripts/smoke_ui.py                 # 自动使用 offscreen
    python scripts/smoke_ui.py --show          # 有显示器时真弹出窗口肉眼看
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["STUDYPILOT_SIMULATE"] = "1"          # 无麦克风也能跑通音频链路

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core.application import Application  # noqa: E402
from ui.labels import fmt_time, module_state_zh, session_state_zh  # noqa: E402
from ui.main_window import build_window  # noqa: E402
from ui.panels.timeline_panel import EMPTY_HINT, _is_activity  # noqa: E402

RESULTS: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))


def pump(qapp, seconds: float) -> None:
    """推进 Qt 事件，让 UI 模式订阅回调真正执行。"""
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.03)
    qapp.processEvents()


def _tab(win, cls_name: str):
    return next((win.tabs.widget(i) for i in range(win.tabs.count())
                 if type(win.tabs.widget(i)).__name__ == cls_name), None)


def main() -> int:
    show = "--show" in sys.argv
    data = Path(tempfile.mkdtemp(prefix="sp_ui_"))
    defaults = json.loads((ROOT / "config" / "defaults.json").read_text(encoding="utf-8"))

    app = Application(data, defaults=defaults, module_search_paths=[str(ROOT / "modules")])
    qapp = QApplication.instance() or QApplication(sys.argv)
    if show:
        os.environ.pop("QT_QPA_PLATFORM", None)

    # 0) 文案映射（纯函数，先验）
    check("会话状态中文化", session_state_zh("ABORTED") == "异常中止"
          and session_state_zh("NOT_STARTED") == "未开始", session_state_zh("ABORTED"))
    check("模块状态中文化", module_state_zh("IDLE") == "待机"
          and module_state_zh("RUNNING") == "运行中", module_state_zh("IDLE"))
    ts = fmt_time("2026-12-18T18:48:39.504Z")
    check("时间戳转本机可读格式", re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", ts) is not None, ts)
    check("时间轴过滤覆盖事件开始/结束", _is_activity("x.event_started")
          and _is_activity("x.event_ended") and not _is_activity("x.volume"),
          "volume 被排除，避免刷屏")

    # 1) 窗口装配
    win = build_window(app)
    win.show()
    check("主窗口构建成功", win.isVisible(), f"tabs={win.tabs.count()}")

    titles = [win.tabs.tabText(i) for i in range(win.tabs.count())]
    check("模块面板动态加入标签页", "音频监测" in titles, ",".join(titles))
    check("固定面板齐全", all(t in titles for t in ("总览", "事件时间轴", "日志", "设置")))

    # 1b) 图形化总览：卡片存在、可添加/删除
    dash = _tab(win, "DashboardPanel")
    check("总览卡片已生成", dash is not None and len(dash._cards) > 0,
          f"卡片={list(dash._cards.keys()) if dash else []}")
    if dash:
        first = next(iter(dash._cards))
        n0 = len(dash._cards)
        dash.remove_card(first)
        check("可删除卡片", len(dash._cards) == n0 - 1, f"{n0} -> {len(dash._cards)}")
        re_added = dash.add_card(first)
        check("可重新添加卡片", re_added and len(dash._cards) == n0,
              f"恢复 {len(dash._cards)} 张")
        check("卡片可跳转模块", callable(dash._on_open))

    # 2) 启动前：不应是空白页
    tl = _tab(win, "TimelinePanel")
    check("时间轴启动前显示空状态提示",
          tl is not None and tl.list.count() == 1 and tl.list.item(0).text() == EMPTY_HINT)
    check("时间轴总览区有内容", tl is not None and "会话：" in tl.overview.text(),
          tl.overview.text()[:60] if tl else "")
    panel = win.panels.get("audio")
    check("音频面板未启动时给出提示", panel is not None and "未启动" in panel.tier.text(),
          panel.tier.text() if panel else "")

    # 3) 主线程投递（关键回归：mode="ui" 必须真的回到 Qt 主线程）
    main_ident = threading.get_ident()
    probe: list = []
    app.bus.subscribe("session.state_changed", lambda e: probe.append(threading.get_ident()),
                      mode="ui", owner="probe")

    # 4) 启动会话并驱动事件
    sid = app.start_session("self_study", "界面自检",
                            {"audio": {"window_s": 0.1, "stat_interval_s": 0.3}})
    check("会话启动", bool(sid), sid[:8] if sid else "")
    pump(qapp, 3.0)

    check("UI 回调在主线程执行", bool(probe) and all(i == main_ident for i in probe),
          f"{len(probe)} 次回调，线程一致={all(i == main_ident for i in probe) if probe else False}")

    badge = win.control.badge.text()
    check("控制条状态随事件刷新(中文)", "进行中" in badge, badge)

    # 5) 音频面板实际收到数据
    check("音频面板已实例化", panel is not None)
    if panel:
        big = panel.big.text()
        check("音频仪表已更新(非初始—)", big != "—", f"当前={big}")
        check("实时曲线有采样点", len(panel.curve._vals) > 0, f"{len(panel.curve._vals)} 点")
        check("档位文字已更新", any(k in panel.tier.text() for k in
                                  ("安静自习", "耳语", "低声说话", "明显交谈", "严重吵闹")),
              panel.tier.text())

        # 6) 切到「全天曲线」自动加载（原来必须手动点「加载」）
        panel.tabs.setCurrentIndex(1)
        pump(qapp, 0.5)
        check("切到全天曲线自动加载", "采样" in panel.summary.text() or "无数据" in panel.summary.text(),
              panel.summary.text()[:60])

        # 7) 全天曲线：渲染 PNG + 导出 CSV
        n = len(panel._day_points)
        check("全天数据加载", n > 0, f"{n} 个采样点")
        try:
            png = panel.render_day_png(data / "Charts" / "ui_smoke.png")
            check("PNG 真实渲染并写盘", png.exists() and png.stat().st_size > 1000,
                  f"{png.stat().st_size} bytes")
        except Exception as exc:  # noqa: BLE001
            check("PNG 真实渲染并写盘", False, str(exc))
        try:
            csvp = panel.save_day_csv(data / "Charts" / "ui_smoke.csv")
            head = csvp.read_text(encoding="utf-8-sig").splitlines()[0]
            check("CSV 导出", csvp.exists() and head == "ts,display_db", head)
        except Exception as exc:  # noqa: BLE001
            check("CSV 导出", False, str(exc))

        # 8) 暂停/恢复在界面上生效
        app.pause()
        pump(qapp, 0.6)
        check("暂停后控制条显示已暂停", "已暂停" in win.control.badge.text(),
              win.control.badge.text())
        app.resume()
        pump(qapp, 0.6)
        check("恢复后控制条显示进行中", "进行中" in win.control.badge.text(),
              win.control.badge.text())
        app.stop("ui_smoke")
        pump(qapp, 0.6)
        check("停止后控制条显示已结束", "已结束" in win.control.badge.text(),
              win.control.badge.text())

    # 9) 注入一条错误事件：日志面板不得抛异常（否则报错->写日志->再报错 死循环）
    before = len([r for r in app.repo.error_reports.list() if r["code"] == "BUS_HANDLER"])
    app.error.report(code="UI_SMOKE_INJECT", module="ui", severity="warning", message="自检注入")
    pump(qapp, 0.8)
    after = [r for r in app.repo.error_reports.list() if r["code"] == "BUS_HANDLER"]
    check("日志面板不再抛异常(无 BUS_HANDLER 刷屏)", len(after) == before, f"新增 {len(after) - before} 条")
    lp = _tab(win, "LogPanel")
    check("日志面板收到注入的错误", lp is not None and "UI_SMOKE_INJECT" in lp.view.toPlainText())

    # 10) 时间轴内容
    if tl:
        items = [tl.list.item(i).text() for i in range(tl.list.count())]
        check("时间轴面板收到事件行", len(items) > 0, f"{len(items)} 行")
        check("时间轴空状态提示已清除", EMPTY_HINT not in items)
        check("时间轴出现中文状态行", any("状态变更" in t or "会话" in t for t in items),
              items[0][:50] if items else "")

    st = _tab(win, "SettingsPanel")
    if st:
        from PySide6.QtCore import Qt as _Qt
        mids = [st.module_list.item(i).data(_Qt.ItemDataRole.UserRole)
                for i in range(st.module_list.count())]
        check("设置页按模块分类列出", "audio" in mids and "__system__" in mids,
              f"条目={','.join([str(m) for m in mids])}")
        # 选中 audio 模块后右侧应渲染出分组参数
        for i in range(st.module_list.count()):
            if st.module_list.item(i).data(_Qt.ItemDataRole.UserRole) == "audio":
                st.module_list.setCurrentRow(i)
                break
        pump(qapp, 0.2)
        check("设置页选中模块后渲染参数", len(st._editors) > 0, f"参数项={len(st._editors)}")
        # 关键回归：控件必须真的挂在详情区布局上（曾因重复 new 布局导致空白）
        from PySide6.QtWidgets import QGroupBox as _QGB
        groups = len(st._detail_body.findChildren(_QGB))
        check("设置页模块详情真正渲染(非空白)", groups > 0, f"分组框={groups}")
        # 逐个模块切换都必须有内容
        blank = []
        for i in range(st.module_list.count()):
            mid = st.module_list.item(i).data(_Qt.ItemDataRole.UserRole)
            st.module_list.setCurrentRow(i)
            pump(qapp, 0.05)
            if len(st._detail_body.findChildren(_QGB)) == 0 and \
                    len(st._detail_body.findChildren(type(st._detail_body))) == 0:
                blank.append(mid)
        check("设置页所有条目都有内容", not blank, f"空白={blank or '无'}")

    # 11) 功能中心树：模块节点状态中文化 + 点击切换面板
    def _leaf_texts(tree):
        out = []
        def walk(parent):
            for i in range(parent.childCount()):
                it = parent.child(i)
                if it.childCount() == 0:
                    out.append(it.text(0))
                walk(it)
        walk(tree.invisibleRootItem())
        return out
    nav_items = _leaf_texts(win.nav)
    check("功能中心树节点状态中文化",
          any(("待机" in t or "运行中" in t or "已停止" in t or "停用" in t)
              for t in nav_items) and nav_items, ";".join(nav_items))
    # 点击"设置"节点应切到设置面板
    st_item = win._find_item("settings")
    if st_item is not None:
        win.nav.setCurrentItem(st_item)
    pump(qapp, 0.1)
    check("点击功能中心节点切换面板",
          st_item is not None and win.tabs.currentIndex() == win._tab_index["settings"],
          f"current={win.tabs.currentIndex()} expected={win._tab_index.get('settings')}")

    # 12) 悬挂会话恢复对话框可构建
    app2 = Application(data, defaults=defaults, module_search_paths=[str(ROOT / "modules")])
    from ui.panels.recovery_dialog import RecoveryDialog
    dlg = RecoveryDialog(app2)
    check("恢复对话框可构建", dlg.table is not None, f"待处理={len(app2.pending_recovery())}")
    app2.shutdown()

    passed = sum(1 for _n, ok, _d in RESULTS if ok)
    print("-" * 56)
    print(f"界面自检: {passed}/{len(RESULTS)} 通过")
    app.shutdown()
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
