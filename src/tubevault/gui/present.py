"""What the window shows for a given state. No widgets here."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime

from tubevault.domain.errors import POLICIES, ErrorCode
from tubevault.domain.models import Job, JobState, Progress, RightsBasis, Stage

from .i18n import tr


@dataclass(frozen=True)
class Buttons:
    """None means hidden; otherwise whether it is enabled. An empty extra means no extra."""

    pause: bool | None
    pause_text: str
    cancel: bool | None
    cancel_text: str
    extra: tuple[tuple[str, str], ...] = ()
    """(action, label) pairs."""


def buttons(job: Job) -> Buttons:
    """The matrix in section 6.3."""
    pause, cancel = tr("Pause"), tr("Cancel")
    state = job.state
    if state is JobState.PROBING:
        return Buttons(False, pause, True, cancel)
    if state is JobState.NEEDS_REVIEW:
        return Buttons(None, pause, True, cancel, (("review", tr("Review rights")),))
    if state is JobState.QUEUED:
        extra = (("settings", tr("Change folder")),) if job.error_code else ()
        return Buttons(True, pause, True, cancel, extra)
    if state is JobState.RUNNING:
        return Buttons(
            job.stage not in (Stage.VERIFY, Stage.FINALIZE),
            pause,
            job.stage is not Stage.FINALIZE,
            cancel,
        )
    if state is JobState.PAUSED:
        return Buttons(True, tr("Resume"), True, cancel)
    if state is JobState.RETRY_WAIT:
        return Buttons(True, pause, True, cancel, (("retry_now", tr("Retry now")),))
    if state is JobState.FAILED:
        return Buttons(
            None, pause, True, tr("Dismiss"), (("retry", tr("Retry")), *_fixes(job.error_code))
        )
    return Buttons(None, pause, None, cancel)


def _fixes(code: str | None) -> tuple[tuple[str, str], ...]:
    """The fix from section 8 that goes with an error."""
    fixes = {
        ErrorCode.YTDLP_MISSING: ("update", tr("Install yt-dlp")),
        ErrorCode.YTDLP_BROKEN: ("update", tr("Install yt-dlp")),
        ErrorCode.CHALLENGE_FAILED: ("update", tr("Update yt-dlp")),
        ErrorCode.FFMPEG_MISSING: ("settings", tr("How to install")),
        ErrorCode.JS_RUNTIME_MISSING: ("settings", tr("How to install")),
        ErrorCode.FORMAT_UNAVAILABLE: ("quality", tr("Choose quality")),
        ErrorCode.FFMPEG_FAILED: ("no_loudness", tr("Save without normalizing")),
        ErrorCode.DISK_LOW: ("settings", tr("Change folder")),
        ErrorCode.DISK_FULL: ("settings", tr("Change folder")),
        ErrorCode.PERMISSION: ("settings", tr("Choose folder")),
    }
    found = fixes.get(ErrorCode(code)) if code in set(ErrorCode) else None
    return (found,) if found else ()


def license_tag(job: Job) -> tuple[str, str]:
    """(text, tone). The text carries the meaning; the colour only repeats it."""
    if job.rights_basis is RightsBasis.OWN_UPLOAD:
        return tr("My upload"), "success"
    if job.rights_basis is RightsBasis.CREATIVE_COMMONS:
        return tr("CC BY"), "success"
    if job.rights_basis is RightsBasis.PUBLIC_DOMAIN:
        return tr("Public domain (declared)"), "success"
    if job.state is JobState.NEEDS_REVIEW:
        return tr("Needs review"), "warning"
    return tr("Rights not checked yet"), ""


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "--:--"
    minutes, second = divmod(int(seconds), 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02}:{second:02}"


def size(count: float) -> str:
    for unit, step in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if count >= step:
            return f"{count / step:.1f} {unit}"
    return f"{int(count)} B"


def countdown(until: datetime, now: datetime) -> str:
    minutes, seconds = divmod(max(0, int((until - now).total_seconds())), 60)
    return f"{minutes}:{seconds:02}"


def stage_line(job: Job, now: datetime) -> str:
    stages = {
        Stage.DOWNLOAD: tr("Downloading"),
        Stage.MERGE: tr("Merging"),
        Stage.MEASURE: tr("Measuring loudness"),
        Stage.NORMALIZE: tr("Normalizing loudness"),
        Stage.VERIFY: tr("Checking the file"),
        Stage.FINALIZE: tr("Saving to the library"),
    }
    problem = job.error_detail or ""
    if job.error_code in set(ErrorCode):
        message = POLICIES[ErrorCode(job.error_code)].message
    else:
        message = problem
    if job.state is JobState.RUNNING:
        return stages.get(job.stage, tr("Starting")) if job.stage else tr("Starting")
    if job.state is JobState.RETRY_WAIT and job.next_attempt_at:
        return tr("Retrying in {}").format(countdown(job.next_attempt_at, now))
    if job.state is JobState.FAILED:
        return tr("Failed: {}").format(message or tr("Open the log for details."))
    if job.state is JobState.QUEUED and job.error_code:
        return problem or message
    if job.state is JobState.PAUSED and job.error_code and message:
        # The engine paused it, for example for a full disk. The user's own pause has no code.
        return tr("Paused: {}").format(message)
    return {
        JobState.PROBING: tr("Reading video details"),
        JobState.NEEDS_REVIEW: tr("Waiting for a rights review"),
        JobState.QUEUED: tr("Waiting"),
        JobState.PAUSED: tr("Paused"),
        JobState.COMPLETED: tr("Saved to the library"),
        JobState.CANCELLED: tr("Cancelled"),
    }.get(job.state, tr("Waiting"))


def speed_and_eta(job: Job, progress: Progress | None) -> tuple[str, str] | None:
    """Shown only while downloading."""
    if job.state is not JobState.RUNNING or job.stage is not Stage.DOWNLOAD or progress is None:
        return None
    speed = f"{size(progress.speed_bps)}/s" if progress.speed_bps is not None else ""
    eta = tr("{} left").format(duration(progress.eta_s)) if progress.eta_s is not None else ""
    return speed, eta


def install_help(program: str, system: str = sys.platform) -> str:
    deno = program == "deno"
    command = {
        "win32": "winget install DenoLand.Deno" if deno else "winget install Gyan.FFmpeg",
        "darwin": "brew install deno" if deno else "brew install ffmpeg",
    }.get(system)
    if command:
        return tr("Run this in a terminal, then restart TubeVault:\n{}").format(command)
    page = (
        "https://docs.deno.com/runtime/getting_started/installation/"
        if deno
        else "https://ffmpeg.org/download.html"
    )
    return tr("Follow the instructions at:\n{}").format(page)
