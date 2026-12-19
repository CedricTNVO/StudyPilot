"""契约一：模块生命周期（技术规范 §2）。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Mapping, Optional

if TYPE_CHECKING:  # 仅类型引用，避免运行期循环/Qt 依赖
    from .events import IEventBus


class ModuleRuntimeState(str, Enum):
    UNREGISTERED = "UNREGISTERED"
    REGISTERED = "REGISTERED"
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"
    IDLE = "IDLE"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    ERROR = "ERROR"


# 模块级允许转换（§2.2）。运行态由 ModuleManager 统一驱动。
_MODULE_ALLOWED: dict[str, set[str]] = {
    "REGISTERED": {"ENABLED", "DISABLED"},
    "ENABLED": {"DISABLED", "IDLE"},
    "DISABLED": {"ENABLED"},
    "IDLE": {"RUNNING"},
    "RUNNING": {"PAUSED", "STOPPED", "ERROR"},
    "PAUSED": {"RUNNING", "STOPPED", "ERROR"},
    "STOPPED": {"IDLE", "RUNNING"},
    "ERROR": {"IDLE"},
}


def module_transition_ok(frm: ModuleRuntimeState, to: ModuleRuntimeState) -> bool:
    return to.value in _MODULE_ALLOWED.get(frm.value, set())


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reasons: tuple = ()
    def __bool__(self) -> bool:  # 便于 `if not m.validate():`
        return self.ok

    @staticmethod
    def success() -> "ValidationResult":
        return ValidationResult(True)

    @staticmethod
    def failure(*reasons: str) -> "ValidationResult":
        return ValidationResult(False, tuple(reasons))


@dataclass(frozen=True)
class ModuleContext:
    """生命周期上下文：依赖注入，模块禁止自行 new 服务（§2.3）。"""
    session_id: str
    module_id: str
    bus: "IEventBus"
    config: Mapping[str, Any]
    logger: Any
    repo: Any
    app_version: str = "0.0.0"


@dataclass(frozen=True)
class ModuleStatus:
    module_id: str
    state: ModuleRuntimeState
    session_id: Optional[str] = None
    message: str = ""
    metrics: Mapping[str, Any] = field(default_factory=dict)
    error_code: Optional[str] = None


class IModule(ABC):
    module_id: str = ""
    title: str = ""
    version: str = "0.0.0"

    # 装配期
    def configure(self, config: Mapping[str, Any]) -> None: ...

    def validate(self) -> ValidationResult:
        return ValidationResult.success()

    # 运行期
    @abstractmethod
    def start(self, ctx: ModuleContext) -> ModuleStatus: ...

    @abstractmethod
    def pause(self, reason: str = "") -> ModuleStatus: ...

    @abstractmethod
    def resume(self) -> ModuleStatus: ...

    @abstractmethod
    def stop(self, reason: str = "user") -> ModuleStatus: ...

    def dispose(self) -> None: ...

    @abstractmethod
    def get_status(self) -> ModuleStatus: ...
