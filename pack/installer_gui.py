"""StudyPilot 图形安装向导（PySide6）。

流程：欢迎/环境检测 -> 选择安装目录与选项 -> 安装进度 -> 完成。
环境检测只做提示，不阻断安装（缺 VC++ 运行库时给出修复指引）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressBar,
                               QPushButton, QTextEdit, QVBoxLayout, QWidget)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from installer_main import (app_dir, default_root, desktop_dir, make_shortcut,  # noqa: E402
                            payload_zip, smoke_check, write_uninstaller)

APP_NAME = "StudyPilot"


# ---------------- 环境检测 ----------------
def check_runtime() -> tuple:
    """运行库说明：程序自带全部运行库，全新电脑也无需另装 Python / VC++ 运行库。"""
    return True, "已内置（Python 运行时与 VC++ 运行库都随程序打包，无需另装）"


def check_windows() -> tuple:
    """检查 Windows 版本：Qt6 需要 Windows 10 及以上。"""
    try:
        import platform
        rel = platform.release()
        major = int(rel.split(".")[0]) if rel and rel[0].isdigit() else 0
        if major >= 10:
            return True, f"Windows {rel}"
        return False, f"Windows {rel}（需要 Windows 10 及以上）"
    except Exception as exc:  # noqa: BLE001
        return True, f"无法检测（{exc}）"


def check_payload() -> tuple:
    """安装包内是否带程序文件。"""
    zp = payload_zip()
    if zp and zp.exists():
        return True, f"已就绪（{zp.stat().st_size / (1024 * 1024):.0f} MB）"
    return False, "未找到程序文件，安装包可能损坏"


def check_disk(path: Path) -> tuple:
    try:
        probe = path
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        free = shutil.disk_usage(probe).free / (1024 ** 3)
        return free >= 2.0, f"可用 {free:.1f} GB"
    except Exception as exc:  # noqa: BLE001
        return False, f"无法检测：{exc}"


def check_existing(path: Path) -> tuple:
    if (path / APP_NAME / f"{APP_NAME}.exe").exists():
        return False, "检测到已安装的版本（安装将覆盖）"
    return True, "未安装过"


class InstallWorker(QThread):
    """后台安装线程，避免界面卡死。"""
    progress = Signal(int, str)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, root: Path, desktop: bool):
        super().__init__()
        self._root = root
        self._desktop = desktop

    def run(self) -> None:
        try:
            zp = payload_zip()
            if not zp:
                self.failed.emit("安装包内未找到程序文件，可能损坏。")
                return
            target = self._root / APP_NAME
            self.progress.emit(5, f"准备安装到 {target}")
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True, exist_ok=True)

            with zipfile.ZipFile(zp) as z:
                names = z.namelist()
                total = max(1, len(names))
                for i, n in enumerate(names):
                    z.extract(n, self._root)
                    if i % 50 == 0:
                        self.progress.emit(5 + int(70 * i / total), f"解压中 {i}/{total}")
            self.progress.emit(78, "解压完成")

            exe = target / f"{APP_NAME}.exe"
            if not exe.exists():
                found = list(target.rglob(f"{APP_NAME}.exe"))
                if not found:
                    self.failed.emit("解压后未找到主程序。")
                    return
                exe = found[0]
                target = exe.parent

            start_menu = Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" \
                / "Windows" / "Start Menu" / "Programs"
            self.progress.emit(82, "创建开始菜单快捷方式…")
            ok_sm = make_shortcut(start_menu / f"{APP_NAME}.lnk", exe, target,
                                  APP_NAME, "学生学习辅助系统")
            ok_desk = True
            if self._desktop:
                self.progress.emit(86, "创建桌面快捷方式…")
                ok_desk = make_shortcut(desktop_dir() / f"{APP_NAME}.lnk", exe, target,
                                        APP_NAME, "学生学习辅助系统")
            self.progress.emit(90, "写入卸载程序…")
            write_uninstaller(target, exe, start_menu, self._desktop, root=self._root)

            self.progress.emit(95, "安装后自检…")
            smoke_check(exe)

            warn = []
            if not ok_sm:
                warn.append("开始菜单快捷方式")
            if self._desktop and not ok_desk:
                warn.append("桌面快捷方式")
            msg = f"已安装到：{exe}"
            # 安装日志：出问题时有据可查（记录用户选的目录与最终落点）
            try:
                import datetime as _dt
                lines = [
                    f"安装时间：{_dt.datetime.now().isoformat(timespec='seconds')}",
                    f"你选择的安装目录：{self._root}",
                    f"实际安装位置：{exe}",
                    f"程序目录：{target}",
                    f"开始菜单快捷方式：{'成功' if ok_sm else '失败'}",
                    f"桌面快捷方式：{'未勾选' if not self._desktop else ('成功' if ok_desk else '失败')}",
                    f"桌面路径：{desktop_dir()}",
                ]
                (target / "install.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
            except Exception:  # noqa: BLE001 写日志失败不影响安装
                pass
            if warn:
                msg += f"\n注意：{'、'.join(warn)}创建失败，可手动从安装目录启动。"
            self.progress.emit(100, "完成")
            self.finished_ok.emit(msg)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class InstallerWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} 安装程序")
        self.resize(640, 560)
        self._worker = None

        central = QWidget()
        lay = QVBoxLayout(central)

        title = QLabel(f"{APP_NAME} 学生辅助学习系统")
        title.setStyleSheet("font-size:18px;font-weight:bold;")
        lay.addWidget(title)
        sub = QLabel("安装到本机，不需要联网，也不需要管理员权限。")
        sub.setStyleSheet("color:#607d8b;")
        lay.addWidget(sub)

        # —— 环境检测 ——
        gb = QGroupBox("环境检测")
        gv = QVBoxLayout(gb)
        self.checks = QTextEdit()
        self.checks.setReadOnly(True)
        self.checks.setMaximumHeight(110)
        gv.addWidget(self.checks)
        lay.addWidget(gb)

        # —— 安装位置 ——
        gb2 = QGroupBox("安装位置")
        gv2 = QVBoxLayout(gb2)
        row = QHBoxLayout()
        self.dir_edit = QLineEdit(str(default_root()))
        b_browse = QPushButton("浏览…")
        b_browse.clicked.connect(self._browse)
        row.addWidget(self.dir_edit, 1)
        row.addWidget(b_browse)
        gv2.addLayout(row)
        self.path_preview = QLabel("")
        self.path_preview.setStyleSheet("color:#1565c0;font-weight:bold;")
        gv2.addWidget(self.path_preview)
        self.dir_edit.textChanged.connect(self._update_preview)
        self._update_preview()
        gv2.addWidget(QLabel("学习数据另存在系统数据目录，不占安装位置。"))
        lay.addWidget(gb2)

        # —— 选项 ——
        self.opt_desktop = QCheckBox("在桌面创建快捷方式")
        self.opt_desktop.setChecked(True)
        lay.addWidget(self.opt_desktop)

        # —— 进度 ——
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        lay.addWidget(self.bar)
        self.status = QLabel("点击「开始安装」")
        self.status.setStyleSheet("color:#607d8b;")
        lay.addWidget(self.status)

        lay.addStretch(1)
        btn = QHBoxLayout()
        self.btn_install = QPushButton("开始安装")
        self.btn_install.setFixedHeight(34)
        self.btn_install.clicked.connect(self._start)
        b_cancel = QPushButton("取消")
        b_cancel.setFixedHeight(34)
        b_cancel.clicked.connect(self.close)
        btn.addWidget(self.btn_install, 2)
        btn.addWidget(b_cancel, 1)
        lay.addLayout(btn)

        self.setCentralWidget(central)
        self._run_checks()

    def _update_preview(self) -> None:
        root = self.dir_edit.text().strip() or str(default_root())
        self.path_preview.setText(f"将安装到：{os.path.normpath(root)}\\{APP_NAME}")

    def _run_checks(self) -> None:
        root = Path(self.dir_edit.text())
        lines = []
        for name, fn, arg in (("系统版本", check_windows, None),
                              ("运行库", check_runtime, None),
                              ("程序文件", check_payload, None),
                              ("磁盘空间", check_disk, root),
                              ("已有版本", check_existing, root)):
            ok, detail = fn(arg) if arg is not None else fn()
            lines.append(f"[{'✓' if ok else '!'}] {name}：{detail}")
        lines.append("[i] 麦克风与摄像头：首次运行时会自动检测并提示")
        lines.append("[i] 本程序不需要 Python，也不需要联网")
        self.checks.setPlainText("\n".join(lines))

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择安装目录", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)
            self._run_checks()

    def _start(self) -> None:
        root = Path(self.dir_edit.text().strip() or str(default_root()))
        self.btn_install.setEnabled(False)
        self.status.setText("正在安装…")
        self._worker = InstallWorker(root, self.opt_desktop.isChecked())
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_done)
        self._worker.failed.connect(self._on_fail)
        self._worker.start()

    def _on_progress(self, pct: int, text: str) -> None:
        self.bar.setValue(pct)
        self.status.setText(text)

    def _on_done(self, msg: str) -> None:
        self.status.setText("安装完成")
        QMessageBox.information(
            self, "安装完成",
            f"{msg}\n\n安装位置已记录在该目录下的 install.log。\n"
            f"现在可以从桌面或开始菜单启动 {APP_NAME}。")
        self.close()

    def _on_fail(self, err: str) -> None:
        self.btn_install.setEnabled(True)
        self.status.setText("安装失败")
        QMessageBox.critical(self, "安装失败", err)


def _arg_value(argv, name: str):
    """取 --name value 形式的参数值。"""
    for i, a in enumerate(argv):
        if a == name and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def main() -> int:
    argv = sys.argv[1:]
    silent = "/S" in argv or "--silent" in argv
    install_to = _arg_value(argv, "--install-to")
    no_desktop = "--no-desktop" in argv

    # 静默安装（供自动化/脚本使用），可用 --install-to 指定目录
    if silent:
        from installer_main import main as cli_main
        extra = []
        if install_to:
            extra += ["--install-to", install_to]
        if no_desktop:
            extra += ["--no-desktop"]
        return cli_main(["/S"] + extra)

    app = QApplication.instance() or QApplication(sys.argv)
    win = InstallerWindow()
    if install_to:
        win.dir_edit.setText(install_to)
    if no_desktop:
        win.opt_desktop.setChecked(False)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
