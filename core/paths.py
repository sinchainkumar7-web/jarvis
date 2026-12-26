"""Safe runtime path helper supporting both Python source & PyInstaller EXE."""

from __future__ import annotations

import sys
from pathlib import Path


def get_app_root() -> Path:
    """Return the folder containing JARVIS.exe (when frozen) or main.py (source)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent
