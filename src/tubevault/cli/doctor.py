"""doctor: is everything there that downloads need?"""

from __future__ import annotations

import sys
from typing import Annotated, Final

import typer

from tubevault.engine.results import Refused
from tubevault.engine.service import (
    BinaryHealth,
    DiskLevel,
    HealthStatus,
    SecretStatus,
    SystemHealth,
)

from .exits import CliError, ExitCode
from .queue import AsJson
from .schema import DiskOut, DoctorOut, ProgramOut
from .session import Session
from .text import size

UPDATE_COMMAND: Final = "tubevault doctor --update-ytdlp"
_FFMPEG: Final = {
    "win32": "winget install Gyan.FFmpeg",
    "darwin": "brew install ffmpeg",
}
_DENO: Final = {
    "win32": "winget install DenoLand.Deno",
    "darwin": "brew install deno",
}
_FFMPEG_PAGE: Final = "https://ffmpeg.org/download.html"
_DENO_PAGE: Final = "https://docs.deno.com/runtime/getting_started/installation/"
_DISK: Final = {
    DiskLevel.OK: "ok",
    DiskLevel.LOW: "getting low",
    DiskLevel.BELOW_RESERVE: "too low, downloads wait",
}


def register(app: typer.Typer) -> None:
    app.command()(doctor)


def doctor(
    context: typer.Context,
    update_ytdlp: Annotated[
        bool, typer.Option("--update-ytdlp", help="Install the newest yt-dlp from GitHub first.")
    ] = False,
    as_json: AsJson = False,
) -> int:
    """Check yt-dlp, ffmpeg, Deno and the free disk space."""
    session: Session = context.obj
    if update_ytdlp:
        session.note("Getting yt-dlp from GitHub...")
        try:
            result = session.service.update_ytdlp()
        except Refused as exc:
            raise CliError(str(exc), ExitCode.ERROR) from exc
        session.note(f"yt-dlp {result.version} is installed.")
    health = session.service.check_health()
    code = _code(health)
    if as_json:
        session.json(_document(session, health, ok=code is ExitCode.OK))
        return code
    for program in _programs(health):
        _show(session, program)
    disk = health.disk
    if disk.free_bytes is None:
        session.say("disk     the library folder can't be read")
    else:
        free, reserve = size(disk.free_bytes), size(disk.reserve_bytes)
        session.say(f"disk     {_DISK[disk.level]}: {free} free, {reserve} kept free")
    session.say(f"library  {session.service.settings.library_dir}")
    session.say(f"logs     {session.service.paths.log_dir}")
    sim_enabled = session.service.settings.sim.enabled
    sim_key = session.service.sim_key_status().source
    key_label = {
        SecretStatus.ENVIRONMENT: "from environment",
        SecretStatus.KEYCHAIN: "saved in keychain",
        SecretStatus.NOT_SET: "not set",
    }[sim_key]
    session.say(f"sim      {'on' if sim_enabled else 'off'} (key: {key_label})")
    session.note("Ready to download." if code is ExitCode.OK else "Downloads can't run yet.")
    return code


def _programs(health: SystemHealth) -> tuple[BinaryHealth, ...]:
    return (health.ytdlp, health.ffmpeg, health.ffprobe, health.deno)


def _code(health: SystemHealth) -> ExitCode:
    if not all(program.usable for program in _programs(health)):
        return ExitCode.DEPENDENCY
    if health.disk.level in (DiskLevel.BELOW_RESERVE, DiskLevel.UNAVAILABLE):
        return ExitCode.DISK
    return ExitCode.OK


def _show(session: Session, program: BinaryHealth) -> None:
    facts = [program.status.value, program.version or "", str(program.path or "")]
    session.say(f"{program.name:<7}  {'  '.join(fact for fact in facts if fact)}")
    if program.status is HealthStatus.OK:
        return
    if program.detail:
        session.say(f"         {program.detail}")
    session.say(f"         {install_hint(program)}")


def install_hint(program: BinaryHealth, system: str = sys.platform) -> str:
    if program.name == "yt-dlp":
        verb = "Install" if program.status is HealthStatus.MISSING else "Update"
        return f"{verb} it with: {UPDATE_COMMAND}"
    commands, page = (_DENO, _DENO_PAGE) if program.name == "deno" else (_FFMPEG, _FFMPEG_PAGE)
    if system in commands:
        return f"Install it with: {commands[system]}  Then open a new terminal."
    return f"Install it: {page}"


def _document(session: Session, health: SystemHealth, *, ok: bool) -> DoctorOut:
    settings, paths = session.service.settings, session.service.paths
    return DoctorOut(
        ok=ok,
        programs=[ProgramOut.model_validate(program) for program in _programs(health)],
        disk=DiskOut.model_validate(health.disk),
        library_dir=settings.library_dir,
        settings_file=paths.settings_file,
        log_dir=paths.log_dir,
        own_channel_ids=list(settings.own_channel_ids),
        terms_acknowledged_at=settings.tos_acknowledged_at,
        sim_enabled=settings.sim.enabled,
        sim_key_source=session.service.sim_key_status().source,
    )
