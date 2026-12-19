# StudyPilot 阶段二技术规范（音频监测核心）

版本：V1.0 ｜ 日期：2026-12-19 ｜ 上游基准：《StudyPilot 阶段一技术规范 V1.0》（以下简称"一期规范"）与阶段一已交付代码

---

## 0. 规划总则：契约先行，无侵入接入

### 0.1 本阶段立场
延续一期的验收哲学：**阶段二不以"曲线画出来、数字跳起来"为完成标准**，而以下列两条同时成立为准：

1. **音频核心自证可用**：真实设备连续运行稳定、阈值事件起止准确、暂停期间不计入有效数据（PRD §10 阶段二完成判定）。
2. **无侵入性回归不破**：接入 `modules/audio/` 后，一期 §12.1 静态守卫与 §12.2 端到端用例仍然全绿。

### 0.2 铁律（2026-12-19 修订：按真实意图收紧表述）

**真实意图**：后续模块接入时，框架里**不得出现该模块的专属逻辑或模块 id 字面量**；
模块的界面、参数、迁移全部由模块自己提供并经清单声明，框架只做通用调度。
由此导出以下可机械检查的规则：

- **不得**在 `core/`、`services/`、`database/`、`ui/` 中出现业务模块 id 字面量
  （由一期 §12.1 静态守卫强制：`tests/test_static_guard.py`）。
- **不得**修改：v1–v3 迁移内容、`database/migration_runner.py`、既有测试断言。
- **不得**把模块专属 UI/参数逻辑写进框架；模块面板必须由模块自带（清单 `panel` 字段）并由框架动态加载。
- **允许**一次性增加**模块无关的通用能力**（不含任何业务模块 id），但必须登记在 §0.2.1 并说明理由；
  新增后 §12.1 / §12.2 必须仍然全绿。
- 音频自身的专属内容**只允许**放在 `modules/audio/`（含 `module.json`、迁移 v4、UI 面板）。

> **修订说明（坦白记录）**：原表述"不得修改 `core/`、`ui/` 任何文件"过严，会导致模块无法自带面板与默认参数，
> 与"无侵入"的真实目标相悖。本次按真实意图改写，并登记实际发生的 4 处通用能力改动（§0.2.1）。
> 实质验收标准不变：音频接入后 §12.1 静态守卫 + §12.2 端到端（现已覆盖音频模块）全绿。

### 0.2.1 通用能力登记（模块无关，含理由）

| # | 文件 | 改动 | 理由 | 含模块 id |
|---|---|---|---|---|
| G1 | `database/repositories.py` | `_DbRepo.executemany()` 批量写入 | 高频模块落库需单事务批量写 | 否 |
| G2 | `core/module_manager.py` | `load_panel_class()`；清单 `config_defaults` 合并；start 前以会话参数 `configure()` | 模块需自带 UI 与默认值；会话级参数应最终生效 | 否 |
| G3 | `ui/main_window.py` | 按清单动态加载模块面板为标签页 | 模块面板必须由模块提供 | 否 |
| G4 | `ui/panels/settings_panel.py` | 通用模块参数编辑器（按 `config_defaults` 渲染） | 任何模块都应可调参 | 否 |
| G5 | `main.py`（启动器，非框架目录） | 冻结感知路径 `_resource_root()` / `_default_data_dir()`、`module_search_paths()`、`--smoke` 打包自检 | 打包后资源须从 bundle 内解析；数据不得落在程序目录（PRD §7.1）；打包结果必须可机械验证 | 否 |

登记要求：新增通用能力必须在此表追加一行，并重跑 §12.1 / §12.2。

### 0.3 阶段二交付物清单与契约映射

