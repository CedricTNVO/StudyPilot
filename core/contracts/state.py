"""契约三：可验证状态机（技术规范 §4）与契约相关异常。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Mapping, Optional


class SessionState(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"


@dataclass
class TransitionCtx:
    """状态转换的守卫输入。"""
    now: datetime
    has_enabled_modules: bool = True
    module_reconnectable: bool = True
    schedule_valid: bool = True
    planned_start: Optional[datetime] = None


@dataclass(frozen=True)
class TransitionResult:
    from_state: SessionState
    to_state: SessionState
    actions: tuple = ()          # 语义动作清单，供上层执行副作用
    reason: str = ""


class StateTransitionError(Exception):
    def __init__(self, frm: SessionState, to: SessionState):
        super().__init__(f"非法状态转换: {frm.value} -> {to.value}")
        self.from_state = frm
        self.to_state = to


class IllegalModuleTransition(Exception):
    def __init__(self, module_id: str, frm: str, to: str):
        super().__init__(f"非法模块转换: {module_id} {frm} -> {to}")
        self.module_id = module_id


class MigrationError(Exception):
    def __init__(self, version: int, name: str, cause: Any):
        super().__init__(f"迁移失败 v{version}:{name}: {cause}")
        self.version = version


class IStateMachine(ABC):
    @abstractmethod
    def can(self, to: SessionState, *, now: datetime, ctx: "TransitionCtx") -> bool: ...

    @abstractmethod
    def transition(self, to: SessionState, *, trigger: str,
                   ctx: "TransitionCtx") -> TransitionResult: ...

    @property
    @abstractmethod
    def current(self) -> SessionState: ...
