"""core.contracts —— 阶段一接口的唯一权威落点（技术规范 §15）。
实现只依赖此包，不互相依赖具体实现。"""
from .util import new_id, now_utc, iso_utc, parse_utc
from .events import Event, DeliveryMode, Subscription, IEventBus
from .state import (SessionState, TransitionCtx, TransitionResult,
                    StateTransitionError, IllegalModuleTransition,
                    MigrationError, IStateMachine)
from .module import (ModuleRuntimeState, ValidationResult, ModuleContext,
                     ModuleStatus, IModule, module_transition_ok)
from .session import Session, ISessionManager

__all__ = [
    "new_id", "now_utc", "iso_utc", "parse_utc",
    "Event", "DeliveryMode", "Subscription", "IEventBus",
    "SessionState", "TransitionCtx", "TransitionResult",
    "StateTransitionError", "IllegalModuleTransition", "MigrationError", "IStateMachine",
    "ModuleRuntimeState", "ValidationResult", "ModuleContext", "ModuleStatus",
    "IModule", "module_transition_ok",
    "Session", "ISessionManager",
]
