# StudyPilot 阶段一 - 目标机一键搭建（联网环境）
# 用法： powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
# 注意：Python 3.10+ 均可，3.14 已验证可用（PySide6 为 cp310-abi3 wheel）。
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\.."

Write-Host "Python 版本：" -NoNewline; python --version

if (-not (Test-Path ".venv")) {
    Write-Host "创建虚拟环境 .venv ..."
    python -m venv .venv
}
$env:VIRTUAL_ENV = (Resolve-Path ".venv").Path
$py = ".venv\Scripts\python.exe"

Write-Host "升级 pip 并安装依赖 ..."
& $py -m pip install --upgrade pip
& $py -m pip install -r requirements.txt

Write-Host "运行自动化验收（无需界面）..."
& $py -m pytest -q

Write-Host "无界面生命周期冒烟 ..."
& $py main.py --data-dir ".\_smoke" --demo-run

Write-Host ""
Write-Host "完成。启动桌面界面：" -ForegroundColor Green
Write-Host "  .\.venv\Scripts\Activate.ps1"
Write-Host "  python main.py --data-dir .\StudyPilot_Data --ui"
