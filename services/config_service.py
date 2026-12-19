"""配置服务（技术规范 §7）。三层优先级深合并，模块只见最终值。

优先级（后者覆盖前者）：打包默认值 -> 用户全局 config.json -> DB module_configs。
真值来源是 DB + 用户文件；默认文件仅作 fallback。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Mapping, Optional

from core.contracts.module import ValidationResult


def deep_merge(base: dict, override: Mapping[str, Any]) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class ConfigService:
    def __init__(self, defaults: Mapping[str, Any], repo=None,
                 user_config_path: Optional[Path] = None):
        self._defaults = copy.deepcopy(dict(defaults))
        self._repo = repo
        self._user_path = Path(user_config_path) if user_config_path else None
        self._user = self._load_user()

    def _load_user(self) -> dict:
        if self._user_path and self._user_path.exists():
            try:
                return json.loads(self._user_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return {}
        return {}

    def get(self, dotted_key: str, default: Any = None) -> Any:
        cur: Any = deep_merge(deep_merge(self._defaults, self._user), {})
        for part in dotted_key.split("."):
            if isinstance(cur, Mapping) and part in cur:
                cur = cur[part]
            else:
                return default
        return cur

    def set(self, dotted_key: str, value: Any) -> None:
        """写入用户级配置（与具体模块无关的通用能力），立即持久化到 config.json。"""
        parts = dotted_key.split(".")
        cur = self._user
        for part in parts[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[part] = nxt
            cur = nxt
        cur[parts[-1]] = value
        if self._user_path:
            try:
                self._user_path.parent.mkdir(parents=True, exist_ok=True)
                self._user_path.write_text(
                    json.dumps(self._user, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass

    def module_config(self, module_id: str) -> Mapping[str, Any]:
        merged: dict = copy.deepcopy(dict(self._defaults.get(module_id, {})))
        merged = deep_merge(merged, self._user.get(module_id, {}))
        if self._repo is not None:
            db = self._repo.module_configs.get(module_id)
            merged = deep_merge(merged, (db or {}).get("config", {}))
        return merged

    def is_enabled(self, module_id: str, default: bool = False) -> bool:
        if self._repo is None:
            return bool(self._defaults.get(module_id, {}).get("enabled", default))
        db = self._repo.module_configs.get(module_id)
        return bool(db["enabled"]) if db else bool(default)

    def set_module(self, module_id: str, key: str, value: Any, *, persist: bool = True) -> None:
        cur = self._repo.module_configs.get(module_id) if self._repo else None
        cfg = dict(cur["config"]) if cur else {}
        cfg[key] = value
        if persist and self._repo is not None:
            enabled = cur["enabled"] if cur else False
            self._repo.module_configs.upsert(module_id, cfg, enabled)

    def set_enabled(self, module_id: str, enabled: bool) -> None:
        if self._repo is not None:
            cur = self._repo.module_configs.get(module_id)
            cfg = cur["config"] if cur else {}
            self._repo.module_configs.upsert(module_id, cfg, bool(enabled))

    @staticmethod
    def validate(raw: Mapping[str, Any], schema: Mapping[str, type]) -> ValidationResult:
        reasons = []
        for k, t in schema.items():
            if k in raw and not isinstance(raw[k], t):
                reasons.append(f"配置项 {k} 类型应为 {t.__name__}")
        return ValidationResult.success() if not reasons else ValidationResult.failure(*reasons)