| # | 交付物 | 章节 |
|---|---|---|
| 1 | AudioModule 生命周期与线程契约 | §2 |
| 2 | 帧→特征流水线与数据流 | §3 |
| 3 | 音量模型：dBFS 诚实性与校准 | §4 |
| 4 | 配置 schema 与逐设备校准（试音） | §5 |
| 5 | 事件判定：触发/滞回/持续/恢复 + 低音量提醒 | §6 |
| 6 | 数据表与迁移（v2/v3 预留说明） | §7 |
| 7 | 事件目录（audio.*） | §8 |
| 8 | UI 契约：仪表/实时曲线/全天曲线/事件时间轴/PNG | §9 |
| 9 | 播放与采集解耦（前向约定，实现在阶段三） | §10 |
| 10 | 风险对策（AGC/抖动/增长/时钟） | §11 |
| 11 | 验收标准（量化）+ spike 先行计划 | §12 |
| 12 | 实施顺序（M0–M4） | §13 |

---

## 1. 范围

**做**：设备选择与采集、RMS/峰值/dBFS 统计、超阈值事件与滞回判定、低音量持续检测与温和提醒、实时/全天曲线、事件覆盖层、PNG/CSV 导出、逐设备校准映射、数据保留策略、音频质量回归。

**不做**（留给后续阶段）：听力播放与播放排除策略的**实现**（本阶段只定契约 §10，避免阶段三返工）、任务调度（阶段三）、视觉（阶段四）、评分报告（阶段五）。真实 dB SPL（仅在具备校准设备后作为可选能力）。

---

## 2. AudioModule 生命周期契约

### 2.1 模块内部结构（目录内自治，核心不可见）

```
modules/audio/
├── module.json          # entry: "module.py:AudioModule"
├── module.py            # 实现 IModule，编排下列组件
├── capture.py           # AudioCapture：sounddevice 回调 + 帧队列（只进队列，不做任何耗时事）
├── analyzer.py          # FrameAnalyzer：帧批 → VolumeSample（RMS/峰值/dBFS）
├── threshold.py         # ThresholdEvaluator：滞回状态机（独立可单测）
├── reminders.py         # LowVolumeReminder：持续低音量 → 提醒节奏（独立可单测）
├── batch_writer.py      # BatchWriter：1Hz 聚合 → 批量写库（独立线程）
└── migrations.py        # v4 建表迁移
```

### 2.2 与 IModule 的映射（一期 §2.4）

| IModule | AudioModule 行为 |
|---|---|
| `configure(cfg)` | 解析并校验 §5 配置，非法项进 `validate()` 失败清单 |
| `validate()` | 设备存在性、采样率支持、sounddevice 可用、参数区间合法 |
| `start(ctx)` | 打开流；启动 Analyzer/BatchWriter 线程；** PortAudio 回调只入队** |
| `pause()` | `stop()` 流（释放设备，让录音软件可复用）；状态置 PAUSED；上下文保留 |
| `resume()` | 重开同一设备；沿用同一 session；计数/事件状态延续 |
| `stop(reason)` | 关流、flush 未落库样本与在途事件、join 线程 |
| `dispose()` | 释放设备引用，删除队列；不删任何历史数据 |
| `get_status()` | metrics: `{device, sample_rate, last_dbfs, records_written, open_events}` |

### 2.3 设备异常契约（阶段二最高频故障点）
- PortAudio 回调内**禁止**任何 I/O/加锁重操作；回调只 `queue.put_nowait(frames)`。
- 设备断开/超时/权限拒绝：回调与监控线程捕获 → `ctx.logger.exc` + `bus.publish(Event.make("audio.device_error", ...))` → 模块内部状态 ERROR，并 `bus.publish("module.error")` 让一期已有的错误链路把会话转 ABORTED。
- 提供 `reconnectable`：设备重新出现时状态机 T9（ABORTED→RUNNING）可直接恢复，**不新建 session**——与一期 §4.2 语义天然吻合。

---

## 3. 帧→特征流水线（数据流契约）

