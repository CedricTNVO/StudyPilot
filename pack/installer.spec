# -*- mode: python ; coding: utf-8 -*-
"""安装器 spec：图形向导（PySide6）+ 内嵌 StudyPilot_app.zip，打成单文件 Setup.exe。"""
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821
ZIP = os.path.join(ROOT, "pack", "StudyPilot_app.zip")

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "pack", "installer_gui.py")],
    pathex=[ROOT, os.path.join(ROOT, "pack")],
    binaries=[],
    datas=[(ZIP, ".")] if os.path.exists(ZIP) else [],
    hiddenimports=["installer_main"],
    hookspath=[],
    runtime_hooks=[],
    # 安装器只需要 QtWidgets/QtCore（向导界面），不需要 numpy/cv2/mediapipe 等重组件
    excludes=["tkinter", "numpy", "cv2", "mediapipe", "sounddevice",
              "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.QtMultimedia", "PySide6.QtQml", "PySide6.QtQuick",
              "PySide6.QtPdf", "PySide6.Qt3DCore", "PySide6.QtCharts"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="StudyPilot_Setup",
    debug=False,
    strip=False,
    upx=False,
    console=False,          # 图形界面，不弹黑框
)
