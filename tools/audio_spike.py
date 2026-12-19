"""StudyPilot M0 —— 音频阈值可行性 spike（阶段二规范 §13 M0）。

目的：在进入正式音频模块开发前，用真实设备验证"同一套 dBFS 阈值是否站得住"，
并把结论固化为报告，据此修订阈值默认值与试音向导文案。

依赖：数学核心只用标准库；仅在真机采集时懒加载 sounddevice。

用法（Windows PowerShell）：
    python tools\\audio_spike.py --list                    # 列出麦克风设备
    python tools\\audio_spike.py --selftest                 # 合成信号自测（无需麦克风）
    python tools\\audio_spike.py --fake                     # 无麦克风走通报告链路
    python tools\\audio_spike.py --device 0 --phases 10,15,10   # 真机采集并出报告
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from pathlib import Path

EPS = 1e-9

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# 数值核心与生产模块共用同一实现（单一真值来源）
from modules.audio.dsp import (FLOOR_DBFS, Sample, make_sample, percentile,  # noqa: E402
                               rms_of, to_dbfs)


def samples_from_frames(frames: list, sample_rate: int, block_s: float) -> list:
    out = []
    t = 0.0
    for chunk in frames:
        if not chunk:
            continue
        out.append(make_sample(t, chunk))
        t += block_s
    return out


# ============================================================ 滞回事件判定（纯函数）
@dataclass
class HysteresisCfg:
    trigger_dbfs: float = -30.0
    recover_dbfs: float = -36.0
    min_duration_s: float = 3.0
    recover_hold_s: float = 2.0


@dataclass
class OverEvent:
    start: float
    end: float | None = None
    peak_dbfs: float = FLOOR_DBFS
    values: list[float] = field(default_factory=list)

    @property
    def duration_s(self) -> float:
        return (self.end if self.end is not None else 0.0) - self.start


def evaluate_over(samples: list[Sample], cfg: HysteresisCfg) -> list[OverEvent]:
    """两阈值滞回（阶段二规范 §6.1）。

    - CLOSED: dbfs >= trigger 进入 ARMED，记录段起点 pending_start。
    - ARMED : 若回落 < recover 则取消；累计达到 min_duration_s 才确认为 START（起点取段首）。
    - OPEN  : 仅当 dbfs <= recover 连续 hold_s 才 END（end 取首次回落时刻）。
              期间 dbfs > recover 的抖动不结束事件 —— 抗碎片化。
    """
    events: list[OverEvent] = []
    state = "CLOSED"
    pending_start: float | None = None
    cur: OverEvent | None = None
    below_since: float | None = None

    for s in samples:
        high = s.dbfs >= cfg.trigger_dbfs
        very_low = s.dbfs <= cfg.recover_dbfs

        if state == "CLOSED":
            if high:
                state, pending_start = "ARMED", s.t
            continue

        if state == "ARMED":
            if very_low:                        # 未确认即回落 -> 丢弃
                state, pending_start = "CLOSED", None
                continue
            if (s.t - pending_start) >= cfg.min_duration_s:
                cur = OverEvent(start=pending_start, peak_dbfs=s.dbfs, values=[s.dbfs])
                events.append(cur)
                state, below_since = "OPEN", None
            continue

        # OPEN
        cur.values.append(s.dbfs)
        cur.peak_dbfs = max(cur.peak_dbfs, s.dbfs)
        if very_low:
            if below_since is None:
                below_since = s.t
            elif (s.t - below_since) >= cfg.recover_hold_s:
                cur.end = below_since
                state, pending_start, below_since, cur = "CLOSED", None, None, None
        else:
            below_since = None                  # 抖动复位，但不结束事件

    if state == "OPEN" and cur is not None and cur.end is None:
        cur.end = samples[-1].t                 # 观测窗口内未恢复：截尾
    return [e for e in events if e.end is not None]


def count_crossings(samples: list[Sample], thr: float) -> int:
    n = 0
    prev = None
    for s in samples:
        side = s.dbfs >= thr
        if prev is not None and side != prev:
            n += 1
        prev = side
    return n


# ============================================================ 真机采集
def list_devices() -> None:
    sd = _sounddevice()
    print("输入设备：")
    for i, d in enumerate(sd.query_devices()):
        if d.get("max_input_channels", 0) > 0:
            mark = " <- 默认" if i == sd.default.device[0] else ""
            rate = int(d.get("default_samplerate") or 0)
            print(f"  [{i}] {d['name']}  ch={d['max_input_channels']} sr={rate}{mark}")


def _sounddevice():
    try:
        import sounddevice as sd  # noqa: F401
        return sd
    except ImportError as exc:
        raise SystemExit(
            "缺少 sounddevice。请执行：pip install sounddevice（Python 3.10+ 均可）") from exc


def capture_phase(sd, device: str | int, rate: int, block_s: float,
                  duration_s: float, prompt: str) -> list[Sample]:
    block = max(1, int(rate * block_s))
    print(f"\n>>> {prompt}（{duration_s:.0f} 秒，3 秒后开始）")
    for i in range(3, 0, -1):
        print(f"    {i}...", flush=True)
        time.sleep(1)

    out: list[list[float]] = []
    with sd.InputStream(samplerate=rate, device=device, channels=1,
                        dtype="float32", blocksize=block) as stream:
        got = 0
        while got < duration_s:
            data, _over = stream.read(block)
            out.append([float(x) for x in data.reshape(-1)])
            got += block_s
            print(f"    采集中 {min(got, duration_s):.0f}/{duration_s:.0f}s", end="\r")
        print()
    return samples_from_frames(out, rate, block_s)


# ============================================================ 分析与报告
@dataclass
class PhaseStats:
    name: str
    n: int
    p10: float
    p50: float
    p90: float
    p99: float
    mx: float
    std: float


def phase_stats(name: str, samples: list[Sample]) -> PhaseStats:
    vals = sorted(s.dbfs for s in samples)
    return PhaseStats(name=name, n=len(vals), p10=percentile(vals, 10),
                      p50=percentile(vals, 50), p90=percentile(vals, 90),
                      p99=percentile(vals, 99), mx=vals[-1] if vals else FLOOR_DBFS,
                      std=round(statistics.pstdev(vals), 2) if len(vals) > 1 else 0.0)


def build_report(phases: dict[str, PhaseStats], device_info: str,
                 fake: bool) -> tuple[dict, list[str]]:
    st = phases
    notes: list[str] = []

    sil, read = st.get("silence"), st.get("read")
    noise = st.get("noise")

    separation = round(read.p50 - sil.p90, 1) if (sil and read) else None
    quiet_floor = round(sil.p50 + 3.0, 1) if sil else -60.0

    # 触发阈值建议：安静场景下"异常响声"应高于朗读上限；无朗读样本则退回噪声分位
    if noise:
        trigger = round(max(noise.p90, (read.p50 if read else -40.0) + 6.0), 1)
    else:
        trigger = round((read.p50 if read else -45.0) + 6.0, 1)
    trigger = max(quiet_floor + 6.0, trigger)
    recover = round(trigger - 6.0, 1)
    low_target = round(read.p50 - 6.0, 1) if read else -45.0

    # AGC / 降噪迹象：静默段电平漂移过大，或朗读段动态被压缩
    agc_suspect = bool(sil and sil.std > 3.0)
    if agc_suspect:
        notes.append("静默电平标准差 > 3 dB，疑似系统自动增益(AGC)/降噪在工作。"
                     "建议在 Windows 声音设置中关闭『音频增强/自动增益』，否则阈值解释不稳定。")
    if separation is not None and separation < 6.0:
        notes.append(f"朗读与静默分离度仅 {separation} dB（<6 dB），"
                     "同一套绝对阈值在该设备上不可用：必须走试音向导按设备配置。")
    elif separation is not None and separation < 12.0:
        notes.append(f"分离度 {separation} dB（6–12 dB，勉强可用）：建议滞回带宽放宽到 ≥6 dB。")

    verdict = ("可用" if (separation or 0) >= 12.0 else
               "勉强可用（需按设备校准）" if (separation or 0) >= 6.0 else
               "不可用（必须逐设备试音或改换设备）")

    rec = {
        "quiet_floor_dbfs": round(quiet_floor, 1),
        "over": {"trigger_dbfs": round(trigger, 1), "recover_dbfs": recover,
                 "min_duration_s": 3.0, "recover_hold_s": 2.0},
        "low": {"target_dbfs": low_target, "min_duration_s": 10.0,
                "remind_interval_s": 60, "max_reminds_per_event": 3},
    }
    summary = {"device": device_info, "fake_data": fake,
               "separation_db": separation, "verdict": verdict,
               "recommended_defaults": rec,
               "phases": {k: asdict(v) for k, v in st.items()},
               "notes": notes}
    return summary, notes


def render_markdown(summary: dict) -> str:
    p = summary["phases"]
    lines = ["# StudyPilot M0 阈值可行性报告", ""]
    lines.append(f"- 生成时间：{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}")
    lines.append(f"- 设备：{summary['device']}")
    if summary.get("fake_data"):
        lines.append("- **数据来源：合成样本（--fake），仅用于验证链路与报告格式**")
    lines.append(f"- 朗读/静默分离度：**{summary['separation_db']} dB**")
    lines.append(f"- 结论：**{summary['verdict']}**")
    lines += ["", "## 各阶段 dBFS 分布", "", "| 阶段 | 样本数 | P10 | P50 | P90 | P99 | 最大 | 标准差 |",
              "|---|---|---|---|---|---|---|---|"]
    for k, v in p.items():
        lines.append(f"| {k} | {v['n']} | {v['p10']:.1f} | {v['p50']:.1f} | {v['p90']:.1f} "
                     f"| {v['p99']:.1f} | {v['mx']:.1f} | {v['std']:.1f} |")
    r = summary["recommended_defaults"]
    lines += ["", "## 建议阈值（写入阶段二 §5.1 默认值）", "", "```json",
              json.dumps(r, ensure_ascii=False, indent=2), "```", ""]
    if summary["notes"]:
        lines += ["## 需要注意", ""]
        lines += [f"- {n}" for n in summary["notes"]]
    lines += ["", "## 下一步", "- 报告连同原始 JSON 回传给方案评审，据此修订 `config_defaults` 与试音向导文案。",
              "- 若结论为『不可用/勉强可用』，则把试音向导（规范 §5.3）从『可选』提升为阶段二必做项。", ""]
    return "\n".join(lines)


def write_report(out_dir: Path, summary: dict, raw: dict) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    md = out_dir / "spike_report.md"
    js = out_dir / "spike_raw.json"
    md.write_text(render_markdown(summary), encoding="utf-8")
    js.write_text(json.dumps({"summary": summary, "raw_samples": raw},
                             ensure_ascii=False, indent=2), encoding="utf-8")
    return md, js


# ============================================================ 合成样本（--fake / --selftest）
def synth_phase(kind: str, n: int, block_s: float) -> list[Sample]:
    out: list[Sample] = []
    for i in range(n):
        t = i * block_s
        if kind == "silence":
            rms = 10 ** ((-62 + (0.8 if i % 5 == 0 else 0)) / 20)
        elif kind == "read":
            base = -38 + 4.0 * math.sin(t / 2.0)
            rms = 10 ** (base / 20)
        else:  # noise：朗读基线上叠加突发响声
            loud = (i % 9 == 0 and 8 <= i <= 40)
            base = -40 + (14 if loud else 0) + 2.0 * math.sin(t)
            rms = 10 ** (base / 20)
        out.append(Sample(t=t, dbfs=to_dbfs(rms), rms=rms, peak=min(1.0, rms * 2.2)))
    return out


# ============================================================ 自测
def selftest() -> int:
    fails: list[str] = []

    def check(cond: bool, msg: str) -> None:
        print(("PASS  " if cond else "FAIL  ") + msg)
        if not cond:
            fails.append(msg)

    # 1) dBFS 数值正确性：正弦 0.1 -> RMS=0.1/sqrt2 -> 20*log10(0.1/sqrt2) = -23.0103 dBFS
    frames = [[0.1 * math.sin(2 * math.pi * 100 * i / 16000) for i in range(16000)]]
    db = to_dbfs(rms_of(frames[0]))
    expected = 20.0 * math.log10(0.1 / math.sqrt(2.0))
    check(abs(db - expected) < 0.01, f"正弦 0.1 的 dBFS={db:.3f}（期望 {expected:.3f}）")

    # 2) 静音下限钳制
    check(abs(to_dbfs(rms_of([0.0, 0.0])) - FLOOR_DBFS) < 1e-6, "全零帧钳制到 FLOOR_DBFS")

    # 3) 百分位
    check(abs(percentile([0, 10, 20, 30], 50) - 15.0) < 1e-6, "percentile 中点插值")

    cfg = HysteresisCfg(trigger_dbfs=-30.0, recover_dbfs=-36.0,
                        min_duration_s=5.0, recover_hold_s=2.0)

    # 4) 短促尖峰（未达最短持续）不产生事件
    spike = [Sample(t=float(i), dbfs=(-25.0 if i in (3, 4) else -70.0)) for i in range(20)]
    check(evaluate_over(spike, cfg) == [], "3s 尖峰 < min_duration 5s -> 0 事件（抗瞬时噪声）")

    # 5) 滞回带内 20 次穿越 -> 只产生 1 个事件
    sig = []
    for i in range(40):
        if i < 5:
            db = -70.0                      # 静默
        elif i < 25:                        # trigger(-30) 上下抖动，但不低于 recover(-36)
            db = -25.0 if i % 2 == 1 else -32.0   # 段首 i=5 即高于 trigger
        elif i < 32:
            db = -50.0                      # 充分回落，触发结束
        else:
            db = -70.0
        sig.append(Sample(t=float(i), dbfs=db))
    ev = evaluate_over(sig, cfg)
    cr = count_crossings(sig, cfg.trigger_dbfs)
    check(len(ev) == 1, f"滞回带内 {cr} 次穿越 -> 仅 1 事件（实际 {len(ev)}）")
    if ev:
        check(abs(ev[0].start - 5.0) < 1e-6, f"事件起点取段首（实际 {ev[0].start}）")
        check(ev[0].end is not None and ev[0].end >= 25.0,
              f"事件终点取首次回落（实际 {ev[0].end}）")

    # 6) 未确认即回落 -> 丢弃
    abort = [Sample(t=float(i), dbfs=(-25.0 if i < 3 else -70.0)) for i in range(10)]
    check(evaluate_over(abort, cfg) == [], "持续 3s 后回落（min=5s）不确认事件")

    # 7) 多事件顺序
    multi = []
    for i in range(60):
        if i % 30 < 12:
            db = -20.0
        elif i % 30 < 20:
            db = -28.0
        else:
            db = -55.0
        multi.append(Sample(t=float(i), dbfs=db))
    mev = evaluate_over(multi, cfg)
    check(len(mev) == 2 and mev[0].end <= mev[1].start, f"两段响声 -> 2 个有序事件（实际 {len(mev)}）")

    # 8) 链路：fake 报告可产出且含建议阈值
    phases = {k: phase_stats(k, synth_phase(k, 30, 0.5)) for k in ("silence", "read", "noise")}
    summary, _ = build_report(phases, "SYNTH", fake=True)
    md, js = write_report(Path(__file__).resolve().parent / "_selftest_out", summary, {})
    check(md.exists() and js.exists() and "recommended_defaults" in json.dumps(summary),
          "报告链路产出 md/json 且含建议阈值")

    print("\n== selftest:", "ALL PASS" if not fails else f"{len(fails)} FAILED", "==")
    return 0 if not fails else 1


# ============================================================ 主流程
def interactive(args) -> int:
    sd = _sounddevice()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    dev_info = sd.query_devices(args.device)
    rate = args.samplerate or int(dev_info.get("default_samplerate") or 48000)
    print(f"设备: [{args.device}] {dev_info['name']}  samplerate={rate}")
    print("说明：全程只做电平统计，不保存任何原始音频。")

    d_sil, d_read, d_noise = [float(x) for x in args.phases.split(",")]
    phases: dict[str, PhaseStats] = {}
    raw: dict[str, list[dict]] = {}

    for key, dur, prompt in (
        ("silence", d_sil, "请保持安静（不说话、无环境噪声）"),
        ("read", d_read, "请以平时朗读的音量持续朗读"),
        ("noise", d_noise, "请制造干扰响声（拍手/敲击/旁人说话）"),
    ):
        s = capture_phase(sd, args.device, rate, args.block, dur, prompt)
        phases[key] = phase_stats(key, s)
        raw[key] = [asdict(x) for x in s]

    # 拍手线性度：一次强瞬态应显著高于朗读 P50
    clap = capture_phase(sd, args.device, rate, args.block, 6.0, "请用力拍 3 次手")
    if clap:
        print(f"  拍手峰值={max(c.dbfs for c in clap):.1f} dBFS，"
              f"朗读 P50={phases['read'].p50:.1f} dBFS（差值应 > 6 dB，否则疑 AGC 压缩）")

    summary, notes = build_report(phases, f"{dev_info['name']} @ {rate}Hz", fake=False)
    out_dir = Path(args.out) / datetime.now().strftime("%Y%m%dT%H%M%S")
    md, js = write_report(out_dir, summary, raw)

    print("\n" + "=" * 60)
    print(render_markdown(summary))
    print("=" * 60)
    print(f"报告：{md}\n原始数据：{js}")
    print("提示：控制台若出现乱码属 GBK 编码问题，请以 UTF-8 打开上面的报告文件。")
    return 0


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001  非控制台输出时忽略
        pass
    ap = argparse.ArgumentParser(description="StudyPilot M0 音频阈值可行性 spike")
    ap.add_argument("--list", action="store_true", help="列出输入设备")
    ap.add_argument("--selftest", action="store_true", help="合成信号自测（无需麦克风）")
    ap.add_argument("--fake", action="store_true", help="合成样本走通报告链路")
    ap.add_argument("--device", default=None, help="设备索引或名称")
    ap.add_argument("--samplerate", type=int, default=0)
    ap.add_argument("--block", type=float, default=0.5, help="分析窗口秒")
    ap.add_argument("--phases", default="10,15,10", help="静默,朗读,噪声 时长")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "spike_out"))
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.list:
        list_devices()
        return 0
    if args.fake:
        phases = {k: phase_stats(k, synth_phase(k, 60, args.block))
                  for k in ("silence", "read", "noise")}
        summary, _ = build_report(phases, "SYNTH(fake)", fake=True)
        out = Path(args.out) / datetime.now().strftime("%Y%m%dT%H%M%S")
        md, js = write_report(out, summary, {})
        print(render_markdown(summary))
        print(f"\n报告：{md}")
        return 0

    if args.device is None:
        list_devices()
        print("\n请用 --device <索引> 指定设备后重跑，例如：python tools\\audio_spike.py --device 0")
        return 0
    return interactive(args)


if __name__ == "__main__":
    raise SystemExit(main())