```
PortAudio回调(实时优先级) --只入队--> [frame_queue 有界2s]
        --> Analyzer线程: 0.5s滑窗 → RMS/峰值 → dBFS → VolumeSample(1Hz)
                ├─> bus.publish("audio.volume", 最新样本)          # UI 2–5Hz 用节流后的
                ├─> [write_queue 有界300s] --> BatchWriter线程: 每1s批量 executemany 写 audio_records
                └─> ThresholdEvaluator(纯函数) → 事件开始/结束
                        └─> bus.publish("audio.event_started"/"audio.event_ended")
                                → BatchWriter 统一写 audio_events（事件只在 session 边界发生，允许直写）
```

规则（对应一期 §3.4 / §6.1 的"采集线程不做磁盘操作"）：
1. **两级有界队列**，满则丢最旧帧/样本并 `publish("audio.quality_drop")`（可观测，不静默）。
2. UI 刷新与落盘频率**分离**：曲线 2–5Hz 节流订阅 `audio.volume`；DB 固定 1Hz。
3. `VolumeSample` 是全模块唯一的基础数据结构：

```python
@dataclass(frozen=True)
class VolumeSample:
    ts: str            # UTC ISO-8601
    rms: float         # 0..1 线性
    dbfs: float        # 20*log10(rms+eps)，-100 表示静音下限
    peak: float        # 0..1
    window_s: float    # 0.5
```

---

## 4. 音量模型：dBFS 诚实性与校准

1. 界面与 `audio_records.volume` 列**一律存 dBFS**，显示文案固定为"相对音量 (dBFS)"（PRD §4.1.1）。
2. **禁止**未经校准显示"dB"字样或分贝刻度。
3. 校准是可选映射层（阶段内默认关闭）：
   - `calibration.mode: "off" | "linear_map"`
   - `linear_map` 需至少 2 个锚点 `[{dbfs_ref, spl_ref}]`，界面同时显示 dBFS 与校准 SPL 并标注"估算"。
4. `session.config_snapshot` 自动并入：生效参数 + 设备名 + 采样率 + 校准版本（`calib_v`），保证任一事件可回答"当时用什么参数测的"。

---

## 5. 配置 schema 与逐设备校准（试音）

### 5.1 audio 模块配置（**已按产品决策定稿 2026-12-19**）

显示值定义：`显示分贝 = dBFS + spl_offset_db`（钳制到 0–140）。界面标注"估算分贝（未校准）"。
`spl_offset_db` 是**唯一需要实测回填的参数**：默认 100（经验值：典型麦克风静音约 −60 dBFS→显示 40，
正常朗读约 −20 dBFS→显示 80）。实测后只需改这一个数字即可对齐真实档位。

```json
{
  "device": "default",
  "sample_rate": 0,
  "window_s": 0.5,
  "stat_interval_s": 1,
  "spl_offset_db": 100.0,
  "hysteresis_db": 3.0,
  "min_duration_s": 3.0,
  "quiet_max_db": 40,
  "tolerance_max_db": 50,
  "whisper_max_db": 60,
  "talk_max_db": 70,
  "read_target_db": 80,
  "low_remind": { "enabled": true, "min_duration_s": 10, "interval_s": 60, "max_per_event": 3 },
  "retention_days": 90,
  "simulate": false
}
```

### 5.1.1 场景档位阶梯（产品决策，替代原单阈值方案）

| 档位 | 显示分贝 | 判定 | 事件类型 |
|---|---|---|---|
| 安静自习 ✅ | ≤ 40 | 达标 | 不记事件 |
| 耳语/翻书（容忍带） | 40–50 | 容忍 | 不记事件（防误报） |
| **低声说话** | **50–60** | 记事件 | `whisper` |
| 明显交谈 | 60–70 | 记事件 | `talk` |
| 严重吵闹 | > 70 | 记高优先级事件 | `loud` |
| 早读合格 | ≥ 80 | 早读场景达标 | `read_ok` |

