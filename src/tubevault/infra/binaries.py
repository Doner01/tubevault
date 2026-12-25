"""Finds yt-dlp, ffmpeg, ffprobe and Deno, and checks that they work (section 4.2)."""

from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Final

from tubevault.domain.errors import ErrorCode
from tubevault.domain.settings import BinaryName

from .process import ProcessRunner, run_to_end

VERSION_TIMEOUT_S: Final = 10
OUTDATED_AFTER_DAYS: Final = 60
MIN_DENO: Final = (2, 3, 0)


class HealthStatus(StrEnum):
    OK = "ok"
    OUTDATED = "outdated"
    BROKEN = "broken"
    MISSING = "missing"


@dataclass(frozen=True)
class BinaryHealth:
    """detail explains a problem in plain words. An outdated program still works."""

    name: BinaryName
    status: HealthStatus
    path: Path | None = None
    version: str | None = None
    detail: str | None = None

    @property
    def usable(self) -> bool:
        return self.status in (HealthStatus.OK, HealthStatus.OUTDATED)

    @property
    def error_code(self) -> ErrorCode | None:
        if self.status is HealthStatus.OK:
            return None
        if self.name == "yt-dlp":
            return {
                HealthStatus.OUTDATED: ErrorCode.YTDLP_OUTDATED,
                HealthStatus.BROKEN: ErrorCode.YTDLP_BROKEN,
                HealthStatus.MISSING: ErrorCode.YTDLP_MISSING,
            }[self.status]
        return ErrorCode.JS_RUNTIME_MISSING if self.name == "deno" else ErrorCode.FFMPEG_MISSING


@dataclass(frozen=True)
class _Check:
    argument: str
    version: re.Pattern[str]


_CHECKS: Final[Mapping[BinaryName, _Check]] = {
    "yt-dlp": _Check("--version", re.compile(r"(\d{4}\.\d{1,2}\.\d{1,2}(?:\.\d+)?)\s*")),
    "ffmpeg": _Check("-version", re.compile(r"ffmpeg version (\S+).*")),
    "ffprobe": _Check("-version", re.compile(r"ffprobe version (\S+).*")),
    "deno": _Check("--version", re.compile(r"deno (\d+\.\d+\.\d+)\S*.*")),
}


def executable_name(name: BinaryName) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def read_version(runner: ProcessRunner, name: BinaryName, path: Path) -> str:
    """Run the version command. Raises BrokenBinary with a plain reason if it does not work."""
    check = _CHECKS[name]
    argv = [str(path), check.argument]
    try:
        done = run_to_end(runner, argv, cwd=path.parent, timeout=VERSION_TIMEOUT_S)
    except TimeoutError as exc:
        raise BrokenBinary(f"It did not answer within {VERSION_TIMEOUT_S} seconds.") from exc
    except OSError as exc:
        raise BrokenBinary(f"It could not be started: {exc.strerror or exc}.") from exc
    if done.exit_code != 0:
        raise BrokenBinary(f"Its version check failed with exit code {done.exit_code}.")
    match = next((m for text in done.text("stdout") if (m := check.version.fullmatch(text))), None)
    if match is None:
        raise BrokenBinary(f"It does not look like {name}.")
    return match.group(1)


class BrokenBinary(Exception):
    """The message is safe to show to the user."""


class BinaryResolver:
    def __init__(
        self,
        runner: ProcessRunner,
        managed_dir: Path,
        *,
        today: Callable[[], date],
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self._runner = runner
        self._managed_dir = managed_dir
        self._today = today
        self._which = which

    def check(self, name: BinaryName, configured: Path | None = None) -> BinaryHealth:
        """Return the first working copy, or explain what is wrong with the best one found."""
        first_problem: BinaryHealth | None = None
        for path in self._candidates(name, configured):
            health = self._check_file(name, path)
            if health.usable:
                return health
            first_problem = first_problem or health
        return first_problem or BinaryHealth(
            name, HealthStatus.MISSING, detail=f"{name} was not found."
        )

    def _candidates(self, name: BinaryName, configured: Path | None) -> Iterator[Path]:
        """The path from settings, then the app's own copy, then PATH."""
        found = self._on_path(name)
        options = (
            configured,
            self._managed_dir / executable_name(name),
            Path(found).absolute() if found else None,
        )
        seen: set[Path] = set()
        for path in options:
            if path is not None and path not in seen and path.is_file():
                seen.add(path)
                yield path

    def _on_path(self, name: BinaryName) -> str | None:
        """Windows also looks in the current folder, where a download may sit. PATH only."""
        found = self._which(name)
        if found is None or Path(found).is_absolute():
            return found
        for folder in os.environ.get("PATH", "").split(os.pathsep):
            if Path(folder).is_absolute() and (found := self._which(str(Path(folder, name)))):
                return found
        return None

    def _check_file(self, name: BinaryName, path: Path) -> BinaryHealth:
        try:
            version = read_version(self._runner, name, path)
        except BrokenBinary as exc:
            return BinaryHealth(name, HealthStatus.BROKEN, path, detail=str(exc))
        if name == "deno" and tuple(map(int, version.split("."))) < MIN_DENO:
            wanted = ".".join(map(str, MIN_DENO))
            detail = f"Deno {version} is too old. Version {wanted} or newer is needed."
            return BinaryHealth(name, HealthStatus.BROKEN, path, version, detail)
        if name == "yt-dlp" and self._age_days(version) > OUTDATED_AFTER_DAYS:
            detail = f"This version is over {OUTDATED_AFTER_DAYS} days old."
            return BinaryHealth(name, HealthStatus.OUTDATED, path, version, detail)
        return BinaryHealth(name, HealthStatus.OK, path, version)

    def _age_days(self, version: str) -> int:
        year, month, day = map(int, version.split(".")[:3])
        try:
            return (self._today() - date(year, month, day)).days
        except ValueError:
            return 0
