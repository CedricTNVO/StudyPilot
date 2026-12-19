# StudyPilot 阶段一 - 离线 / 内网实装指南

适用：目标机（如学校机房、内网办公机）**无法访问公网 PyPI**。

## 核心原则
在一台**能联网、且与目标机同架构同 Python 小版本**的 Windows 机器上，先把依赖"下载成文件"（wheelhouse），
再连同项目一起拷到离线机安装。PySide6 是带 C++ 的二进制包，**必须在同平台/同版本**上准备 wheel，
否则离线装会失败或装上无法运行的版本。

> 版本务必对齐：两台机器用**同一 Python 小版本**（3.10+ 均可，3.14 已验证）。
> PySide6 为 `cp310-abi3` wheel、sounddevice 为 `py3-none` wheel，跨小版本通用；
> 但 numpy 等含 C 扩展的包需与目标 Python 版本匹配，故离线包要在同版本上准备。

## 步骤 1：在联网机制作 wheelhouse
```powershell
cd <项目目录>
python -m venv .buildenv
.\.buildenv\Scripts\Activate
python -m pip install --upgrade pip
# 只下载、不安装，落到 wheelhouse\
pip download -r requirements.txt -d wheelhouse\
# 顺带把打包工具也备上（如需离线产出 exe）
pip download pyinstaller -d wheelhouse\
```
得到 `wheelhouse\*.whl`。

## 步骤 2：拷贝到离线机
把以下两样拷到目标机（U 盘/内网共享）：
- 整个 `StudyPilot\` 项目目录（含 `wheelhouse\`）
- 目标机需已装同版本 Python（或用 embeddable/安装包一并带上）

## 步骤 3：离线安装并验证
```powershell
cd <目标项目目录>
python -m venv .venv
.\.venv\Scripts\Activate
python -m pip install --no-index --find-links wheelhouse -r requirements.txt
python -m pytest -q            # 期望全部 passed（契约层不需联网）
python main.py --data-dir .\StudyPilot_Data --demo-run
python main.py --data-dir .\StudyPilot_Data --ui
```

## 若有公司私有 PyPI 镜像
不必 wheelhouse，直接指向内网索引：
```powershell
pip install -r requirements.txt -i https://内网镜像/simple
```
（QwenWork 企业环境包镜像仅覆盖 node/python/uv/ffmpeg 等运行时，**不覆盖 PySide6 这类第三方库**；
PySide6 请走公司 PyPI 镜像或上面的 wheelhouse 方案。）

## 数据迁移（换机 / 重装）
全部数据在 `StudyPilot_Data\`（SQLite + 文件目录）。整目录拷到新机即可；
数据库带 `user_version`，首启自动迁移到最新表结构，历史记录不丢。

## 打包成免 Python 的 exe（可选，在联网或已备 pyinstaller 的机器）
```powershell
pip install pyinstaller
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
# 产物： dist\StudyPilot\StudyPilot.exe （连同 dist\StudyPilot\ 目录一起分发）
```
