# StudyPilot 阶段一技术规范（核心架构与运行基础设施）

版本：V1.0 ｜ 日期：2026-12-18 ｜ 适用范围：阶段一（基础框架），不含任何音频/视觉正式功能

---

## 0. 目的与验收总则

### 0.1 本规范的目的
本规范定义阶段一交付的**五项核心契约**及其接口、数据结构、状态转换规则。它不是功能说明书，而是"后续所有模块必须遵守、且必须仅凭这些契约即可接入"的**接口标准**。本规范一经确认，即作为阶段一编码、测试与代码评审的唯一基准。

### 0.2 验收总则（唯一硬门槛）
> 阶段一的成功**不以页面数或功能数为验收标准**，而以"正式功能模块（首个真实对象是阶段二音频模块）能否**无侵入**地接入"为验收标准。

**"无侵入接入"的可判定定义**：在满足以下全部条件的前提下，新增一个模块即可被系统完整调度、显示、持久化与监控——

1. 不修改 `core/` 下任何文件（application / module_manager / state_manager / event_bus / session）。
2. 不修改 `database/schema` 的迁移框架代码（只允许**新增**一条迁移版本，见 §5）。
3. 不修改 `ui/` 主界面与导航代码。
4. 接入动作仅为：在 `modules/<id>/` 放置实现 `IModule` 的类 + 一份 `module.json` 清单 +（如需）一条数据库迁移。

满足上述四条即视为"无侵入"。§12 给出对应的自动化验收用例 `test_non_invasive_module_integration`，该用例通过，阶段一方可判定为完成。

### 0.3 阶段一交付物与契约映射

| 交付物 | 契约/章节 |
|---|---|
| 模块生命周期规范 | §2 契约一 |
| 可运行 EventBus | §3 契约二 |
| 可验证状态机 | §4 契约三 |
| Session 管理 | §5 契约四 |
| 数据库迁移机制 | §6 契约五 |
| 配置与日志系统 | §7 / §8 |
| DemoModule | §10 |
| 桌面主界面（契约层） | §11 |
| 错误报告系统 | §9 |
| 自动化测试与打包 | §13 / §14 |

---

## 1. 全局约定

### 1.1 标识符
- `session_id`：**UUIDv4 字符串**。一次学习任务/运行的唯一标识，贯穿该次运行产生的所有记录、事件、日志、报告。
- `event_id`：UUIDv4，单条事件唯一标识。
- `module_id`：短横线小写字符串（`audio`、`player`、`demo`…），全局唯一，作为模块注册键与命名空间前缀。
- `trace_id`：可选，跨线程/跨模块关联同一次操作链路的日志聚合键。

### 1.2 时间
- 全部持久化时间戳统一存 **UTC**，ISO-8601 带 `Z`（如 `2026-12-18T07:30:00Z`）。
- 展示层负责转本地时区。每条带时间戳记录**必须可还原时区基准**。
- 数据库中以 TEXT 存储 ISO-8601；`created_at` 默认 `strftime('%Y-%m-%dT%H:%M:%fZ','now')`。

### 1.3 线程模型（强制）
- **UI 线程（Qt 主线程）**：只处理界面与事件渲染，禁止做任何 I/O、采集、计算阻塞。
- **Dispatcher 线程**：EventBus 的唯一分发线程（§3.6）。
- **Worker/模块自有线程**：模块内部异步工作在此，禁止直接调用 UI 对象。
- 跨线程通信只允许两种途径：① EventBus（跨模块）；② Qt `Signal`（EventBus → UI 适配层）。
- 共享可变状态（session 表、状态机当前态）通过单写者（SessionManager / StateManager 各持锁）保护。

### 1.4 错误策略（统一约定）
- 契约层方法**不得吞异常**：可恢复错误转 `error_reports` 并发 `error.created` 事件；不可恢复（状态转换非法、迁移失败）抛类型化异常（`StateTransitionError`、`MigrationError`）。
- 任何对外部资源的失败（磁盘不可写、DB 锁、设备缺失）必须"提示 + 记录 + 不崩溃"。

### 1.5 命名与返回值约定
- 生命周期方法返回结构化状态对象，不返回裸布尔。
- 所有枚举值大写蛇形；所有事件类型 `domain.action` 命名空间形式。
- 公共接口集中在 `core/contracts/`，实现与接口分离，供模块只依赖接口、不依赖实现。

---

## 2. 契约一：模块生命周期规范

### 2.1 设计立场
"模块管理器"的价值取决于生命周期契约是否收敛。阶段一用**抽象基类 `IModule` + 清单 `module.json`** 锁定接口，任何模块（含阶段二音频）只实现它即可被统一管理。

### 2.2 模块级状态枚举（与 §4 全局会话状态是两个层次）

