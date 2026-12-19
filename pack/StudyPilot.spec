# -*- mode: python ; coding: utf-8 -*-
"""StudyPilot PyInstaller 配置（onedir，Windows）。

构建：  pyinstaller --noconfirm pack\\StudyPilot.spec
产物：  dist\\StudyPilot\\StudyPilot.exe（连同整个 dist\\StudyPilot 目录一起分发）

两个必须处理的坑：
1) 模块靠文件路径动态加载，PyInstaller 看不到 modules.audio.* 的内部 import，
   必须显式收集子模块，否则运行时报 ModuleNotFoundError。
2) sounddevice 携带 portaudio DLL，必须作为数据文件收集。
"""
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# 项目根（spec 位于 pack/ 下）
ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821

# 首次交付建议保持 True：双击出错时能看到控制台报错，排查完再改 False
# 正式版不带黑框控制台（否则启动时会多一个黑色终端窗口）。
# 需要看命令行输出时设环境变量 SP_DEBUG_CONSOLE=1 再打包。
DEBUG_CONSOLE = os.environ.get("SP_DEBUG_CONSOLE", "0") == "1"

datas = [
    (os.path.join(ROOT, "config"), "config"),
    (os.path.join(ROOT, "modules"), "modules"),
]
datas += collect_data_files("sounddevice")          # portaudio 原生库

# 视觉辅助（离席/睡着检测）用的 MediaPipe 及其依赖，放在 vendor_mp/ 下。
# 已排除 numpy（项目自带），避免重复打包与版本冲突。
VENDOR = os.path.join(ROOT, "vendor_mp")
HAS_VENDOR = os.path.isdir(VENDOR)
if HAS_VENDOR:
    for name in os.listdir(VENDOR):
        src = os.path.join(VENDOR, name)
        if os.path.isdir(src):
            datas.append((src, name))
        else:
            datas.append((src, "."))

hiddenimports = collect_submodules("modules") + [   # 动态加载的模块必须显式收集
    "numpy",
    "sounddevice",
    "cv2",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
]
if HAS_VENDOR:
    hiddenimports += ["mediapipe", "mediapipe.tasks.python.vision",
                      "matplotlib", "PIL", "fontTools"]

# 只用 Widgets，其余 Qt 大模块（WebEngine 132MB、Addons、Qml、3D…）全部排除，
# 否则包体积会膨胀到几百 MB 且构建很慢。
HEAVY_UNUSED = [
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngine",
    "PySide6.QtWebChannel", "PySide6.QtWebSockets", "PySide6.QtPositioning",
    "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQml", "PySide6.QtQmlModels",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras",
    "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtSpatialAudio",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtSerialPort",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtSensors", "PySide6.QtDesigner",
    "PySide6.QtUiTools", "PySide6.QtTextToSpeech", "PySide6.QtHelp", "PySide6.QtTest",
    "PySide6.QtSvgWidgets", "PySide6.QtSvg", "PySide6.QtOpenGLWidgets", "PySide6.QtOpenGL",
]

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT] + ([VENDOR] if HAS_VENDOR else []),
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "pytest"] + HEAVY_UNUSED,
    noarchive=False,
)

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="StudyPilot",
    debug=False,
    strip=False,
    upx=False,
    console=DEBUG_CONSOLE,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="StudyPilot",
)
