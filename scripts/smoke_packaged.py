"""阶段一/二 打包冒烟（技术规范 §14）。

优先使用 `--smoke`（无界面、无麦克风的 11 项自检）。默认对源码运行；传 --exe 则测打包版本。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NEED_TABLES = {"sessions", "state_events", "module_configs", "system_logs",
               "error_reports", "reports", "audio_records", "audio_events"}


def run(cmd: list[str]) -> int:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.call(cmd, cwd=str(ROOT), env=env)


def check_db(data_dir: Path) -> list[str]:
    db = data_dir / "Database" / "studypilot.db"
    if not db.exists():
        return [f"缺少数据库文件: {db}"]
    conn = sqlite3.connect(db)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    conn.close()
    problems = []
    miss = NEED_TABLES - tables
    if miss:
        problems.append(f"缺少表: {sorted(miss)}")
    if version < 4:
        problems.append(f"user_version={version}，应 >=4（含音频迁移）")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=None, help="打包可执行文件路径；缺省则对源码冒烟")
    ap.add_argument("--seconds", type=float, default=8.0, help="自检采样时长（秒）")
    args = ap.parse_args()

    data_dir = Path(tempfile.mkdtemp(prefix="sp_smoke_"))
    cmd = ([args.exe] if args.exe else [sys.executable, "main.py"])
    cmd += ["--data-dir", str(data_dir), "--smoke", "--seconds", str(args.seconds)]

    print("== 冒烟命令 ==", " ".join(cmd))
    rc = run(cmd)
    problems = check_db(data_dir)
    if rc != 0:
        problems.append(f"自检退出码 {rc}（详见 {data_dir / 'smoke_report.txt'}）")
    report = data_dir / "smoke_report.txt"
    if report.exists():
        print(report.read_text(encoding="utf-8"))

    if problems:
        print("\n冒烟失败:")
        for p in problems:
            print("  -", p)
        return 1
    print("\n冒烟通过：资源路径 / 迁移 / 模块发现 / 生命周期 / 落库 / 备份 / 导出 均 OK")
    print(f"报告：{report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