```python
class ModuleRuntimeState(str, Enum):
    UNREGISTERED = "UNREGISTERED"  # 未在注册表中
    REGISTERED   = "REGISTERED"    # 已发现/登记，未启用
    ENABLED      = "ENABLED"       # 已启用，可 start（隐藏≠卸载）
    DISABLED     = "DISABLED"      # 已禁用（保留历史数据，不删除）
    IDLE         = "IDLE"          # 已启用、空闲，等待 start
    RUNNING      = "RUNNING"       # 工作中
    PAUSED       = "PAUSED"        # 暂停，保留上下文
    STOPPED      = "STOPPED"       # 本轮已停止，可再次 start
    ERROR        = "ERROR"         # 模块内部错误，需恢复
```

允许转换（非法转换抛 `IllegalModuleTransition`）：
`REGISTERED→ENABLED→IDLE→RUNNING→(PAUSED↔RUNNING)→STOPPED→IDLE`；`DISABLED→ENABLED`；任意运行态→`ERROR`；`ERROR→IDLE`。`ENABLED↔DISABLED` 不销毁数据。

### 2.3 生命周期上下文（依赖注入，禁止模块自行 new 服务）

```python
@dataclass(frozen=True)
class ModuleContext:
    session_id: str
    module_id: str
    bus: "IEventBus"
    config: "Mapping[str, Any]"      # 该模块已解析的最终配置（§7）
    logger: "ModuleLogger"           # 预绑定 module 标签的记录器
    repo: "IRepositories"            # 数据访问句柄（含 session 作用域）
    app_version: str
```

### 2.4 IModule 抽象接口（契约核心）

```python
class IModule(ABC):
    module_id: str
    title: str
    version: str                      # 模块自身语义版本

    # 装配期（一次）
    def configure(self, config: Mapping[str, Any]) -> None: ...
    def validate(self) -> "ValidationResult":
        """启用前自检：参数合法性、依赖可用性。不通过→DISABLED 并记录原因。"""

    # 运行期（可多次）
    def start(self, ctx: ModuleContext) -> "ModuleStatus":
        """进入 RUNNING；重复 start 抛 IllegalModuleTransition。"""
    def pause(self, reason: str = "") -> "ModuleStatus": ...
    def resume(self) -> "ModuleStatus": ...
    def stop(self, reason: str = "user") -> "ModuleStatus":
        """结束本轮：释放采集/线程/句柄，幂等；STOPPED 后可再 start。"""
    def dispose(self) -> None: ...   # 退出释放，仍不得删除历史数据

    def get_status(self) -> "ModuleStatus": ...
```

### 2.5 统一状态对象

```python
@dataclass(frozen=True)
class ModuleStatus:
    module_id: str
    state: ModuleRuntimeState
    session_id: Optional[str]
    message: str = ""
    metrics: Mapping[str, Any] = field(default_factory=dict)
    error_code: Optional[str] = None
```

### 2.6 契约不变式（评审/测试必覆盖）
1. 模块**只能通过 `ctx.bus` 对外通信**，禁止 import 其他模块内部或直接操作 UI。
2. 模块**不得自建数据库连接**，一律经 `ctx.repo`。
3. `start` 前必须 `IDLE/STOPPED`；`stop` 后线程 join、句柄 close。
4. `pause` 期间不得产生计入"有效监测时长"的新记录。
5. `dispose` 与 `DISABLED` **永不删除历史数据**（PRD §11.1）。

### 2.7 清单 module.json

```json
{
  "module_id": "demo",
  "title": "演示模块",
  "version": "1.0.0",
  "entry": "modules.demo:DemoModule",
  "enabled_by_default": true,
  "requires": [],
  "config_defaults": {},
  "provides_events": ["demo.tick", "demo.simulated_event"],
  "consumes_events": ["session.state_changed"]
}
```

---

## 3. 契约二：EventBus

### 3.1 事件数据结构

```python
@dataclass(frozen=True)
class Event:
    event_id: str            # UUIDv4
    type: str                # "domain.action"，如 "session.state_changed"
    timestamp: str           # UTC ISO-8601
    source: str              # 产生方 module_id 或 "core"
    payload: Mapping[str, Any]
    session_id: Optional[str] = None
    schema_version: int = 1
```

### 3.2 核心事件目录（阶段一定义，阶段二只增不改）

| 事件类型 | 触发方 | payload 关键字段 |
|---|---|---|
| `session.created` | SessionManager | session_id, type, status |
| `session.state_changed` | StateManager | session_id, from, to, reason |
| `session.paused` / `session.resumed` / `session.stopped` | SessionManager | session_id, at, reason |
| `module.state_changed` | ModuleManager | module_id, from, to, session_id |
| `module.error` | 模块 / ErrorService | module_id, error_code, message |
| `error.created` | ErrorService | report_id, code, module, severity |
| `log.record` | LoggingService（可选镜像） | level, module, message |
| `demo.tick` / `demo.simulated_event` | DemoModule | 见 §10 |

