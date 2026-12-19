"""StudyPilot 发布构建：主程序 exe -> 便携 zip -> 内嵌安装器 -> 交付物。

用法：
    python pack/build_release.py            # 全流程
    python pack/build_release.py --app-only # 只打主程序
产出（复制到工作区 outputs 目录）：
    StudyPilot_win_x64_portable.zip   便携版，解压即用
    StudyPilot_Setup.exe              安装包（用户级，免管理员）
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "pack"
# 每次构建写入全新目录：避免 --clean 删除旧产物时撞上行锁/杀软占用（PermissionError）。
# 需要换目录时用环境变量 SP_DIST / SP_BUILD 覆盖。
DIST = Path(os.environ.get("SP_DIST") or (ROOT / "dist_release"))
BUILD = Path(os.environ.get("SP_BUILD") or (ROOT / "build_release"))
LOGS = ROOT.parent / "pack_build_logs"


def sh(cmd: list[str], log: str) -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    print(">> " + " ".join(cmd))
    with open(LOGS / log, "w", encoding="utf-8", errors="replace") as f:
        return subprocess.call(cmd, stdout=f, stderr=subprocess.STDOUT, cwd=str(ROOT))


def pyinstaller(spec: str, log: str) -> int:
    DIST.mkdir(parents=True, exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    return sh([sys.executable, "-m", "PyInstaller", "--noconfirm",
               "--distpath", str(DIST), "--workpath", str(BUILD),
               str(PACK / spec)], log)


def make_app_zip(out: Path) -> int:
    src = DIST / "StudyPilot"
    if not src.exists():
        print(f"未找到 {src}")
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in src.rglob("*"):
            if f.is_file():
                z.write(f, os.path.relpath(f, DIST))
                n += 1
    print(f"打包便携 zip: {out.name} ({n} 个文件, {out.stat().st_size // 1024 // 1024} MB)")
    return 0


def copy_to_outputs(files: list[Path]) -> Path:
    out_dir = ROOT  # 工作区输出根由外部 present 使用；这里也放一份到 dist_release
    rel = ROOT.parent / "release"
    rel.mkdir(exist_ok=True)
    for f in files:
        if f.exists():
            shutil.copy2(f, rel / f.name)
    return rel


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-only", action="store_true")
    args = ap.parse_args(argv)

    print("== 1/4 构建主程序 (onedir) ==")
    if pyinstaller("StudyPilot.spec", "build_app.log") != 0:
        print("主程序构建失败，见 pack_build_logs/build_app.log")
        return 1
    exe = DIST / "StudyPilot" / "StudyPilot.exe"
    if not exe.exists():
        print("构建结束但未产出 exe")
        return 1
    print(f"主程序 OK: {exe}")

    if args.app_only:
        return 0

    print("== 2/4 生成内嵌用的程序 zip ==")
    if make_app_zip(PACK / "StudyPilot_app.zip") != 0:
        return 1

    print("== 3/4 构建安装包 (onefile) ==")
    if pyinstaller("installer.spec", "build_installer.log") != 0:
        print("安装器构建失败，见 pack_build_logs/build_installer.log")
        return 1

    print("== 4/4 汇总交付物 ==")
    portable = ROOT / "StudyPilot_win_x64_portable.zip"
    make_app_zip(portable)
    setup = DIST / "StudyPilot_Setup.exe"
    if not setup.exists():
        print("未找到安装器 exe")
        return 1
    rel = copy_to_outputs([setup, portable])
    print(f"\n交付物目录: {rel}")
    print(f"  便携版: {portable.name}")
    print(f"  安装包: {setup.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
