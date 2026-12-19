# StudyPilot · 学生辅助学习系统

一个**完全本地运行、离线可用**的 Windows 桌面软件，用来帮学生在自习、早读、晚诵时做自我管理：
监测环境音量、按计划自动开关功能、发现离席和长时间不动，并生成客观的学习报告。

> **不上传、不联网**。所有数据只存在你自己的电脑上，随时可以迁移、备份或删除。

**第一次用请读 [docs/使用说明.md](docs/使用说明.md)**（安装、权限、界面、常见问题）；
想知道每个功能按什么规则判定，看 [docs/功能说明书.md](docs/功能说明书.md)。
本文其余部分面向开发者。

---

## 功能一览

| 模块 | 能做什么 |
|---|---|
| **音频监测** | 实时显示分贝与档位（安静 / 耳语 / 低声说话 / 明显交谈 / 严重吵闹 / 早读达标），记录事件，生成**全天曲线**，可导出 PNG 与 CSV；音量过低时会提醒 |
| **任务调度** | 按星期 + 时间自动开始 / 结束学习任务；还能让某个功能在指定时间段自动开启、到点自动关闭 |
| **视觉辅助** | 判断画面里有没有人：没人记「离席」；有人但 5 分钟不动记「疑似睡着」，10 分钟不动记「确认睡着」并拍一张照片。带实时画面预览 |
| **数据报告** | 汇总会话数、有效时长、暂停次数、音量均值与峰值、按日趋势，导出 CSV / JSON。**默认只出客观统计，不打分** |
| **定时运行** | 到点自动启动 StudyPilot 自己、软件里的某个功能，或你指定的任意程序；可设结束时间自动关闭 |
| **总览卡片** | 把各功能做成卡片放在一屏：右键添加 / 删除、拖动换位置、拖边缘改大小，卡片上可直接启动 / 暂停 / 停止 |
| **后台常驻** | 关窗口后缩到系统托盘继续运行；支持开机自启 |

设置页按模块分类，每个参数都有中文名和说明，分贝阈值可以直接拖滑块。

---

## 隐私说明（请先读这一段）

- **音频**：只计算音量数值，**不录音、不保存任何声音**。
- **视觉**：
  - 只用本地人体骨架模型判断"画面里有没有人"，**不认人、不做身份识别、不判断情绪**；
  - 画面预览**只在本机显示，不写入硬盘**；
  - 确认睡着时的拍照可以随时在设置里关掉；照片默认保留 7 天后自动删除，导出诊断包时**不包含任何照片**；
  - 该功能**默认关闭**，必须手动授权后才会开启摄像头。
- **数据**：全部保存在本机数据目录，可随时迁移、备份、导出或删除。

---

## 快速开始

### 从源码运行

```bash
pip install -r requirements.txt
python main.py --ui
```

### 没有麦克风 / 摄像头也能验证

```bash
# 模拟数据跑通全链路
python main.py --simulate --ui

# 无界面自检（结果写入数据目录下的 smoke_report.txt）
python main.py --smoke --data-dir ./_smoke
```

### 常用命令

| 命令 | 作用 |
|---|---|
| `python main.py --ui` | 启动桌面界面 |
| `python main.py --smoke` | 12 项无界面自检 |
| `python main.py --ui-check` | 界面构建自检（offscreen） |
| `python main.py --simulate --ui` | 模拟模式（无需真实设备） |
| `python -m pytest -q` | 全量自动化测试 |

---

## 目录结构

```
StudyPilot/
├── main.py                  # 启动器
├── config/defaults.json     # 默认配置
├── core/                    # 框架底座：契约、事件总线、状态机、会话、模块管理、门面
├── database/                # 连接、迁移机制、仓储
├── services/                # 配置、日志、错误、存储、导出、开机自启
├── ui/                      # 薄客户端界面（面板不引用任何业务模块 id）
├── modules/                 # 业务模块（各自独立、清单声明、动态加载）
│   ├── audio/               # 音频监测
│   ├── scheduler/           # 任务调度 + 模块定时开关
│   ├── visual/              # 视觉辅助（含姿态模型文件）
│   ├── report/              # 数据报告
│   ├── launcher/            # 定时运行
│   └── demo/                # 契约参考实现
├── pack/                    # PyInstaller 打包与安装器（GUI 向导）
├── scripts/                 # 构建与冒烟脚本
├── tests/                   # 单元测试 + 无侵入验收 + 静态守卫
└── docs/                    # 技术规范与测试 / 打包指南
```

---

## 架构：为什么"加功能不用改框架"

整个系统以 **"后续模块能否无侵入接入"** 为验收门槛。核心是五项契约：

