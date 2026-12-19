import zipfile
import pytest

from services.error_service import ErrorService, redact_dict
from tests._util import fresh_db, make_bus


class _NoopLog:
    def __getattr__(self, _):
        return lambda *a, **k: None


def test_redaction_media_and_secret():
    changed, out = redact_dict({"path": "C:\\users\\x\\audio.wav",
                                "api_token": "secret", "n": 1})
    assert out["path"] == "<redacted-media-path>"
    assert out["api_token"] == "***"
    assert out["n"] == 1
    assert changed


def test_report_redacts_before_persist(tmp_path):
    conn, repo = fresh_db(tmp_path)
    bus = make_bus()
    err = ErrorService(repo, bus, _NoopLog(), tmp_path, config={"app": {"name": "x"}})
    rid = err.report(code="MODULE_DEMO", module="demo", severity="error",
                     message="设备不可用", details={"file": "D:\\data\\clip.mp3"},
                     session_id="s1")
    bus.wait_idle(1.0)
    row = repo.error_reports.get(rid)
    assert "<redacted" in row["details"] and "clip.mp3" not in row["details"]
    # error.created 已发布
    bus.stop()
    conn.close()


def test_export_bundle_is_clean(tmp_path):
    conn, repo = fresh_db(tmp_path)
    bus = make_bus()
    err = ErrorService(repo, bus, _NoopLog(), tmp_path, config={"app": {"name": "x"}})
    rid = err.report(code="X", module="m", severity="error", message="boom",
                     details={"src": "/home/u/song.mp3"})
    bus.wait_idle(1.0)
    bundle = err.export_bundle([rid], tmp_path / "Reports")
    with zipfile.ZipFile(bundle) as z:
        assert set(z.namelist()) == {"manifest.json", "errors.txt"}
        assert not [n for n in z.namelist() if n.lower().endswith(
            (".mp3", ".wav", ".png", ".jpg", ".mp4"))]
    conn.close()


def test_export_privacy_check_blocks_leaked_path(tmp_path):
    conn, repo = fresh_db(tmp_path)
    bus = make_bus()
    err = ErrorService(repo, bus, _NoopLog(), tmp_path)
    rid = err.report(code="X", module="m", severity="error", message="ok")
    repo.system_logs.add("ERROR", "参考录音 C:\\tmp\\voice.wav", "core")   # 泄漏点
    with pytest.raises(RuntimeError):
        err.export_bundle([rid], tmp_path / "Reports")
    conn.close()
