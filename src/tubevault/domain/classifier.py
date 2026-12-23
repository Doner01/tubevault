"""Turns the evidence left by a finished process into one outcome.

Order of evidence, from section 8: user intent, disk state, error text, exit code.
Text patterns were checked against the source of yt-dlp 2026.12.12.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from .errors import ErrorCode
from .models import ControlRequest


class Tool(StrEnum):
    YTDLP = "yt-dlp"
    FFMPEG = "ffmpeg"


class OutcomeKind(StrEnum):
    SUCCEEDED = "succeeded"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True)
class Evidence:
    tool: Tool
    exit_code: int
    lines: Sequence[str] = ()
    intent: ControlRequest | None = None
    disk_low: bool = False


@dataclass(frozen=True)
class Outcome:
    """detail is the output line that decided the result, if there was one."""

    kind: OutcomeKind
    code: ErrorCode | None = None
    detail: str | None = None


@dataclass(frozen=True)
class TextRule:
    """Matches an error line. If warning is set, that text must also appear on any line."""

    code: ErrorCode
    error: re.Pattern[str]
    warning: re.Pattern[str] | None = None


def _rule(code: ErrorCode, error: str, warning: str | None = None) -> TextRule:
    return TextRule(
        code,
        re.compile(error, re.IGNORECASE),
        re.compile(warning, re.IGNORECASE) if warning else None,
    )


_NO_FORMATS: Final = r"Requested format is not available|No video formats found"

# First match wins. yt-dlp reports a missing runtime or a failed challenge as a warning, then
# fails with a generic "no formats" error, so those two rules must come before that error's own.
TEXT_RULES: Final[tuple[TextRule, ...]] = (
    _rule(
        ErrorCode.DISK_FULL,
        r"Errno 28\b|No space left on device|WinError 112\b|not enough space on the disk",
    ),
    _rule(ErrorCode.PERMISSION, r"PermissionError|Errno 13\b|Permission denied|WinError 5\b"),
    _rule(ErrorCode.RATE_LIMITED, r"HTTP Error 429\b"),
    _rule(ErrorCode.BOT_CHECK, r"\bnot a bot\b"),
    _rule(ErrorCode.DRM_PROTECTED, r"\bDRM protected\b"),
    _rule(
        ErrorCode.ACCESS_RESTRICTED,
        r"Private video|confirm your age|members-only|available to this channel's members",
    ),
    _rule(ErrorCode.JS_RUNTIME_MISSING, _NO_FORMATS, r"No supported JavaScript runtime"),
    _rule(ErrorCode.CHALLENGE_FAILED, _NO_FORMATS, r"n challenge solving failed"),
    _rule(ErrorCode.FORMAT_UNAVAILABLE, r"Requested format is not available"),
    _rule(ErrorCode.VIDEO_UNAVAILABLE, r"Video unavailable|HTTP Error 404\b"),
    _rule(ErrorCode.FFMPEG_MISSING, r"(ffmpeg|ffprobe)( and ffmpeg)? (not found|is not installed)"),
    _rule(
        ErrorCode.NETWORK,
        r"timed out|HTTP Error 5\d\d\b|Connection (reset|refused|aborted)|Network is unreachable"
        r"|name resolution|getaddrinfo failed|Name or service not known|nodename nor servname"
        r"|IncompleteRead"
        r"|WinError 100(51|53|54|60|61)\b",
    ),
)

_OFFLINE: Final = re.compile(
    r"name resolution|getaddrinfo failed|Name or service not known|nodename nor servname"
    r"|Network is unreachable|WinError 10051\b",
    re.IGNORECASE,
)
_FFMPEG_CODES: Final = frozenset({ErrorCode.DISK_FULL, ErrorCode.PERMISSION})


def classify(evidence: Evidence) -> Outcome:
    """Decide what happened to a process that has ended."""
    if evidence.intent is ControlRequest.CANCEL:
        return Outcome(OutcomeKind.CANCELLED)
    if evidence.intent is ControlRequest.PAUSE:
        return Outcome(OutcomeKind.PAUSED)
    if evidence.disk_low:
        return Outcome(OutcomeKind.FAILED, ErrorCode.DISK_LOW)
    if evidence.tool is Tool.FFMPEG and evidence.exit_code == 0:
        # ffmpeg does not label its error lines, so its text only counts once it has failed.
        return Outcome(OutcomeKind.SUCCEEDED)
    matched = _match_text(evidence)
    if matched is not None:
        return matched
    if evidence.exit_code == 0:
        return Outcome(OutcomeKind.SUCCEEDED)
    fallback = ErrorCode.FFMPEG_FAILED if evidence.tool is Tool.FFMPEG else ErrorCode.UNKNOWN
    return Outcome(OutcomeKind.FAILED, fallback, _last_line(evidence))


def is_offline(detail: str | None) -> bool:
    """True if a NETWORK error means there is no connection at all, not one bad request."""
    return detail is not None and _OFFLINE.search(detail) is not None


def _error_lines(evidence: Evidence) -> list[str]:
    """yt-dlp marks fatal problems with ERROR:. Its warnings often name problems it survived."""
    if evidence.tool is Tool.FFMPEG:
        return list(evidence.lines)
    return [line for line in evidence.lines if line.startswith("ERROR:")]


def _match_text(evidence: Evidence) -> Outcome | None:
    errors = _error_lines(evidence)
    for rule in TEXT_RULES:
        if evidence.tool is Tool.FFMPEG and rule.code not in _FFMPEG_CODES:
            continue
        if rule.warning and not any(rule.warning.search(line) for line in evidence.lines):
            continue
        for line in errors:
            if rule.error.search(line):
                return Outcome(OutcomeKind.FAILED, rule.code, line)
    return None


def _last_line(evidence: Evidence) -> str | None:
    candidates = _error_lines(evidence) or list(evidence.lines)
    return next((line for line in reversed(candidates) if line.strip()), None)
