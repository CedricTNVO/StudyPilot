"""Application 数据管理门面：查询/删除/备份/迁移/导出（§7.3 / S1-09）。"""
import os
from pathlib import Path

import pytest

from core.application import Application
from core.contracts.session import Session
from core.contracts.state import SessionState as S
from core.contracts.util import iso_utc

DEFAULTS = {"app": {"version": "t"}, "log": {"level": "INFO", "db_min_level": "CRITICAL"},
            "event_bus": {"queue_maxsize": 500}}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    return Application(tmp_path / "d1", defaults=DEFAULTS, module_search_paths=[])


def test_list_and_create(app):
    app.session.create("self_study", "晚自习", {})
    assert len(app.list_sessions()) >= 1


def test_delete_session(app):
    s = app.session.create("t", "n", {})
    app.repo.state_events.add(s.id, "start", iso_utc())
    assert app.delete_session(s.id)
    assert app.repo.sessions.get(s.id) is None
    assert app.repo.state_events.list(s.id) == []     # 级联清理


def test_backup_and_list(app):
    b = app.backup()
    assert b.exists()
    assert len(app.list_backups()) >= 1


def test_validate_data_dir(app, tmp_path):
    assert app.validate_data_dir(tmp_path / "fresh").ok
    f = tmp_path / "fileblock"
    f.write_text("x")
    assert not app.validate_data_dir(f).ok


def test_relocate_via_facade(app, tmp_path):
    s = app.session.create("t", "迁移前", {})
    d2 = tmp_path / "d2"
    new_db = app.relocate_data(d2)
    assert app.get_data_dir() == d2
    assert app.repo.sessions.get(s.id) is not None     # 连接已热替换，旧数据仍在
    # 锚点写入，供下次启动使用
    assert (tmp_path / "appdata" / "StudyPilot" / "location.json").exists()


def test_export_through_facade(app):
    app.session.create("t", "导出", {})
    p = app.export_sessions()
    assert p.exists()
    assert "导出" in p.read_text(encoding="utf-8-sig")