约定：会话 `session.*`、模块 `module.*`、错误 `error.*`。新增事件必须落在既有命名空间下。

### 3.3 订阅接口

```python
class IEventBus(ABC):
    def publish(self, event: Event) -> None:
        """非阻塞：入队即返回。UI/worker 线程均可调用。"""
    def subscribe(self, type_pattern: str, handler: Callable[[Event], None],
                  *, mode: "DeliveryMode" = DeliveryMode.ASYNC,
                  predicate: Optional[Callable[[Event], bool]] = None) -> "Subscription": ...
    def unsubscribe_all(self, owner: str) -> None: ...
```

`DeliveryMode`：`ASYNC`（Dispatcher 线程）/ `SYNC`（发布线程内联，仅限核心快速路径）/ `UI`（投递 Qt 主线程，供界面）。

### 3.4 投递语义
- **至多一次**（at-most-once）。
- **每会话有序**：同一 session 事件经单 Dispatcher 线程串行，保证状态事件不乱序。
- **handler 隔离**：单 handler 异常不影响其余；异常捕获→发 `error.created`+日志，派发继续。
- **禁止在 handler 内做阻塞 I/O**（会阻塞 Dispatcher）；耗时处理后异步再 publish 结果事件。

### 3.5 背压与溢出
- 有界队列（默认 `maxsize=10000`）。
- 溢出策略：`BLOCK`（session/module 关键事件，保序）或 `DROP_OLDEST_WITH_ERROR`（log 等高频可丢事件，触发 `error.created(code="BUS_OVERFLOW")`）。

### 3.6 与 Qt 的边界
- EventBus **纯 Python、无 Qt 依赖**（便于离线测试）。
- UI 侧 `QtEventBridge` 订阅并转 Qt `Signal` 刷新界面。**核心从不 import Qt**。这是"无侵入 + UI 解耦"的关键。

---

## 4. 契约三：可验证状态机

### 4.1 会话状态枚举（全局任务生命周期，PRD §4.3.1）

```python
class SessionState(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    PENDING     = "PENDING"
    RUNNING     = "RUNNING"
    PAUSED      = "PAUSED"
    COMPLETED   = "COMPLETED"
    ABORTED     = "ABORTED"
```

### 4.2 状态转换表（定稿，表驱动测试）

| # | From | To | 触发源 | 守卫 | 副作用 |
|---|---|---|---|---|---|
| T1 | NOT_STARTED | PENDING | 创建定时任务 | schedule 合法 | 写 sessions、`session.created` |
| T2 | NOT_STARTED | RUNNING | 用户手动启动 | 至少一个模块 ENABLED | 生成 session、启动模块、`session.state_changed` |
| T3 | PENDING | RUNNING | 到达计划时间 | now≥start_time | `session.state_changed` |
| T4 | RUNNING | PAUSED | 用户/全局暂停 | — | 记 pause_started_at、暂停模块、`session.paused` |
| T5 | PAUSED | RUNNING | 用户恢复 | — | 记 resumed_at、复用同一 session、`session.resumed` |
| T6 | RUNNING | COMPLETED | 到点/正常停止 | — | 写 end_at、停模块、触发 `report.generate`、`session.stopped` |
| T7 | PAUSED | COMPLETED | 暂停中被停 | — | end_reason=stopped_while_paused |
| T8 | RUNNING/PAUSED | ABORTED | 模块/设备异常 | — | end_reason=error、`session.state_changed` |
| T9 | ABORTED | RUNNING | 用户恢复 | 模块可重连 | 复用 session（不新建） |
| T10 | ABORTED | COMPLETED | 用户标记结束 | — | 结束并出部分报告 |

**非法转换**：表外任何转换 → 抛 `StateTransitionError(from,to)` + 写 `error_reports(code="ILLEGAL_TRANSITION")`，绝不静默改写。

### 4.3 关键语义约束
- 恢复必须复用**同一 session_id**（T5/T9），不得新建（PRD §8.2）。
- `PAUSED` 区间不计入有效监测时长、不生成普通音量事件。
- 状态机是**纯逻辑、无 UI、无 I/O** 的确定型 FSM，可离线完整单测（§13）。

### 4.4 接口

```python
class IStateMachine(ABC):
    def can(self, to: SessionState, *, now: datetime, ctx: "TransitionCtx") -> bool: ...
    def transition(self, to: SessionState, *, trigger: str,
                   ctx: "TransitionCtx") -> "TransitionResult": ...
    @property
    def current(self) -> SessionState: ...
```

---

## 5. 契约四：Session 管理

### 5.1 数据结构

