"""Exit codes (section 7)."""

from __future__ import annotations

from enum import IntEnum
from typing import Final

from tubevault.domain.errors import ErrorCode
from tubevault.engine.results import Refused


class ExitCode(IntEnum):
    OK = 0
    ERROR = 1
    USAGE = 2
    DEPENDENCY = 3
    REVIEW = 4
    JOB_FAILED = 5
    DISK = 6
    INTERRUPTED = 130


class CliError(Exception):
    """Ends the command with a message for the user."""

    def __init__(self, message: str, code: ExitCode) -> None:
        super().__init__(message)
        self.code = code


_BY_CODE: Final = {
    ErrorCode.YTDLP_MISSING: ExitCode.DEPENDENCY,
    ErrorCode.YTDLP_BROKEN: ExitCode.DEPENDENCY,
    ErrorCode.FFMPEG_MISSING: ExitCode.DEPENDENCY,
    ErrorCode.JS_RUNTIME_MISSING: ExitCode.DEPENDENCY,
    ErrorCode.RIGHTS_REQUIRED: ExitCode.REVIEW,
    ErrorCode.DISK_LOW: ExitCode.DISK,
    ErrorCode.DISK_FULL: ExitCode.DISK,
}


def exit_code(code: ErrorCode) -> ExitCode:
    return _BY_CODE.get(code, ExitCode.ERROR)


def refusal_code(refused: Refused) -> ExitCode:
    """A refusal without an error code means the command asked for something that can't be done."""
    return ExitCode.USAGE if refused.code is None else exit_code(refused.code)
