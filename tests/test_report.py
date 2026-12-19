"""阶段五：数据分析与报告模块测试（统计纯逻辑 + 规则 + 迁移 + 端到端生成）。"""
import json
from pathlib import Path

import pytest

from core.application import Application

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {
    "app": {"version": "t"},
    "log": {"level": "INFO", "db_min_level": "CRITICAL", "db_min_level_x": "CRITICAL"},
    "event_bus": {"queue_maxsize": 1000},
    "report": {"include_rules": False, "export_dir_name": "Reports"},
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDYPILOT_SIMULATE", "1")
    d = dict(DEFAULTS)
    d["log"] = {"level": "INFO", "db_min_level": "CRITICAL"}
    a = Application(tmp_path, defaults=d, module_search_paths=[ROOT / "modules"])
    yield a
    a.shutdown()


# ---------- 统计纯逻辑 ----------
def test_compute_metrics_objective_only():
    from modules.report.statistics import compute_metrics
    sessions = [{"id": "s1", "type": "self_study", "name": "晚自习",
                 "start_at": "2026-12-18T20:00:00Z", "end_at": "2026-12-18T21:00:00Z"}]
    se = {"s1": []}
    audio = {"s1": [{"volume": -30.0}, {"volume": -20.0}]}
    events = {"s1": [{"type": "loud", "duration_s": 120.0}]}
    m = compute_metrics(sessions, se, audio, events, lambda sid: 3600.0)
    assert m["session_count"] == 1
    assert m["sample_count"] == 2
    assert m["mean_volume"] == -25.0 and m["peak_volume"] == -20.0
    assert m["event_counts"]["loud"] == 1
    assert m["event_duration_s"]["loud"] == 120.0
    assert m["valid_duration_s"] == 3600.0


def test_daily_trend():
    from modules.report.statistics import daily_trend
    sessions = [{"id": "s1", "created_at": "2026-12-18T08:00:00Z"}]
    audio = {"s1": [{"volume": -40.0}, {"volume": -30.0}]}
    t = daily_trend(sessions, audio)
    assert t[0]["day"] == "2026-12-18" and t[0]["samples"] == 2


# ---------- 规则 ----------
def test_rules_default_off_and_validation():
    from modules.report import rules
    d = rules.default_rules()
    assert d["enabled"] is False and "version" in d
    assert rules.apply_rules({"event_duration_s": {"loud": 999}}, d) == []  # 默认不评分
    d2 = {**d, "enabled": True}
    verdicts = rules.apply_rules({"event_duration_s": {"loud": 999}}, d2)
    assert verdicts and verdicts[0]["passed"] is False
    ok, reason = rules.validate_rules({"version": "v1", "rules": [{"op": "bad", "threshold": 1}]})
    assert not ok


def test_rules_versioned_roundtrip():
    from modules.report import rules
    obj = {"version": "custom-v2", "enabled": True,
           "rules": [{"id": "x", "metric": "sample_count", "op": "ge", "threshold": 5,
                      "label": "样本≥5"}]}
    ok, _ = rules.validate_rules(obj)
    assert ok
    assert rules.load_rules(json.dumps(obj))["version"] == "custom-v2"
    assert rules.load_rules("not json")["version"] == rules.DEFAULT_RULES_VERSION


# ---------- 迁移 + 端到端 ----------
def test_schema_rules_persistence(app):
    inst = app.modules._registry["report"].instance
    cols = {r["name"] for r in app.repo.db.fetchall("PRAGMA table_info(report_rules)")}
    assert {"rules_json", "updated_at"} <= cols
    r = inst.get_rules()
    assert r["enabled"] is False
    obj = {"version": "v3", "enabled": True,
           "rules": [{"id": "a", "metric": "sample_count", "op": "ge", "threshold": 1}]}
    inst.set_rules(obj)
    assert inst.get_rules()["version"] == "v3"


def test_generate_report_writes_files(app):
    inst = app.modules._registry["report"].instance
    generated = []
    app.bus.subscribe("report.generated", lambda e: generated.append(e))
    result = inst.generate(date="2026-12-18")
    assert Path(result["csv"]).exists() and Path(result["json"]).exists()
    payload = json.loads(Path(result["json"]).read_text(encoding="utf-8"))
    assert "metrics" in payload and "rules" in payload and "verdicts" in payload
    app.bus.wait_idle(1.0)
    assert generated
