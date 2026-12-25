"""Smoke test of a frozen build, run by CI and the release workflow on every system.

    python packaging/smoke_check.py dist/tubevault [--version 0.1.1]

It checks that `tubevault --version` and `tubevault doctor --json` answer, and that
`tubevault-gui` really starts: a second start exits with 0 only when the first one has built
its main window and listens for it (see `tubevault.gui.app`).

The build runs with an empty temporary profile, so a queue, a library or settings that exist
on this machine are never used. No window is shown, and nothing is downloaded.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DOCTOR_CODES = (0, 3, 6)  # ready, a program is missing, the disk is too full
STARTS = 6
WAIT_S = 20


def _fail(message: str) -> None:
    print(f"smoke test failed: {message}", file=sys.stderr)
    raise SystemExit(1)


def _profile_env(home: Path) -> dict[str, str]:
    """An environment in which TubeVault keeps everything under `home`."""
    local = home / "AppData" / "Local"
    roaming = home / "AppData" / "Roaming"
    for folder in (local, roaming):
        folder.mkdir(parents=True)
    return {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "HOME": str(home),
        "USERPROFILE": str(home),
        "LOCALAPPDATA": str(local),
        "APPDATA": str(roaming),
        # platformdirs asks Windows for these folders and reads no other variable.
        "WIN_PD_OVERRIDE_LOCAL_APPDATA": str(local),
        "WIN_PD_OVERRIDE_APPDATA": str(roaming),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
        "XDG_CACHE_HOME": str(home / ".cache"),
    }


def _run(program: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(program), *args],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )


def check_cli(cli: Path, env: dict[str, str], home: Path, version: str | None) -> None:
    shown = _run(cli, env, "--version")
    if shown.returncode != 0 or not shown.stdout.startswith("tubevault "):
        _fail(f"--version gave exit code {shown.returncode}: {shown.stdout!r} {shown.stderr!r}")
    if version is not None and shown.stdout.strip() != f"tubevault {version}":
        _fail(f"--version says {shown.stdout.strip()!r}, but the release is {version!r}")
    print(shown.stdout.strip())

    doctor = _run(cli, env, "doctor", "--json")
    if doctor.returncode not in DOCTOR_CODES:
        _fail(f"doctor gave exit code {doctor.returncode}: {doctor.stderr}")
    report = json.loads(doctor.stdout)
    if report.get("schema_version") != 1 or "programs" not in report:
        _fail(f"doctor --json is not the expected document: {doctor.stdout}")
    print(f"doctor --json: exit code {doctor.returncode}, {len(report['programs'])} programs")
    # The window must not be started with somebody's real queue.
    for key in ("settings_file", "library_dir", "log_dir"):
        if home not in Path(report[key]).resolve().parents:
            _fail(f"{key} is {report[key]}, which is outside the temporary profile {home}")


def check_window(gui: Path, env: dict[str, str]) -> None:
    started: list[subprocess.Popen[bytes]] = []
    try:
        for number in range(1, STARTS + 1):
            process = subprocess.Popen([str(gui)], env=env, stdin=subprocess.DEVNULL)
            started.append(process)
            try:
                code = process.wait(timeout=WAIT_S)
            except subprocess.TimeoutExpired:
                continue  # It is running its window. The next start should find it.
            if code == 0 and number > 1:
                print(f"{gui.name}: start {number} found the running window")
                return
            # A crash. On Windows `tubevault gui` prints the traceback that this one can't.
            _fail(f"{gui.name} ended with exit code {code} on start {number}")
        _fail(f"{gui.name} was started {STARTS} times and no start found a running window")
    finally:
        for process in started:
            if process.poll() is None:
                process.kill()
            process.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke test of a frozen TubeVault build.")
    parser.add_argument("folder", type=Path, help="the PyInstaller output, such as dist/tubevault")
    parser.add_argument("--version", help="the version the build must report")
    options = parser.parse_args()
    suffix = ".exe" if sys.platform == "win32" else ""
    cli = options.folder / f"tubevault{suffix}"
    gui = options.folder / f"tubevault-gui{suffix}"
    for program in (cli, gui):
        if not program.is_file():
            _fail(f"{program} is missing")
    home = Path(tempfile.mkdtemp(prefix="tubevault-smoke-")).resolve()
    try:
        env = _profile_env(home)
        check_cli(cli, env, home, options.version)
        check_window(gui, env)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    print("smoke test passed")


if __name__ == "__main__":
    main()
