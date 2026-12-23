"""Decides what happens to a job, and to the queue, once its worker has ended (section 8)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Final

from tubevault.domain.classifier import is_offline
from tubevault.domain.errors import POLICIES, ErrorAction, ErrorCode
from tubevault.domain.metadata import VideoMetadata
from tubevault.domain.models import EventLevel, Job, JobFilter, JobState
from tubevault.domain.rights import decide_rights
from tubevault.domain.settings import Settings
from tubevault.infra.db import Database
from tubevault.infra.repositories import JobRepository

from .active import Interruption
from .gate import QueueGate
from .ledger import Ledger
from .pipeline import JobFailed
from .runtime import Runtime

USER_ACTIONS: Final = ("ADDED", "RETRIED", "RESUMED")
"""Events after which a job gets its full number of automatic retries again."""
TOOL_RETRY_S: Final = 30
_CONNECTION_CODES: Final = (ErrorCode.NETWORK, ErrorCode.STALLED)
_WAITING_STATES: Final = frozenset({JobState.QUEUED, JobState.RETRY_WAIT})


class Outcomes:
    """The scheduler calls this while holding its lock."""

    def __init__(
        self,
        *,
        db: Database,
        jobs: JobRepository,
        ledger: Ledger,
        gate: QueueGate,
        settings: Callable[[], Settings],
        runtime: Runtime,
        interrupt_all: Callable[[Interruption], None],
    ) -> None:
        self._db = db
        self._jobs = jobs
        self._ledger = ledger
        self._gate = gate
        self._settings = settings
        self._runtime = runtime
        self._interrupt_all = interrupt_all

    def probed(self, job: Job, metadata: VideoMetadata) -> None:
        """Save the details, then let the rights policy decide where the job goes."""
        self._gate.reached_youtube()
        decision = decide_rights(
            license_raw=metadata.license,
            channel_id=metadata.channel_id,
            own_channel_ids=self._settings().own_channel_ids,
            public_domain_reason=job.rights_evidence,
        )
        with self._db.transaction():
            self._jobs.set_details(
                job.id,
                title=metadata.title,
                channel=metadata.channel,
                channel_id=metadata.channel_id,
                duration_s=metadata.duration,
                upload_date=metadata.upload_date,
                metadata=metadata.model_dump(mode="json", exclude_none=True),
                license_raw=metadata.license,
            )
            if decision.permitted:
                self._ledger.move(
                    job.id,
                    JobState.QUEUED,
                    code="RIGHTS_FOUND",
                    message=decision.explanation,
                    rights_basis=decision.basis,
                    rights_evidence=decision.evidence,
                    rights_confirmed_at=self._runtime.now(),
                    attempt=0,
                )
            else:
                self._ledger.move(
                    job.id,
                    JobState.NEEDS_REVIEW,
                    code=ErrorCode.RIGHTS_REQUIRED,
                    message=decision.explanation,
                    level=EventLevel.WARNING,
                    rights_evidence=None,
                    error_code=ErrorCode.RIGHTS_REQUIRED,
                    error_detail=decision.explanation,
                    attempt=0,
                )

    def interrupted(self, job: Job, reason: Interruption) -> None:
        if reason is Interruption.CANCEL:
            self._ledger.cancel(job.id)
        elif reason is Interruption.STALLED:
            self.failed(job, JobFailed(ErrorCode.STALLED))
        elif job.state is JobState.PROBING:
            self._jobs.clear_worker(job.id)  # It is read again once the queue goes on.
            self._ledger.announce(job.id)
        elif reason is Interruption.PAUSE:
            self._ledger.pause(job.id)
        elif reason is Interruption.SHUTDOWN:
            self._ledger.move(
                job.id,
                JobState.QUEUED,
                code="STOPPED",
                message="Stopped because the app closed. It continues at the next start.",
                crash_recovery=True,
            )
        elif reason is Interruption.DISK_LOW:
            self._pause(job, ErrorCode.DISK_LOW)
        else:
            self._join_wait(job, ErrorCode.RATE_LIMITED)

    def _join_wait(self, job: Job, code: ErrorCode) -> None:
        """Another job ran into a limit, so this one waits with it."""
        until = self._gate.waiting_for(code)
        if until is None:
            self._pause(job, self._gate.status.code or code)
            return
        self._ledger.move(
            job.id,
            JobState.RETRY_WAIT,
            code="QUEUE_WAITING",
            message=POLICIES[code].message,
            next_attempt_at=until,
            error_code=code,
        )

    def failed(self, job: Job, failure: JobFailed) -> None:
        code = failure.code
        action = POLICIES[code].action
        if action is ErrorAction.PAUSE_QUEUE:
            self._queue_limit(job, failure)
        elif action is ErrorAction.PAUSE_ALL_JOBS:
            if job.state is JobState.PROBING:
                self._fail(job, failure)
            else:
                self._pause(job, code, failure.detail)
            self.pause_everything(code, Interruption.DISK_LOW)
        elif code is ErrorCode.NETWORK and is_offline(failure.detail):
            self._offline(job, failure)
        elif action is ErrorAction.RETRY_JOB:
            self._retry(job, failure, POLICIES[code].retry_delays_s)
        elif action is ErrorAction.HOLD_QUEUE:
            # The health check decides whether the queue is held. One more try covers a program
            # that was only missing for a moment, and never loops if the check sees nothing wrong.
            self._retry(job, failure, (TOOL_RETRY_S,))
        else:
            self._fail(job, failure)

    def pause_everything(self, code: ErrorCode, reason: Interruption) -> None:
        """Stop running jobs, and pause waiting ones so they need the user to go on."""
        self._interrupt_all(reason)
        for job in self._jobs.list_jobs(JobFilter(states=_WAITING_STATES)):
            self._pause(job, code)

    def rate_limited(self) -> datetime | None:
        """Make the whole queue wait after a 429. None means every wait has been used."""
        until = self._gate.next_wait(ErrorCode.RATE_LIMITED, self._runtime.now())
        if until is None:
            self._block(ErrorCode.RATE_LIMITED)
        else:
            self._interrupt_all(Interruption.RATE_LIMITED)
        return until

    def _queue_limit(self, job: Job, failure: JobFailed) -> None:
        until = self.rate_limited() if failure.code is ErrorCode.RATE_LIMITED else None
        if until is not None:
            level = self._gate.level(ErrorCode.RATE_LIMITED)
            self._postpone(job, failure, until=until, attempt=level)
            return
        if job.state is JobState.PROBING:
            self._fail(job, failure)
        else:
            self._pause(job, failure.code, failure.detail)
        self._block(failure.code)

    def _block(self, code: ErrorCode) -> None:
        if not self._gate.is_blocked:
            self._gate.block(code, self._jobs.last_event_id(USER_ACTIONS))
        self.pause_everything(code, Interruption.RATE_LIMITED)

    def _offline(self, job: Job, failure: JobFailed) -> None:
        """Without any connection, one shared wait replaces a separate one for each job."""
        until = self._gate.next_wait(ErrorCode.NETWORK, self._runtime.now())
        if until is not None:
            level = self._gate.level(ErrorCode.NETWORK)
            self._postpone(job, failure, until=until, attempt=level)
            return
        self._fail(job, failure)
        self._block(ErrorCode.NETWORK)

    def _retry(self, job: Job, failure: JobFailed, delays: tuple[int, ...]) -> None:
        code = failure.code
        group = _CONNECTION_CODES if code in _CONNECTION_CODES else (code,)
        used = self._jobs.count_events(job.id, group, USER_ACTIONS)
        if used >= len(delays):
            self._fail(job, failure)
            return
        until = self._runtime.now() + timedelta(seconds=delays[used])
        self._postpone(job, failure, until=until, attempt=used + 1)

    def _postpone(self, job: Job, failure: JobFailed, *, until: datetime, attempt: int) -> None:
        code = failure.code
        message = POLICIES[code].message
        if job.state is JobState.PROBING:
            self._jobs.postpone_probe(job.id, code, message, until=until, attempt=attempt)
            self._jobs.clear_worker(job.id)
            self._ledger.announce(job.id)
            return
        self._ledger.move(
            job.id,
            JobState.RETRY_WAIT,
            code=code,
            message=message,
            level=EventLevel.WARNING,
            next_attempt_at=until,
            attempt=attempt,
            error_code=code,
            error_detail=failure.detail,
        )

    def _pause(self, job: Job, code: ErrorCode, detail: str | None = None) -> None:
        self._ledger.move(
            job.id,
            JobState.PAUSED,
            code=code,
            message=POLICIES[code].message,
            level=EventLevel.WARNING,
            error_code=code,
            error_detail=detail,
        )

    def _fail(self, job: Job, failure: JobFailed) -> None:
        code = failure.code
        detail = failure.detail
        if code is ErrorCode.FORMAT_UNAVAILABLE:
            detail = _available_heights(job) or detail
        if code in (ErrorCode.VERIFY_FAILED, ErrorCode.DUPLICATE):
            self._ledger.delete_staging(job.id)
        self._ledger.move(
            job.id,
            JobState.FAILED,
            code=code,
            message=POLICIES[code].message,
            level=EventLevel.ERROR,
            error_code=code,
            error_detail=detail,
            final_path=None,
        )


def _available_heights(job: Job) -> str | None:
    if job.metadata is None:
        return None
    heights = VideoMetadata.model_validate(job.metadata).available_heights
    return f"Available: {', '.join(f'{height}p' for height in heights)}" if heights else None
