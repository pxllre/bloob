"""Every bot module must import cleanly.

Catches missing dependencies, broken imports and syntax errors in modules that no other test touches.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

BOT_DIR = Path(__file__).resolve().parent.parent / "adore"
SKIP_DIRS = {"scripts", "logs", "__pycache__"}


def _modules() -> list[str]:
    mods = []
    for path in sorted(BOT_DIR.rglob("*.py")):
        rel = path.relative_to(BOT_DIR)
        if rel.parts[0] in SKIP_DIRS or rel.name == "main.py":
            continue
        mods.append(".".join(rel.with_suffix("").parts).removesuffix(".__init__"))
    return mods


@pytest.fixture(autouse=True)
def _bot_cwd(monkeypatch):
    # The bot runs with bloob/ as its working directory and imports `from utils...`.
    monkeypatch.chdir(BOT_DIR)
    if str(BOT_DIR) not in sys.path:
        sys.path.insert(0, str(BOT_DIR))


@pytest.mark.parametrize("module", _modules())
def test_module_imports(module: str):
    importlib.import_module(module)