```python
@dataclass
class Session:
    id: str                     # UUIDv4
    type: str                   # morning_read|evening_recite|self_study|custom
    name: str
    status: SessionState
    planned_start: Optional[str]
    planned_end: Optional[str]
    start_at: Optional[str]
    end_at: Optional[str]
    end_reason: Optional[str]   # user_stop|timeout|error|stopped_while_paused
    schedule_id: Optional[str]
    config_snapshot: Mapping[str, Any]  # 启动时全参数快照（可复现）
    tz: str
    created_at: str
```

### 5.2 SessionManager 职责（唯一 session 权威源）
1. `create(type, name, config_snapshot, ...) -> Session`：生成 UUIDv4、写 `sessions`、发 `session.created`。
2. 与 `IStateMachine` 协作：状态变更经状态机→落 `sessions.status` 并追加 `state_events`。
3. `finalize(session_id, end_reason)`：写 end_at、触发报告事件、置终态。
4. `get` / `list_by_date` / `list_dangling()`。
5. **启动自检（PRD §8.2 属阶段一）**：扫描 `status ∈ {PENDING,RUNNING,PAUSED,ABORTED}` 悬挂会话→产出恢复候选清单，交 UI"恢复/结束/标记异常"三选一，不自动改数据。

### 5.3 有效时长规则
`valid_duration = Σ(running 区间)`，由 `state_events` 中 RUNNING↔PAUSED/终态配对推导，排除暂停/异常/设备不可用区间。阶段一提供纯函数 `compute_valid_duration(state_events) -> seconds` 并单测。

### 5.4 持久化关联
后续业务记录外键指向 `sessions.id`；媒体按 `session_id`/`YYYY-MM-DD` 归档（PRD §7.1）。

---

## 6. 契约五：数据库与迁移机制

### 6.1 引擎与全局 pragma

```sql
PRAGMA journal_mode = WAL;      -- 并发读写友好
PRAGMA foreign_keys = ON;       -- 强制外键
PRAGMA busy_timeout = 5000;
```

### 6.2 版本管理（迁移框架，阶段一定稿且不再改动）
- 采用 **`PRAGMA user_version`** 作为当前 schema 版本号（单调递增整数）。
- 迁移注册表：有序列表，每项 `Migration(version:int, name:str, up: Callable[[Connection], None])`。
- 执行流程（应用启动初始化时）：
  1. 读取 `user_version`；若为 0 → 视为空库执行全部迁移。
  2. 逐个执行 `version > current` 的迁移，**每条迁移包在事务里**：`BEGIN; <DDL/DML>; PRAGMA user_version = v; COMMIT;`。
  3. 任一失败 → `ROLLBACK` + 抛 `MigrationError` + 终止启动（禁止半升级状态运行）。
  4. 升级前若存在数据 → 触发一次自动备份（PRD §7.3）。
- **幂等要求**：迁移脚本用 `CREATE TABLE IF NOT EXISTS` 等，支持重放。
- **无侵入关系**：阶段二新增 `audio_records/audio_events` 只需**追加一条 `Migration(version=2, ...)`**，不改迁移框架、不改已有版本——这是 §12 验收的关键之一。

### 6.3 阶段一表结构（DDL 权威）

```sql
-- 会话：每次学习任务
CREATE TABLE IF NOT EXISTS sessions (
  id              TEXT PRIMARY KEY,          -- UUIDv4
  type            TEXT NOT NULL,
  name            TEXT NOT NULL,
  status          TEXT NOT NULL,             -- SessionState
  planned_start   TEXT,
  planned_end     TEXT,
  start_at        TEXT,
  end_at          TEXT,
  end_reason      TEXT,
  schedule_id     TEXT,
  config_snapshot TEXT NOT NULL,             -- JSON
  tz              TEXT NOT NULL,
  created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

-- 状态事件：驱动暂停/有效时长/恢复判定
CREATE TABLE IF NOT EXISTS state_events (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  event_type  TEXT NOT NULL,                 -- started|paused|resumed|stopped|aborted|completed
  timestamp   TEXT NOT NULL,
  reason      TEXT,
  meta        TEXT                           -- JSON
);
CREATE INDEX IF NOT EXISTS ix_state_events_session ON state_events(session_id, timestamp);

-- 模块配置与启用状态
CREATE TABLE IF NOT EXISTS module_configs (
  module_id   TEXT PRIMARY KEY,
  config_json TEXT NOT NULL DEFAULT '{}',
  enabled     INTEGER NOT NULL DEFAULT 0,
  updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

-- 运行日志（结构化镜像，明细仍以文件为主）
CREATE TABLE IF NOT EXISTS system_logs (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  level     TEXT NOT NULL,
  module    TEXT,
  message   TEXT NOT NULL,
  session_id TEXT,
  timestamp TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS ix_system_logs_ts ON system_logs(timestamp);

-- 错误报告
CREATE TABLE IF NOT EXISTS error_reports (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  code       TEXT NOT NULL,                  -- 见 §9.2 分类
  module     TEXT,
  severity   TEXT NOT NULL,                  -- info|warning|error|critical
  message    TEXT NOT NULL,
  details    TEXT,                           -- JSON，脱敏后
  stack      TEXT,
  session_id TEXT,
  resolved   INTEGER NOT NULL DEFAULT 0,
  timestamp  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

-- 报告索引（报告文件本身存磁盘，此表仅索引）
CREATE TABLE IF NOT EXISTS reports (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id  TEXT REFERENCES sessions(id) ON DELETE SET NULL,
  report_path TEXT NOT NULL,
  created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
```

