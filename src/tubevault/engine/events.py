"""Typed events for the CLI and GUI. Nothing here knows about Qt."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from tubevault.domain.errors import ErrorCode
from tubevault.domain.models import ArchiveItem, Job, OutboxEntry, Progress

from .health import DiskStatus, SystemHealth

_log = logging.getLogger(__name__)


class QueueState(StrEnum):
    READY = "ready"
    WAITING = "waiting"
    """A shared countdown is running. It ends by itself."""
    HELD = "held"
    """Something is missing, such as ffmpeg. The queue goes on once it is there."""
    BLOCKED = "blocked"
    """Nothing starts until the user adds, resumes or retries a job."""
    STOPPED = "stopped"
    """The database failed. Restart the app."""


@dataclass(frozen=True)
class QueueStatus:
    state: QueueState = QueueState.READY
    code: ErrorCode | None = None
    message: str = ""
    until: datetime | None = None


@dataclass(frozen=True)
class Standstill:
    """Nothing is running and nothing will start by itself.

    The code says what the queue needs from the user. None means there is nothing left to do.
    """

    code: ErrorCode | None = None


@dataclass(frozen=True)
class JobChanged:
    job: Job


@dataclass(frozen=True)
class JobProgressed:
    job_id: str
    progress: Progress


@dataclass(frozen=True)
class QueueChanged:
    status: QueueStatus


@dataclass(frozen=True)
class HealthChanged:
    health: SystemHealth


@dataclass(frozen=True)
class DiskChanged:
    disk: DiskStatus


@dataclass(frozen=True)
class ArchiveChanged:
    item: ArchiveItem


@dataclass(frozen=True)
class OutboxChanged:
    entry: OutboxEntry


Event = (
    JobChanged
    | JobProgressed
    | QueueChanged
    | HealthChanged
    | DiskChanged
    | ArchiveChanged
    | OutboxChanged
)
Listener = Callable[[Event], None]
Unsubscribe = Callable[[], None]


class EventBus:
    """Calls listeners on the thread that published, so they must return quickly."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: list[Listener] = []

    def subscribe(self, listener: Listener) -> Unsubscribe:
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def publish(self, event: Event) -> None:
        with self._lock:
            listeners = tuple(self._listeners)
        for listener in listeners:
            try:
                listener(event)
            except Exception:  # noqa: BLE001 - a display bug must not stop a download
                _log.exception("a listener failed on %s", type(event).__name__)
