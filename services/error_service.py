"""错误报告服务（技术规范 §9）。入库前与导出前两级脱敏（PRD S1-08 硬要求）。

红线：诊断包禁止包含原始音频/视频/截图/媒体路径/密钥；导出前自动隐私检查。
"""
from __future__ import annotations

import json
import re
import traceback
import zipfile
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from core.contracts.events import DeliveryMode, Event, IEventBus
from core.contracts.util import iso_utc

# 命中即视为媒体/敏感，导出前剔除
_MEDIA_EXT = re.compile(
    r"\.(wav|mp3|aac|ogg|flac|m4a|mp4|avi|mkv|mov|png|jpg|jpeg|bmp|gif|webp)\b", re.I)
_ABS_PATH = re.compile(r"(?:[A-Za-z]:\\|/)[^\s\"']+\.(?:wav|mp3|mp4|png|jpg|jpeg|avi|mov|mkv)\b", re.I)
_SECRET_KEYS = re.compile(r"(?i)^(.*_)?(password|passwd|secret|token|api_?key|authorization)$")


def _redact_value(key: str, value: Any) -> tuple[bool, Any]:
    """返回 (是否脱敏, 新值)。"""
    if _SECRET_KEYS.match(str(key)):
        return True, "***"
    if isinstance(value, str):
        if _MEDIA_EXT.search(value) or _ABS_PATH.search(value):
            return True, "<redacted-media-path>"
        return False, value
    if isinstance(value, Mapping):
        return redact_dict(value)
    if isinstance(value, (list, tuple)):
        return redact_any_list(value)
    return False, value


def redact_dict(d: Mapping[str, Any]) -> tuple[bool, dict]:
    changed = False
    out: dict = {}
    for k, v in d.items():
        c, nv = _redact_value(k, v)
        changed = changed or c
        out[k] = nv
    return changed, out


def redact_any_list(lst: Sequence[Any]) -> tuple[bool, list]:
    changed = False
    out = []
    for v in lst:
        if isinstance(v, Mapping):
            c, nv = redact_dict(v)
            changed = changed or c
            out.append(nv)
        elif isinstance(v, str):
            if _MEDIA_EXT.search(v) or _ABS_PATH.search(v):
                changed = True
                out.append("<redacted-media-path>")
            else:
                out.append(v)
        else:
            out.append(v)
    return changed, out


class ErrorService:
    def __init__(self, repo, bus: IEventBus, logger, log_dir: Path,
                 config: Optional[Mapping[str, Any]] = None):
        self._repo = repo
        self._bus = bus
        self._log = logger
        self._log_dir = Path(log_dir)
        self._config = dict(config or {})

    def report(self, *, code: str, module: Optional[str], severity: str, message: str,
               details: Optional[Mapping[str, Any]] = None, stack: str = "",
               session_id: Optional[str] = None) -> int:
        _, red_details = redact_dict(details or {})
        rid = self._repo.error_reports.add(
            code=code, module=module, severity=severity, message=message,
            details=red_details, stack=stack, session_id=session_id)
        getattr(self._log, "warning" if severity in ("info", "warning") else "error")(
            f"[{code}] {message}", session_id=session_id)
        self._bus.publish(Event.make("error.created", "core",
                                     {"report_id": rid, "code": code, "module": module,
                                      "severity": severity}, session_id))
        return rid

    def from_exception(self, exc: BaseException, *, code: str, module: Optional[str],
                       severity: str = "error", session_id: Optional[str] = None) -> int:
        stack = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        return self.report(code=code, module=module, severity=severity,
                           message=str(exc), details={"exception": type(exc).__name__},
                           stack=stack, session_id=session_id)

    def export_bundle(self, report_ids: Sequence[int], out_dir: str | Path) -> Path:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = iso_utc().replace(":", "").replace("-", "")
        bundle = out_dir / f"studypilot_diag_{ts}.zip"

        errors = []
        for rid in report_ids:
            row = self._repo.error_reports.get(rid)
            if row:
                _, det = redact_dict(json.loads(row["details"] or "{}"))
                errors.append({k: row[k] for k in row.keys() if k != "details"}
                              | {"details": det})
        logs = [dict(zip(r.keys(), tuple(r))) for r in self._repo.system_logs.tail(500)]
        _, safe_config = redact_dict(self._config)
        safe_config = _strip_media_paths(safe_config)

        manifest = {"generated_at": iso_utc(), "app_version": self._config.get("app", {}),
                    "errors": errors, "recent_logs": logs, "config": safe_config,
                    "privacy_note": "本包不含任何原始音视频/截图/媒体绝对路径。"}
        text = self._render_text(errors, logs)

        with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            z.writestr("errors.txt", text)
            # 不复制任何 Logs 原始媒体或数据文件，仅结构化文本

        self._privacy_check(bundle)
        return bundle

    @staticmethod
    def _render_text(errors, logs) -> str:
        lines = ["# StudyPilot 诊断报告", "", "## 错误",]
        for e in errors:
            lines.append(f"- id={e['id']} [{e['severity']}] {e['code']} "
                         f"module={e['module']}: {e['message']}")
        lines += ["", "## 最近日志"]
        for l in logs:
            lines.append(f"- {l.get('timestamp')} [{l.get('level')}] "
                         f"{l.get('module')}: {l.get('message')}")
        return "\n".join(lines)

    def _privacy_check(self, bundle: Path) -> None:
        forbidden_ext = (".wav", ".mp3", ".mp4", ".png", ".jpg", ".jpeg", ".avi", ".mov",
                         ".mkv", ".flac", ".ogg")
        with zipfile.ZipFile(bundle) as z:
            for name in z.namelist():
                if name.lower().endswith(forbidden_ext):
                    raise RuntimeError(f"隐私检查失败：诊断包含媒体文件 {name}")
                blob = z.read(name).decode("utf-8", "ignore")
                if _ABS_PATH.search(blob):
                    raise RuntimeError(f"隐私检查失败：诊断包文本含媒体路径 ({name})")


def _strip_media_paths(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return {k: ("<redacted-media-path>" if isinstance(v, str)
                    and _MEDIA_EXT.search(v) else _strip_media_paths(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_strip_media_paths(v) for v in obj]
    return obj
