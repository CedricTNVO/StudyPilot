"""§12.1 静态判据：框架层不得出现任何业务模块 id 字面量，核心不得 import 具体模块。"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAMEWORK_DIRS = [ROOT / "core", ROOT / "services", ROOT / "database", ROOT / "ui"]
BUSINESS_IDS = ["demo", "audio", "player", "visual", "plugintest"]


def _framework_py_files():
    for d in FRAMEWORK_DIRS:
        for f in d.rglob("*.py"):
            yield f


def test_no_business_module_id_literals_in_framework():
    offenders = []
    for f in _framework_py_files():
        src = f.read_text(encoding="utf-8")
        for bid in BUSINESS_IDS:
            if re.search(r'\b' + re.escape(bid) + r'\b', src):
                offenders.append(f"{f.relative_to(ROOT)} -> {bid}")
    assert not offenders, "框架层出现业务模块 id 字面量，违反无侵入：\n" + "\n".join(offenders)


def test_core_does_not_import_ui_or_modules():
    for d in [ROOT / "core", ROOT / "database", ROOT / "services"]:
        for f in d.rglob("*.py"):
            src = f.read_text(encoding="utf-8")
            assert not re.search(r'\bimport\s+ui\b', src), f"{f.name} import ui"
            assert not re.search(r'\bfrom\s+modules\b', src), f"{f.name} import modules"
            assert not re.search(r'\bimport\s+modules\b', src), f"{f.name} import modules"


def test_framework_does_not_import_qt():
    for d in [ROOT / "core", ROOT / "database", ROOT / "services"]:
        for f in d.rglob("*.py"):
            src = f.read_text(encoding="utf-8")
            assert "PySide6" not in src, f"{f.relative_to(ROOT)} 违反核心不依赖 Qt（§3.6）"
