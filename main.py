"""StudyPilot 阶段一入口（装配根之上的启动器）。

默认无界面运行，可驱动完整生命周期做冒烟演示；`--ui` 在已安装 PySide6 时启动桌面外壳。
核心契约层不依赖 Qt，故无 `--ui` 也能端到端运行与验证。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# 可选重组件（视觉辅助用的 mediapipe 及其依赖）放在 vendor_mp/，
# 源码运行时自动加入搜索路径；冻结后它们已在 bundle 内，无需处理。
_VENDOR = ROOT / "vendor_mp"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

from core.application import Application  # noqa: E402


def _resource_root() -> Path:
    """只读资源（config/、modules/）所在位置。

    源码运行 -> 项目目录；PyInstaller 冻结 -> bundle 内部（_MEIPASS）。
    """
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return ROOT


def _default_data_dir() -> Path:
    """用户数据目录：绝不能落在程序安装目录内（PRD §7.1）。

    冻结后程序可能在 Program Files 等只读位置，故默认放 %LOCALAPPDATA%。
    """
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "StudyPilot" / "Data"


def load_defaults() -> dict:
    return json.loads((_resource_root() / "config" / "defaults.json").read_text(encoding="utf-8"))


def module_search_paths() -> list:
    return [str(_resource_root() / "modules")]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="StudyPilot")
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--ui", action="store_true", help="启动 PySide6 桌面界面")
    ap.add_argument("--demo-run", action="store_true", help="无界面生命周期冒烟")
    ap.add_argument("--smoke", action="store_true",
                    help="打包后自检（无需界面/麦克风），产出 smoke_report.txt 与退出码")
    ap.add_argument("--ui-check", action="store_true",
                    help="无头界面自检：offscreen 下真实构建主窗口后立即退出（打包验证用）")
    ap.add_argument("--simulate", action="store_true",
                    help="模拟音频输入（无需麦克风，用于测试全链路）")
    ap.add_argument("--seconds", type=float, default=45.0,
                    help="模拟运行时长（秒），默认 45")
    args = ap.parse_args(argv)

    # 双击 exe 时没有任何参数：默认直接打开界面（否则窗口会一闪即退）
    if not (args.ui or args.demo_run or args.smoke or args.ui_check or args.simulate):
        args.ui = True

    if args.simulate or args.smoke:
        # 通过环境变量传递，启动器不引用任何具体模块 id（保持无侵入）
        os.environ["STUDYPILOT_SIMULATE"] = "1"

    from services.storage_service import get_anchor_dir
    data_dir = args.data_dir or get_anchor_dir() or str(_default_data_dir())
    _install_crash_log(data_dir)
    app = Application(data_dir, defaults=load_defaults(),
                      module_search_paths=module_search_paths())

    if args.smoke:
        return _smoke(app, seconds=max(6.0, args.seconds if args.seconds != 45.0 else 8.0))

    if args.ui_check:
        return _ui_check(app)

    if args.ui:
        try:
            from ui.main_window import run_ui  # 仅此时才 import PySide6
        except ImportError as exc:
            print(f"界面依赖缺失：{exc}\n请执行：pip install PySide6")
            _pause()
            return 1
        try:
            return run_ui(app)
        except Exception as exc:  # noqa: BLE001  双击运行时不让窗口静默消失
            app.error.report(code="BOOT_UI", module="ui", severity="critical", message=str(exc))
            print(f"界面启动失败：{exc}")
            print(f"诊断包：{app.export_errors([r['id'] for r in app.repo.error_reports.list()])}")
            _pause()
            app.shutdown()
            return 1

    if args.demo_run:
        return _demo_run(app)

    if args.simulate:
        return _simulate_run(app, seconds=args.seconds)

    print("StudyPilot 阶段一底座已就绪。")
    print(f"数据目录: {data_dir}")
    print(f"已注册模块: {[m['module_id'] for m in app.list_modules()]}")
    print(f"待恢复会话: {len(app.pending_recovery())}")
    print("提示: --demo-run 运行无界面生命周期冒烟；--ui 启动桌面界面（需 PySide6）。")
    app.shutdown()
    return 0


def _pause() -> None:
    """双击运行时避免错误窗口一闪即逝。"""
    try:
        input("\n按回车键退出…")
    except Exception:  # noqa: BLE001  无 stdin（重定向/服务）时忽略
        pass


_FAULT_FILE = None   # 保持句柄存活，faulthandler 需要长期打开的文件对象


def _install_crash_log(data_dir: str) -> None:
    """把未捕获异常与致命信号写进数据目录，避免闪退后无从排查。

    - sys.excepthook：Python 未捕获异常
    - faulthandler：段错误/中止等致命信号（进程直接消失时唯一能留下的线索）
    """
    import faulthandler
    import traceback
    from datetime import datetime

    global _FAULT_FILE
    log_dir = Path(data_dir) / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return

    def _hook(exc_type, exc, tb):
        try:
            with (log_dir / "crash.log").open("a", encoding="utf-8") as f:
                f.write(f"\n===== {datetime.now().isoformat(timespec='seconds')} =====\n")
                traceback.print_exception(exc_type, exc, tb, file=f)
        except Exception:  # noqa: BLE001
            pass
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _hook
    try:
        _FAULT_FILE = (log_dir / "faulthandler.log").open("a", encoding="utf-8")
        faulthandler.enable(file=_FAULT_FILE, all_threads=True)
    except Exception:  # noqa: BLE001
        pass


def _ui_check(app: Application) -> int:
    """无头界面自检：offscreen 下真实构建主窗口，用于验证打包后界面可用。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        print(f"[FAIL] PySide6 不可用: {exc}")
        return 1
    try:
        from ui.main_window import build_window
        qapp = QApplication.instance() or QApplication(sys.argv)
        win = build_window(app)
        win.show()
        qapp.processEvents()
        tabs, panels = win.tabs.count(), sorted(win.panels)
        ok = tabs >= 3 and bool(panels)

        # 关键回归：UI 模式事件必须回到 Qt 主线程执行。
        # 曾因 mode="ui" 判断失效 + 桥接信号未连接，导致界面不刷新/空白/闪退。
        import threading
        from core.contracts.events import Event
        main_ident = threading.get_ident()
        got: list = []
        app.bus.subscribe("session.state_changed",
                          lambda e: got.append(threading.get_ident()),
                          mode="ui", owner="ui-check")
        app.bus.publish(Event.make("session.state_changed", "ui-check",
                                   {"from": "NOT_STARTED", "to": "RUNNING"}))
        for _ in range(100):
            qapp.processEvents()
            if got:
                break
            time.sleep(0.02)
        delivery_ok = bool(got) and all(i == main_ident for i in got)

        print(f"[{'PASS' if ok else 'FAIL'}] 主窗口构建 platform={qapp.platformName()} "
              f"tabs={tabs} 模块面板={','.join(panels) or '无'}")
        print(f"[{'PASS' if delivery_ok else 'FAIL'}] UI 事件回到主线程 "
              f"收到={len(got)} 次")
        app.shutdown()
        return 0 if (ok and delivery_ok) else 1
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] 界面构建异常: {exc!r}")
        app.shutdown()
        return 1


