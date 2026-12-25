"""Changes to jobs that also tell the user interface about them."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Unpack

from tubevault.domain.models import ControlRequest, EventLevel, Job, JobState
from tubevault.infra.files import FileStore
from tubevault.infra.repositories import JobChanges, JobRepository

from .events import EventBus, JobChanged

_log = logging.getLogger(__name__)


class Ledger:
    def __init__(
        self, jobs: JobRepository, files: Callable[[], FileStore], events: EventBus
    ) -> None:
        self._jobs = jobs
        self._files = files
        self._events = events

    def move(
        self,
        job_id: str,
        target: JobState,
        *,
        code: str,
        message: str,
        level: EventLevel = EventLevel.INFO,
        crash_recovery: bool = False,
        **changes: Unpack[JobChanges],
    ) -> Job:
        job = self._jobs.transition(
            job_id,
            target,
            code=code,
            message=message,
            level=level,
            crash_recovery=crash_recovery,
            **changes,
        )
        self._events.publish(JobChanged(job))
        return job

    def announce(self, job_id: str) -> Job:
        job = self._jobs.get(job_id)
        self._events.publish(JobChanged(job))
        return job

    def cancel(self, job_id: str) -> Job:
        """Section 8.2. The intent is saved first, and the job's programs must have ended."""
        self._jobs.request_control(job_id, ControlRequest.CANCEL)
        self.delete_staging(job_id)
        return self.move(
            job_id, JobState.CANCELLED, code="CANCELLED", message="Cancelled", final_path=None
        )

    def pause(self, job_id: str) -> Job:
        """A pause the user asked for. One the app makes itself keeps its reason on the job.

        A problem noted earlier, while waiting to retry or for disk space, is cleared here:
        on a paused job it would read as the reason for the pause.
        """
        return self.move(
            job_id,
            JobState.PAUSED,
            code="PAUSED",
            message="Paused",
            error_code=None,
            error_detail=None,
        )

    def delete_staging(self, job_id: str) -> None:
        """A folder that cannot be deleted is left for the clean-up at a later start."""
        try:
            self._files().delete_staging(job_id)
        except OSError as exc:
            _log.warning("staging of job %s could not be deleted: %s", job_id, exc)
            self._jobs.add_event(
                job_id,
                EventLevel.WARNING,
                "CLEANUP_FAILED",
                f"Temporary files could not be deleted: {exc}",
            )
