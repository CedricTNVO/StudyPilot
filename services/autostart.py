"""开机自启（Windows 注册表 Run 键，用户级，不需要管理员权限）。

- 只写 HKCU，不碰 HKLM，普通用户即可。
- 非 Windows 环境全部安全降级为"不支持"，不影响其它功能。
"""
from __future__ import annotations

import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "StudyPilot"


def _winreg():
    try:
        import winreg  # type: ignore
        return winreg
    except ImportError:
        return None


def is_supported() -> bool:
    """当前环境是否支持开机自启（仅 Windows）。"""
    return _winreg() is not None


def launch_command() -> str:
    """自启时执行的命令行。"""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable)}"'
    main_py = Path(__file__).resolve().parents[1] / "main.py"
    return f'"{Path(sys.executable)}" "{main_py}"'


def is_enabled() -> bool:
    wr = _winreg()
    if wr is None:
        return False
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, RUN_KEY, 0, wr.KEY_READ) as key:
            value, _ = wr.QueryValueEx(key, VALUE_NAME)
            return bool(value)
    except OSError:
        return False


def enable() -> tuple:
    """开启开机自启。返回 (是否成功, 说明)。"""
    wr = _winreg()
    if wr is None:
        return False, "当前系统不支持（仅 Windows 可用）"
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, RUN_KEY, 0, wr.KEY_SET_VALUE) as key:
            wr.SetValueEx(key, VALUE_NAME, 0, wr.REG_SZ, launch_command())
        return True, "已设置开机自动启动"
    except OSError as exc:
        return False, f"写入注册表失败：{exc}"


def disable() -> tuple:
    """关闭开机自启。返回 (是否成功, 说明)。"""
    wr = _winreg()
    if wr is None:
        return False, "当前系统不支持（仅 Windows 可用）"
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, RUN_KEY, 0, wr.KEY_SET_VALUE) as key:
            wr.DeleteValue(key, VALUE_NAME)
        return True, "已取消开机自动启动"
    except FileNotFoundError:
        return True, "本来就没有设置"
    except OSError as exc:
        return False, f"删除注册表项失败：{exc}"