> 阶段二音频表（`audio_records/audio_events`）、`schedules` 表**不在阶段一 DDL 内**，通过 `Migration(version=2)` 追加，验证无侵入性。

### 6.4 Repository 契约
```python
class IRepositories(Protocol):
    sessions: "SessionRepository"
    state_events: "StateEventRepository"
    module_configs: "ModuleConfigRepository"
    system_logs: "LogRepository"
    error_reports: "ErrorRepository"
```
模块经 `ctx.repo` 访问；写操作走事务；采集线程不直接做磁盘/DB 阻塞写（PRD §6.1）——由批量写入器在独立线程消化。

---

## 7. 配置系统

### 7.1 来源与优先级（消除"双源歧义"）
生效值 = 深合并，后者覆盖前者：
1. **打包默认值** `config/defaults.json`（只读，随版本发布）。
2. **用户全局配置** `<DataDir>/config.json`（首次运行生成）。
3. **模块运行态配置** `module_configs.config_json`（UI 设置页写入，最高优先）。

规则：模块只见"合并后的最终 config"（注入进 `ModuleContext.config`），**不知道有几层来源**。真值来源=数据库 `module_configs` + 用户文件；默认文件仅作 fallback。

### 7.2 接口
```python
class IConfigService(ABC):
    def get(self, dotted_key: str, default: Any = None) -> Any: ...
    def module_config(self, module_id: str) -> Mapping[str, Any]: ...
    def set_module(self, module_id: str, key: str, value: Any, *, persist=True) -> None: ...
    def validate(self, module_id: str, raw: Mapping[str, Any]) -> "ValidationResult": ...
```
- 配置按**类型化 schema** 校验（键、类型、范围）；非法写入被拒并记 `error_reports`。
- 变更写库同时发 `module.config_changed` 事件，供运行中模块热应用（是否热应用由模块决定）。

---

## 8. 日志系统

### 8.1 双落点规则（明确分工，回应 PRD §7.1 文件 vs §6.3 system_logs 表）
- **文件为主**：`<DataDir>/Logs/`，按天/大小轮转，全量明细。
- **DB 为镜像、仅高价值**：`WARNING` 及以上写入 `system_logs`，便于错误页/诊断聚合查询。
- **保留策略**：文件与 DB 分别可配 TTL（PRD §7.3），自动清理。

### 8.2 结构化字段
每条记录固定：`timestamp(UTC) level module message session_id trace_id extra(JSON)`。
```python
class ILoggingService(ABC):
    def for_module(self, module_id: str) -> "ModuleLogger": ...
    # ModuleLogger.debug/info/warning/error/exc(msg, *, session_id=None, **extra)
```
- 预绑定 `module` 标签（`ctx.logger` 由此而来）。
- 可选：WARNING+ 同时发 `log.record` 事件，供界面"最近日志"面板订阅。

---

## 9. 错误报告系统

### 9.1 采集入口
1. EventBus handler 异常（§3.4）。
2. 模块 `start/pause/...` 抛错或 `validate()` 失败 → `module.error`。
3. 状态机非法转换 → `ILLEGAL_TRANSITION`。
4. DB / 磁盘 / 目录不可写 / 设备缺失 → 资源类错误码。
5. 全局兜底：`sys.excepthook` + Qt 未处理异常 → 记 `critical` 并提示。

### 9.2 错误码分类（命名空间，稳定契约）
`BOOT_*` / `CONFIG_*` / `DB_*` / `MIGRATION_*` / `BUS_*` / `STATE_*` / `MODULE_<id>_*` / `STORAGE_*` / `PRIVACY_*`。新增码只追加，不复用语义。

### 9.3 持久化与脱敏（PRD S1-08 验收硬要求）
```python
class IErrorService(ABC):
    def report(self, *, code, module, severity, message,
               details: Mapping[str, Any], stack: str, session_id=None) -> int:
        """入库 error_reports + 发 error.created + 写日志，返回 report_id。"""
    def export_bundle(self, report_ids: Sequence[int], out_dir: str) -> str:
        """导出结构化诊断包，返回路径。"""
```
**导出红线**：包内仅含 `error_reports` 记录、日志尾部、去敏配置。**禁止**包含任何原始音频/视频、截图、麦克风原始缓冲、可能含个人信息的媒体路径。入库前与导出前**两级脱敏过滤**（正则去密钥、去绝对媒体路径、字段黑名单）。

