"""报告统计纯逻辑（阶段五，PRD §4.5）。无框架/Qt 依赖，可离线测试。

原则（PRD §4.5 / §9）：报告同时展示“原始客观统计”与“规则计算结果”，
不把推断包装成事实；评分规则默认不固化，只出客观统计。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Mapping, Optional, Sequence


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def compute_metrics(sessions: Sequence[Mapping], state_events: Mapping[str, Sequence],
                    audio_by_session: Mapping[str, Sequence],
                    events_by_session: Mapping[str, Sequence],
                    valid_duration_fn) -> Dict[str, Any]:
    """按 PRD §4.5 汇总客观指标。

    sessions: 每条含 id/type/planned_start/planned_end/start_at/end_at/status
    state_events: session_id -> 状态事件序列
    audio_by_session: session_id -> audio_records（含 volume/rms/peak）
    events_by_session: session_id -> audio_events（含 type/duration_s）
    valid_duration_fn: (session_id) -> 有效秒数（复用一期 compute_valid_duration）
    """
    out = {
        "session_count": len(sessions),
        "planned_duration_s": 0.0,
        "valid_duration_s": 0.0,
        "pause_count": 0,
        "sample_count": 0,
        "mean_volume": 0.0,
        "peak_volume": 0.0,
        "event_counts": defaultdict(int),
        "event_duration_s": defaultdict(float),
        "anomaly_count": 0,
        "per_session": [],
    }
    all_vols: List[float] = []
    for s in sessions:
        sid = s.get("id") or s["id"]
        se = list(state_events.get(sid, []) or [])
        recs = list(audio_by_session.get(sid, []) or [])
        evs = list(events_by_session.get(sid, []) or [])

        planned = _planned_seconds(s)
        valid = _num(valid_duration_fn(sid))
        pauses = sum(1 for e in se if (e["event_type"] if not isinstance(e, dict)
                                        else e.get("event_type")) == "pause")
        vols = [_num(r["volume"] if not isinstance(r, dict) else r.get("volume"))
                for r in recs]
        all_vols.extend(vols)

        for e in evs:
            etype = e["type"] if not isinstance(e, dict) else e.get("type", "unknown")
            out["event_counts"][etype] += 1
            out["event_duration_s"][etype] += _num(
                e["duration_s"] if not isinstance(e, dict) else e.get("duration_s"))

        out["planned_duration_s"] += planned
        out["valid_duration_s"] += valid
        out["pause_count"] += pauses
        out["sample_count"] += len(recs)
        out["per_session"].append({
            "session_id": sid, "type": s.get("type", ""), "name": s.get("name", ""),
            "planned_s": round(planned, 1), "valid_s": round(valid, 1),
            "pauses": pauses, "samples": len(recs),
            "mean": round(sum(vols) / len(vols), 2) if vols else 0.0,
            "peak": round(max(vols), 2) if vols else 0.0,
        })

    if all_vols:
        out["mean_volume"] = round(sum(all_vols) / len(all_vols), 2)
        out["peak_volume"] = round(max(all_vols), 2)
    out["event_counts"] = dict(out["event_counts"])
    out["event_duration_s"] = {k: round(v, 1) for k, v in out["event_duration_s"].items()}
    return out


def _planned_seconds(s: Mapping) -> float:
    from core.contracts.util import parse_utc
    a, b = s.get("start_at"), s.get("end_at")
    if not a or not b:
        # 退而用 planned_start/planned_end
        a, b = s.get("planned_start"), s.get("planned_end")
    if not a or not b:
        return 0.0
    try:
        return max(0.0, (parse_utc(b) - parse_utc(a)).total_seconds())
    except Exception:  # noqa: BLE001
        return 0.0


def daily_trend(sessions: Sequence[Mapping], audio_by_session: Mapping[str, Sequence],
                bucket: str = "day") -> List[Dict[str, Any]]:
    """按日聚合均值/峰值/样本数，用于趋势展示。"""
    buckets: Dict[str, List[float]] = defaultdict(list)
    for s in sessions:
        sid = s.get("id") or s["id"]
        day = str(s.get("created_at") or "")[:10] or "unknown"
        for r in audio_by_session.get(sid, []) or []:
            v = r["volume"] if not isinstance(r, dict) else r.get("volume")
            try:
                buckets[day].append(float(v))
            except (TypeError, ValueError):
                pass
    return [
        {"day": d, "samples": len(v),
         "mean": round(sum(v) / len(v), 2), "peak": round(max(v), 2)}
        for d, v in sorted(buckets.items())
    ]
