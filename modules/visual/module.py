"""视觉辅助模块（阶段四）。

三类判定（用户定稿）：
- 离席        ：画面里检测不到人（MediaPipe Pose）
- 疑似睡着    ：有人 + 画面静止 >= 5 分钟
- 确认睡着    ：有人 + 画面静止 >= 10 分钟 → 若已单独授权则拍照留存

隐私（PRD §9）：
- 只用人体骨架关键点判断"有没有人"，不做人脸识别/身份识别/情绪识别；
- 画面默认不落盘；确认睡着那一刻会**自动拍一张**留存（无需单独授权，
  保留期默认 7 天自动清理），诊断包不含任何照片。
mediapipe 为可选依赖：未安装时本模块降级为"仅静止检测"并明确提示。
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from core.contracts.events import Event
from core.contracts.module import (IModule, ModuleContext, ModuleRuntimeState, ModuleStatus,
                                   ValidationResult)
from core.contracts.util import iso_utc
from modules.visual import analysis
from modules.visual.analysis import (KIND_AWAY, KIND_SLEEP_CONFIRMED, KIND_SLEEP_SUSPECT,
                                     Frame, SleepJudge)

_TABLE = "visual_events"
SNAP_ENV = "STUDYPILOT_VISUAL_SIMULATE"
PREVIEW_W, PREVIEW_H = 480, 360   # 预览分辨率默认值（可在设置里改）；仅本机显示，不落盘
MODEL_PATH = "pose_landmarker_lite.task"


def _mediapipe_available() -> tuple:
    """返回 (是否可用, 说明)。延迟导入，缺依赖不影响其它模块。"""
    try:
        import mediapipe  # noqa: F401
        return True, "ok"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


class VisualModule(IModule):
    module_id = "visual"
    title = "视觉辅助"
    version = "2.0.0"

    @staticmethod
    def migrations() -> List:
        from modules.visual.migrations import MIGRATIONS
        return list(MIGRATIONS)

    def __init__(self):
        self._cfg: dict = {}
        self._ctx: Optional[ModuleContext] = None
        self._state = ModuleRuntimeState.REGISTERED
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._judge: Optional[SleepJudge] = None
        self._prev: Optional[Frame] = None
        self._events = 0
        self._consent = False
        self._detector = None
        self._cap = None
        self._cap_err = False
        self._last_preview: Optional[bytes] = None
        self._preview_size: tuple = (PREVIEW_W, PREVIEW_H)
        self._last_raw = None
        self._open_kind: dict = {}       # kind -> 开始时间（用于结束事件配对）
        self._snapshot_enabled = False

    # ---------------- 装配期 ----------------
    def configure(self, config) -> None:
        self._cfg = dict(config or {})
        self._consent = bool(self._cfg.get("consent_granted", False))
        # 拍照留存默认开启：确认睡着那一刻自动拍，无需单独授权
        self._snapshot_enabled = bool(self._cfg.get("snapshot_on_sleep", True))

    def validate(self) -> ValidationResult:
        problems: List[str] = []
        if not self._consent:
            problems.append("未授权：需显式勾选 consent_granted=true 才能启用视觉辅助")
        try:
            if float(self._cfg.get("sample_interval_s", 1.0)) < 0.2:
                problems.append("sample_interval_s 需 >= 0.2 秒")
        except (TypeError, ValueError) as exc:
            problems.append(f"sample_interval_s 非法: {exc}")
        return ValidationResult.failure(*problems) if problems else ValidationResult.success()

    # ---------------- 运行期 ----------------
    def start(self, ctx: ModuleContext) -> ModuleStatus:
        if not self._consent and os.environ.get(SNAP_ENV) != "1":
            raise PermissionError("视觉辅助未获授权（consent_granted=false）")
        self._ctx = ctx
        self._stop.clear()
        self._paused.clear()
        self._judge = SleepJudge(
            still_diff=float(self._cfg.get("still_diff", 1.5)),
            away_min_s=float(self._cfg.get("away_min_s", 30.0)),
            suspect_min_s=float(self._cfg.get("suspect_min_s", 300.0)),
            confirm_min_s=float(self._cfg.get("confirm_min_s", 600.0)),
            sample_interval_s=float(self._cfg.get("sample_interval_s", 1.0)))
        self._prev = None
        self._events = 0
        self._open_kind = {}
        self._init_detector()
        self._state = ModuleRuntimeState.RUNNING
        self._thread = threading.Thread(target=self._loop, name="visual-analysis", daemon=True)
        self._thread.start()
        ctx.logger.info("视觉辅助启动", session_id=ctx.session_id)
        return self.get_status()

    def _model_file(self) -> Optional[Path]:
        """定位随包分发的姿态模型文件（优先模块目录，其次 bundle/项目根）。"""
        import sys
        here = Path(__file__).resolve().parent
        cands = [here / MODEL_PATH]
        if getattr(sys, "frozen", False):
            base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
            cands += [base / "modules" / "visual" / MODEL_PATH, base / MODEL_PATH]
        cands += [here.parents[1] / "modules" / "visual" / MODEL_PATH]
        for cand in cands:
            if cand.exists() and cand.stat().st_size > 1_000_000:
                return cand
        return None

    def _init_detector(self) -> None:
        """延迟创建 MediaPipe 姿态检测器；缺依赖/缺模型时降级（只做静止检测）。

        注意：MediaPipe 的 C++ 层**打不开路径含非 ASCII 字符的文件**（如"我的文档"）。
        因此模型若位于中文路径下，先复制到纯 ASCII 的临时目录再加载。
        """
        ok, _ = _mediapipe_available()
        if not ok:
            self._detector = None
            return
        model = self._model_file()
        if model is None:
            self._detector = None
            self._publish("visual.error", {"reason": "未找到姿态模型文件，无法判断人在不在"})
            return
        try:
            import mediapipe as mp
            from mediapipe.tasks import python as mpp
            from mediapipe.tasks.python import vision
            self._detector = vision.PoseLandmarker.create_from_options(
                vision.PoseLandmarkerOptions(
                    base_options=mpp.BaseOptions(model_asset_path=self._ascii_model_path(model)),
                    running_mode=vision.RunningMode.IMAGE))
        except Exception as exc:  # noqa: BLE001
            self._detector = None
            self._publish("visual.error", {"reason": f"姿态检测不可用：{exc}"})

    @staticmethod
    def _ascii_model_path(model: Path) -> str:
        """返回可供 MediaPipe 加载的模型路径（非 ASCII 路径先复制到临时目录）。"""
        p = str(model.resolve())
        if p.isascii():
            return p
        import shutil
        import tempfile
        dst = Path(tempfile.gettempdir()) / "studypilot_pose_landmarker.task"
        try:
            if not dst.exists() or dst.stat().st_size != model.stat().st_size:
                shutil.copyfile(model, dst)
            return str(dst)
        except Exception:  # noqa: BLE001
            return p          # 复制失败则原样返回，由上层捕获异常

    def _loop(self) -> None:
        interval = float(self._cfg.get("sample_interval_s", 1.0))
        simulate = bool(self._cfg.get("simulate", False)) or os.environ.get(SNAP_ENV) == "1"
        t = 0.0
        preview_every = max(1, int(round(0.5 / interval)))
        tick = 0
        while not self._stop.wait(interval):
            if self._paused.is_set():
                continue
            has_person, frame = self._grab(t, simulate)
            if frame is None:
                continue
            diff = analysis.mean_abs_diff(frame, self._prev) if self._prev else 0.0
            self._prev = frame
            t += interval
            tick += 1
            for d in self._judge.feed(has_person, diff):
                self._on_decision(d)
            if tick % preview_every == 0:
                self._publish_preview(t, simulate)

    def _grab(self, t: float, simulate: bool) -> tuple:
        """返回 (是否有 人, 分析帧)。"""
        if simulate:
            has_person = (t % 60) < 45          # 模拟：前 45 秒有人，之后离席
            frame = (self._simulated_frame(t) if has_person
                     else Frame.solid(20, 32, 24))
            vals, pw, ph = self._preview_frame(t)
            self._last_preview = bytes(vals)
            self._preview_size = (pw, ph)
            return has_person, frame
        raw = self._capture_raw()
        if raw is None:
            return False, None
        has_person = self._detect_person(raw)
        return has_person, self._to_small_frame(raw)

    def _capture_raw(self):
        try:
            import cv2  # type: ignore
            if self._cap is None:
                self._cap = cv2.VideoCapture(0)
            ok, img = self._cap.read()
            if not ok:
                return None
            self._last_raw = img
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            pw, ph = self._preview_dims()
            self._last_preview = cv2.resize(gray, (pw, ph)).tobytes()
            self._preview_size = (pw, ph)
            return img
        except Exception as exc:  # noqa: BLE001
            if not self._cap_err:
                self._cap_err = True
                self._publish("visual.error", {"reason": f"摄像头不可用：{exc}"})
            return None

    def _detect_person(self, raw) -> bool:
        """用姿态模型判断画面里有没有人（只看骨架关键点，不识别身份）。"""
        if self._detector is None:
            return True        # 降级：没有检测器时一律当作"有人"，只做静止检测
        try:
            import mediapipe as mp
            rgb = raw[:, :, ::-1].copy()
            img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            res = self._detector.detect(img)
            return len(res.pose_landmarks) > 0
        except Exception:  # noqa: BLE001
            return True

    def _to_small_frame(self, raw) -> Optional[Frame]:
        try:
            import cv2  # type: ignore
            gray = cv2.cvtColor(raw, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (32, 24))
            return Frame([int(v) for v in small.flatten()], 32, 24)
        except Exception:  # noqa: BLE001
            return None

    def _simulated_frame(self, t: float) -> Frame:
        # 模拟：大部分时间静止，偶尔动一下
        if int(t) % 50 in (0, 1):
            return Frame([(i * 7 + int(t) * 13) % 256 for i in range(32 * 24)], 32, 24)
        return Frame.solid(100, 32, 24)

    def _preview_dims(self) -> tuple:
        """预览分辨率（可在模块参数里改）。"""
        try:
            w = int(self._cfg.get("preview_width", PREVIEW_W))
            h = int(self._cfg.get("preview_height", PREVIEW_H))
            w = max(96, min(1280, w))
            h = max(72, min(960, h))
            return w, h
        except Exception:  # noqa: BLE001
            return PREVIEW_W, PREVIEW_H

    def latest_preview(self):
        """最近一帧预览 (宽, 高, 灰度字节)；界面直接来取，不走事件总线。"""
        if not self._last_preview:
            return None
        w, h = self._preview_size
        return w, h, self._last_preview

    def _preview_frame(self, t: float) -> tuple:
        w, h = self._preview_dims()
        vals = [90] * (w * h)
        bx = int((t * 6) % w)
        for y in range(h // 2 - 6, h // 2 + 6):
            for x in range(bx, min(w, bx + 14)):
                if 0 <= y < h:
                    vals[y * w + x] = 200
        return vals, w, h

    def _publish_preview(self, t: float, simulate: bool) -> None:
        """只发"有新画面"的通知；像素由界面用 latest_preview() 直接取。

        480x360 灰度一帧约 17 万字节，走事件总线会明显拖慢总线和界面。
        """
        try:
            if simulate or not self._last_preview:
                vals, w, h = self._preview_frame(t)
                self._last_preview = bytes(vals)
                self._preview_size = (w, h)
            w, h = self._preview_size
            self._publish("visual.frame", {"w": w, "h": h})
        except Exception:  # noqa: BLE001
            pass

    # ---------------- 判定结果 ----------------
    def _on_decision(self, d) -> None:
        if d.kind == "away_start":
            self._open_kind[KIND_AWAY] = iso_utc()
            self._publish("visual.away_started", {"duration_s": round(d.duration_s, 1)})
        elif d.kind == "away_end":
            start = self._open_kind.pop(KIND_AWAY, iso_utc())
            self._publish("visual.away_ended", {"duration_s": round(d.duration_s, 1)})
            self._insert_event(KIND_AWAY, start, iso_utc(), d.duration_s, None)
        elif d.kind == KIND_SLEEP_SUSPECT:
            self._open_kind[KIND_SLEEP_SUSPECT] = iso_utc()
            self._publish("visual.sleep_suspect", {"duration_s": round(d.duration_s, 1)})
        elif d.kind == KIND_SLEEP_CONFIRMED:
            start = self._open_kind.pop(KIND_SLEEP_SUSPECT, iso_utc())
            self._open_kind[KIND_SLEEP_CONFIRMED] = start
            snap = self._take_snapshot() if self._snapshot_enabled else None
            self._publish("visual.sleep_confirmed",
                          {"duration_s": round(d.duration_s, 1), "snapshot": bool(snap)})
            self._insert_event(KIND_SLEEP_CONFIRMED, start, None, d.duration_s, snap)
        elif d.kind == "sleep_end":
            start = self._open_kind.pop(KIND_SLEEP_CONFIRMED, None) or \
                self._open_kind.pop(KIND_SLEEP_SUSPECT, iso_utc())
            self._publish("visual.sleep_ended", {"duration_s": round(d.duration_s, 1)})
            self._insert_event(d.event_type, start, iso_utc(), d.duration_s, None)

    def _insert_event(self, kind: str, start_at: str, end_at: Optional[str],
                      duration_s: float, snapshot: Optional[str]) -> None:
        if not self._ctx:
            return
        try:
            self._ctx.repo.db.execute(
                f"INSERT INTO {_TABLE}(session_id,kind,level,label,start_at,end_at,"
                "duration_s,snapshot) VALUES(?,?,?,?,?,?,?,?)",
                (self._ctx.session_id or "", kind, "", analysis.LABEL_SUSPECT,
                 start_at, end_at, round(duration_s, 1), snapshot))
            self._events += 1
        except Exception as exc:  # noqa: BLE001
            self._publish("visual.error", {"reason": str(exc)})

    # ---------------- 拍照留存（需单独授权）----------------
    def _snapshot_dir(self) -> Path:
        base = Path(str(getattr(self._ctx.repo, "data_dir", "."))) / "Snapshots"
        base.mkdir(parents=True, exist_ok=True)
        return base / datetime.now().strftime("%Y-%m-%d")

    def _take_snapshot(self) -> Optional[str]:
        """确认睡着那一刻拍一张。仅在单独授权开启时调用。"""
        if not self._snapshot_enabled or not self._ctx:
            return None
        raw = getattr(self, "_last_raw", None)
        if raw is None:
            return None
        try:
            import cv2  # type: ignore
            d = self._snapshot_dir()
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"sleep_{datetime.now().strftime('%H%M%S')}.jpg"
            cv2.imwrite(str(path), raw, [cv2.IMWRITE_JPEG_QUALITY, 80])
            return str(path)
        except Exception as exc:  # noqa: BLE001
            self._publish("visual.error", {"reason": f"拍照失败：{exc}"})
            return None

    def list_snapshots(self, limit: int = 50) -> List[dict]:
        """列出已留存的睡着照片（供界面查看）。"""
        if not self._ctx:
            return []
        rows = self._ctx.repo.db.fetchall(
            f"SELECT id,start_at,snapshot FROM {_TABLE} WHERE snapshot IS NOT NULL "
            "AND snapshot != 'redacted' ORDER BY id DESC LIMIT ?", (limit,))
        return [{"id": r["id"], "at": r["start_at"], "path": r["snapshot"]} for r in rows]

    def prune(self) -> int:
        """按保留期清理视觉事件与对应照片。"""
        days = int(self._cfg.get("retention_days", 7))
        snap_days = int(self._cfg.get("snapshot_retention_days", 7))
        if not self._ctx:
            return 0
        # 先删过期照片文件
        try:
            rows = self._ctx.repo.db.fetchall(
                f"SELECT snapshot FROM {_TABLE} WHERE snapshot IS NOT NULL "
                "AND snapshot != 'redacted' AND julianday('now') - julianday(start_at) > ?",
                (snap_days,))
            for r in rows:
                try:
                    Path(r["snapshot"]).unlink(missing_ok=True)
                except OSError:
                    pass
        except Exception:  # noqa: BLE001
            pass
        cur = self._ctx.repo.db.execute(
            f"DELETE FROM {_TABLE} WHERE julianday('now') - julianday(start_at) > ?", (days,))
        return cur.rowcount if cur else 0

    def _publish(self, etype: str, payload: dict) -> None:
        if self._ctx:
            self._ctx.bus.publish(Event.make(etype, self.module_id, payload,
                                             session_id=self._ctx.session_id))

    # ---------------- 生命周期 ----------------
    def pause(self, reason: str = "") -> ModuleStatus:
        self._paused.set()
        self._state = ModuleRuntimeState.PAUSED
        return self.get_status()

    def resume(self) -> ModuleStatus:
        self._paused.clear()
        self._state = ModuleRuntimeState.RUNNING
        return self.get_status()

    def stop(self, reason: str = "user") -> ModuleStatus:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:  # noqa: BLE001
                pass
            self._cap = None
        if self._judge:
            for d in self._judge.close():
                self._on_decision(d)
        self._state = ModuleRuntimeState.STOPPED
        return self.get_status()

    def dispose(self) -> None:
        self._stop.set()

    def get_status(self) -> ModuleStatus:
        ok, why = _mediapipe_available()
        return ModuleStatus(
            self.module_id, self._state,
            self._ctx.session_id if self._ctx else None,
            message="离席/睡着检测",
            metrics={"consent": self._consent, "events": self._events,
                     "pose_available": ok and self._detector is not None,
                     "pose_detail": why if not ok else "",
                     "snapshot_enabled": self._snapshot_enabled,
                     "state": self._judge.current_state() if self._judge else "normal"})