### 9.4 界面契约
错误面板订阅 `error.created`；一键"导出诊断包"调用 `export_bundle`；导出成功前**自动运行隐私检查**（§13 有断言用例）。

---

## 10. DemoModule（契约的参考实现与验收探针）

### 10.1 为什么必须有
阶段一没有真实音频模块，状态机的 `启动/暂停/恢复/停止` 与"有效时长排除"**无法被演示与验收**。DemoModule 是**生命周期契约的参考实现**，也是 §12 无侵入验收的运行载体。它不碰任何硬件，纯逻辑，可在 CI/offscreen 运行。

### 10.2 行为契约
- 实现完整 `IModule`；`start` 后在自有 worker 线程每 `tick_ms` 发一个 `demo.tick`（payload: `count`, `session_id`）。
- 每 `simulate_every_n` 个 tick 发一个 `demo.simulated_event`（模拟"阈值事件"），写入自身示例表 `demo_events(session_id, at, value)`（**由该模块的迁移版本创建**，证明迁移可扩展）。
- `pause` 后停止发 tick；`resume` 后**继续同一 session 计数不清零**（验证 session 复用）。
- 支持注入故障开关 `validate()→False` 或运行中 `raise`，用于验证 `module.error → ABORTED` 与错误报告链路。
- 配置项来自 §7：`tick_ms`、`simulate_every_n`、`fail_after`。

### 10.3 验收探针清单
| 验证目标 | 由 DemoModule 证明 |
|---|---|
| 生命周期接口可被统一驱动 | start/pause/resume/stop 全走 ModuleManager |
| 事件契约可用 | 发布 demo.* 事件被订阅、被 UI 显示 |
| 状态机暂停语义 | pause 期间无 tick、不计有效时长 |
| session 复用 | resume 后计数与 session_id 连续 |
| 迁移可扩展 | demo_events 由独立迁移建表 |
| 错误链路 | 注入故障→error_reports+ABORTED+导出脱敏 |

---

## 11. 主界面 / Application 门面契约

### 11.1 UI 是"薄客户端"
UI **只依赖 `IApplication` 门面与 EventBus 订阅**，绝不直接调用任何模块内部或 repository：

```python
class IApplication(ABC):           # 唯一暴露给 UI 的入口
    def list_modules(self) -> Sequence["ModuleView"]: ...
    def enable(self, module_id: str) -> None: ...
    def disable(self, module_id: str) -> None: ...
    def start_session(self, type: str, name: str, config: Mapping) -> str: ...
    def pause(self) -> None: ...
    def resume(self) -> None: ...
    def stop(self, reason: str = "user") -> None: ...
    def current_state(self) -> SessionState: ...
    def pending_recovery(self) -> Sequence[Session]: ...   # §5.2 启动自检
    def resolve_recovery(self, session_id: str, action: str) -> None: ...
```

### 11.2 界面契约点（对应 PRD §5）
- **全局控制条常驻可见**（启动/暂停/恢复/停止 + 状态徽章），订阅 `session.state_changed` 刷新。
- **功能中心/导航**由 `list_modules()` **动态生成**——新增模块自动出现一个入口，无需改导航代码（无侵入体现）。
- 状态显示、事件时间轴、错误面板均通过 `QtEventBridge` 订阅事件驱动，UI 不轮询、不持有业务对象。
- 隐藏模块 = 不显示入口，不卸载、不删数据（PRD §5.2）。

### 11.3 装配根（Composition Root）
仅 `main.py` / `application.py` 负责 new 具体实现并注入；其余模块一律依赖接口。这条边界是"可替换、可测、无侵入"的前提。

---

## 12. 无侵入接入判据与验收（阶段一完成闸门）

> 本节是 §0.2 的落地。**通过 `test_non_invasive_module_integration` 即判定阶段一完成。**

### 12.1 静态判据（代码审查 + 依赖检查）
1. `core/`、`ui/`、`database/`（框架部分）**不出现任何具体业务模块的 module_id 字面量**（`demo`/`audio` 等），全部走注册表/接口。可用 import-linter 或 `grep` 守卫用例强制。
2. 模块目录**不被核心 import**；核心只 import 接口与注册协议。
3. 迁移框架代码与"某条迁移内容"物理分离（框架 `migration_runner.py` vs 各版本 `migrations/vN_*.py`）。

