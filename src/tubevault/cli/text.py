"""Turns values into text for a terminal."""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from typing import Final

from tubevault.domain.errors import POLICIES, ErrorCode
from tubevault.domain.models import Job, Progress, Stage

MIN_ID: Final = 8
_STAGES: Final = {
    Stage.DOWNLOAD: "Downloading",
    Stage.MERGE: "Joining",
    Stage.MEASURE: "Measuring loudness",
    Stage.NORMALIZE: "Normalizing",
    Stage.VERIFY: "Checking",
    Stage.FINALIZE: "Saving",
}


def clean(text: str) -> str:
    """Remove what could move the cursor, recolor the terminal or reverse the text.

    Titles and log lines come from YouTube, so anyone may have written them.
    """
    spaced = (" " if char in "\t\n\r" else char for char in text)
    return "".join(char for char in spaced if unicodedata.category(char) not in ("Cc", "Cf", "Cs"))


def label(job: Job) -> str:
    return job.title or job.video_id


def short_ids(ids: Sequence[str]) -> dict[str, str]:
    """The shortest beginning of each ID that names only that one."""
    ordered = sorted(ids)
    short = {}
    for index, job_id in enumerate(ordered):
        neighbors = [*ordered[max(0, index - 1) : index], *ordered[index + 1 : index + 2]]
        shared = max((_shared_length(job_id, other) for other in neighbors), default=0)
        short[job_id] = job_id[: max(MIN_ID, shared + 1)]
    return short


def _shared_length(one: str, other: str) -> int:
    for index, (a, b) in enumerate(zip(one, other, strict=True)):
        if a != b:
            return index
    return len(one)


def problem(job: Job) -> str | None:
    """What is wrong with a job and what to do about it."""
    if job.error_code is None:
        return None
    try:
        message = POLICIES[ErrorCode(job.error_code)].message
    except ValueError:
        message = job.error_code
    return f"{message} ({job.error_detail})" if job.error_detail else message


def size(count: float) -> str:
    for unit in ("B", "KB", "MB"):
        if count < 1000:
            return f"{count:.0f} {unit}"
        count /= 1000
    return f"{count:.1f} GB"


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    minutes, rest = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}" if hours else f"{minutes}:{rest:02}"


def progress(stage: Stage | None, now: Progress | None) -> str:
    parts = [_STAGES[stage] if stage else "Starting"]
    if now is not None:
        if now.percent is not None:
            parts.append(f"{now.percent:.0f}%")
        if now.speed_bps:
            parts.append(f"{size(now.speed_bps)}/s")
        if now.eta_s is not None:
            parts.append(f"{duration(now.eta_s)} left")
    return " ".join(parts)
