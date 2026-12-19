"""可配置评分规则（阶段五，PRD §4.5）。默认不固化评分，仅客观统计。

规则必须带版本号，报告同时展示原始统计与规则结果，避免把推断包装成事实。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional

DEFAULT_RULES_VERSION = "objective-only-v1"


def default_rules() -> dict:
    """默认规则：不评分，只定义“达标/需关注”的可解释阈值（可关闭）。"""
    return {
        "version": DEFAULT_RULES_VERSION,
        "enabled": False,           # 默认关闭评分，只出客观统计
        "rules": [
            {"id": "loud_ratio", "metric": "event_duration_s", "key": "loud",
             "op": "le", "threshold": 600, "label": "严重吵闹累计≤10分钟"},
        ],
    }


def validate_rules(obj: Mapping[str, Any]) -> tuple[bool, str]:
    if not isinstance(obj, Mapping):
        return False, "规则须为对象"
    if not str(obj.get("version", "")).strip():
        return False, "规则缺少 version"
    rules = obj.get("rules", [])
    if not isinstance(rules, list):
        return False, "rules 须为数组"
    allowed_ops = {"le", "lt", "ge", "gt", "eq"}
    for r in rules:
        if not isinstance(r, Mapping):
            return False, "单条规则须为对象"
        if r.get("op") not in allowed_ops:
            return False, f"非法 op: {r.get('op')}"
        try:
            float(r.get("threshold"))
        except (TypeError, ValueError):
            return False, "threshold 须为数字"
    return True, "ok"


def _cmp(value: float, op: str, threshold: float) -> bool:
    return {"le": value <= threshold, "lt": value < threshold,
            "ge": value >= threshold, "gt": value > threshold,
            "eq": value == threshold}.get(op, False)


def apply_rules(metrics: Mapping[str, Any], rules: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """对客观统计套用规则，逐条返回可解释结论（不掩盖原始数值）。"""
    if not rules.get("enabled", False):
        return []
    results = []
    for r in rules.get("rules", []) or []:
        field = r.get("metric")
        key = r.get("key")
        raw = metrics.get(field, {})
        value = raw.get(key, 0) if isinstance(raw, Mapping) and key else raw
        try:
            value = float(value)
        except (TypeError, ValueError):
            value = 0.0
        passed = _cmp(value, str(r.get("op")), float(r.get("threshold", 0)))
        results.append({"id": r.get("id", ""), "label": r.get("label", ""),
                        "value": value, "threshold": float(r.get("threshold", 0)),
                        "op": r.get("op"), "passed": passed,
                        "note": "规则结论（可解释），原始统计见同报告"})
    return results


def load_rules(raw: Optional[str]) -> dict:
    if not raw:
        return default_rules()
    try:
        obj = json.loads(raw)
        ok, _ = validate_rules(obj)
        return obj if ok else default_rules()
    except (ValueError, TypeError):
        return default_rules()