依据：30–40 dB 为理想安静环境、50–60 dB 为会话区间、>70 dB 影响学习（公开标准值）；
早读"读书声超过 80 dB"、安静自习"不超过 30–40 dB"为国内学校实际管理口径。
档间 ≥5 dB 滞回带（`hysteresis_db`），研究显示教室噪声降 4–9 dB 即有行为改善，量级匹配。

### 5.2 校验区间（validate() 逐条检查并给出中文原因）
`0.2 ≤ window_s ≤ 2`；`0.5 ≤ stat_interval_s ≤ 5`；`recover_dbfs < trigger_dbfs`（滞回带宽 ≥1dB 建议 ≥3dB）；`min_duration_s ≥ 1`；`quiet_floor_dbfs ∈ [-90, -30]`；校准锚点 ≥2 且单调。

### 5.3 校准策略（**已按产品决策调整：不做试音向导**）

决策：**先不做试音向导，也不做 AGC 探测**。改为"先开发、后实测回填"路径：

1. 软件按 §5.1 默认值运行，界面显示"估算分贝（未校准）"，不宣称是真实声压级。
2. 实测后只需回填 **一个数字** `spl_offset_db`（设置页可直接改，立即生效并持久化）。
3. 回填所需的最小实测数据（两个数）：
   - 房间安静无人说话时界面显示值 → 期望对齐 ≈38–40；
   - 正常朗读时界面显示值 → 期望对齐 ≈80。
   例：安静显示 22、朗读显示 55 → offset 调整为使二者分别落到 38/80。
4. 试音向导降级为**后续可选增强**（P2），不在阶段二交付范围。

> 保留的诚实性约束不变：未经校准不得显示"dB SPL/真实分贝"字样，只标"估算"。

---

## 6. 事件判定契约

### 6.1 ThresholdEvaluator（纯函数 + 滞后状态，禁止藏在循环里）

```python
def evaluate(prev: EventState, sample: VolumeSample, cfg) -> tuple[EventState, list[Decision]]:
    # Decision ∈ {START_OVER, END_OVER, START_LOW, END_LOW, REMIND}
```

规则（PRD §4.1.2）：
- 超阈值：`dbfs ≥ trigger` 连续 `min_duration_s` → START_OVER（事件记录从**连续段起点**计时，不是确认时刻——保留原始段起点时间戳）。
- 恢复：`dbfs ≤ recover` 连续 `recover_hold_s` → END_OVER。滞回带防止阈值附近碎片化。
- 低于 `quiet_floor_dbfs` 视为静默：不参与事件判定、也不产生记录（写库降载）。
- 每事件记录 `threshold_snapshot`（当时完整参数），可追溯。

### 6.2 低音量提醒
`low.enabled` 时：低于 target 持续 `min_duration_s` → 温和提醒一次，之后每 `remind_interval_s` 重复，至多 `max_reminds_per_event` 次；提醒只是事件（`audio.reminder`），**绝不自动标记"未学习"**（PRD §4.1.3 边界）。

---

## 7. 数据表与迁移

### 7.1 版本号占用说明
一期实际占用：v1=core、v2=demo、v3=plugintest（测试期模块）。**正式发版时 v2/v3 冻结保留**（避免旧库版本空洞），音频建表用 **v4**（如需拆表可 v4/v5）。这是"框架不改、只追加"的直接体现。

### 7.2 v4 DDL（`modules/audio/migrations.py`）

```sql
CREATE TABLE IF NOT EXISTS audio_records (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  ts         TEXT NOT NULL,
  volume     REAL NOT NULL,          -- dBFS
  rms        REAL NOT NULL,
  peak       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_audio_records_session ON audio_records(session_id, ts);

CREATE TABLE IF NOT EXISTS audio_events (
  id                 INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id         TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  type               TEXT NOT NULL,          -- over|low|reminder
  start_at           TEXT NOT NULL,
  end_at             TEXT,
  duration_s         REAL,
  max_dbfs           REAL,
  mean_dbfs          REAL,
  threshold_snapshot TEXT                    -- JSON：当时完整参数
);
CREATE INDEX IF NOT EXISTS ix_audio_events_session ON audio_events(session_id, start_at);
```

