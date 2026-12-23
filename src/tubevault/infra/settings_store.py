"""Loads and saves settings.json."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from tubevault.domain.settings import Settings

from .files import write_atomic


@dataclass(frozen=True)
class LoadedSettings:
    """If the file was corrupt, corrupt_copy is where it was moved so the user can be told."""

    settings: Settings
    corrupt_copy: Path | None = None


class SettingsStore:
    def __init__(self, path: Path, default_library_dir: Path) -> None:
        self._path = path
        self._defaults = Settings(library_dir=default_library_dir)

    def load(self) -> LoadedSettings:
        """Read the settings. A file that cannot be opened raises OSError and is left alone."""
        try:
            raw = self._path.read_bytes()
        except FileNotFoundError:
            return LoadedSettings(self._defaults)
        try:
            return LoadedSettings(Settings.model_validate_json(raw))
        except ValidationError:
            return LoadedSettings(self._defaults, self._set_aside())

    def save(self, settings: Settings) -> None:
        """Replace the file in one step, so a crash leaves either the old or the new version."""
        write_atomic(self._path, settings.model_dump_json(indent=2).encode() + b"\n")

    def stamp(self) -> tuple[int, int] | None:
        """Changes whenever the file does, including when another process saves it."""
        try:
            info = self._path.stat()
        except FileNotFoundError:
            return None
        return info.st_mtime_ns, info.st_size

    def _set_aside(self) -> Path:
        target = self._path.with_name(self._path.name + ".bad")
        number = 2
        while target.exists():
            target = self._path.with_name(f"{self._path.name}.bad{number}")
            number += 1
        self._path.rename(target)
        return target
