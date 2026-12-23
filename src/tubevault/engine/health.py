"""Whether the external programs and the disk are fit for work."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from tubevault.domain.errors import ErrorCode
from tubevault.domain.settings import BinaryName, Settings
from tubevault.infra.binaries import BinaryHealth, BinaryResolver
from tubevault.infra.ffmpeg import FfmpegTools
from tubevault.infra.ytdlp import YtDlpTools

GB: Final = 1_000_000_000
_PROBE_NEEDS: Final[tuple[BinaryName, ...]] = ("yt-dlp", "deno")
_DOWNLOAD_NEEDS: Final[tuple[BinaryName, ...]] = (*_PROBE_NEEDS, "ffmpeg", "ffprobe")


class DiskLevel(StrEnum):
    OK = "ok"
    LOW = "low"
    """Below twice the reserve."""
    BELOW_RESERVE = "below_reserve"
    UNAVAILABLE = "unavailable"
    """The library folder cannot be read."""


@dataclass(frozen=True)
class DiskStatus:
    free_bytes: int | None
    reserve_bytes: int

    @property
    def level(self) -> DiskLevel:
        if self.free_bytes is None:
            return DiskLevel.UNAVAILABLE
        if self.free_bytes < self.reserve_bytes:
            return DiskLevel.BELOW_RESERVE
        return DiskLevel.LOW if self.free_bytes < 2 * self.reserve_bytes else DiskLevel.OK

    @property
    def is_critical(self) -> bool:
        """Below half the reserve, which stops everything that is running."""
        return self.free_bytes is not None and self.free_bytes < self.reserve_bytes / 2


@dataclass(frozen=True)
class SystemHealth:
    ytdlp: BinaryHealth
    ffmpeg: BinaryHealth
    ffprobe: BinaryHealth
    deno: BinaryHealth
    disk: DiskStatus

    def program(self, name: BinaryName) -> BinaryHealth:
        return {
            "yt-dlp": self.ytdlp,
            "ffmpeg": self.ffmpeg,
            "ffprobe": self.ffprobe,
            "deno": self.deno,
        }[name]

    @property
    def has_problem(self) -> bool:
        programs = (self.ytdlp, self.ffmpeg, self.ffprobe, self.deno)
        return any(p.error_code for p in programs) or self.disk.level is not DiskLevel.OK


class DiskMeter:
    def __init__(self, free_bytes: Callable[[Path], int], settings: Callable[[], Settings]) -> None:
        self._free_bytes = free_bytes
        self._settings = settings

    def read(self) -> DiskStatus:
        settings = self._settings()
        reserve = int(settings.disk_reserve_gb * GB)
        folder = settings.library_dir
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        try:
            return DiskStatus(self._free_bytes(folder), reserve)
        except OSError:
            return DiskStatus(None, reserve)


class HealthMonitor:
    """Remembers the last check, because starting four programs takes a moment."""

    def __init__(
        self, resolver: BinaryResolver, settings: Callable[[], Settings], disk: DiskMeter
    ) -> None:
        self._resolver = resolver
        self._settings = settings
        self._disk = disk
        self._lock = threading.Lock()
        self._programs: dict[BinaryName, BinaryHealth] = {}
        self._checked_paths: Mapping[BinaryName, Path] | None = None

    @property
    def is_known(self) -> bool:
        return bool(self._programs)

    @property
    def is_current(self) -> bool:
        """False if the user has chosen a different program since the last check."""
        return self._checked_paths == self._settings().binary_paths

    def refresh(self) -> SystemHealth:
        paths = dict(self._settings().binary_paths)
        found = {name: self._resolver.check(name, paths.get(name)) for name in _DOWNLOAD_NEEDS}
        with self._lock:
            self._programs, self._checked_paths = found, paths
        return self.last()

    def last(self) -> SystemHealth:
        if not self._programs:
            return self.refresh()
        with self._lock:
            found = dict(self._programs)
        return SystemHealth(
            found["yt-dlp"], found["ffmpeg"], found["ffprobe"], found["deno"], self._disk.read()
        )

    def probe_problem(self) -> BinaryHealth | None:
        """The first program that stops metadata from being read."""
        return self._first_problem(_PROBE_NEEDS)

    def download_problem(self) -> BinaryHealth | None:
        """The first program that stops a download. A missing ffmpeg must be found before one."""
        return self._first_problem(_DOWNLOAD_NEEDS)

    def _first_problem(self, names: tuple[BinaryName, ...]) -> BinaryHealth | None:
        with self._lock:
            programs = [self._programs[name] for name in names]
        return next((program for program in programs if not program.usable), None)

    def ytdlp_tools(self) -> YtDlpTools:
        """Call only when probe_problem() is None. ffmpeg may still be missing."""
        with self._lock:
            ytdlp, deno, ffmpeg = (self._programs[n] for n in ("yt-dlp", "deno", "ffmpeg"))
        assert ytdlp.path is not None
        assert deno.path is not None
        return YtDlpTools(ytdlp.path, deno.path, (ffmpeg.path or ytdlp.path).parent)

    def ffmpeg_tools(self) -> FfmpegTools:
        """Call only when download_problem() is None."""
        with self._lock:
            ffmpeg, ffprobe = self._programs["ffmpeg"], self._programs["ffprobe"]
        assert ffmpeg.path is not None
        assert ffprobe.path is not None
        return FfmpegTools(ffmpeg.path, ffprobe.path)


def problem_code(problem: BinaryHealth) -> ErrorCode:
    code = problem.error_code
    assert code is not None
    return code
