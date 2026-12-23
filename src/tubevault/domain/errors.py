"""Error codes, what the app does about each one, and what the user is told (section 8)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class ErrorCode(StrEnum):
    YTDLP_MISSING = "YTDLP_MISSING"
    YTDLP_BROKEN = "YTDLP_BROKEN"
    YTDLP_OUTDATED = "YTDLP_OUTDATED"
    FFMPEG_MISSING = "FFMPEG_MISSING"
    JS_RUNTIME_MISSING = "JS_RUNTIME_MISSING"
    CHALLENGE_FAILED = "CHALLENGE_FAILED"
    FORMAT_UNAVAILABLE = "FORMAT_UNAVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    BOT_CHECK = "BOT_CHECK"
    ACCESS_RESTRICTED = "ACCESS_RESTRICTED"
    VIDEO_UNAVAILABLE = "VIDEO_UNAVAILABLE"
    DRM_PROTECTED = "DRM_PROTECTED"
    LIVE_NOT_SUPPORTED = "LIVE_NOT_SUPPORTED"
    NETWORK = "NETWORK"
    STALLED = "STALLED"
    DISK_LOW = "DISK_LOW"
    DISK_FULL = "DISK_FULL"
    FFMPEG_FAILED = "FFMPEG_FAILED"
    VERIFY_FAILED = "VERIFY_FAILED"
    PERMISSION = "PERMISSION"
    RIGHTS_REQUIRED = "RIGHTS_REQUIRED"
    DUPLICATE = "DUPLICATE"
    DB_ERROR = "DB_ERROR"
    UNKNOWN = "UNKNOWN"


class ErrorAction(StrEnum):
    WARN = "warn"
    """Show a warning and carry on."""
    HOLD_QUEUE = "hold_queue"
    """Start nothing new until the problem is fixed. Jobs keep their state."""
    PAUSE_QUEUE = "pause_queue"
    """Stop the whole queue, for the delays listed or until the user resumes it."""
    PAUSE_ALL_JOBS = "pause_all_jobs"
    """Stop running jobs as paused and keep their partial files."""
    RETRY_JOB = "retry_job"
    """Run the job again after each delay, then fail it."""
    RETRY_STAGE = "retry_stage"
    """Repeat only the current stage, then fail the job."""
    RESTART_JOB = "restart_job"
    """Clear staging and repeat from download, then fail the job."""
    RETRY_MOVE = "retry_move"
    """Repeat only the file move, then fail the job."""
    FAIL_JOB = "fail_job"
    REVIEW_RIGHTS = "review_rights"
    REJECT = "reject"
    """Do not create a job."""
    STOP_QUEUE = "stop_queue"
    """Stop safely. Never delete or recreate the database."""


@dataclass(frozen=True)
class ErrorPolicy:
    """What to do about a code. Each retry delay, in seconds, allows one more attempt."""

    action: ErrorAction
    message: str
    retry_delays_s: tuple[int, ...] = ()

    @property
    def max_retries(self) -> int:
        return len(self.retry_delays_s)


_A = ErrorAction
_C = ErrorCode
_NETWORK_DELAYS: Final = (10, 60, 300)
_DISK_MESSAGE: Final = "There is not enough free disk space. Free some space or change the folder."

POLICIES: Final[Mapping[ErrorCode, ErrorPolicy]] = {
    _C.YTDLP_MISSING: ErrorPolicy(_A.HOLD_QUEUE, "yt-dlp isn't installed. Install it to continue."),
    _C.YTDLP_BROKEN: ErrorPolicy(_A.HOLD_QUEUE, "yt-dlp doesn't start. Install it again."),
    _C.YTDLP_OUTDATED: ErrorPolicy(
        _A.WARN, "yt-dlp may be out of date. Update it if downloads start failing."
    ),
    _C.FFMPEG_MISSING: ErrorPolicy(
        _A.HOLD_QUEUE, "ffmpeg or ffprobe isn't installed. Install ffmpeg or choose its file."
    ),
    _C.JS_RUNTIME_MISSING: ErrorPolicy(
        _A.HOLD_QUEUE, "YouTube needs a JavaScript runtime. Install Deno or choose its file."
    ),
    _C.CHALLENGE_FAILED: ErrorPolicy(
        _A.FAIL_JOB,
        "YouTube's player check could not be solved. Update yt-dlp and Deno, then retry.",
    ),
    _C.FORMAT_UNAVAILABLE: ErrorPolicy(
        _A.FAIL_JOB, "This video isn't available in the chosen quality. Choose another one."
    ),
    _C.RATE_LIMITED: ErrorPolicy(
        _A.PAUSE_QUEUE,
        "YouTube is limiting requests. The queue is waiting; leave it for a while.",
        (900, 1800, 3600),
    ),
    _C.BOT_CHECK: ErrorPolicy(
        _A.PAUSE_QUEUE, "YouTube is asking for verification. Try again later."
    ),
    _C.ACCESS_RESTRICTED: ErrorPolicy(
        _A.FAIL_JOB,
        "This video is private or restricted. If it is yours, download it in YouTube Studio.",
    ),
    _C.VIDEO_UNAVAILABLE: ErrorPolicy(
        _A.FAIL_JOB, "This video is no longer available. Check the link."
    ),
    _C.DRM_PROTECTED: ErrorPolicy(
        _A.FAIL_JOB, "This video is DRM protected, which is not supported. Remove it."
    ),
    _C.LIVE_NOT_SUPPORTED: ErrorPolicy(
        _A.FAIL_JOB, "Live videos aren't supported. Try again after the stream has been processed."
    ),
    _C.NETWORK: ErrorPolicy(
        _A.RETRY_JOB, "The connection failed. Check your internet connection.", _NETWORK_DELAYS
    ),
    _C.STALLED: ErrorPolicy(
        _A.RETRY_JOB, "The download stopped responding. Check your connection.", _NETWORK_DELAYS
    ),
    _C.DISK_LOW: ErrorPolicy(_A.PAUSE_ALL_JOBS, _DISK_MESSAGE),
    _C.DISK_FULL: ErrorPolicy(_A.PAUSE_ALL_JOBS, _DISK_MESSAGE),
    _C.FFMPEG_FAILED: ErrorPolicy(
        _A.RETRY_STAGE,
        "ffmpeg could not process the file. Retry, or save it without normalizing.",
        (0,),
    ),
    _C.VERIFY_FAILED: ErrorPolicy(
        _A.RESTART_JOB, "The finished file did not pass its checks. Retry the download.", (0,)
    ),
    _C.PERMISSION: ErrorPolicy(
        _A.RETRY_MOVE,
        "The folder can't be written to. Close programs using it or choose another folder.",
        (2, 2, 2, 2, 2),
    ),
    _C.RIGHTS_REQUIRED: ErrorPolicy(
        _A.REVIEW_RIGHTS, "This video needs a rights basis. Review its rights to continue."
    ),
    _C.DUPLICATE: ErrorPolicy(
        _A.REJECT, "This video is already saved or queued in this format. Open the existing one."
    ),
    _C.DB_ERROR: ErrorPolicy(
        _A.STOP_QUEUE, "The database reported an error. Check the log and the latest backup."
    ),
    _C.UNKNOWN: ErrorPolicy(
        _A.RETRY_JOB, "Something unexpected went wrong. Open the log for details.", (10,)
    ),
}
