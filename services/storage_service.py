"""存储服务（技术规范 §7.3 / PRD S1-09）。

- validate：目录可创建可写校验，失败给明确原因（不崩溃）。
- backup / restore：SQLite 在线备份 API，恢复前自动备份当前版本，恢复后完整性校验。
- relocate：把当前库克隆到新数据目录并热替换连接；迁移时校验文件与完整性。
- anchor：记录用户选择的默认数据目录（存于 %LOCALAPPDATA%，不写死在安装目录）。
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from core.contracts.module import ValidationResult
from core.contracts.util import iso_utc

_TABLES = ("sessions", "state_events", "module_configs", "system_logs",
           "error_reports", "reports")


class StorageService:
    def __init__(self, conn: sqlite3.Connection, db_path: str | Path, data_dir: str | Path):
        self.conn = conn
        self.db_path = Path(db_path)
        self.data_dir = Path(data_dir)

    # ---- 校验 ----
    @staticmethod
    def validate(path: str | Path) -> ValidationResult:
        p = Path(path)
        if p.exists() and not p.is_dir():
            return ValidationResult.failure(f"路径已存在且不是目录: {p}")
        try:
            p.mkdir(parents=True, exist_ok=True)
            probe = p / ".sp_write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except (OSError, PermissionError) as exc:
            return ValidationResult.failure(f"目录不可写: {p} ({exc})")
        return ValidationResult.success()

    # ---- 备份 ----
    def backups_dir(self) -> Path:
        d = self.data_dir / "Backups"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def backup(self, label: str = "manual") -> Path:
        ts = iso_utc().replace(":", "").replace("-", "")
        target = self.backups_dir() / f"studypilot_{label}_{ts}.db"
        dst = sqlite3.connect(str(target))
        try:
            self.conn.backup(dst)  # 在线备份，无需停机
            ok = dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            dst.close()
        if not ok:
            target.unlink(missing_ok=True)
            raise RuntimeError("备份完整性校验失败")
        return target

    def list_backups(self) -> List[Path]:
        return sorted(self.backups_dir().glob("*.db"), key=lambda p: p.stat().st_mtime,
                      reverse=True)

    # ---- 恢复 ----
    def restore(self, backup_path: str | Path) -> Path:
        backup_path = Path(backup_path)
        if not backup_path.exists():
            raise FileNotFoundError(f"备份不存在: {backup_path}")
        # 校验来源完整性
        probe = sqlite3.connect(str(backup_path))
        try:
            if probe.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("备份文件完整性校验未通过")
            names = {r[0] for r in probe.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            missing = set(_TABLES) - names
            if missing:
                raise RuntimeError(f"备份缺少核心表: {sorted(missing)}")
        finally:
            probe.close()

        pre = self.backup(label="pre_restore")   # 恢复前先存当前，避免误覆盖唯一副本
        src = sqlite3.connect(str(backup_path))
        try:
            src.backup(self.conn)                # 在线覆盖当前库
        finally:
            src.close()
        return pre

    # ---- 迁移数据目录 ----
    def relocate(self, new_dir: str | Path) -> Path:
        vr = self.validate(new_dir)
        if not vr.ok:
            raise RuntimeError("; ".join(vr.reasons))
        new_dir = Path(new_dir)
        for sub in ("Database", "Logs", "Reports", "Charts", "Snapshots", "Backups", "Exports"):
            (new_dir / sub).mkdir(parents=True, exist_ok=True)
        new_db = new_dir / "Database" / "studypilot.db"

        dst = sqlite3.connect(str(new_db))
        try:
            self.conn.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("迁移后数据库完整性校验失败")
        finally:
            dst.close()

        self.conn.close()
        self.conn = sqlite3.connect(str(new_db), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode = WAL;")
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.db_path = new_db
        self.data_dir = new_dir
        return new_dir

    def count_tables(self) -> int:
        return self.conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]


# ---- 锚点：跨启动记住用户选定的数据目录 ----
def _anchor_file() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    d = Path(base) / "StudyPilot"
    d.mkdir(parents=True, exist_ok=True)
    return d / "location.json"


def get_anchor_dir() -> Optional[str]:
    try:
        f = _anchor_file()
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8")).get("data_dir")
    except (json.JSONDecodeError, OSError):
        pass
    return None


def set_anchor_dir(path: str) -> None:
    _anchor_file().write_text(json.dumps({"data_dir": str(path)}, ensure_ascii=False),
                              encoding="utf-8")
