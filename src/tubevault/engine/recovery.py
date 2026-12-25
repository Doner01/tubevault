"""Puts everything back in order after a crash (section 8.4). Needs the engine lock."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Final

from tubevault.domain.errors import ErrorCode
from tubevault.domain.models import ControlRequest, Job, JobFilter, JobState, OutboxState
from tubevault.domain.states import FINAL_STATES
from tubevault.infra.files import FileStore, sha256_file
from tubevault.infra.repositories import (
    DuplicateArchiveItem,
    JobRepository,
    OutboxRepository,
)

from . import checkpoint
from .archiver import Archiver
from .gate import QueueGate
from .ledger import Ledger
from .runtime import Runtime

_log = logging.getLogger(__name__)

KEEP_STAGING: Final = timedelta(hours=24)
_OPEN: Final = JobFilter(states=frozenset(JobState) - FINAL_STATES)
_RUNNING: Final = JobFilter(states=frozenset({JobState.RUNNING}))
_PROBING: Final = JobFilter(states=frozenset({JobState.PROBING}))
_LIMITED: Final = JobFilter(states=frozenset({JobState.RETRY_WAIT, JobState.PROBING}))


class Recovery:
    def __init__(
        self,
        *,
        jobs: JobRepository,
        outbox: OutboxRepository,
        ledger: Ledger,
        archiver: Archiver,
        files: Callable[[], FileStore],
        gate: QueueGate,
        runtime: Runtime,
    ) -> None:
        self._jobs = jobs
        self._outbox = outbox
        self._ledger = ledger
        self._archiver = archiver
        self._files = files
        self._gate = gate
        self._runtime = runtime

    def run(self) -> None:
        for job in self._jobs.list_jobs(_PROBING):
            if job.worker_pid is not None:
                self._stop_leftover(job)
                self._jobs.clear_worker(job.id)
        for job in self._jobs.list_jobs(_RUNNING):
            self._stop_leftover(job)
            self._recover(job)
        self._clean_staging()
        for entry in self._outbox.in_state(OutboxState.SENDING):
            self._outbox.update(entry.id, OutboxState.PENDING)
        self._archiver.repair_exports()
        self._restore_wait()

    def _stop_leftover(self, job: Job) -> None:
        """Never by PID alone: the number may belong to another program by now."""
        if job.worker_pid is not None and job.worker_started_at is not None:
            self._runtime.stop_orphan(job.worker_pid, job.worker_started_at)

    def _recover(self, job: Job) -> None:
        if self._finish_commit(job):
            return
        if job.control_request is ControlRequest.CANCEL:
            self._ledger.cancel(job.id)
        elif job.control_request is ControlRequest.PAUSE:
            self._ledger.pause(job.id)
        else:
            self._ledger.move(
                job.id,
                JobState.QUEUED,
                code="RECOVERED",
                message="The app closed unexpectedly. The download continues.",
                crash_recovery=True,
                final_path=None,
            )

    def _finish_commit(self, job: Job) -> bool:
        """If the file reached the library before the crash, only the records are missing.

        The checkpoint was written after the file passed its checks, so an equal hash proves that
        this is the same, verified file.
        """
        if job.final_path is None:
            return False
        files = self._files()
        target = Path(job.final_path)
        try:
            done = checkpoint.load(files.staging(job.id))
            if done is None or done.verified is None or not target.is_file():
                return False
            if not target.resolve().is_relative_to(files.library.resolve()):
                return False
            if sha256_file(target) != done.verified.sha256:
                return False
        except OSError:
            _log.exception("the saved file of job %s could not be checked", job.id)
            return False
        try:
            self._archiver.commit(job, target, done)
        except DuplicateArchiveItem as exc:
            # The archive already has this video in this form, or this path. Nothing is
            # recorded twice and no library file is deleted here: the job is queued again and
            # then ends as a duplicate, which tells the user to open the existing entry.
            _log.warning(
                "job %s was not recorded for %s, which stays where it is: %s", job.id, target, exc
            )
            return False
        self._ledger.announce(job.id)
        return True

    def _clean_staging(self) -> None:
        open_jobs = {job.id for job in self._jobs.list_jobs(_OPEN)}
        try:
            problems = self._files().clean_up(open_jobs, self._runtime.now() - KEEP_STAGING)
        except OSError as exc:
            problems = [str(exc)]
        for problem in problems:
            _log.warning("staging could not be cleaned: %s", problem)

    def _restore_wait(self) -> None:
        """Closing the app must not cut short a wait YouTube asked for."""
        now = self._runtime.now()
        waiting = [
            (job.next_attempt_at, job.attempt)
            for job in self._jobs.list_jobs(_LIMITED)
            if job.error_code == ErrorCode.RATE_LIMITED
            and job.next_attempt_at is not None
            and job.next_attempt_at > now
        ]
        if waiting:
            until = max(when for when, _ in waiting)
            level = max(attempt for _, attempt in waiting)
            self._gate.restore(ErrorCode.RATE_LIMITED, until, level)
