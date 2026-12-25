"""Plain QObjects fed by the engine. Widgets only show what these say."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage

from tubevault.domain.models import ArchiveQuery, Job, JobFilter, JobState, Progress
from tubevault.domain.urls import InvalidUrl, UrlKind, parse_url
from tubevault.engine.events import (
    ArchiveChanged,
    DiskChanged,
    Event,
    HealthChanged,
    JobChanged,
    JobProgressed,
    QueueChanged,
    QueueStatus,
)
from tubevault.engine.service import DiskStatus, Service, SystemHealth

from .i18n import tr
from .tasks import Tasks

REPAINT_MS = 250
REFRESH_MS = 2000
LINGER_MS = 3000
THUMBNAIL_SIZE = QSize(288, 162)
"""Twice the size a card shows, so a full-size picture is not kept for every job."""
_OPEN = frozenset(JobState) - {JobState.COMPLETED, JobState.CANCELLED}


class QueueVM(QObject):
    reset = Signal()
    """Cards were added, removed or reordered."""
    changed = Signal(str)
    completed = Signal(object)
    status_changed = Signal()

    def __init__(self, service: Service, tasks: Tasks) -> None:
        super().__init__()
        self._service, self._tasks = service, tasks
        self.jobs: dict[str, Job] = {}
        self.order: list[str] = []
        self.progress: dict[str, Progress] = {}
        self.pending: dict[str, tuple[str, JobState]] = {}
        self.status: QueueStatus = service.queue_status
        self.loading = True
        self.failed_to_load = ""
        self.thumbnails: dict[str, QImage | None] = {}
        self._dirty: set[str] = set()
        self._newer: set[str] = set()
        self._refreshing = False
        self._paint = QTimer(self, interval=REPAINT_MS, timeout=self.flush)
        self._paint.start()
        self._poll = QTimer(self, interval=REFRESH_MS, timeout=self.refresh)
        self._poll.start()

    @property
    def open_count(self) -> int:
        return sum(job.state in _OPEN for job in self.jobs.values())

    def counts(self) -> tuple[int, int]:
        """(running, waiting)"""
        states = [job.state for job in self.jobs.values()]
        waiting = states.count(JobState.QUEUED) + states.count(JobState.RETRY_WAIT)
        return states.count(JobState.RUNNING), waiting

    def refresh(self) -> None:
        """Also picks up what another process, such as the command line, has done."""
        if self._refreshing:
            return
        self._refreshing = True
        self._newer.clear()
        flt = JobFilter(states=_OPEN)
        self._tasks.run(lambda: self._service.list_jobs(flt), self.load, self._load_failed)

    def _load_failed(self, exc: Exception) -> None:
        self._refreshing = False
        self.loading = False
        self.failed_to_load = tr("The queue could not be read: {}").format(exc)
        self.reset.emit()

    def load(self, jobs: list[Job]) -> None:
        self._refreshing = False
        first, self.loading, self.failed_to_load = self.loading, False, ""
        # Events that arrived while the list was being read are newer than the list.
        fresh = {j.id: self.jobs[j.id] if j.id in self._newer and j.id in self.jobs else j
                 for j in jobs}  # fmt: skip
        for job_id, job in self.jobs.items():
            if job_id not in fresh and (job.state is JobState.COMPLETED or job_id in self._newer):
                fresh[job_id] = job
        order = sorted(fresh, key=lambda job_id: fresh[job_id].queue_pos)
        changed = [j for j, job in fresh.items() if self.jobs.get(j) != job]
        old_order, self.jobs, self.order = self.order, fresh, order
        for job_id in self.thumbnails.keys() - fresh.keys():
            del self.thumbnails[job_id]
        for job_id in changed:
            self._settle(job_id)
        if first or order != old_order:
            self.reset.emit()
        else:
            for job_id in changed:
                self.changed.emit(job_id)
        self.status_changed.emit()

    def apply(self, event: Event) -> None:
        if isinstance(event, JobChanged):
            self._update(event.job)
        elif isinstance(event, JobProgressed):
            self.progress[event.job_id] = event.progress
            self._dirty.add(event.job_id)
        elif isinstance(event, QueueChanged):
            self.status = event.status
            self.status_changed.emit()

    def _update(self, job: Job) -> None:
        known = job.id in self.jobs
        self._newer.add(job.id)
        if job.state is JobState.CANCELLED:
            self._remove(job.id)
            return
        self.jobs[job.id] = job
        if job.state is not JobState.RUNNING or job.stage is None:
            self.progress.pop(job.id, None)
        self._settle(job.id)
        if not known:
            self.order.append(job.id)
            self.order.sort(key=lambda job_id: self.jobs[job_id].queue_pos)
            self.reset.emit()
        else:
            self.changed.emit(job.id)
        if job.state is JobState.COMPLETED:
            self.completed.emit(job)
            QTimer.singleShot(LINGER_MS, self, lambda: self._remove(job.id))
        self.status_changed.emit()

    def _settle(self, job_id: str) -> None:
        """A button stays disabled until the engine reports a different state."""
        if job_id in self.pending and self.jobs[job_id].state is not self.pending[job_id][1]:
            del self.pending[job_id]

    def _remove(self, job_id: str) -> None:
        if self.jobs.pop(job_id, None) is None:
            return
        self.order.remove(job_id)
        self.pending.pop(job_id, None)
        self.progress.pop(job_id, None)
        self.thumbnails.pop(job_id, None)
        self.reset.emit()
        self.status_changed.emit()

    def flush(self) -> None:
        dirty, self._dirty = self._dirty, set()
        for job_id in dirty & self.jobs.keys():
            self.changed.emit(job_id)

    def progress_of(self, job_id: str) -> Progress | None:
        return self.progress.get(job_id) or self.jobs[job_id].progress

    # Requests

    def toggle_pause(self, job_id: str) -> None:
        job = self.jobs[job_id]
        if job.state is JobState.PAUSED:
            self._request(job, tr("Resuming..."), lambda: self._service.resume(job_id))
        else:
            self._request(job, tr("Pausing..."), lambda: self._service.pause(job_id))

    def cancel(self, job_id: str) -> None:
        job = self.jobs[job_id]
        self._request(job, tr("Cancelling..."), lambda: self._service.cancel(job_id))

    def _request(self, job: Job, label: str, work: object) -> None:
        assert callable(work)
        self.pending[job.id] = (label, job.state)
        self.changed.emit(job.id)

        def failed(exc: Exception) -> None:
            self.pending.pop(job.id, None)
            if job.id in self.jobs:
                self.changed.emit(job.id)
            self._tasks.report(exc)

        self._tasks.run(work, lambda _: self.refresh(), failed)

    def move(self, job_id: str, before_id: str | None) -> None:
        self._tasks.run(
            lambda: self._service.move_job(job_id, before_id), lambda _: self.refresh()
        )

    def thumbnail(self, job_id: str) -> QImage | None:
        """None until it has been loaded in the background."""
        if job_id not in self.thumbnails:
            self.thumbnails[job_id] = None

            def work() -> QImage | None:
                path: Path | None = self._service.thumbnail(job_id)
                if path is None:
                    return None
                return QImage(str(path)).scaled(
                    THUMBNAIL_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )

            def done(image: QImage | None) -> None:
                if job_id in self.jobs:
                    self.thumbnails[job_id] = image
                    self.changed.emit(job_id)

            self._tasks.run(work, done, lambda _: None)
        return self.thumbnails[job_id]

    def close(self) -> None:
        self._paint.stop()
        self._poll.stop()


class HealthVM(QObject):
    changed = Signal()

    def __init__(self, service: Service, tasks: Tasks) -> None:
        super().__init__()
        self._service, self._tasks = service, tasks
        self.health: SystemHealth | None = None
        self.disk: DiskStatus | None = None
        self.updating = False
        self._asking_disk = False
        self._timer = QTimer(self, interval=5000, timeout=self.refresh_disk)
        self._timer.start()

    @property
    def has_problem(self) -> bool:
        return self.health is not None and self.health.has_problem

    @property
    def ytdlp_ok(self) -> bool:
        return self.health is not None and self.health.ytdlp.usable

    def check(self) -> None:
        self._tasks.run(self._service.check_health, self.set_health)

    def refresh_disk(self) -> None:
        if self._asking_disk:
            return  # a slow disk must not fill the pool with the same question
        self._asking_disk = True

        def done(status: DiskStatus) -> None:
            self._asking_disk = False
            self.set_disk(status)

        def failed(exc: Exception) -> None:
            self._asking_disk = False
            self._tasks.report(exc)

        self._tasks.run(self._service.disk_status, done, failed)

    def update_ytdlp(self) -> None:
        """One update at a time, however often it is asked for."""
        if self.updating:
            return
        self.updating = True
        self.changed.emit()

        def finished(problem: Exception | None = None) -> None:
            self.updating = False
            self.changed.emit()
            if problem is None:
                self.check()
            else:
                self._tasks.report(problem)

        self._tasks.run(self._service.update_ytdlp, lambda _: finished(), finished)

    def set_health(self, health: SystemHealth) -> None:
        self.health, self.disk = health, health.disk
        self.changed.emit()

    def set_disk(self, disk: DiskStatus) -> None:
        self.disk = disk
        self.changed.emit()

    def apply(self, event: Event) -> None:
        if isinstance(event, HealthChanged):
            self.set_health(event.health)
        elif isinstance(event, DiskChanged):
            self.set_disk(event.disk)

    def close(self) -> None:
        self._timer.stop()


class LibraryVM(QObject):
    """Totals for the sidebar, shared by the archive and vault pages."""

    changed = Signal()

    def __init__(self, service: Service, tasks: Tasks) -> None:
        super().__init__()
        self._service, self._tasks = service, tasks
        self.total = 0
        self.error_count = 0

    def refresh(self) -> None:
        def work() -> tuple[int, int]:
            return self._service.count_archive(ArchiveQuery()), self._service.note_problems()

        self._tasks.run(work, self._set)

    def _set(self, totals: tuple[int, int]) -> None:
        self.total, self.error_count = totals
        self.changed.emit()

    def apply(self, event: Event) -> None:
        if isinstance(event, ArchiveChanged):
            self.refresh()


class AddBarVM(QObject):
    """Checks the link locally on every edit and says why Add is off."""

    changed = Signal()

    def __init__(self, service: Service, health: HealthVM) -> None:
        super().__init__()
        self._service, self._health = service, health
        self.url = ""
        self.url_state = "empty"
        self.url_reason = ""
        health.changed.connect(self.changed)

    def set_url(self, text: str) -> None:
        self.url, self.url_reason = text.strip(), ""
        if not self.url:
            self.url_state = "empty"
        else:
            try:
                parsed = parse_url(self.url)
            except InvalidUrl as exc:
                self.url_state, self.url_reason = "invalid", str(exc)
            else:
                playlist = parsed.kind is UrlKind.PLAYLIST
                self.url_state = "valid playlist" if playlist else "valid video"
        self.changed.emit()

    @property
    def terms_accepted(self) -> bool:
        return self._service.settings.tos_acknowledged_at is not None

    @property
    def ytdlp_ok(self) -> bool:
        return self._health.ytdlp_ok

    @property
    def blocked_reason(self) -> str:
        """Empty if Add can be pressed."""
        if not self.terms_accepted:
            return tr("Read and accept the notice about YouTube's terms first.")
        if self._health.health is None:
            return tr("Still checking yt-dlp.")
        if not self._health.ytdlp_ok:
            return tr("yt-dlp is missing or broken. See Settings & Engines.")
        if self.url_state == "empty":
            return tr("Enter a YouTube link.")
        return self.url_reason if self.url_state == "invalid" else ""
