"""Decides what runs next. Everything it does happens in short, non-blocking ticks."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Final

from tubevault.domain.errors import ErrorCode
from tubevault.domain.estimate import SPACE_FACTOR, estimate_bytes
from tubevault.domain.metadata import VideoMetadata
from tubevault.domain.models import ControlRequest, Job, JobFilter, JobState, Stage
from tubevault.domain.states import InvalidTransition
from tubevault.infra.db import Database, DatabaseError
from tubevault.infra.files import FileStore
from tubevault.infra.repositories import JobRepository

from .active import ActiveJob, Interrupted, Interruption
from .archiver import Archiver
from .events import (
    DiskChanged,
    EventBus,
    HealthChanged,
    QueueChanged,
    QueueStatus,
    Standstill,
)
from .gate import QueueGate
from .health import GB, DiskMeter, DiskStatus, HealthMonitor, problem_code
from .ledger import Ledger
from .live_settings import LiveSettings
from .outbox import OutboxWorker
from .outcomes import USER_ACTIONS, Outcomes
from .pipeline import JobFailed, Pipeline
from .results import Refused
from .runtime import Runtime

_log = logging.getLogger(__name__)

TICK_S: Final = 0.5
WATCH_S: Final = 5
STALL_S: Final = 180
HEALTH_RECHECK_S: Final = 30
SHUTDOWN_S: Final = 40
_QUEUED: Final = JobFilter(states=frozenset({JobState.QUEUED}))
_WAITING: Final = frozenset({JobState.PROBING, JobState.QUEUED, JobState.RETRY_WAIT})
_PAUSABLE: Final = frozenset(
    {JobState.RUNNING, JobState.QUEUED, JobState.RETRY_WAIT, JobState.PAUSED}
)
_UNPAUSABLE: Final = frozenset({Stage.VERIFY, Stage.FINALIZE})


def check_control(job: Job, request: ControlRequest) -> None:
    """Refuse a request that this job's state can't follow. Asking twice is fine."""
    if request is ControlRequest.CANCEL:
        if job.state is JobState.COMPLETED:
            raise Refused("This video is already saved. Remove it from the archive instead.")
    elif job.state not in _PAUSABLE:
        raise Refused("Only a waiting or running download can be paused.")


class Scheduler:
    def __init__(
        self,
        *,
        db: Database,
        jobs: JobRepository,
        ledger: Ledger,
        archiver: Archiver,
        pipeline: Pipeline,
        health: HealthMonitor,
        disk: DiskMeter,
        settings: LiveSettings,
        files: Callable[[], FileStore],
        runtime: Runtime,
        events: EventBus,
        outbox: OutboxWorker | None = None,
    ) -> None:
        self._db = db
        self._jobs = jobs
        self._ledger = ledger
        self._archiver = archiver
        self._pipeline = pipeline
        self._health = health
        self._disk = disk
        self._settings = settings
        self._files = files
        self._runtime = runtime
        self._events = events
        self._outbox = outbox
        self.gate = QueueGate()
        self.outcomes = Outcomes(
            db=db,
            jobs=jobs,
            ledger=ledger,
            gate=self.gate,
            settings=settings,
            runtime=runtime,
            interrupt_all=self._interrupt_all,
        )
        self._lock = threading.RLock()
        self._all_ended = threading.Condition(self._lock)
        self._wake = threading.Event()
        self._active: dict[str, ActiveJob] = {}
        self._estimates: dict[tuple[str, str], int] = {}
        self._closing = False
        self._reserved = False
        self._look = True
        self._no_room: ErrorCode | None = None
        self._checking_health = False
        self._health_checked_at: float | None = None
        self._watched_at: float | None = None
        self._last_download_at: float | None = None
        self._last_status = QueueStatus()
        self._last_disk: DiskStatus | None = None
        self._running_outbox = False

    # The loop

    def run(self) -> None:
        """Tick until close() is called or the queue has to stop."""
        try:
            while not self._closing and not self.gate.is_stopped:
                self.tick()
                self._wake.wait(TICK_S)
                self._wake.clear()
        finally:
            self._db.release_thread()

    def wake(self) -> None:
        self._look = True
        self._wake.set()

    def tick(self) -> None:
        with self._lock:
            if self._closing or self.gate.is_stopped:
                return
            try:
                self._settings.reload(library_in_use=bool(self._active))
                self._apply_control_requests()
                self._watch()
                self._start_work()
                self._trigger_outbox()
                self._publish_status()
            except DatabaseError:
                _log.exception("the database failed")
                self._stop_queue(ErrorCode.DB_ERROR)
            except Exception:  # noqa: BLE001 - stop in a known state instead of half-working
                _log.exception("the scheduler failed")
                self._stop_queue(ErrorCode.UNKNOWN)

    def _publish_status(self) -> None:
        status = self.gate.status
        if status != self._last_status:
            self._last_status = status
            self._events.publish(QueueChanged(status))

    def _stop_queue(self, code: ErrorCode) -> None:
        """Running jobs are stopped. What the database still says is repaired at the next start."""
        self.gate.stop(code)
        self._interrupt_all(Interruption.SHUTDOWN)
        self._publish_status()
        self._wake.set()

    def _interrupt_all(self, reason: Interruption) -> None:
        """Details being read are only stopped by a reason that is about YouTube or closing."""
        for active in self._active.values():
            if not active.is_probe or reason is not Interruption.DISK_LOW:
                active.interrupt(reason)

    # Watching what runs

    def _is_due(self, since: float | None, every_s: float) -> bool:
        return since is None or self._runtime.monotonic() - since >= every_s

    def _watch(self) -> None:
        if not self._is_due(self._watched_at, WATCH_S):
            return
        self._watched_at = self._runtime.monotonic()
        self._look = True
        self._measure_active()
        disk = self._disk.read()
        if disk != self._last_disk:
            self._last_disk = disk
            self._events.publish(DiskChanged(disk))
        if disk.is_critical:
            self.outcomes.pause_everything(ErrorCode.DISK_LOW, Interruption.DISK_LOW)

    def _measure_active(self) -> None:
        for active in self._active.values():
            if active.is_probe:
                continue
            size = self._files().staging_size(active.job_id)
            if size != active.staged_bytes:
                active.staged_bytes = size
                active.touch()
            if active.stage is Stage.DOWNLOAD and active.quiet_for() >= STALL_S:
                active.interrupt(Interruption.STALLED)

    # Starting work

    def _start_work(self) -> None:
        now = self._runtime.now()
        if self.gate.is_blocked:
            self.gate.unblock_after(self._jobs.last_event_id(USER_ACTIONS))
        self.gate.end_wait(now)
        self._check_health()
        if self._reserved or not self.gate.is_open or not self._health.is_known:
            return
        for job in self._jobs.due_retries(now):
            try:
                self._ledger.move(job.id, JobState.QUEUED, code="RETRYING", message="Trying again")
            except InvalidTransition:
                continue  # "Retry now" or another process moved it since the list was read.
            self._look = True
        if self._health.probe_problem() is None:
            self._start_probe()
        if self._look and self._health.download_problem() is None:
            self._start_downloads()

    def _check_health(self) -> None:
        problem = self._health.download_problem() if self._health.is_known else None
        self.gate.held = problem_code(problem) if problem else None
        stale = not self._health.is_known or not self._health.is_current
        overdue = problem is not None and self._is_due(self._health_checked_at, HEALTH_RECHECK_S)
        if stale or overdue:
            self.refresh_health()

    def refresh_health(self) -> None:
        """Check the programs in the background, because a hanging one takes ten seconds."""
        with self._lock:
            if self._checking_health:
                return
            self._checking_health = True
            self._health_checked_at = self._runtime.monotonic()
        self._runtime.start_helper("health", self._refresh_health)

    def _refresh_health(self) -> None:
        try:
            self._events.publish(HealthChanged(self._health.refresh()))
        finally:
            self._checking_health = False
            self.wake()

    def _trigger_outbox(self) -> None:
        """Run Sim deliveries off the scheduler tick so slow HTTP never stalls downloads."""
        if self._outbox is None or self._running_outbox or not self._outbox.has_due():
            return
        self._running_outbox = True
        caller = threading.current_thread()

        def work() -> None:
            try:
                assert self._outbox is not None
                self._outbox.run_once()
            finally:
                if threading.current_thread() is not caller:
                    self._db.release_thread()
                with self._lock:
                    self._running_outbox = False
                    self._all_ended.notify_all()

        self._runtime.start_helper("sim-outbox", work)

    def _start_probe(self) -> None:
        if any(active.is_probe for active in self._active.values()):
            return
        job = self._jobs.next_probe(self._runtime.now())
        if job is not None:
            self._start(ActiveJob(job.id, self._runtime, is_probe=True))

    def _start_downloads(self) -> None:
        self._look = False
        self._no_room = None
        no_room: ErrorCode | None = None
        settings = self._settings()
        if self._running_downloads() >= settings.max_concurrent:
            return
        if not self._is_due(self._last_download_at, settings.job_gap_seconds):
            self._look = True  # Nothing may start yet, so the queue is not read at all.
            return
        disk = self._disk.read()
        for job in self._jobs.list_jobs(_QUEUED):
            if self._running_downloads() >= settings.max_concurrent:
                return
            if not self._is_due(self._last_download_at, settings.job_gap_seconds):
                self._look = True
                return
            needed = self._needed_bytes(job)
            staged = self._files().staging_size(job.id)
            problem = self._room_problem(job, disk, max(0, needed - staged))
            if problem is not None:
                no_room = no_room or problem
                continue
            try:
                self._ledger.move(job.id, JobState.RUNNING, code="STARTED", message="Started")
            except InvalidTransition:
                continue  # Another process changed it since the list was read.
            self._last_download_at = self._runtime.monotonic()
            active = ActiveJob(job.id, self._runtime)
            active.needed_bytes, active.staged_bytes = needed, staged
            self._start(active)
        self._no_room = no_room

    def _needed_bytes(self, job: Job) -> int:
        key = (job.id, job.format_key.value)
        if key not in self._estimates:
            metadata = VideoMetadata.model_validate(job.metadata) if job.metadata else None
            size = estimate_bytes(job.format_key, metadata, job.duration_s)
            self._estimates[key] = int(SPACE_FACTOR * size)
        return self._estimates[key]

    def _running_downloads(self) -> int:
        return sum(not active.is_probe for active in self._active.values())

    def _room_problem(self, job: Job, disk: DiskStatus, needed: int) -> ErrorCode | None:
        """Section 8.1. A job that does not fit stays queued and says why."""
        if disk.free_bytes is None:
            self._explain(job, ErrorCode.PERMISSION, "The library folder can't be read.")
            return ErrorCode.PERMISSION
        needed += disk.reserve_bytes + sum(
            active.remaining_bytes for active in self._active.values()
        )
        if disk.free_bytes >= needed:
            return None
        detail = f"Needs {needed / GB:.1f} GB free. {disk.free_bytes / GB:.1f} GB is free."
        self._explain(job, ErrorCode.DISK_LOW, detail)
        return ErrorCode.DISK_LOW

    def _explain(self, job: Job, code: ErrorCode, detail: str) -> None:
        if (job.error_code, job.error_detail) != (code, detail):
            self._jobs.set_problem(job.id, code, detail)
            self._ledger.announce(job.id)

    # Workers

    def _start(self, active: ActiveJob) -> None:
        self._active[active.job_id] = active
        self._apply_control_requests()  # One may have come between "Started" and this line.
        self._runtime.start_worker(f"job-{active.job_id}", lambda: self._work(active))

    def _work(self, active: ActiveJob) -> None:
        result: VideoMetadata | JobFailed | None = None
        try:
            try:
                if active.is_probe:
                    result = self._pipeline.probe(active)
                else:
                    self._pipeline.run(active)
            except Interrupted:
                pass  # active.reason says why, and may have changed since.
            except JobFailed as exc:
                result = exc
            except DatabaseError:
                raise
            except Exception as exc:  # noqa: BLE001 - a bug must fail one job, not the queue
                _log.exception("job %s failed unexpectedly", active.job_id)
                result = JobFailed(ErrorCode.UNKNOWN, f"{type(exc).__name__}: {exc}")
            self._settle(active, result)
        except Exception as exc:  # noqa: BLE001 - the job's state could not be saved
            _log.exception("the result of job %s could not be saved", active.job_id)
            is_database = isinstance(exc, DatabaseError)
            with self._lock:
                self._stop_queue(ErrorCode.DB_ERROR if is_database else ErrorCode.UNKNOWN)
        finally:
            with self._lock:
                self._active.pop(active.job_id, None)
                self._all_ended.notify_all()
            self._db.release_thread()
            self.wake()

    def _settle(self, active: ActiveJob, result: VideoMetadata | JobFailed | None) -> None:
        """Save what became of a job. Holding the lock means no request can slip in between."""
        with self._lock:
            if not active.is_probe:
                self._last_download_at = self._runtime.monotonic()
            job = self._jobs.get(active.job_id)
            reason = self._asked_by_another_process(job, active) or active.reason
            del self._active[active.job_id]
            if reason is not None:
                self.outcomes.interrupted(job, reason)
            elif isinstance(result, JobFailed):
                self.outcomes.failed(job, result)
                self.refresh_health()
            elif result is not None:
                self.outcomes.probed(job, result)
            else:
                self.gate.reached_youtube()
                self._ledger.announce(job.id)
            self._publish_status()

    # Requests from the user

    @staticmethod
    def _asked_by_another_process(job: Job, active: ActiveJob) -> Interruption | None:
        """A request written since the last tick. The worker ended before it was seen, and
        saving the worker's own result would erase it, so it is followed here (section 4.7)."""
        if job.control_request is ControlRequest.CANCEL:
            return None if job.state is JobState.COMPLETED else Interruption.CANCEL
        if job.control_request is ControlRequest.PAUSE and active.reason is not Interruption.CANCEL:
            pausable = job.state is JobState.RUNNING and active.stage not in _UNPAUSABLE
            return Interruption.PAUSE if pausable else None
        return None

    def _apply_control_requests(self) -> None:
        """Requests written by another process, such as the command line."""
        for job in self._jobs.with_control_request():
            active = self._active.get(job.id)
            if active is not None and active.reason is not None:
                continue
            try:
                if job.control_request is ControlRequest.CANCEL:
                    self.cancel(job.id)
                else:
                    self.pause(job.id)
            except Refused as exc:
                _log.info("request for job %s refused: %s", job.id, exc)
                self._jobs.request_control(job.id, None)
                self._ledger.announce(job.id)

    def cancel(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job.state is JobState.CANCELLED:
                self._jobs.request_control(job_id, None)
                return
            check_control(job, ControlRequest.CANCEL)
            active = self._active.get(job_id)
            if active is None and job.state is not JobState.RUNNING:
                self._ledger.cancel(job_id)
                return
            self._request(job_id, active, ControlRequest.CANCEL)

    def pause(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job.state is JobState.PAUSED:
                self._jobs.request_control(job_id, None)
                return
            check_control(job, ControlRequest.PAUSE)
            active = self._active.get(job_id)
            if active is None and job.state is not JobState.RUNNING:
                self._ledger.pause(job_id)
                return
            if active is not None and active.stage in _UNPAUSABLE:
                raise Refused("The download is almost done and can't be paused now.")
            self._request(job_id, active, ControlRequest.PAUSE)

    def _request(self, job_id: str, active: ActiveJob | None, request: ControlRequest) -> None:
        """Save the intent, then stop the program. Without a worker, recovery finishes it."""
        self._jobs.request_control(job_id, request)
        reason = Interruption.CANCEL if request is ControlRequest.CANCEL else Interruption.PAUSE
        if active is not None and not active.interrupt(reason):
            self._jobs.request_control(job_id, None)
            raise Refused("The video is being saved right now, so it can't be stopped.")
        self._ledger.announce(job_id)

    def rate_limited(self) -> None:
        """A request outside the queue, such as a playlist preview, was answered with a 429."""
        with self._lock:
            self.outcomes.rate_limited()
            self._publish_status()

    @property
    def has_active(self) -> bool:
        with self._lock:
            return bool(self._active)

    def standstill(self) -> Standstill | None:
        """Whether the queue has come to rest, or None while something can still happen."""
        with self._lock:
            status = self.gate.status
            if self.gate.is_stopped:
                return Standstill(status.code)
            if self._active or self._reserved or self._checking_health:
                return None
            if self.gate.is_blocked:
                return Standstill(status.code)
            # Only the states are needed, so the jobs themselves are not loaded.
            waiting = _WAITING & self._jobs.count_by_state().keys()
            if not waiting:
                return Standstill()
            if not self.gate.is_open or not self._health.is_known or not self._health.is_current:
                return None
            if JobState.RETRY_WAIT in waiting:
                return None
            if JobState.PROBING in waiting and self._health.probe_problem() is None:
                return None
            problem = self._health.download_problem()
            if problem is not None:
                return Standstill(problem_code(problem))
            if self._look or self._no_room is None:
                return None
            return Standstill(self._no_room)

    @contextmanager
    def reserved(self) -> Iterator[None]:
        """Keep the queue from starting anything, for example while yt-dlp is replaced."""
        with self._lock:
            if self._active:
                raise Refused("Wait until nothing is running, or pause the queue first.")
            self._reserved = True
        try:
            yield
        finally:
            self._reserved = False
            self.wake()

    def close(self) -> bool:
        """Stop everything and wait. Returns False if a worker did not end in time."""
        with self._all_ended:
            self._closing = True
            if self._outbox is not None:
                self._outbox.close()
            self._interrupt_all(Interruption.SHUTDOWN)
            self._wake.set()
            return self._all_ended.wait_for(
                lambda: not self._active and not self._running_outbox, SHUTDOWN_S
            )