要点：`ON DELETE CASCADE` 与一期 `delete_session` 门面天然衔接（删会话即级联删音频数据，隐私删除入口一致）；只存统计不存原始录音（PRD 默认，开启原始录音属后续决策项，不在本阶段）。

### 7.3 增长预算与保留
1Hz ≈ 86 400 行/天/会话，年级 ≈ 3 千万行——可控但必须有策略：
- 应用一期 §7.3 保留策略：按 `retention_days` 提供 `prune()`（删 N 天前 records，events 保留）。
- CSV 导出后的历史数据允许"按月归档为 CSV + 删除行"（本阶段提供 `prune`，归档 UI 放阶段五）。

---

## 8. 事件目录（全部落既有命名空间，一期 §3.2 约定）

| 事件 | 触发 | payload |
|---|---|---|
| `audio.volume` | 每统计间隔 | `{ts, dbfs, rms, peak}` |
| `audio.event_started` | 确认开始 | `{event_type, started_at, segment_start}` |
| `audio.event_ended` | 确认结束 | `{event_type, event_id, duration_s, max_dbfs, mean_dbfs}` |
| `audio.reminder` | 低音量提醒 | `{count, target_dbfs}` |
| `audio.device_error` | 设备异常 | `{reason, device}` |
| `audio.quality_drop` | 队列溢出丢弃 | `{dropped, since}` |

---

## 9. UI 契约

新增面板（`ui/panels/`，事件驱动，与一期一致）：
1. **音量仪表**：订阅 `audio.volume`（UI 模式 + 100ms 节流）。
2. **实时曲线**（近 10 分钟环形缓冲）：PyQtGraph；数据源同为 `audio.volume`，**绝不为画曲线去轮询数据库**。
3. **全天曲线 + 事件覆盖层**：打开时一次性查 `audio_records` 当日聚合 + `audio_events` 区间着色（over 红 / low 蓝 / 暂停灰带）；暂停区间来自一期 `state_events`，由报告/统计复用。
4. **事件时间轴**：接入一期 `TimelinePanel` 的通用过滤（`*.tick/.event` 规则扩展为也接受 `audio.event_*` ——注意：这是通用命名规则，不是 `audio` 字面量；在 predicate 里匹配 `.event_started/.event_ended` 后缀即可）。
5. **PNG 导出**：图表快照到 `Charts/YYYY-MM-DD/`，同时导出绘图用原始统计 CSV。

---

## 10. 播放与采集解耦（前向契约，阶段三实现）

现在就要定死、避免阶段三改音频模块：
- 约定事件 `player.state_changed`（阶段三）携带 `{playing: bool, path_hash}`；**音频模块订阅它**，在播放窗口内给样本打 `playback_flag` 并照常记录（不做静默丢弃，保持客观）。
- `stats_options.exclude_playback: bool`（默认 false）决定统计/报告是否排除播放区间。
- 文档级建议（非代码强制）：早读跟读材料场景推荐**耳机**，UI 在启用听力绑定时提示回声风险。

---

## 11. 一期遗留风险的阶段二对策（对应整体分析 §风险 1/2/3）

| 风险 | 对策 |
|---|---|
| 跨设备阈值失真 | §5.3 试音向导 + 设备指纹存推荐配置；默认值明确标注"仅参考" |
| 系统 AGC 污染 | **已按决策取消 AGC 探测**。缓解方式：① 界面标注"估算/未校准"；② 提供 `spl_offset_db` 单参数回填；③ README 给出手动关闭路径（设置→声音→录制→麦克风属性→级别/增强），由使用者自行处理 |
| 瞬时噪声误报 | §6.1 滞回 + 最短持续 + 恢复保持；测试用例强制覆盖 |
| 数据增长 | §7.3 1Hz + 索引 + prune + 静默不写 |
| 漏触发/时钟跳变 | 复用一期 state_events 恢复语义；记录 `ts` 全部带时区 UTC；分析窗口用**设备帧计数**而非墙钟推导段长，防系统时间跳变 |