### 12.2 动态验收用例（端到端，全部在 offscreen 运行）
`test_non_invasive_module_integration`：
1. 造一个**全新模块** `plugintest`（与 DemoModule 同构，但用独立目录/独立迁移建 `plugintest_rows` 表）放入 `modules/plugintest/`。
2. **断言未改动任何** `core/`、`ui/`、`database/` 框架文件、未改动既有迁移版本（用 git diff / 文件哈希对比）。
3. 启动应用 → 该模块自动被发现、出现在 `list_modules()`、可 enable。
4. `start_session` → 模块进入 RUNNING、`plugintest.tick` 事件被订阅、界面导航自动出现入口。
5. `pause/resume/stop` 全链路正确；resume 后 session_id 连续。
6. 模块写入 `plugintest_rows`（证明其迁移已并入且互不影响既有表）。
7. 注入模块错误 → `error_reports` 生成、状态转 ABORTED、诊断包导出不含媒体。
8. 卸载（disable）→ 历史数据仍在。
- **全部通过 = 契约自洽 = 阶段二音频可无侵入接入。** 任一失败 = 契约有洞，不得宣布阶段一完成。

### 12.3 阶段一完成判定（对齐 PRD §10）
- 启动/暂停/恢复/停止可用 ✅（由 DemoModule + 状态机 + §12.2 证明）
- 数据可持久化 ✅（§6 + §12.2.6）
- 错误可导出 ✅（§9 + §12.2.7，且脱敏）
- **后续模块可无侵入接入 ✅（§12.2，本规范新增的核心门槛）**

---

## 13. 自动化测试规范

### 13.1 分层与工具
`pytest` + `pytest-qt`（`QT_QPA_PLATFORM=offscreen`）。原则：**契约逻辑全部可在无 UI 下测**；UI 仅测门面接线。

### 13.2 必备用例（表驱动，禁止只测 happy path）
| 域 | 关键用例 |
|---|---|
| 状态机 | §4.2 转换表**逐条**正反用例；表外转换必抛 `StateTransitionError`；恢复复用同 session |
| EventBus | 多订阅者隔离（一个抛错不影响其余）；单 Dispatcher 每会话有序；从 worker 线程 publish；`unsubscribe_all` 防泄漏；背压 BLOCK/DROP 行为 |
| 生命周期 | 非法 `start`（重复/前置态）拒绝；`stop` 后线程 join、句柄释放；`disable`/`dispose` 不删数据 |
| Session | `create/finalize` 字段完整；`compute_valid_duration` 排除暂停/异常区间（构造混合 state_events） |
| 迁移 | 空库→最新；跨版本逐级；失败→回滚+不启动；重放幂等；**新增 v2 不影响 v1** |
| 配置 | 三层优先级合并；非法值拒绝；热应用事件 |
| 错误/脱敏 | 导出包扫描：无 `.wav/.png/媒体路径/密钥`；错误码不重复语义 |
| 无侵入 | §12.2 端到端 |

### 13.3 量化验收阈值（回应"验收偏定性"）
- 状态机：连续 1000 次随机合法转换无异常、无非法态；非法转换 100% 拦截。
- EventBus：10k 事件压测无丢关键 `session.*`；有序性断言通过。
- 迁移：0→v2 用时 < 1s，失败注入后 DB 版本不变。
- 全部 offscreen 通过且无对显示设备/网络依赖，视为可入 CI。

---

## 14. Windows 打包规范（前置冒烟）

> PRD 把安装包放阶段五，但**依赖坑必须阶段一暴露**。阶段一只做**空壳冒烟打包**，不做正式发布产物。

### 14.1 冒烟目标
`PyInstaller`（`--onedir`，先不 onefile）打一个含 UI + 四契约 + DemoModule 的最小可执行；验证：
- 双击启动主窗口；SQLite 在**用户数据目录**正确初始化并迁移到最新；
- start/pause/resume/stop 驱动 DemoModule；错误面板可导出脱敏包；退出释放干净。

### 14.2 已知风险点（阶段一即验证）
- PySide6 Qt 插件（platforms/styles）随包；
- `sqlite3`、`numpy`（阶段二才用，但先预留 hidden-import 验证不炸）；
- 数据目录不得写死安装目录（PRD §7.1），打包后仍可在非程序盘选择/读写；
- 路径含中文/空格；权限受限目录给提示不崩。

### 14.3 产物与判据
产出 `dist/StudyPilot/`（onedir）；自检脚本为 `scripts/smoke_packaged.py`（源码或 exe 均可），
现统一走 `main.py --smoke` 的 11 项检查。通过即认可打包链路可行，避免阶段五才发现打不出可运行 exe。

### 14.4 打包关键约束（阶段二实施后回填，2026-12-19）

本节原为"已知风险点"，实际接入音频模块后确认为**必须处理的硬约束**，已落地：