def _smoke(app: Application, seconds: float = 8.0) -> int:
    """打包后自检：不需要界面也不需要麦克风，验证资源路径/迁移/模块加载/落库/导出。"""
    from database.connection import get_version

    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, bool(ok), detail))

    # 1) 数据目录不在程序目录内
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
    check("数据目录独立于程序目录", str(app.get_data_dir()).lower() != str(exe_dir).lower(),
          str(app.get_data_dir()))

    # 2) 核心表与迁移版本
    tables = {r["name"] for r in app.repo.db.fetchall(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    need = {"sessions", "state_events", "module_configs", "system_logs",
            "error_reports", "reports"}
    check("核心表齐全 + 迁移生效", need <= tables and get_version(app._conn) >= 1,
          f"version={get_version(app._conn)} tables={len(tables)}")

    # 3) 模块发现（文件路径动态加载）
    mods = app.list_modules()
    check("模块动态发现成功", len(mods) >= 1, ",".join(m["module_id"] for m in mods))

    # 4) 模块自带面板可加载（有 Qt 时验证；无 Qt 环境跳过）
    try:
        import PySide6  # noqa: F401
        has_qt = True
    except ImportError:
        has_qt = False
    if has_qt:
        loaded = []
        for m in mods:
            if m.get("has_panel"):
                try:
                    if app.modules.load_panel_class(m["module_id"]):
                        loaded.append(m["module_id"])
                except Exception as exc:  # noqa: BLE001
                    check("模块面板加载", False, f"{m['module_id']}: {exc}")
                    loaded = None
                    break
        if loaded is not None:
            check("模块面板加载", bool(loaded), ",".join(loaded))
    else:
        check("模块面板加载", True, "跳过（本环境无 PySide6）")

    # 5) 生命周期 + 音频落库（模拟源）
    vols = []
    app.bus.subscribe("audio.volume", lambda e: vols.append(e))
    sid = app.start_session("self_study", "smoke", {})
    time.sleep(seconds)
    app.pause(); time.sleep(0.6); app.resume(); time.sleep(0.6)
    app.stop("smoke_end")
    app.bus.wait_idle(2.0)

    n_rec = app.repo.db.fetchall(
        "SELECT count(*) AS c FROM audio_records WHERE session_id=?", (sid,))[0]["c"]
    check("音频样本落库", n_rec >= 1, f"{n_rec} 条")
    check("音量事件上总线", len(vols) >= 1, f"{len(vols)} 次")
    sess = app.repo.sessions.get(sid)
    check("会话正常结束", sess is not None and sess.status.value == "COMPLETED",
          sess.status.value if sess else "None")
    dur = app.valid_duration(sid)
    check("有效时长排除暂停", dur > 0, f"{dur:.1f}s")

    # 6) 备份 / CSV 导出 / 诊断包
    try:
        b = app.backup()
        check("数据库备份", b.exists(), b.name)
    except Exception as exc:  # noqa: BLE001
        check("数据库备份", False, str(exc))
    try:
        c = app.export_sessions()
        check("CSV 导出", c.exists(), c.name)
    except Exception as exc:  # noqa: BLE001
        check("CSV 导出", False, str(exc))
    try:
        ids = [r["id"] for r in app.repo.error_reports.list()]
        z = app.export_errors(ids)
        check("诊断包导出（脱敏）", z.exists(), z.name)
    except Exception as exc:  # noqa: BLE001
        check("诊断包导出（脱敏）", False, str(exc))

    # 7) 可选重组件是否随包（缺失只提示，不判失败：视觉辅助会降级为仅静止检测）
    try:
        import mediapipe  # noqa: F401
        has_mp = True
    except Exception:  # noqa: BLE001
        has_mp = False
    try:
        import cv2  # noqa: F401
        has_cv = True
    except Exception:  # noqa: BLE001
        has_cv = False
    results.append(("可选组件（信息项，不计入失败）", True,
                    f"mediapipe={'有' if has_mp else '无'} cv2={'有' if has_cv else '无'}"))

    passed = sum(1 for _n, ok, _d in results if ok)
    lines = [f"StudyPilot 打包自检  {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}",
             f"frozen={getattr(sys, 'frozen', False)}  python={sys.version.split()[0]}",
             "-" * 58]
    lines += [f"[{'PASS' if ok else 'FAIL'}] {n}  {d}" for n, ok, d in results]
    lines += ["-" * 58, f"结果: {passed}/{len(results)} 通过"]
    text = "\n".join(lines)
    print(text)
    try:
        (app.get_data_dir() / "smoke_report.txt").write_text(text, encoding="utf-8")
    except OSError:
        pass
    app.shutdown()
    return 0 if passed == len(results) else 1


def _demo_run(app: Application) -> int:
    print("== 无界面生命周期冒烟 ==")
    sid = app.start_session("self_study", "晚自习-演示", {})
    if not sid:
        print("启动被拒绝，见下方错误报告")
        app.shutdown()
        return 1
    print(f"启动会话: {sid}  state={app.current_state()}")
    time.sleep(0.6)
    paused = app.pause()
    print(f"暂停请求: {'OK' if paused else '被拒绝'}  state={app.current_state()}")
    time.sleep(0.4)
    app.resume()
    print(f"已恢复    state={app.current_state()}")
    time.sleep(0.4)
    app.stop("user_stop")
    print(f"已结束    state={app.current_state()}")
    print(f"有效监测时长(秒): {app.valid_duration(sid):.2f}")

    errs = app.repo.error_reports.list()
    if errs:
        print("\n运行期错误（若有）：")
        for e in errs[:5]:
            print(f"  - [{e['severity']}] {e['code']}: {e['message'][:110]}")
        if any(e["code"].startswith("MODULE_") for e in errs):
            print("提示：模块启动失败通常是没有麦克风/未装 sounddevice。"
                  "无麦克风环境请用：python main.py --simulate --ui")

    bundle = app.export_errors([e["id"] for e in errs])
    print(f"\n诊断包导出: {bundle}")
    app.shutdown()
    return 0


def _simulate_run(app: Application, seconds: float = 45.0) -> int:
    """无界面模拟运行：不需要麦克风即可验证采集→判定→落库→事件全链路。"""
    print("== 模拟音频监测（无需麦克风）==")
    lines = []
    app.bus.subscribe("audio.volume", lambda e: lines.append(
        f"  {e.payload.get('db')} dB  档位={e.payload.get('tier') or '-'}"), owner="cli")
    app.bus.subscribe("audio.event_started", lambda e: lines.append(
        f"  ▶ 事件开始 [{e.payload.get('label')}] {e.payload.get('db')} dB"), owner="cli")
    app.bus.subscribe("audio.event_ended", lambda e: lines.append(
        f"  ■ 事件结束 [{e.payload.get('label')}] 时长={e.payload.get('duration_s')}s"), owner="cli")

    sid = app.start_session("self_study", "模拟自习", {})
    print(f"会话: {sid}  运行 {seconds:.0f} 秒…")
    deadline = time.time() + seconds
    shown = 0
    while time.time() < deadline:
        time.sleep(0.5)
        app.bus.wait_idle(1.0)
        while shown < len(lines):
            print(lines[shown])
            shown += 1
    app.stop("user_stop")
    app.bus.wait_idle(1.0)
    while shown < len(lines):
        print(lines[shown])
        shown += 1

    recs = app.repo.db.fetchall("SELECT count(*) AS c FROM audio_records WHERE session_id=?", (sid,))
    evts = app.repo.db.fetchall("SELECT type, count(*) AS c FROM audio_events "
                                "WHERE session_id=? GROUP BY type", (sid,))
    print("\n== 落库结果 ==")
    print(f"音量记录条数: {recs[0]['c'] if recs else 0}")
    for r in evts:
        print(f"事件 {r['type']}: {r['c']} 次")
    print(f"有效监测时长: {app.valid_duration(sid):.1f} 秒")
    print(f"数据目录: {app.get_data_dir()}")
    app.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
