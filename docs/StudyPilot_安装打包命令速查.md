# StudyPilot 安装 / 运行 / 打包 命令速查（Windows）

> 全部命令在 PowerShell 里执行。第一行先进入项目目录：
> ```powershell
> cd "<项目目录>"
> ```
> 若提示脚本被禁止运行，先执行一次：
> ```powershell
> Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
> ```

---

## 1. 用国内镜像装（解决"官网下载太慢"）

### 方式 A：一次性指定镜像（推荐，改动最小）
```powershell
pip install -i https://mirrors.aliyun.com/pypi/simple --trusted-host mirrors.aliyun.com PySide6 PyInstaller sounddevice numpy
```

### 方式 B：永久设为默认镜像（以后所有 pip 都走国内）
```powershell
pip config set global.index-url https://mirrors.aliyun.com/pypi/simple
pip config set global.trusted-host mirrors.aliyun.com
pip config list        # 确认生效
```
想换别的源，把上面 URL 换成：

| 镜像 | index-url |
|---|---|
| 阿里云（实测最快 0.5s） | `https://mirrors.aliyun.com/pypi/simple` |
| 清华 TUNA | `https://pypi.tuna.tsinghua.edu.cn/simple` |
| 中科大 USTC | `https://mirrors.ustc.edu.cn/pypi/simple` |
| 腾讯云 | `https://mirrors.cloud.tencent.com/pypi/simple` |
| 华为云 | `https://repo.huaweicloud.com/repository/pypi/simple` |

**临时改回官方源**：
```powershell
pip install --index-url https://pypi.org/simple 包名
```
**删掉永久配置**：
```powershell
pip config unset global.index-url
pip config unset global.trusted-host
```

---

## 2. 完整安装（含虚拟环境，最干净）

```powershell
cd "<项目目录>"

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip -i https://mirrors.aliyun.com/pypi/simple --trusted-host mirrors.aliyun.com
pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple --trusted-host mirrors.aliyun.com
```

**需要装的东西一共 4 个**（`requirements.txt` 已包含前 2 个，后 2 个用于打包）：

| 包 | 用途 | 是否必须 |
|---|---|---|
| PySide6 | 桌面界面 | 必须（约 150MB，走镜像几分钟） |
| sounddevice | 麦克风采集（自动带 numpy、cffi） | 必须 |
| pytest | 跑自动化测试 | 可选（想验证就装） |
| PyInstaller | 打成 exe | 只有要打包时才需要 |

验证装好了：
```powershell
python -m pytest -q          # 期望 106 passed
python -c "import PySide6, sounddevice; print('OK')"
```

---

## 3. 运行

```powershell
python main.py --simulate --ui     # 模拟音频，不用麦克风（先跑这个看效果）
python main.py --ui                # 真实麦克风
python main.py --simulate --seconds 60    # 不开界面，命令行看数字
python main.py --smoke             # 自检（11 项，产出 smoke_report.txt）
python tools\audio_spike.py --list # 列出麦克风设备
```

---

## 4. 打成 EXE + 安装包

### 一键全流程（自动产出便携版 zip + 安装器 exe）
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

### 或者用发布脚本（产物更规整）
```powershell
pip install pyinstaller -i https://mirrors.aliyun.com/pypi/simple
python pack\build_release.py
```
产出：
```
dist\StudyPilot\StudyPilot.exe           可直接双击的主程序
StudyPilot_win_x64_portable.zip          便携版（解压即用）
release\StudyPilot_Setup.exe             安装包（用户级，免管理员）
```

### 只想先验证打包能否成功（省时）
```powershell
python -m PyInstaller --noconfirm --clean pack\StudyPilot.spec
dist\StudyPilot\StudyPilot.exe --smoke
```

---

## 5. 拷到其他电脑

1. **便携版**：解压 zip 到任意位置（别放 Program Files），双击 `StudyPilot.exe`
2. **安装包**：双击 `StudyPilot_Setup.exe` → 一路回车 → 装到
   `%LOCALAPPDATA%\Programs\StudyPilot`，并创建开始菜单/桌面快捷方式
3. 对方电脑**不需要 Python、不需要联网**，只要有 Windows 10/11 64 位 + 麦克风
4. 第一次运行允许"麦克风访问"权限
5. 数据存在：`%LOCALAPPDATA%\StudyPilot\Data\`
6. 卸载：开始菜单里的"卸载 StudyPilot"，或直接删程序文件夹

---

## 6. 常见问题

| 现象 | 处理 |
|---|---|
| pip 下载慢/卡住 | 用第 1 节的镜像；或加 `--timeout 120` |
| `pip` 不是内部或外部命令 | 用 `python -m pip ...` 代替 |
| 装 PySide6 报版本不匹配 | 确认 `python --version` 是 3.10+；3.14 已验证可用（abi3 包） |
| 双击 exe 闪退 | 命令行执行 `StudyPilot.exe --smoke` 看报错，或看 `%LOCALAPPDATA%\StudyPilot\Data\smoke_report.txt` |
| 杀软 / SmartScreen 拦截 | 没有数字签名导致，选"仍要运行"或加白名单 |
| 界面中文乱码 | PowerShell 里执行 `chcp 65001`，或 `$env:PYTHONIOENCODING="utf-8"` |
| 启动任务立刻变"异常中" | 麦克风被占用或权限未开；用 `--simulate` 可先绕过 |
| 装到 Program Files 后无法保存 | 程序数据本就写到 `%LOCALAPPDATA%`，若仍失败请换到 D 盘等可写目录 |

---

## 7. 一句话备忘

- **装不上/太慢** → 换镜像（阿里云）
- **想立刻看效果** → `python main.py --simulate --ui`
- **要发给别人** → `python pack\build_release.py`，发 `StudyPilot_Setup.exe`
- **测完要校准** → 把「安静时显示值」和「朗读时显示值」两个数字告诉我
