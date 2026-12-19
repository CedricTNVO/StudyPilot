"""模块管理器（技术规范 §2.6 / §6.2）。发现-注册-启用-生命周期编排，且收集模块迁移。

发现机制基于 module.json 清单（文件路径式 entry），因此新增模块只需放置目录，
核心代码不出现任何业务模块 id 字面量（满足 §12 静态守卫）。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any, List, Mapping, Optional

from core.contracts.events import Event
from core.contracts.module import (IModule, ModuleContext, ModuleRuntimeState,
                                   module_transition_ok)
from core.contracts.state import IllegalModuleTransition


class _Registered:
    def __init__(self, manifest: dict, instance: IModule, path: Path):
        self.manifest = manifest
        self.instance = instance
        self.path = path
        self.state = ModuleRuntimeState.REGISTERED

    @property
    def module_id(self) -> str:
        return self.manifest["module_id"]


class ModuleManager:
    def __init__(self, bus, config_service, logging_service, error_service, repo):
        self._bus = bus
        self._cfg = config_service
        self._logs = logging_service
        self._err = error_service
        self._repo = repo
        self._registry: dict[str, _Registered] = {}

    # ---- 发现 ----
    def discover(self, search_paths: List[str | Path]) -> None:
        for base in search_paths:
            base = Path(base)
            if not base.exists():
                continue
            for child in sorted(p for p in base.iterdir() if p.is_dir()):
                manifest_file = child / "module.json"
                if not manifest_file.exists():
                    continue
                try:
                    self._load_module(child, manifest_file)
                except Exception as exc:  # noqa: BLE001 单模块加载失败不阻断整体
                    self._err.report(code=f"BOOT_MODULE_DISCOVER", module=child.name,
                                     severity="error", message=f"模块加载失败: {exc}",
                                     details={"path": str(child)})

    def _load_module(self, child: Path, manifest_file: Path) -> None:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        cls = _import_entry(manifest["entry"], child)
        instance = cls()
        instance.module_id = manifest["module_id"]
        instance.title = manifest.get("title", manifest["module_id"])
        instance.version = manifest.get("version", "0.0.0")
        reg = _Registered(manifest, instance, child)
        self._registry[reg.module_id] = reg

    def migrations(self) -> List:
        """收集各模块声明的迁移（可选 IModule.migrations()），供框架统一执行。"""
        result: List = []
        for reg in self._registry.values():
            getter = getattr(reg.instance, "migrations", None)
            if callable(getter):
                result.extend(getter())
        return result

    def registered(self):
        return list(self._registry.values())

    def list_modules(self):
        return [{"module_id": r.module_id, "title": r.instance.title,
                 "version": r.instance.version, "state": r.state.value,
                 "has_panel": bool(r.manifest.get("panel")),
                 "has_card": bool(r.manifest.get("card")),
                 "app_scoped": self._is_app_scoped(r),
                 "nav_group": r.manifest.get("nav_group", ""),
                 "enabled": r.state not in (ModuleRuntimeState.DISABLED,
                                            ModuleRuntimeState.REGISTERED)}
                for r in self._registry.values()]

    def param_labels(self, module_id: str) -> dict:
        """按清单声明取参数的中文名与说明（通用能力，不含任何模块 id 字面量）。

        返回 {参数名: {"label": 中文名, "desc": 说明}}；模块未声明时返回空字典。
        """
        reg = self._registry.get(module_id)
        if not reg:
            return {}
        labels = reg.manifest.get("config_labels") or {}
        return dict(labels) if isinstance(labels, dict) else {}

    def load_panel_class(self, module_id: str):
        """按清单声明动态加载模块自带 UI 面板类（通用能力，不含任何模块 id 字面量）。

        面板类约定：构造签名为 (app)。未声明 panel 的模块返回 None。
        """
        reg = self._registry.get(module_id)
        if not reg or not reg.manifest.get("panel"):
            return None
        return _import_entry(reg.manifest["panel"], reg.path)

    def load_card_class(self, module_id: str):
        """按清单声明动态加载模块自带的"总览卡片"类（通用能力 G9）。

        卡片用于图形化总览：模块自己提供摘要视图，框架只负责摆放/增删，
        因此总览面板不需要出现任何业务模块 id 字面量。
        卡片类约定：构造签名为 (app)，可选实现 refresh()。
        """
        reg = self._registry.get(module_id)
        if not reg or not reg.manifest.get("card"):
            return None
        return _import_entry(reg.manifest["card"], reg.path)

    def any_enabled(self) -> bool:
        return any(r.state in (ModuleRuntimeState.IDLE, ModuleRuntimeState.RUNNING,
                               ModuleRuntimeState.PAUSED, ModuleRuntimeState.ENABLED,
                               ModuleRuntimeState.STOPPED)
                   for r in self._registry.values())

    # ---- 单模块独立启停（通用能力 G10，不含任何模块 id 字面量）----
    def start_module(self, module_id: str, session_id: str = "", config=None) -> bool:
        """单独启动某个模块（无论它是 app 常驻还是随 session 型）。

        已 RUNNING 时直接返回 True（幂等）。ENABLED/IDLE/STOPPED 均可启动。
        """
        reg = self._registry.get(module_id)
        if reg is None or reg.state == ModuleRuntimeState.DISABLED:
            return False
        if reg.state == ModuleRuntimeState.RUNNING:
            return True
        ctx = self._make_ctx(reg, session_id, config or {})
        reg.instance.configure(ctx.config)
        return self._safe_call(reg, lambda m, c=ctx: m.start(c), session_id,
                               to=ModuleRuntimeState.RUNNING)

    def stop_module(self, module_id: str, reason: str = "user") -> bool:
        """单独停止某个模块（幂等）。未运行返回 True。"""
        reg = self._registry.get(module_id)
        if reg is None:
            return False
        if reg.state not in (ModuleRuntimeState.RUNNING, ModuleRuntimeState.PAUSED):
            return True
        return self._safe_call(reg, lambda m: m.stop(reason), None,
                               to=ModuleRuntimeState.STOPPED)

    def pause_module(self, module_id: str, reason: str = "user") -> bool:
        """单独暂停某个模块（幂等）。仅运行中有效。"""
        reg = self._registry.get(module_id)
        if reg is None or reg.state != ModuleRuntimeState.RUNNING:
            return False
        return self._safe_call(reg, lambda m: m.pause(reason), None,
                               to=ModuleRuntimeState.PAUSED)

    def resume_module(self, module_id: str) -> bool:
        """单独恢复某个模块（幂等）。仅暂停中有效。"""
        reg = self._registry.get(module_id)
        if reg is None or reg.state != ModuleRuntimeState.PAUSED:
            return False
        return self._safe_call(reg, lambda m: m.resume(), None,
                               to=ModuleRuntimeState.RUNNING)

    def start_all_modules(self, session_id: str = "", config=None) -> None:
        """整体开启：启动所有已启用模块（含常驻）。"""
        for reg in self._registry.values():
            if reg.state != ModuleRuntimeState.DISABLED:
                self.start_module(reg.module_id, session_id, config)

    def stop_all_modules(self, reason: str = "user") -> None:
        """整体关闭：停止所有运行中模块（含常驻），不删除任何历史数据。"""
        for reg in self._registry.values():
            if reg.state in (ModuleRuntimeState.RUNNING, ModuleRuntimeState.PAUSED):
                self.stop_module(reg.module_id, reason)

    def running_modules(self):
        return [r for r in self._registry.values()
                if r.state in (ModuleRuntimeState.RUNNING, ModuleRuntimeState.PAUSED)]

    def stop_session_modules(self, reason: str = "user") -> None:
        """停止所有"随会话"的模块（不含常驻模块）。

        用于会话接管：模块在会话外被单独启动后，又要开始一个学习会话时，
        先把它们的运行态收干净，避免"两套控制"互相打架。
        """
        for reg in self.session_modules():
            if reg.state in (ModuleRuntimeState.RUNNING, ModuleRuntimeState.PAUSED):
                self._safe_call(reg, lambda m: m.stop(reason), None,
                                to=ModuleRuntimeState.STOPPED)

    def session_modules(self):
        """仅返回随 session 起停的模块（剔除 app 常驻）。（通用能力 G6）"""
        return [r for r in self.running_modules() if not self._is_app_scoped(r)]

    # ---- 常驻模块（通用能力 G6：框架不含任何模块 id 字面量）----
    # 清单声明 "lifetime": "app" 的模块在应用启动时 start、关闭时 stop，
    # 不随单个 session 生命周期起停（调度器/后台服务属于此类）。
    def _is_app_scoped(self, reg: _Registered) -> bool:
        return reg.manifest.get("lifetime") == "app"

    def start_app_scoped(self, session_id: str = "") -> None:
        for reg in self._registry.values():
            if not self._is_app_scoped(reg):
                continue
            if reg.state not in (ModuleRuntimeState.IDLE, ModuleRuntimeState.STOPPED,
                                 ModuleRuntimeState.ENABLED):
                continue
            ctx = self._make_ctx(reg, session_id, {})
            reg.instance.configure(ctx.config)
            self._safe_call(reg, lambda m, c=ctx: m.start(c), session_id,
                            to=ModuleRuntimeState.RUNNING)

    def stop_app_scoped(self, session_id: str = "") -> None:
        for reg in self._registry.values():
            if self._is_app_scoped(reg) and reg.state in (
                    ModuleRuntimeState.RUNNING, ModuleRuntimeState.PAUSED):
                self._safe_call(reg, lambda m: m.stop("shutdown"), session_id,
                                to=ModuleRuntimeState.STOPPED)

    # ---- 启用/禁用 ----
    def _set_state(self, reg: _Registered, to: ModuleRuntimeState, session_id=None) -> None:
        if not module_transition_ok(reg.state, to):
            raise IllegalModuleTransition(reg.module_id, reg.state.value, to.value)
        frm = reg.state
        reg.state = to
        self._bus.publish(Event.make("module.state_changed", "core",
                                     {"module_id": reg.module_id, "from": frm.value,
                                      "to": to.value}, session_id=session_id))

    def initialize_enabled(self) -> None:
        for reg in self._registry.values():
            default = bool(reg.manifest.get("enabled_by_default", False))
            enabled = self._cfg.is_enabled(reg.module_id, default=default)
            if enabled:
                self.enable(reg.module_id)
            else:
                self._set_state(reg, ModuleRuntimeState.DISABLED)

    def effective_config(self, module_id: str) -> dict:
        """对外：该模块当前生效的完整参数（清单默认值 + 三层配置合并）。"""
        reg = self._registry.get(module_id)
        return self._effective_config(reg) if reg else {}

    def _effective_config(self, reg: _Registered) -> dict:
        """清单默认值 <- 配置服务（defaults.json/用户/DB）三层合并后的最终值。"""
        base = dict(reg.manifest.get("config_defaults") or {})
        base.update(dict(self._cfg.module_config(reg.module_id)))
        return base

    def enable(self, module_id: str) -> None:
        reg = self._registry[module_id]
        if reg.state == ModuleRuntimeState.DISABLED:
            self._set_state(reg, ModuleRuntimeState.ENABLED)
        elif reg.state == ModuleRuntimeState.REGISTERED:
            self._set_state(reg, ModuleRuntimeState.ENABLED)
        if reg.state == ModuleRuntimeState.ENABLED:
            reg.instance.configure(self._effective_config(reg))
            vr = reg.instance.validate()
            if vr.ok:
                self._set_state(reg, ModuleRuntimeState.IDLE)
                self._cfg.set_enabled(module_id, True)
            else:
                # 用 _set_state 而非直接赋值：validate 失败回退到 DISABLED 也必须发
                # module.state_changed，否则 UI 导航/设置面板不知道启用被拒绝（曾导致
                # "点了视觉辅助开启却没任何反馈"）。
                self._set_state(reg, ModuleRuntimeState.DISABLED)
                self._err.report(code="MODULE_VALIDATE", module=module_id, severity="warning",
                                 message=f"启用校验未通过: {', '.join(vr.reasons)}")

    def disable(self, module_id: str) -> None:
        reg = self._registry.get(module_id)
        if not reg:
            return
        # 运行中则先停止，再禁用；不删除历史数据（§2.6）。
        if reg.state in (ModuleRuntimeState.RUNNING, ModuleRuntimeState.PAUSED):
            self._safe_call(reg, lambda m: m.stop("disable"), None, to=ModuleRuntimeState.STOPPED)
        reg.state = ModuleRuntimeState.DISABLED
        self._cfg.set_enabled(module_id, False)
        self._bus.publish(Event.make("module.state_changed", "core",
                                     {"module_id": module_id, "to": "DISABLED"}))

    # ---- 生命周期编排 ----
    def _make_ctx(self, reg: _Registered, session_id: str, config: Mapping) -> ModuleContext:
        merged = self._effective_config(reg)
        if isinstance(config, Mapping):
            merged.update(dict(config.get(reg.module_id, {}) or {}))
        return ModuleContext(session_id=session_id, module_id=reg.module_id, bus=self._bus,
                             config=merged, logger=self._logs.for_module(reg.module_id),
                             repo=self._repo)

    def start_all(self, session_id: str, config: Mapping) -> None:
        for reg in list(self._registry.values()):
            if self._is_app_scoped(reg):       # 常驻模块不随 session 起停（G6）
                continue
            # 必须同时接受 STOPPED：上一轮 stop 后模块停在 STOPPED，若只认 IDLE，
            # 第二次会话就再也不会启动它（曾导致"停止一次后音频再也不工作"）。
            if reg.state in (ModuleRuntimeState.IDLE, ModuleRuntimeState.STOPPED):
                ctx = self._make_ctx(reg, session_id, config)
                reg.instance.configure(ctx.config)      # 会话级参数为最终生效值
                self._safe_call(reg, lambda m, c=ctx: m.start(c), session_id,
                                to=ModuleRuntimeState.RUNNING)

    def pause_all(self, session_id: str, reason: str = "") -> None:
        for reg in self.session_modules():
            if reg.state == ModuleRuntimeState.RUNNING:
                self._safe_call(reg, lambda m: m.pause(reason), session_id,
                                to=ModuleRuntimeState.PAUSED)

    def resume_all(self, session_id: str) -> None:
        for reg in self.session_modules():
            if reg.state == ModuleRuntimeState.PAUSED:
                self._safe_call(reg, lambda m: m.resume(), session_id,
                                to=ModuleRuntimeState.RUNNING)

    def stop_all(self, session_id: str, reason: str = "user") -> None:
        for reg in self.session_modules():
            self._safe_call(reg, lambda m: m.stop(reason), session_id,
                            to=ModuleRuntimeState.STOPPED)

    def _safe_call(self, reg: _Registered, fn, session_id=None, *, to=None) -> bool:
        try:
            fn(reg.instance)
            if to is not None:
                reg.state = to
            return True
        except Exception as exc:  # noqa: BLE001
            reg.state = ModuleRuntimeState.ERROR
            self._err.from_exception(exc, code=f"MODULE_{reg.module_id.upper()}",
                                      module=reg.module_id, session_id=session_id)
            self._bus.publish(Event.make("module.error", reg.module_id,
                                         {"module_id": reg.module_id}, session_id=session_id))
            return False

    def dispose_all(self) -> None:
        for reg in self._registry.values():
            try:
                reg.instance.dispose()
            except Exception:  # noqa: BLE001
                pass


def _import_entry(entry: str, module_dir: Path):
    """entry 形如 'module.py:ClassName'，按文件加载，避免包路径依赖。"""
    rel, _, cls_name = entry.partition(":")
    file_path = (module_dir / rel).resolve()
    mod_name = f"studypilot_module_{module_dir.name}"
    spec = importlib.util.spec_from_file_location(mod_name, str(file_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"无法导入 {file_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return getattr(mod, cls_name)