1. **动态加载的模块 PyInstaller 看不见**。模块经 `importlib` 按文件路径加载，其内部
   `from modules.audio.dsp import ...` 不在静态导入图上，不处理则打包后 `ModuleNotFoundError`。
   → `pack/StudyPilot.spec` 使用 `collect_submodules("modules")` 显式收集，并把 `modules/` 作为 datas 打入。
2. **原生库需随包**：`sounddevice` 携带 portaudio DLL
   → spec 使用 `collect_data_files("sounddevice")`。
3. **数据目录不得落在程序目录**（PRD §7.1）。冻结后 `__file__` 指向 bundle 内部，原默认值会把数据写进程序目录，
   装到 Program Files 即失败。
   → `main.py` 增加 `_resource_root()`（只读资源从 `sys._MEIPASS` 解析）与
     `_default_data_dir()`（默认 `%LOCALAPPDATA%\StudyPilot\Data`）。
4. **打包结果必须可机械验证**：新增 `--smoke`（无界面、无麦克风）自检
   资源路径 / 迁移版本 / 模块发现 / 面板加载 / 样本落库 / 暂停不计入有效时长 / 备份 / CSV / 脱敏诊断包，
   输出 `smoke_report.txt` 与退出码；`scripts/build.ps1` 构建后自动执行。
   源码模式已验证 **11/11 通过**；**在装有 Qt 的机器上实际构建并跑通 `--smoke` 仍是交付前置条件**。

> 交付状态：PyInstaller 构建未在开发沙箱内实跑（无法安装 Qt），故 §14 的"打包链路可行"
> 尚待使用者机器上 `scripts/build.ps1` 通过后确认。

---

## 15. 工程目录与契约归属映射

```
StudyPilot/
├── main.py                      # 装配根（§11.3）
├── config/defaults.json         # 打包默认值（§7）
├── core/
│   ├── contracts/               # ★接口/枚举/dataclass 定义（本规范的代码化）
│   │   ├── module.py            # IModule, ModuleContext, ModuleStatus, ModuleRuntimeState
│   │   ├── events.py            # Event, IEventBus, DeliveryMode
│   │   ├── state.py             # SessionState, IStateMachine
│   │   └── session.py           # Session, ISessionManager
│   ├── application.py           # IApplication 实现（门面）
│   ├── module_manager.py        # 注册/发现/生命周期驱动（§2）
│   ├── state_manager.py         # FSM 实现（§4）
│   ├── event_bus.py             # EventBus 实现（§3）
│   └── session_manager.py       # Session 权威源 + 启动自检（§5）
├── database/
│   ├── connection.py            # pragma/连接（§6.1）
│   ├── migration_runner.py      # 迁移框架（§6.2，不再改）
│   ├── migrations/v1_core.py    # §6.3 建表
│   └── repositories.py          # IRepositories
├── services/
│   ├── config_service.py        # §7
│   ├── logging_service.py       # §8
│   └── error_service.py         # §9
├── ui/
│   ├── main_window.py           # 薄客户端（§11）
│   ├── qt_event_bridge.py       # EventBus→Qt Signal（§3.6）
│   └── panels/                  # 控制条/导航/事件/错误，订阅驱动
├── modules/
│   └── demo/                    # DemoModule + 其独立迁移（§10）
└── tests/                       # §12.2 / §13
```
归属原则：`core/contracts/` 是本规范的唯一权威落点；实现只依赖 contracts，不互相依赖。

---

## 16. 遗留决策点（编码前需拍板，但不阻塞契约冻结）

| 事项 | 建议默认 | 需确认 |
|---|---|---|
| Event handler 是否允许 SYNC 模式给业务模块 | 否，仅核心内部 | 团队约定 |
| config 热应用范围 | 参数级即时、结构性下个 session | 阶段二前 |
| 悬挂会话默认处理 | 不自动，交用户三选一 | 已定（PRD §8.2） |
| 日志 WARNING+ 是否入库 | 是（便于错误页聚合） | 可选关 |
| 打包 onedir/onefile | 阶段一 onedir | 阶段五再定 |
| DemoModule 是否随正式版发布 | 否，仅测试期注册 | 已倾向否 |

---

## 结论与执行建议
本规范把阶段一收敛为**五项契约 + 一条无侵入验收闸门（§12）**。建议下一步：
1. 评审并冻结本规范（重点 §2–§6 接口与 §4.2 转换表、§6.3 DDL）。
2. 先落 `core/contracts/` 的接口/枚举/dataclass 代码骨架（纯定义，无实现）。
3. 依 §12.2 先写"验收用例"（含 `plugintest` 探针模块），**以测试驱动**逐步实现各契约，直至 §12.2 全绿。
4. 做 §14 空壳冒烟打包。
> 至此阶段一完成，阶段二音频模块按"仅新增实现 + 一条迁移"即可接入，无需触碰核心。

（本规范为阶段一实施基准；如需可导出为 Word 版供评审。）
