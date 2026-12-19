# StudyPilot 一键打包 + 自检（Windows / PowerShell）
# 用法： powershell -ExecutionPolicy Bypass -File scripts\build.ps1
$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\.."

Write-Host "== 1/4 安装打包工具 ==" -ForegroundColor Cyan
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install pyinstaller

Write-Host "== 2/4 构建（onedir）==" -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean pack\StudyPilot.spec

$exe = "dist\StudyPilot\StudyPilot.exe"
if (-not (Test-Path $exe)) {
    Write-Host "构建失败：未找到 $exe" -ForegroundColor Red
    exit 1
}

Write-Host "== 3/4 打包自检（无界面、无麦克风）==" -ForegroundColor Cyan
$smokeDir = Join-Path $env:TEMP ("sp_pkg_smoke_" + [DateTimeOffset]::Now.ToUnixTimeSeconds())
& $exe --smoke --data-dir "$smokeDir"
$code = $LASTEXITCODE

Write-Host "== 4/4 结果 ==" -ForegroundColor Cyan
if ($code -eq 0) {
    Write-Host "打包验证通过。可分发目录：dist\StudyPilot\（整个文件夹都要拷走）" -ForegroundColor Green
    Write-Host "自检报告： $smokeDir\smoke_report.txt"
} else {
    Write-Host "打包自检失败（退出码 $code）。请把下面两份东西发回来定位：" -ForegroundColor Red
    Write-Host "  1) $smokeDir\smoke_report.txt"
    Write-Host "  2) 控制台红字报错"
}
exit $code
