"""日志服务（技术规范 §8）。文件为主（轮转），DB 仅镜像 WARNING+ 结构化记录。

注意：Python logging 保留 `module` 字段，因此自定义字段用 `src_module`/`session_id`。
"""
from __future__ import annotations

import logging
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

_LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}


class _DefaultsFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "src_module"):
            record.src_module = "core"
        if not hasattr(record, "session_id"):
            record.session_id = "-"
        return True


class _DBSink(logging.Handler):
    """把 >= db_min_level 的记录镜像进 system_logs。"""

    def __init__(self, repo, db_min_level: int):
        super().__init__(level=db_min_level)
        self._repo = repo
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            with self._lock:
                self._repo.system_logs.add(
                    level=record.levelname,
                    message=record.getMessage(),
                    module=getattr(record, "src_module", None),
                    session_id=None if getattr(record, "session_id", "-") == "-"
                    else record.session_id,
                )
        except Exception:  # noqa: BLE001  日志不可反噬主流程
            pass


class ModuleLogger:
    """绑定模块标签的记录器；模块经 ctx.logger 使用（§2.3）。"""

    def __init__(self, base: logging.Logger, module: str):
        self._base = base
        self.module = module

    def _log(self, level: int, msg: str, session_id, extra: dict):
        self._base.log(level, msg, extra={"src_module": self.module,
                                          "session_id": session_id or "-", **extra})

    def debug(self, msg, *, session_id=None, **e):
        self._log(_LEVELS["DEBUG"], msg, session_id, e)

    def info(self, msg, *, session_id=None, **e):
        self._log(_LEVELS["INFO"], msg, session_id, e)

    def warning(self, msg, *, session_id=None, **e):
        self._log(_LEVELS["WARNING"], msg, session_id, e)

    def error(self, msg, *, session_id=None, **e):
        self._log(_LEVELS["ERROR"], msg, session_id, e)

    def exc(self, msg, *, session_id=None, **e):
        self._base.exception(msg, extra={"src_module": self.module,
                                         "session_id": session_id or "-", **e})


class LoggingService:
    def __init__(self, repo, log_dir: str | Path, *, level: str = "INFO",
                 db_min_level: str = "WARNING", max_bytes: int = 5_242_880,
                 backup_count: int = 5, name: str = "studypilot"):
        self._repo = repo
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._db_min = _LEVELS.get(db_min_level.upper(), _LEVELS["WARNING"])

        self.logger = logging.getLogger(name)
        self.logger.setLevel(_LEVELS.get(level.upper(), _LEVELS["INFO"]))
        self.logger.propagate = False
        self.logger.addFilter(_DefaultsFilter())

        fh = RotatingFileHandler(self.log_dir / f"{name}.log", maxBytes=max_bytes,
                                 backupCount=backup_count, encoding="utf-8")
        fh.setFormatter(logging.Formatter(
            "%(asctime)sZ %(levelname)s [%(src_module)s] sid=%(session_id)s %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S"))
        self.logger.addHandler(fh)

        if self._repo is not None:
            self.logger.addHandler(_DBSink(self._repo, self._db_min))

    def for_module(self, module_id: str) -> ModuleLogger:
        return ModuleLogger(self.logger, module_id)

    def close(self):
        for h in list(self.logger.handlers):
            self.logger.removeHandler(h)
            try:
                h.close()
            except Exception:  # noqa: BLE001
                pass
