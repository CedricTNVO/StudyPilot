"""全天历史：加载/降采样/保留清理/CSV 导出（阶段二规范 §7.3 / §9）。"""
from datetime import datetime, timezone

import pytest

from modules.audio import history
from modules.audio.migrations import _up_v4
from core.contracts.session import Session
from core.contracts.state import SessionState as S
from core.contracts.util import iso_utc
from tests._util import fresh_db


def _iso(epoch_s: float) -> str:
    return history._z(datetime.fromtimestamp(epoch_s, tz=timezone.utc))


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


@pytest.fixture
def repo(tmp_path):
    conn, repos = fresh_db(tmp_path)
    _up_v4(conn)
    repos.sessions.create(Session(id="s", type="self_study", name="测试", status=S.RUNNING,
                                  config_snapshot={}, tz="UTC", created_at=iso_utc()))
    yield repos
    conn.close()


def test_day_bounds_span_24h():
    lo, hi = history.day_bounds_utc("2026-12-19")
    assert abs(history.epoch(hi) - history.epoch(lo) - 86400) < 1.5


def test_load_points_applies_offset(repo):
    d = _today()
    t0 = history.epoch(history.day_bounds_utc(d)[0])
    repo.db.executemany(
        "INSERT INTO audio_records(session_id,ts,volume,rms,peak) VALUES(?,?,?,?,?)",
        [("s", _iso(t0 + 10), -62.0, 0.001, 0.002),
         ("s", _iso(t0 + 20), -20.0, 0.1, 0.2)])
    pts = history.load_points(repo, d, 100.0)
    assert len(pts) == 2
    assert pts[0][1] == pytest.approx(38.0)
    assert pts[1][1] == pytest.approx(80.0)


def test_load_points_excludes_other_days(repo):
    d = _today()
    t0 = history.epoch(history.day_bounds_utc(d)[0])
    repo.db.execute(
        "INSERT INTO audio_records(session_id,ts,volume,rms,peak) VALUES(?,?,?,?,?)",
        ("s", _iso(t0 - 3600), -30.0, 0.03, 0.05))     # 前一天
    assert history.load_points(repo, d, 100.0) == []


def test_load_events(repo):
    d = _today()
    t0 = history.epoch(history.day_bounds_utc(d)[0])
    repo.db.execute(
        "INSERT INTO audio_events(session_id,type,start_at,end_at,duration_s,"
        "max_db,mean_db,threshold_snapshot) VALUES(?,?,?,?,?,?,?,?)",
        ("s", "whisper", _iso(t0 + 5), _iso(t0 + 15), 10.0, 58.0, 55.0, "{}"))
    ev = history.load_events(repo, d)
    assert len(ev) == 1 and ev[0]["type"] == "whisper"


def test_load_pauses_pairs_and_truncates(repo):
    d = _today()
    t0 = history.epoch(history.day_bounds_utc(d)[0])
    repo.db.executemany(
        "INSERT INTO state_events(session_id,event_type,timestamp) VALUES(?,?,?)",
        [("s", "start", _iso(t0 + 1)), ("s", "pause", _iso(t0 + 10)),
         ("s", "resume", _iso(t0 + 20)), ("s", "pause", _iso(t0 + 30))])
    ps = history.load_pauses(repo, d)
    assert len(ps) == 2
    assert ps[0] == (_iso(t0 + 10), _iso(t0 + 20))
    assert ps[1][0] == _iso(t0 + 30)      # 未闭合 -> 截到当日结束


def test_bucket_series_downsamples(repo):
    d = _today()
    t0 = history.epoch(history.day_bounds_utc(d)[0])
    rows = [("s", _iso(t0 + i), -60.0 + (i % 2), 0.001, 0.002) for i in range(120)]
    repo.db.executemany(
        "INSERT INTO audio_records(session_id,ts,volume,rms,peak) VALUES(?,?,?,?,?)", rows)
    pts = history.load_points(repo, d, 100.0)
    s = history.bucket_series(pts, d, bucket_s=60)
    assert len(s) == 2                                  # 120 秒 -> 2 个 60 秒桶
    assert s[0][1] == pytest.approx(40.5, abs=0.6)      # 40/41 交替 -> 均值 40.5


def test_bucket_series_empty():
    assert history.bucket_series([], "2026-12-19") == []


def test_prune_records_deletes_old_only(repo):
    now = datetime.now(timezone.utc)
    old = history._z(now.replace(year=now.year - 1))
    recent = history._z(now)
    repo.db.executemany(
        "INSERT INTO audio_records(session_id,ts,volume,rms,peak) VALUES(?,?,?,?,?)",
        [("s", old, -50.0, 0.003, 0.01), ("s", recent, -50.0, 0.003, 0.01)])
    assert history.prune_records(repo, 90) == 1
    left = repo.db.fetchall("SELECT ts FROM audio_records")
    assert len(left) == 1 and left[0]["ts"] == recent


def test_export_points_csv(tmp_path):
    p = history.export_points_csv([("2026-12-19T01:00:00.000Z", 38.0)], tmp_path / "a.csv")
    lines = p.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0] == "ts,display_db"
    assert "38.0" in lines[1]
