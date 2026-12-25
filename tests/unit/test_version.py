"""The version is written in two places. A release needs them to agree."""

from __future__ import annotations

import tomllib
from pathlib import Path

import tubevault

PYPROJECT = Path(__file__).parents[2] / "pyproject.toml"


def test_the_package_and_pyproject_name_the_same_version() -> None:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    assert project["version"] == tubevault.__version__