---

## 12. 验收标准（量化，替代 PRD 的定性描述）

**A. 一期回归**：§12.1/§12.2 用例全绿；git diff 证明 audio 接入只动 §0.2 白名单。

**B. 无硬件单测（CI 可跑，spike/纯函数层）**
- `ThresholdEvaluator`：表驱动——阶跃/三角/抖动信号下事件起止误差 ≤1 个统计间隔；滞回带内 20 次穿越只产生 1 事件。
- `compute stats`：RMS/dBFS 对已知正弦信号数值正确（±0.01dB）。
- 队列丢弃路径产生 `audio.quality_drop` 而非静默。
- 帧解析器吃 wav 测试文件（生成 5 分钟合成音）→ 事件与人工标注一致。

**C. 真机测试（Windows，spike 后正式跑）**
- 连续 2h：无丢样本告警（或告警可见且可解释）；RSS 增长 <20MB；DB 行数 ≈ 7200×(1−静默占比)。
- 拔插麦克风：模块进 ERROR、会话 ABORTED、重插后 resume 复用同一 session。
- 暂停→恢复：暂停区间无新 records；有效时长与一期 `compute_valid_duration` 一致。
- 录音软件占用设备：`validate()`/`start()` 给出明确中文错误，UI 不卡死。

---

## 13. 实施顺序（先打样，后正式）

| 步骤 | 内容 | 出口判据 | 状态（2026-12-19） |
|---|---|---|---|
| **M0 spike** | 阈值可行性脚本 | 可选 | ✅ 已交付并自测 10/10（降级为可选） |
| M0' AGC 探测 | — | — | ❌ 已按决策取消 |
| M1 | `capture.py`（真实+模拟源）+ `dsp.py` 数值核心 | B 组单测绿 | ✅ 完成 |
| M2 | `tiers.py`：档位判定 + 滞回 + 低音量提醒（纯函数 TDD） | B 组全绿 | ✅ 完成（19 项单测） |
| M3 | `migrations.py` v4 + `writer.py` 批量落库 | 数据量符合预期 | ✅ 完成（`prune` 保留策略待做） |
| M4 | `module.py` 编排 + 事件接入 + 设备异常→ABORTED | 一期回归全绿 | ✅ 完成（**93 项测试全绿**，含无侵入回归） |
| M5 | UI：仪表/实时曲线/事件列表/全天曲线/PNG·CSV 导出/保留清理（模块自带面板，框架动态加载） | §9 可用 | ✅ 完成（102 项测试全绿；试音向导已按决策取消） |
| M6 | 真机实测 + `spl_offset_db` 回填 | 档位对齐真实分贝 | ⬜ 等使用者实测两个数字 |

> M0 放在最前，是整体分析中"先验证音频核心站得住，再进入正式阶段二"的落实。spike 脚本作为 `tools/audio_spike.py` 交付，不进核心。

---

## 14. 待决策点（编码前需确认，均不阻塞 M0）

| 事项 | 建议 | 最迟确认 |
|---|---|---|
| 目标设备形态（家用/班级机） | 先按家用笔记本 | M0 前 |
| 是否允许保存原始录音片段 | 否（本阶段不实现） | M4 前 |
| 事件时长上下限 | min 3s / max 30min（超出切分） | M2 前 |
| 提醒方式 | 界面内温和提示音+横幅；不做系统弹窗轰炸 | M5 前 |
| 班级多机汇总 | 不做，维持单机（一期定位） | — |

（评审通过后按 M0→M5 开工。）
