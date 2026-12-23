"""A job that a worker is running right now, and how to interrupt it."""

from __future__ import annotations

import logging
import threading
from enum import IntEnum

from tubevault.domain.models import Stage
from tubevault.infra.process import RunningProcess

from .runtime import Runtime

_log = logging.getLogger(__name__)


class Interruption(IntEnum):
    """Why a job was stopped. The user's wish wins over every other reason."""

    CANCEL = 1
    PAUSE = 2
    SHUTDOWN = 3
    DISK_LOW = 4
    RATE_LIMITED = 5
    STALLED = 6


class Interrupted(Exception):
    def __init__(self, reason: Interruption) -> None:
        super().__init__(reason.name)
        self.reason = reason


class ActiveJob:
    def __init__(self, job_id: str, runtime: Runtime, *, is_probe: bool = False) -> None:
        self.job_id = job_id
        self.is_probe = is_probe
        self.stage: Stage | None = None
        self.needed_bytes = 0
        self.staged_bytes = 0
        self._runtime = runtime
        self._lock = threading.Lock()
        self._reason: Interruption | None = None
        self._process: RunningProcess | None = None
        self._saving = False
        self._last_sign_of_life = runtime.monotonic()

    @property
    def reason(self) -> Interruption | None:
        with self._lock:
            return self._reason

    @property
    def remaining_bytes(self) -> int:
        """Disk space this job will still use."""
        return max(0, self.needed_bytes - self.staged_bytes)

    def touch(self) -> None:
        self._last_sign_of_life = self._runtime.monotonic()

    def quiet_for(self) -> float:
        return self._runtime.monotonic() - self._last_sign_of_life

    def interrupt(self, reason: Interruption) -> bool:
        """Ask the job to stop. Returns False once it is being saved to the library."""
        with self._lock:
            if self._saving:
                return False
            if self._reason is None or reason < self._reason:
                self._reason = reason
            process = self._process
        if process is not None:
            self._runtime.start_helper(f"stop-{self.job_id}", lambda: self._stop(process))
        return True

    def _stop(self, process: RunningProcess) -> None:
        try:
            process.stop()
        except TimeoutError:
            _log.exception("a program of job %s could not be stopped", self.job_id)

    def attach(self, process: RunningProcess) -> None:
        """Remember the running program, or stop it at once if an interruption came first."""
        self.touch()
        with self._lock:
            self._process = process
            stop_now = self._reason is not None
        if stop_now:
            self._stop(process)

    def check(self) -> None:
        """Raise Interrupted if the job should stop."""
        with self._lock:
            if self._reason is not None:
                raise Interrupted(self._reason)

    def begin_saving(self) -> None:
        """From here on the job can only finish, so it is either fully archived or not at all."""
        with self._lock:
            if self._reason is not None:
                raise Interrupted(self._reason)
            self._saving = True
