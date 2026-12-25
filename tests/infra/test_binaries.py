from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest

from fakes.runner import FakeClock, FakeProcess, FakeRunner, out
from tubevault.domain.errors import ErrorCode
from tubevault.domain.settings import BinaryName
from tubevault.infra.binaries import BinaryResolver, HealthStatus, executable_name

TODAY = date(2026, 12, 23)
WORKING: dict[BinaryName, str] = {
    "yt-dlp": "2026.12.12",
    "ffmpeg": "ffmpeg version 8.0.1-3ubuntu2 Copyright (c) 2000-2025 the FFmpeg developers",
    "ffprobe": "ffprobe version n8.0 Copyright (c) 2007-2025 the FFmpeg developers",
    "deno": "deno 2.3.0 (stable, release, x86_64-pc-windows-msvc)",
}
CODES: dict[BinaryName, tuple[ErrorCode, ErrorCode]] = {
    "yt-dlp": (ErrorCode.YTDLP_MISSING, ErrorCode.YTDLP_BROKEN),
    "ffmpeg": (ErrorCode.FFMPEG_MISSING, ErrorCode.FFMPEG_MISSING),
    "ffprobe": (ErrorCode.FFMPEG_MISSING, ErrorCode.FFMPEG_MISSING),
    "deno": (ErrorCode.JS_RUNTIME_MISSING, ErrorCode.JS_RUNTIME_MISSING),
}
NAMES = list(WORKING)


def resolver(tmp_path: Path, runner: FakeRunner, on_path: Path | None = None) -> BinaryResolver:
    return BinaryResolver(
        runner,
        tmp_path / "managed",
        today=lambda: TODAY,
        which=lambda _name: str(on_path) if on_path else None,
    )


def make(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


@pytest.mark.parametrize("name", NAMES)
def test_a_working_program_is_ok(tmp_path: Path, name: BinaryName) -> None:
    runner = FakeRunner([FakeProcess(out(WORKING[name], "more text"))])
    health = resolver(tmp_path, runner, make(tmp_path / "p" / name)).check(name)
    assert (health.status, health.error_code) == (HealthStatus.OK, None)
    assert health.version
    assert health.version in WORKING[name]


@pytest.mark.parametrize("name", NAMES)
def test_t10_missing(tmp_path: Path, name: BinaryName) -> None:
    health = resolver(tmp_path, FakeRunner([])).check(name, tmp_path / "deleted")
    assert (health.status, health.usable) == (HealthStatus.MISSING, False)
    assert health.error_code is CODES[name][0]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(
    "process",
    [
        FakeProcess(exit_code=1),
        FakeProcess(out("Hello from something else")),
        PermissionError(13, "Permission denied"),
    ],
    ids=["crashes", "wrong-program", "cannot-start"],
)
def test_t10_crashing(tmp_path: Path, name: BinaryName, process: FakeProcess | OSError) -> None:
    path = make(tmp_path / "p" / name)
    health = resolver(tmp_path, FakeRunner([process]), path).check(name)
    assert (health.status, health.path) == (HealthStatus.BROKEN, path)
    assert health.error_code is CODES[name][1]
    assert health.detail


@pytest.mark.parametrize("name", NAMES)
def test_t10_hanging(tmp_path: Path, name: BinaryName) -> None:
    clock = FakeClock()
    process = FakeProcess(clock=clock)
    health = resolver(tmp_path, FakeRunner([process]), make(tmp_path / "p" / name)).check(name)
    assert health.status is HealthStatus.BROKEN
    assert process.stopped
    assert 0 < clock.now < 11


def test_the_first_working_copy_wins(tmp_path: Path) -> None:
    configured = make(tmp_path / "mine" / "yt-dlp")
    managed = make(tmp_path / "managed" / executable_name("yt-dlp"))
    on_path = make(tmp_path / "path" / "yt-dlp")
    good = FakeProcess(out("2026.12.12"))

    runner = FakeRunner([good])
    assert resolver(tmp_path, runner, on_path).check("yt-dlp", configured).path == configured
    runner = FakeRunner([FakeProcess(exit_code=1), good])
    assert resolver(tmp_path, runner, on_path).check("yt-dlp", configured).path == managed
    runner = FakeRunner([FakeProcess(exit_code=1), FakeProcess(exit_code=1), good])
    assert resolver(tmp_path, runner, on_path).check("yt-dlp", configured).path == on_path
    runner = FakeRunner([FakeProcess(exit_code=1) for _ in range(3)])
    assert resolver(tmp_path, runner, on_path).check("yt-dlp", configured).path == configured


@pytest.mark.parametrize(
    ("version", "status"),
    [
        ("2026.10.24", HealthStatus.OK),
        ("2026.10.23", HealthStatus.OUTDATED),
        ("2026.10.23.232815", HealthStatus.OUTDATED),
        ("2026.99.99", HealthStatus.OK),
    ],
)
def test_an_old_ytdlp_is_only_a_warning(tmp_path: Path, version: str, status: HealthStatus) -> None:
    runner = FakeRunner([FakeProcess(out(version))])
    health = resolver(tmp_path, runner, make(tmp_path / "yt-dlp")).check("yt-dlp")
    assert (health.status, health.usable) == (status, True)
    expected = ErrorCode.YTDLP_OUTDATED if status is HealthStatus.OUTDATED else None
    assert health.error_code is expected


@pytest.mark.parametrize("version", ["1.46.3", "2.2.12"])
def test_an_old_deno_does_not_count(tmp_path: Path, version: str) -> None:
    runner = FakeRunner([FakeProcess(out(f"deno {version} (stable)"))])
    health = resolver(tmp_path, runner, make(tmp_path / "deno")).check("deno")
    assert health.error_code is ErrorCode.JS_RUNTIME_MISSING
    assert "2.3.0" in (health.detail or "")


def test_a_program_in_the_current_folder_is_not_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Section 4.2 names PATH. Windows would also run a file planted where the user stands."""
    planted = make(tmp_path / "downloads" / executable_name("ffmpeg"))
    real = make(tmp_path / "bin" / executable_name("ffmpeg"))
    for file in (planted, real):
        file.chmod(0o755)
    monkeypatch.chdir(planted.parent)

    def check() -> tuple[HealthStatus, Path | None, list[list[str]]]:
        runner = FakeRunner([FakeProcess(out(WORKING["ffmpeg"]))])
        health = BinaryResolver(runner, tmp_path / "managed", today=lambda: TODAY).check("ffmpeg")
        return health.status, health.path, runner.calls

    monkeypatch.setenv("PATH", os.pathsep.join(["", "."]))
    assert check() == (HealthStatus.MISSING, None, [])
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(real.parent)]))
    status, path, calls = check()
    assert (status, path) == (HealthStatus.OK, real)
    assert [Path(argv[0]) for argv in calls] == [real]
