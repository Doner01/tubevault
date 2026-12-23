"""Windowless GUI entry point for PyInstaller (no console window)."""

from __future__ import annotations

import sys

from tubevault.gui.app import run

if __name__ == "__main__":
    sys.exit(run())
