"""Enforces the module boundaries in section 3 by reading imports from the source."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

import tubevault

ROOT = Path(tubevault.__file__).parent
FORBIDDEN_EVERYWHERE = ("yt_dlp",)
IO_MODULES = (
    "asyncio", "ctypes", "httpx", "io", "keyring", "multiprocessing", "os", "platformdirs",
    "psutil", "shutil", "socket", "sqlite3", "subprocess", "sys", "tempfile", "threading",
    "time", "urllib.request",
)  # fmt: skip
FORBIDDEN = {
    "domain": (
        *IO_MODULES,
        *(f"tubevault.{p}" for p in ("infra", "engine", "export", "cli", "gui")),
        "PySide6",
        "typer",
    ),
    "infra": ("tubevault.engine", "tubevault.cli", "tubevault.gui", "PySide6", "typer"),
    "engine": ("tubevault.cli", "tubevault.gui", "PySide6", "typer"),
    "export": ("tubevault.engine", "tubevault.cli", "tubevault.gui", "subprocess", "psutil"),
    "cli": ("tubevault.infra", "PySide6", "sqlite3"),
    "gui": ("tubevault.infra", "typer", "sqlite3", "PySide6.QtQml", "PySide6.QtWebEngineWidgets"),
}


def imported_names(source: str, module: str, *, is_package: bool) -> Iterator[str]:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = module.split(".")
                keep = len(parts) - node.level + (1 if is_package else 0)
                base = ".".join([*parts[:keep], *([base] if base else [])])
            yield base
            yield from (f"{base}.{alias.name}" for alias in node.names)


def violations(source: str, module: str, *, is_package: bool = False) -> set[str]:
    package = module.split(".")[1] if "." in module else ""
    banned = (*FORBIDDEN_EVERYWHERE, *FORBIDDEN.get(package, ()))
    names = imported_names(source, module, is_package=is_package)
    return {n for n in names if any(n == b or n.startswith(b + ".") for b in banned)}


@pytest.mark.parametrize(
    "path", sorted(ROOT.rglob("*.py")), ids=lambda p: p.relative_to(ROOT).as_posix()
)
def test_module_respects_its_boundary(path: Path) -> None:
    parts = ["tubevault", *path.relative_to(ROOT).with_suffix("").parts]
    is_package = parts[-1] == "__init__"
    module = ".".join(parts[:-1] if is_package else parts)
    assert violations(path.read_text(encoding="utf-8"), module, is_package=is_package) == set()


@pytest.mark.parametrize(
    ("module", "source"),
    [
        ("tubevault.domain.x", "import sqlite3"),
        ("tubevault.domain.x", "from tubevault import infra"),
        ("tubevault.domain.x", "from ..infra.db import Database"),
        ("tubevault.domain.x", "from .. import infra"),
        ("tubevault.infra.x", "def f():\n    from tubevault.engine import service"),
        ("tubevault.engine.x", "from PySide6.QtCore import QObject"),
        ("tubevault.cli.x", "from tubevault.infra.db import Database"),
        ("tubevault.gui.pages.x", "from ...infra import db"),
        ("tubevault.infra.x", "import yt_dlp"),
    ],
)
def test_the_checker_catches_violations(module: str, source: str) -> None:
    assert violations(source, module)


def test_the_checker_allows_siblings() -> None:
    assert violations("from .models import Job", "tubevault.domain.x") == set()
