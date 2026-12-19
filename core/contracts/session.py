"""契约四：Session 管理（技术规范 §5）。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Optional, Sequence

from .state import SessionState


@dataclass
class Session:
    id: str
    type: str
    name: str
    status: SessionState
    planned_start: Optional[str] = None
    planned_end: Optional[str] = None
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    end_reason: Optional[str] = None
    schedule_id: Optional[str] = None
    config_snapshot: Mapping[str, Any] = field(default_factory=dict)
    tz: str = "UTC"
    created_at: str = ""

    def to_row(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        d["config_snapshot"] = d["config_snapshot"]  # 序列化交由 repository
        return d


class ISessionManager(ABC):
    @abstractmethod
    def create(self, type: str, name: str, config_snapshot: Mapping[str, Any],
               status: SessionState = SessionState.NOT_STARTED,
               planned_start: Optional[str] = None,
               planned_end: Optional[str] = None,
               schedule_id: Optional[str] = None,
               tz: str = "UTC") -> Session: ...

    @abstractmethod
    def get(self, session_id: str) -> Optional[Session]: ...

    @abstractmethod
    def finalize(self, session_id: str, end_reason: str = "user_stop") -> None: ...

    @abstractmethod
    def list_dangling(self) -> Sequence[Session]: ...
