"""Frozen-binary entry point for PyInstaller."""

from __future__ import annotations

import sys

from tubevault.cli.main import main

if __name__ == "__main__":
    sys.exit(main())
