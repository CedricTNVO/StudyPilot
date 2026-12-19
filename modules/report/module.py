"""数据分析与报告模块（阶段五，PRD §4.5）。常驻模块，手动/会话结束生成报告。

门面不新增业务方法：本模块经 ctx.repo 读会话/音频/事件/状态，复用一期
compute_valid_duration，统计逻辑为纯函数（statistics.py），规则可配置带版本（rules.py）。
报告写入 Reports/YYYY-MM-DD/, 并登记到 framework 的 reports 索引表。
"""
from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from core.contracts.events import Event
from core.contracts.module import (IModule, ModuleContext, ModuleRuntimeState, ModuleStatus,
                                   ValidationResult)
from core.session_manager import compute_valid_duration
from modules.report import rules as rule_engine
from modules.report import statistics as stats


class ReportModule(IModule):
    module_id = "report"
    title = "数据报告"
    version = "1.0.0"

    @staticmethod
    def migrations() -> List:
        from modules.report.migrations import MIGRATIONS
        return list(MIGRATIONS)

    def __init__(self):
        self._cfg: dict = {}
        self._ctx: Optional[ModuleContext] = None
        self._state = ModuleRuntimeState.REGISTERED
        self._generated = 0

    def configure(self, config) -> None:
        self._cfg = dict(config or {})

    def validate(self) -> ValidationResult:
        return ValidationResult.success()

    def start(self, ctx: ModuleContext) -> ModuleStatus:
        self._ctx = ctx
        self._state = ModuleRuntimeState.RUNNING
        self._ensure_default_rules()
        ctx.logger.info("数据报告就绪", session_id=ctx.session_id)
        return self.get_status()

    def pause(self, reason: str = "") -> ModuleStatus:
        self._state = ModuleRuntimeState.PAUSED
        return self.get_status()

    def resume(self) -> ModuleStatus:
        self._state = ModuleRuntimeState.RUNNING
        return self.get_status()

    def stop(self, reason: str = "user") -> ModuleStatus:
        self._state = ModuleRuntimeState.STOPPED
        return self.get_status()

    def dispose(self) -> None:
        pass

    # ---------------- 规则存取 ----------------
    def _ensure_default_rules(self) -> None:
        if not self._ctx:
            return
        row = self._ctx.repo.db.fetchall("SELECT rules_json FROM report_rules WHERE id=1")
        if not row:
            self._ctx.repo.db.execute(
                "INSERT INTO report_rules(id,rules_json) VALUES(1,?)",
                (json.dumps(rule_engine.default_rules(), ensure_ascii=False),))

    def get_rules(self) -> dict:
        if not self._ctx:
            return rule_engine.default_rules()
        self._ensure_default_rules()
        row = self._ctx.repo.db.fetchall("SELECT rules_json FROM report_rules WHERE id=1")[0]
        return rule_engine.load_rules(row[0])

    def set_rules(self, obj: dict) -> None:
        ok, reason = rule_engine.validate_rules(obj)
        if not ok:
            raise ValueError(reason)
        self._ensure_default_rules()
        self._ctx.repo.db.execute("UPDATE report_rules SET rules_json=?,updated_at="
                                  "strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=1",
                                  (json.dumps(obj, ensure_ascii=False),))

    # ---------------- 统计与生成 ----------------
    def compute(self, sessions=None) -> dict:
        if not self._ctx:
            return {}
        repo = self._ctx.repo
        all_sessions = sessions if sessions is not None else repo.sessions.list_all()
        se_map, audio_map, ev_map = {}, {}, {}
        for s in all_sessions:
            sid = s.id if hasattr(s, "id") else s["id"]
            se_map[sid] = repo.state_events.list(sid)
            audio_map[sid] = repo.db.fetchall(
                "SELECT volume,rms,peak FROM audio_records WHERE session_id=?", (sid,))
            ev_map[sid] = repo.db.fetchall(
                "SELECT type,duration_s FROM audio_events WHERE session_id=?", (sid,))
        rows = [s if isinstance(s, dict) else
                {"id": s.id, "type": s.type, "name": s.name,
                 "start_at": s.start_at, "end_at": s.end_at,
                 "planned_start": s.planned_start, "planned_end": s.planned_end,
                 "created_at": s.created_at, "status": s.status.value if s.status else ""}
                for s in all_sessions]
        metrics = stats.compute_metrics(rows, se_map, audio_map, ev_map,
                                        lambda sid: compute_valid_duration(se_map.get(sid, [])))
        metrics["trend"] = stats.daily_trend(rows, audio_map)
        return metrics

    def generate(self, date: Optional[str] = None, sessions=None) -> dict:
        """生成报告：返回统计 dict，并写 CSV/JSON 到 Reports/<日期>/，登记索引。"""
        if not self._ctx:
            return {}
        metrics = self.compute(sessions)
        rules_obj = self.get_rules() if self._cfg.get("include_rules", False) \
            else rule_engine.default_rules()
        verdicts = rule_engine.apply_rules(metrics, rules_obj)

        day = date or datetime.now().strftime("%Y-%m-%d")
        out_dir = self._app_data_dir() / str(self._cfg.get("export_dir_name", "Reports")) / day
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%H%M%S")
        csv_path = out_dir / f"报告_{day}_{stamp}.csv"
        json_path = out_dir / f"报告_{day}_{stamp}.json"
        self._write_csv(csv_path, metrics, verdicts)
        json_path.write_text(json.dumps({"metrics": metrics, "rules": rules_obj,
                                         "verdicts": verdicts}, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        self._ctx.repo.reports.add(self._ctx.session_id or None, str(json_path))
        self._generated += 1
        self._publish("report.generated", {"date": day, "csv": csv_path.name,
                                           "json": json_path.name, "sessions": metrics.get("session_count", 0)})
        return {"metrics": metrics, "rules": rules_obj, "verdicts": verdicts,
                "csv": str(csv_path), "json": str(json_path)}

    def _app_data_dir(self) -> Path:
        # G8：Application 在 repo 上暴露 data_dir（通用能力，无模块 id）
        return Path(getattr(self._ctx.repo, "data_dir", ".")
                    or Path(str(getattr(self._ctx.repo, "db_path", "studypilot.db"))).parent.parent)

    @staticmethod
    def _write_csv(path: Path, metrics: dict, verdicts: list) -> None:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["指标", "数值", "说明"])
            w.writerow(["会话数", metrics.get("session_count", 0), "客观统计"])
            w.writerow(["计划时长(秒)", metrics.get("planned_duration_s", 0), "客观统计"])
            w.writerow(["有效监测时长(秒)", metrics.get("valid_duration_s", 0), "排除暂停/异常"])
            w.writerow(["暂停次数", metrics.get("pause_count", 0), "客观统计"])
            w.writerow(["样本数", metrics.get("sample_count", 0), "1Hz 统计"])
            w.writerow(["平均音量(dBFS)", metrics.get("mean_volume", 0), "客观统计"])
            w.writerow(["峰值音量(dBFS)", metrics.get("peak_volume", 0), "客观统计"])
            for k, v in (metrics.get("event_counts") or {}).items():
                w.writerow([f"事件数:{k}", v, "客观统计"])
            for v in verdicts:
                w.writerow([f"规则:{v['id']}", "通过" if v["passed"] else "未通过", v["note"]])

    def _publish(self, etype: str, payload: dict) -> None:
        if self._ctx:
            self._ctx.bus.publish(Event.make(etype, self.module_id, payload,
                                             session_id=self._ctx.session_id))

    def get_status(self) -> ModuleStatus:
        return ModuleStatus(
            self.module_id, self._state,
            self._ctx.session_id if self._ctx else None,
            metrics={"generated": self._generated,
                     "rules_version": (self.get_rules().get("version")
                                       if self._state != ModuleRuntimeState.REGISTERED else "")})
