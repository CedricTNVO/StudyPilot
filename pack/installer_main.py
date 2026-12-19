"""StudyPilot 用户级安装器（无需管理员、无需 Inno/NSIS）。

用法（双击或由 build 产出的 StudyPilot_Setup.exe 调用）：
    StudyPilot_Setup.exe            交互式安装
    StudyPilot_Setup.exe /S         静默安装到默认位置

流程：内嵌的程序 zip 解压到 %LOCALAPPDATA%\\Programs\\StudyPilot
      -> 创建开始菜单（可选桌面）快捷方式 -> 运行 --smoke 自检 -> 写卸载程序。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


def app_dir() -> Path:
    """安装器自身可定位资源的目录（onefile 冻结时为临时解包目录）。"""
    return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))


def payload_zip() -> Path | None:
    """定位内嵌的程序 zip。

    冻结后 zip 在 _MEIPASS 根；源码运行时在 pack/ 下（便于不经打包直接测试安装器）。
    """
    here = Path(__file__).resolve().parent
    bases = [app_dir(), Path(sys.executable).resolve().parent, Path.cwd(),
             here, here.parent]
    for base in bases:
        cand = Path(base) / "StudyPilot_app.zip"
        if cand.exists():
            return cand
    return None


def default_root() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Programs"


def run_ps(script: str) -> bool:
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", script],
                       check=True, capture_output=True, timeout=60)
        return True
    except Exception:  # noqa: BLE001  快捷方式失败不阻断安装
        return False


def make_shortcut(lnk: Path, target: Path, workdir: Path, name: str, desc: str) -> bool:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    script = (
        f"$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{lnk}'); "
        f"$s.TargetPath = '{target}'; "
        f"$s.WorkingDirectory = '{workdir}'; "
        f"$s.IconLocation = '{target},0'; "
        f"$s.Description = '{desc}'; "
        f"$s.Save()"
    )
    return run_ps(script)


def install(root: Path, desktop: bool, quiet: bool) -> int:
    zp = payload_zip()
    if not zp:
        print("错误：安装器内未找到 StudyPilot_app.zip，安装包可能损坏。")
        return 2

    target = root / "StudyPilot"
    if not quiet:
        print(f"安装位置: {target}")
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zp) as z:
        names = z.namelist()
        z.extractall(root)
    if not quiet:
        print(f"已解压 {len(names)} 个文件")

    exe = target / "StudyPilot.exe"
    if not exe.exists():
        # zip 可能多一层目录，向下找一次
        found = list(target.rglob("StudyPilot.exe"))
        if not found:
            print("错误：解压后未找到 StudyPilot.exe")
            return 3
        exe = found[0]
        target = exe.parent

    start_menu = Path(os.environ.get("ProgramData", "")) if False else \
        Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" \
        / "Programs"
    make_shortcut(start_menu / "StudyPilot.lnk", exe, target, "StudyPilot", "学生学习辅助系统")

    if desktop:
        make_shortcut(desktop_dir() / "StudyPilot.lnk", exe, target, "StudyPilot",
                      "学生学习辅助系统")

    write_uninstaller(target, exe, start_menu, desktop, root=root)
    return 0


def desktop_dir() -> Path:
    """定位真实桌面目录（兼容 OneDrive / 企业策略重定向）。"""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as k:
            val, _ = winreg.QueryValueEx(k, "Desktop")
            if val and Path(str(val)).exists():
                return Path(str(val))
    except Exception:  # noqa: BLE001
        pass
    for cand in (Path.home() / "Desktop", Path.home() / "OneDrive" / "Desktop",
                 Path.home() / "OneDrive" / "桌面", Path.home() / "桌面"):
        if cand.exists():
            return cand
    return Path.home() / "Desktop"


def write_uninstaller(target: Path, exe: Path, start_menu: Path, desktop: bool,
                      root: Path | None = None) -> None:
    """写卸载器。必须解决"bat 要删掉正在运行的自己"这个经典死结：

    Windows 会锁住正在执行的 .bat，所以 uninstall.bat 放在安装目录里时，
    `del target\\*` 删不掉它自己，`rd target` 也随之失败（目录非空）。
    修法：bat 启动后先把自己复制到 %TEMP% 再从临时位置重新拉起，
    由临时副本删除安装目录（含原 uninstall.bat），自己最后自删。

    另外：卸载后若用户指定的安装目录已空，也一并删除（此前会残留空目录）。
    用 `rd /q`（不带 /s）——只删空目录，目录里还有别的内容就保留，安全。
    """
    bat = target / "uninstall.bat"
    sm_lnk = start_menu / "StudyPilot.lnk"
    sm_uninstall_lnk = start_menu / "卸载 StudyPilot.lnk"
    desk_lnk = desktop_dir() / "StudyPilot.lnk"
    bat.write_text(
        "@echo off\r\n"
        "setlocal\r\n"
        "set \"SRC=%~f0\"\r\n"
        "set \"TMPBAT=%TEMP%\\StudyPilot_uninstall_%RANDOM%.bat\"\r\n"
        "rem 第一次运行：从临时副本重新拉起，让原 bat 不再被占用\r\n"
        "if not \"%~1\"==\"__stage2\" (\r\n"
        "  copy /y \"%SRC%\" \"%TMPBAT%\" >nul\r\n"
        "  start \"\" \"%TMPBAT%\" __stage2\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo 正在卸载 StudyPilot...\r\n"
        f'del /f /q "{sm_lnk}" 2>nul\r\n'
        f'del /f /q "{sm_uninstall_lnk}" 2>nul\r\n'
        f'del /f /q "{desk_lnk}" 2>nul\r\n'
        "echo 程序文件将被删除，学习数据保留在 %LOCALAPPDATA%\\StudyPilot\\Data\r\n"
        "timeout /t 2 /nobreak >nul\r\n"
        f'for /D %%I in ("{target}\\*") do rd /s /q "%%I" 2>nul\r\n'
        f'del /f /q "{target}\\*" 2>nul\r\n'
        f'rd /s /q "{target}" 2>nul\r\n'
        # 用户指定的安装目录：空了就删（非空自动保留）
        + (f'rd /q "{root}" 2>nul\r\n' if root and str(root) != str(target) else "")
        + "echo 卸载完成。学习数据未删除（如需清除可手动删 %LOCALAPPDATA%\\StudyPilot）。\r\n"
        "del /f /q \"%~f0\" 2>nul\r\n"
        "pause\r\n",
        encoding="gbk", errors="ignore")
    make_shortcut(sm_uninstall_lnk, bat, target, "卸载 StudyPilot",
                  "卸载 StudyPilot")


def smoke_check(exe: Path) -> None:
    try:
        r = subprocess.run([str(exe), "--smoke", "--seconds", "6"],
                           capture_output=True, text=True, timeout=120,
                           encoding="utf-8", errors="replace")
        print("安装后自检:", "通过" if r.returncode == 0 else f"失败(rc={r.returncode})")
        if r.returncode != 0:
            print((r.stdout or "")[-800:])
    except Exception as exc:  # noqa: BLE001
        print(f"自检未能运行（不影响已安装的程序）：{exc}")


def main(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    print("=" * 46)
    print("  StudyPilot 安装程序（用户级，免管理员）")
    print("=" * 46)
    quiet = "/S" in argv
    root = default_root()
    desktop = True

    def _val(name):
        for i, a in enumerate(argv):
            if a == name and i + 1 < len(argv):
                return argv[i + 1]
            if a.startswith(name + "="):
                return a.split("=", 1)[1]
        return None

    install_to = _val("--install-to")
    if install_to:
        root = Path(install_to)
    if "--no-desktop" in argv:
        desktop = False

    if not quiet:
        try:
            ans = input(f"默认安装到 {root}\\StudyPilot\n回车确认，或输入其它安装目录: ").strip()
            if ans:
                root = Path(ans)
            d = input("是否在桌面创建快捷方式？[Y/n]: ").strip().lower()
            desktop = d != "n"
        except EOFError:
            pass
    rc = install(root, desktop, quiet)
    if rc == 0:
        exe = root / "StudyPilot" / "StudyPilot.exe"
        print(f"\n安装完成：{exe}")
        if exe.exists():
            smoke_check(exe)
        print("\n以后可直接双击 StudyPilot.exe，或从开始菜单启动。")
        if not quiet:
            try:
                input("\n按回车退出…")
            except EOFError:
                pass
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
