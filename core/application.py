"""Application 门面实现（技术规范 §11.3 装配根）。唯一 new 具体实现并注入之处。

UI/其它消费方只依赖 IApplication 与 EventBus 订阅，不触碰内部实现——
这是"无侵入接入"与"可替换/可测"的边界（§12）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from core.contracts.util import parse_utc
from core.event_bus import EventBus
from core.module_manager import ModuleManager
from core.session_manager import SessionManager, compute_valid_duration
from database.connection import open_connection
from database.migration_runner import run_migrations
from database.migrations.v1_core import MIGRATIONS as CORE_MIGRATIONS
from database.repositories import Repositories
from services.config_service import ConfigService
from services.error_service import ErrorService
from services.export_service import ExportService
from services.logging_service import LoggingService
from services.storage_service import StorageService, set_anchor_dir
from core.contracts.module import ValidationResult

_DATA_DIRS = ("Database", "Logs", "Reports", "Charts", "Snapshots", "Backups")


class Application:
    def __init__(self, data_dir: str | Path, *, defaults: Mapping[str, Any],
                 module_search_paths: Optional[Sequence[str | Path]] = None,
                 init_logging: bool = True):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        for d in _DATA_DIRS:
            (self.data_dir / d).mkdir(parents=True, exist_ok=True)

        self.db_path = self.data_dir / "Database" / "studypilot.db"
        self._conn = open_connection(self.db_path)
        self.repo = Repositories(self._conn)
        # 通用能力 G8：把数据目录/库路径暴露在 repo 上，供模块按约定访问自身数据文件，
        # 不经门面、不含任何业务模块 id（报告模块写 Reports/<日期>/ 用）。
        self.repo.data_dir = str(self.data_dir)
        self.repo.db_path = str(self.db_path)
        run_migrations(self._conn, CORE_MIGRATIONS)

        user_cfg = self.data_dir / "config.json"
        self.config = ConfigService(defaults, self.repo, user_config_path=user_cfg)
        self.bus = EventBus(maxsize=int(self.config.get("event_bus.queue_maxsize", 10000)))
        self.logging = (LoggingService(
            self.repo, self.data_dir / "Logs",
            level=str(self.config.get("log.level", "INFO")),
            db_min_level=str(self.config.get("log.db_min_level", "WARNING")))
            if init_logging else None)
        core_logger = self.logging.for_module("core") if self.logging else _NoopLogger()
        self.error = ErrorService(self.repo, self.bus, core_logger, self.data_dir / "Logs",
                                  config=defaults)
        self.bus.set_error_handler(self._on_bus_error)
        self._log = core_logger
        self.storage = StorageService(self._conn, self.db_path, self.data_dir)
        self.export = ExportService(self.repo, self.data_dir)

        # 模块发现 -> 追加模块迁移 -> 再执行迁移
        paths = list(module_search_paths or [Path(__file__).resolve().parent.parent / "modules"])
        self.modules = ModuleManager(self.bus, self.config, self.logging or _NoopLogging(),
                                     self.error, self.repo)
        self.modules.discover(paths)
        run_migrations(self._conn, CORE_MIGRATIONS + self.modules.migrations())
        self.modules.initialize_enabled()

        self.session = SessionManager(self.repo, self.bus, self.modules)
        # 模块运行期错误 -> 会话进入 ABORTED（§4.2 T8），端到端贯通错误链路
        self.bus.subscribe("module.error", self._on_module_error, owner="application")
        # 通用能力：模块可请求门面启停任意模块（框架不含任何模块 id 字面量）
        self.bus.subscribe("module.control.request", self._on_module_control,
                          owner="application")
        # 通用会话控制请求（G7）：任何模块/UI 均可经总线请求 start/stop/pause/resume，
        # 门面是唯一执行者；框架不含任何业务模块 id 字面量。
        self.bus.subscribe("session.control.request", self._on_control_request,
                           owner="application")
        self._pending = self.session.list_dangling()
        # 常驻模块（G6）：应用启动即运行（如调度器），不随单个 session 起停。
        self.modules.start_app_scoped("")
        self._log.info(f"Application 就绪, data_dir={self.data_dir}, "
                       f"modules={[m['module_id'] for m in self.modules.list_modules()]}")

    # ---- IApplication 门面 ----
    def list_modules(self):
        return self.modules.list_modules()

    def enable(self, module_id: str) -> None:
        self.modules.enable(module_id)

    def disable(self, module_id: str) -> None:
        self.modules.disable(module_id)

    def get_param_labels(self, module_id: str) -> dict:
        """参数的中文名与说明，供设置页渲染。"""
        return self.modules.param_labels(module_id)

    def get_module_config(self, module_id: str) -> dict:
        """模块生效参数（含清单 config_defaults），供设置页/面板显示与编辑。"""
        return self.modules.effective_config(module_id)

    # ---- 单模块 / 整体 启停门面（G10）----
    def start_module(self, module_id: str) -> bool:
        """单独运行某个模块。"""
        return self.modules.start_module(
            module_id, getattr(self.session, "active_session_id", "") or "")

    def stop_module(self, module_id: str) -> bool:
        """单独停止某个模块（不删历史数据）。"""
        return self.modules.stop_module(module_id, "user")

    def pause_module(self, module_id: str) -> bool:
        """单独暂停某个模块。"""
        return self.modules.pause_module(module_id, "user")

    def resume_module(self, module_id: str) -> bool:
        """单独恢复某个模块。"""
        return self.modules.resume_module(module_id)

    def start_all_modules(self) -> None:
        """整体开启：启动所有已启用模块。"""
        self.modules.start_all_modules(getattr(self.session, "active_session_id", "") or "")

    def stop_all_modules(self) -> None:
        """整体关闭：若有学习会话先正常结束它，再停止所有模块（不删历史数据）。"""
        if getattr(self.session, "active", None):
            self.stop("user_all_off")
        self.modules.stop_all_modules("user")

    def start_session(self, type: str, name: str, config: Mapping) -> str:
        from core.contracts.state import StateTransitionError
        # 若有模块在会话外被单独启动，先收干净，交给会话统一接管
        try:
            self.modules.stop_session_modules("session_takeover")
        except Exception:  # noqa: BLE001 接管失败不阻断会话启动
            pass
        try:
            s = self.session.start(type, name, config)
        except (StateTransitionError, RuntimeError) as exc:
            self.error.report(code="STATE_START_REJECTED", module="core", severity="warning",
                              message=str(exc))
            return ""
        self._log.info("会话启动", session_id=s.id)
        return s.id

    def pause(self) -> bool:
        return self._guard(lambda: self.session.pause(), "pause")

    def resume(self) -> bool:
        return self._guard(lambda: self.session.resume(), "resume")

    def stop(self, reason: str = "user_stop") -> bool:
        ok = self._guard(lambda: self.session.stop(reason), reason)
        if ok:
            self._log.info("会话结束", reason=reason)
        return ok

    def _guard(self, fn, reason: str) -> bool:
        """门面层兜底：非法状态转换不得把异常抛到界面导致崩溃（UI 鲁棒性）。"""
        from core.contracts.state import StateTransitionError
        try:
            fn()
            return True
        except StateTransitionError as exc:
            self.error.report(code="STATE_ILLEGAL_TRANSITION", module="core",
                              severity="warning", message=str(exc),
                              session_id=getattr(self.session, "active_session_id", None))
            return False
        except RuntimeError as exc:              # 例如已存在活动会话
            self.error.report(code="STATE_BUSY", module="core", severity="warning",
                              message=str(exc),
                              session_id=getattr(self.session, "active_session_id", None))
            return False

    def current_state(self):
        return self.session._sm.current if getattr(self.session, "_sm", None) else None

    def valid_duration(self, session_id: str, now=None) -> float:
        return compute_valid_duration(self.repo.state_events.list(session_id),
                                      now=parse_utc(now))

    def pending_recovery(self) -> Sequence:
        return list(self._pending)

    def resolve_recovery(self, session_id: str, action: str) -> None:
        s = self.session.get(session_id)
        if s:
            self.session.recover(s, action)
            self._pending = [p for p in self._pending if p.id != session_id]

    def export_errors(self, report_ids: Sequence[int], out_dir: Optional[str] = None) -> Path:
        return self.error.export_bundle(report_ids, out_dir or str(self.data_dir / "Reports"))

    # ---- 数据管理门面（§7.3 / S1-09）----
    def get_data_dir(self) -> Path:
        return self.data_dir

    def validate_data_dir(self, path: str | Path) -> ValidationResult:
        return StorageService.validate(path)

    def relocate_data(self, new_dir: str | Path) -> Path:
        new_db = self.storage.relocate(new_dir)
        self.repo.set_connection(self.storage.conn)
        self._conn = self.storage.conn
        self.db_path = self.storage.db_path
        self.data_dir = self.storage.data_dir
        self.repo.data_dir = str(self.data_dir)       # G8：迁移后同步
        self.repo.db_path = str(self.db_path)
        self.export.data_dir = self.data_dir
        set_anchor_dir(str(new_dir))       # 下次启动默认使用新目录
        self._log.info(f"数据目录已迁移至 {new_dir}")
        return new_db

    def backup(self) -> Path:
        return self.storage.backup()

    def restore(self, backup_path: str | Path) -> Path:
        pre = self.storage.restore(backup_path)
        self._log.info(f"已从备份恢复，恢复前快照: {pre.name}")
        return pre

    def list_backups(self):
        return self.storage.list_backups()

    def list_sessions(self, date: Optional[str] = None) -> Sequence:
        return self.repo.sessions.list_all() if date is None \
            else self.repo.sessions.list_by_date(date)

    def export_sessions(self, date: Optional[str] = None) -> Path:
        return self.export.export_sessions(date)

    def export_state_events(self, session_id: str) -> Path:
        return self.export.export_state_events(session_id)

    def export_error_reports(self) -> Path:
        return self.export.export_error_reports()

    def delete_session(self, session_id: str) -> bool:
        self.repo.sessions.delete(session_id)   # 外键级联清理 state_events/reports
        self._log.info(f"删除会话 {session_id}", session_id=session_id)
        return True

    def delete_sessions_by_date(self, date: str) -> int:
        removed = 0
        for s in self.repo.sessions.list_by_date(date):
            self.repo.sessions.delete(s.id)
            removed += 1
        return removed


    # ---- 内部 ----
    def _on_control_request(self, event) -> None:
        """通用会话控制请求处理器（G7）。请求方只发事件，不直接调门面。

        payload: {"action": "start"|"stop"|"pause"|"resume", ...}
        start 额外接受 type/name/config；仅在无活动会话时生效。
        """
        p = event.payload or {}
        action = str(p.get("action", "")).lower()
        if action == "start":
            if not getattr(self.session, "active", None):
                self.start_session(str(p.get("type", "custom")),
                                   str(p.get("name", "计划任务")),
                                   p.get("config") or {})
        elif action == "stop":
            self.stop(str(p.get("reason", "control_request")))
        elif action == "pause":
            self.pause()
        elif action == "resume":
            self.resume()

    def _on_module_control(self, event) -> None:
        """处理 module.control.request：到点自动启动/停止指定模块。"""
        try:
            payload = getattr(event, "payload", {}) or {}
            module_id = str(payload.get("module_id") or "").strip()
            action = str(payload.get("action") or "").strip().lower()
            if not module_id:
                return
            if action == "start":
                self.start_module(module_id)
            elif action == "stop":
                self.stop_module(module_id)
            elif action == "enable":
                self.enable(module_id)
            elif action == "disable":
                self.disable(module_id)
        except Exception as exc:  # noqa: BLE001 控制请求失败不得拖垮总线
            try:
                self.error.report(code="MODULE_CONTROL", severity="warning",
                                  message=f"模块定时控制失败: {exc}")
            except Exception:  # noqa: BLE001
                pass

    def _on_module_error(self, event) -> None:
        mid = event.payload.get("module_id")
        if getattr(self.session, "active", None):
            self.session.abort(mid or "unknown", event.payload.get("code", "MODULE_ERROR"))

    def _on_bus_error(self, exc, event, owner) -> None:
        if exc is None:
            self.error.report(code="BUS_OVERFLOW", module=owner, severity="warning",
                              message="EventBus 队列溢出，已丢弃最旧批量事件")
            return
        # 防死循环：处理器异常 -> 记错误事件 -> 又触发某个处理器 -> 再异常……
        # 超过阈值后只写文件日志，不再产生新的错误事件（否则刷屏、拖垮界面）。
        self._bus_err_count = getattr(self, "_bus_err_count", 0) + 1
        self._log.warning(f"事件处理器异常 owner={owner} "
                          f"type={getattr(event, 'type', None)}: {exc!r}")
        if self._bus_err_count > 20:
            return
        try:
            self.error.from_exception(exc, code="BUS_HANDLER", module=str(owner),
                                      session_id=getattr(event, "session_id", None))
        except Exception:  # noqa: BLE001 错误上报本身失败时不再二次上报
            pass

    def shutdown(self) -> None:
        try:
            if getattr(self.session, "active", None):
                self.session.stop("shutdown")
        except Exception:  # noqa: BLE001
            pass
        self.modules.stop_all(getattr(self.session, "active_session_id", "") or "", "shutdown")
        self.modules.stop_app_scoped("")
        self.modules.dispose_all()
        self.bus.stop()
        if self.logging:
            self.logging.close()
        self._conn.close()


class _NoopLogger:
    def __getattr__(self, _):
        return lambda *a, **k: None


class _NoopLogging:
    def for_module(self, _mid):
        return _NoopLogger()