| 契约 | 位置 | 要点 |
|---|---|---|
| 模块生命周期 | `core/contracts/module.py`、`core/module_manager.py` | `IModule` / `ModuleContext` / 状态枚举，清单发现 |
| 事件总线 | `core/contracts/events.py`、`core/event_bus.py` | 单线程分发、每会话有序、处理器隔离、背压 |
| 状态机 | `core/contracts/state.py`、`core/state_manager.py` | 转换表 + 守卫，非法转换直接拒绝，纯逻辑可测 |
| 会话 | `core/contracts/session.py`、`core/session_manager.py` | UUID 贯穿、暂停语义、悬挂恢复、有效时长计算 |
| 数据库迁移 | `database/` | `user_version`、事务回滚、幂等，**模块只追加自己的版本** |

在此之上登记了几项**与业务无关**的通用能力（框架里不出现任何模块 id）：

| 能力 | 说明 |
|---|---|
| 常驻模块 | 清单 `lifetime="app"` 的模块随应用启停，不随单个会话 |
| 会话控制请求 | 模块通过事件请求门面启停会话 |
| 模块控制请求 | 模块通过事件请求门面启停任意模块 |
| 数据目录暴露 | 模块按约定写自己的数据文件 |

### 自己加一个模块（三步）

1. 在 `modules/` 下新建目录，写 `module.json`（声明 `entry`、可选的 `panel` / `card` / `config_defaults` / `config_labels`）；
2. 实现 `IModule`（需要建表就实现 `migrations()`，只追加自己的版本号）；
3. 完成 —— 界面、设置页、总览卡片会自动出现它的入口。

**不需要改动 `core/`、`ui/`、`database/` 的任何一行。** 这条性质由两个测试锁死：

- `tests/test_static_guard.py`：框架层不得出现业务模块 id 字面量；
- `tests/test_non_invasive_module_integration.py`：放入一个探针模块，验证它被发现、可调度、可落库、可随暂停 / 恢复复用同一会话、停用后历史不丢。

---

## 测试

```bash
python -m pytest -q          # 137 项
python main.py --smoke       # 12 项自检
python scripts/smoke_ui.py   # 40 项界面自检（offscreen）
```

---

## 打包

```bash
python pack/build_release.py
```

产物：便携版 zip 与图形化安装包（环境检测、选安装目录、桌面快捷方式、卸载器）。
需要先用 PyInstaller 环境构建；详见 `docs/StudyPilot_打包部署指南.md`。

---

## 可选依赖：离席检测

视觉模块的"画面里有没有人"依赖 MediaPipe 姿态模型。模型文件已随仓库提供
（`modules/visual/pose_landmarker_lite.task`），但运行库体积较大，不随仓库分发：

```bash
pip install --target vendor_mp mediapipe matplotlib
```

未安装时模块会自动降级为"仅静止检测"，并在界面上明确提示。

---

## 已知限制（如实说明）

- **音频分贝尚未校准**：`spl_offset_db` 默认 100 是经验值，档位与真实响度可能对不上，需要按真机实测调整。
- **视觉阈值未在真实环境校准**：离席 30 秒、疑似睡着 5 分钟、确认睡着 10 分钟都是设计值，实际效果取决于摄像头角度、光线与坐姿。
- **定时任务要求软件在运行**：电脑关机期间不会触发，建议开启"开机自启"。
- **预览与导出图表依赖系统中文字体**。
- 目前只支持 Windows。

---

## 第三方组件

| 组件 | 用途 | 许可 |
|---|---|---|
| PySide6 | 桌面界面 | LGPL v3 / GPL v2+ |
| MediaPipe + 姿态模型 | 判断画面里有没有人 | Apache-2.0 |
| OpenCV | 摄像头取帧 | Apache-2.0 |
| NumPy | 数值计算 | BSD-3-Clause |
| sounddevice | 麦克风采集 | MIT |

各组件的许可以其官方声明为准。

---

## 文档

- **[docs/使用说明.md](docs/使用说明.md)** —— 面向使用者：安装、麦克风/摄像头权限、界面操作、数据管理、常见问题
- **[docs/功能说明书.md](docs/功能说明书.md)** —— 每个功能的判定规则、默认阈值与参数含义
- `docs/StudyPilot_阶段一技术规范_V1.0.md`、`docs/StudyPilot_阶段二技术规范_音频监测_V1.0.md` —— 内部契约与设计依据
- `docs/StudyPilot_测试指南.md` —— 真机测试步骤与可调参数表
- `docs/StudyPilot_打包部署指南.md`、`docs/StudyPilot_安装打包命令速查.md`、`docs/INSTALL_OFFLINE.md`

---

## 许可

本项目采用 **MIT 许可**，详见 [LICENSE](LICENSE)。

注意：第三方组件适用各自许可证（PySide6 为 LGPL v3 / GPL v2+，MediaPipe 与 OpenCV 为
Apache-2.0，NumPy 为 BSD-3-Clause，sounddevice 为 MIT）。
**分发打包后的可执行文件时需同时满足 PySide6 的 LGPL 义务**
（保留版权声明、允许用户替换该库）。组件清单与义务说明见 [NOTICE](NOTICE)。
