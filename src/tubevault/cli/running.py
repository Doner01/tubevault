"""run: work through the queue in this terminal."""

from __future__ import annotations

import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from queue import Empty, SimpleQueue
from typing import Annotated, Final

import typer

from tubevault.domain.errors import POLICIES, ErrorCode
from tubevault.domain.models import Job, JobFilter, JobState, Progress
from tubevault.engine.events import (
    Event,
    JobChanged,
    JobProgressed,
    QueueChanged,
    QueueState,
    QueueStatus,
    Standstill,
)

from .exits import CliError, ExitCode, exit_code
from .session import Session
from .text import MIN_ID, label, problem, progress

TICK_S: Final = 0.5
_NEWS: Final = {
    JobState.NEEDS_REVIEW: "Needs a rights review",
    JobState.RUNNING: "Downloading",
    JobState.PAUSED: "Paused",
    JobState.RETRY_WAIT: "Will try again",
    JobState.COMPLETED: "Saved",
    JobState.FAILED: "Failed",
    JobState.CANCELLED: "Cancelled",
}
_REVIEW_HELP: Final = (
    "Videos that need a review are only downloaded if you may keep them.\n"
    'Public domain:  tubevault add URL --public-domain "reason"\n'
    "Your channel:   tubevault channels add ID"
)


def register(app: typer.Typer) -> None:
    app.command()(run)


def run(
    context: typer.Context,
    until_idle: Annotated[
        bool, typer.Option("--until-idle", help="Stop when there is nothing left to do.")
    ] = False,
) -> int:
    """Download what is in the queue. Ctrl+C stops safely, and `run` continues later."""
    session: Session = context.obj
    session.require_terms()
    service = session.service
    display = Display(session)
    service.subscribe(display.events.put)
    if not service.acquire():
        raise CliError("TubeVault is already running the queue.", ExitCode.ERROR)
    if not until_idle:
        session.note("Running the queue. Press Ctrl+C to stop.")
    with _stop_signal() as stop:
        while not stop.is_set():
            service.tick()
            display.update()
            rest = service.standstill()
            stopped = service.queue_status.state is QueueState.STOPPED
            if rest is not None and (until_idle or stopped):
                display.update()
                return _finish(session, display, rest)
            session.wait(TICK_S)
    display.update()  # A video may have been saved since the last look.
    session.note("Stopping. The next `tubevault run` continues from here.")
    session.close()
    return ExitCode.INTERRUPTED


@contextmanager
def _stop_signal() -> Iterator[threading.Event]:
    """Ctrl+C ends the loop calmly. A second one ends the program at once."""
    stop = threading.Event()
    signals = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGBREAK"):
        signals.append(signal.SIGBREAK)
    before = {number: signal.getsignal(number) for number in signals}

    def restore() -> None:
        for number, handler in before.items():
            signal.signal(number, handler)

    def on_signal(_number: int, _frame: object) -> None:
        stop.set()
        restore()

    for number in signals:
        signal.signal(number, on_signal)
    try:
        yield stop
    finally:
        restore()


def _finish(session: Session, display: Display, rest: Standstill) -> int:
    reviews = session.service.list_jobs(JobFilter(states=frozenset({JobState.NEEDS_REVIEW})))
    saved, failed = display.count(JobState.COMPLETED), display.count(JobState.FAILED)
    session.note(f"{saved} saved, {failed} failed, {len(reviews)} need a rights review.")
    if reviews:
        for line in _REVIEW_HELP.splitlines():
            session.note(line)
    code = rest.code or display.paused_by()
    if code is not None:
        session.note(POLICIES[code].message)
        _point_to_doctor(session, code)
    if code in (ErrorCode.DB_ERROR, ErrorCode.UNKNOWN):
        return ExitCode.ERROR
    if code is ErrorCode.PERMISSION:
        return ExitCode.DISK  # The free space of the library folder can't be read.
    if code is not None and exit_code(code) is not ExitCode.ERROR:
        return exit_code(code)
    if failed or code is not None:
        return ExitCode.JOB_FAILED
    return ExitCode.REVIEW if reviews else ExitCode.OK


def _point_to_doctor(session: Session, code: ErrorCode | None) -> None:
    if code is not None and exit_code(code) is ExitCode.DEPENDENCY:
        session.note("See how with: tubevault doctor")


class Display:
    """Workers only add to events. Everything is printed by the main thread."""

    def __init__(self, session: Session) -> None:
        self.events: SimpleQueue[Event] = SimpleQueue()
        self._session = session
        self._jobs: dict[str, Job] = {}
        self._progress: dict[str, Progress] = {}

    def count(self, state: JobState) -> int:
        return sum(job.state is state for job in self._jobs.values())

    def paused_by(self) -> ErrorCode | None:
        """Why jobs were paused, if it was not the user who did it."""
        paused = (job for job in self._jobs.values() if job.state is JobState.PAUSED)
        return next((ErrorCode(job.error_code) for job in paused if job.error_code), None)

    def update(self) -> None:
        while True:
            try:
                event = self.events.get_nowait()
            except Empty:
                break
            if isinstance(event, JobChanged):
                self._job_changed(event.job)
            elif isinstance(event, JobProgressed):
                self._progress[event.job_id] = event.progress
            elif isinstance(event, QueueChanged):
                self._queue_changed(event.status)
        self._session.live(self._live_text())

    def _job_changed(self, job: Job) -> None:
        before = self._jobs.get(job.id)
        self._jobs[job.id] = job
        if job.state is not JobState.RUNNING:
            self._progress.pop(job.id, None)
        if before and (before.state, before.error_code) == (job.state, job.error_code):
            return
        news = _NEWS.get(job.state)
        if job.state is JobState.QUEUED and job.error_code:
            news = "Waiting"
        if news is None:
            return
        self._session.say(f"{job.id[:MIN_ID]}  {news}: {label(job)}")
        reason = job.final_path if job.state is JobState.COMPLETED else problem(job)
        if reason:
            self._session.say(f"{'':<{MIN_ID}}  {reason}")

    def _queue_changed(self, status: QueueStatus) -> None:
        if status.state is QueueState.READY:
            self._session.note("The queue is running again.")
            return
        until = f" Until {status.until.astimezone():%H:%M}." if status.until else ""
        self._session.note(f"{status.message}{until}")
        _point_to_doctor(self._session, status.code)

    def _live_text(self) -> str:
        running = [job for job in self._jobs.values() if job.state is JobState.RUNNING]
        return " | ".join(
            f"{progress(job.stage, self._progress.get(job.id))}: {label(job)}" for job in running
        )
