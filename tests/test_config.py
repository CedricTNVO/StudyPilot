import json

from services.config_service import ConfigService, deep_merge
from tests._util import fresh_db


def test_deep_merge():
    assert deep_merge({"a": {"x": 1}}, {"a": {"y": 2}}) == {"a": {"x": 1, "y": 2}}


def test_three_layer_precedence(tmp_path):
    conn, repo = fresh_db(tmp_path)
    user = tmp_path / "config.json"
    user.write_text(json.dumps({"demo": {"tick_ms": 2}}), encoding="utf-8")
    defaults = {"demo": {"tick_ms": 1, "simulate_every_n": 10}}

    cs = ConfigService(defaults, repo, user_config_path=user)
    assert cs.module_config("demo")["tick_ms"] == 2          # user > default
    assert cs.module_config("demo")["simulate_every_n"] == 10

    repo.module_configs.upsert("demo", {"tick_ms": 3}, True)
    assert cs.module_config("demo")["tick_ms"] == 3          # db > user
    assert cs.module_config("demo")["simulate_every_n"] == 10
    conn.close()


def test_get_dotted(tmp_path):
    conn, repo = fresh_db(tmp_path)
    cs = ConfigService({"a": {"b": 7}}, repo)
    assert cs.get("a.b") == 7
    assert cs.get("a.missing", "def") == "def"
    conn.close()


def test_is_enabled_falls_back_to_default(tmp_path):
    conn, repo = fresh_db(tmp_path)
    cs = ConfigService({"demo": {"enabled_by_default": True}}, repo)
    assert cs.is_enabled("demo", default=True) is True        # 无记录 -> 默认
    repo.module_configs.upsert("demo", {}, False)
    assert cs.is_enabled("demo", default=True) is False       # 显式覆盖
    conn.close()
