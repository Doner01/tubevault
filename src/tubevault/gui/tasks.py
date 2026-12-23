"""Keeps slow work off the UI thread and brings engine events onto it."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal, Slot

from tubevault.engine.events import Event
from tubevault.engine.results import Refused
from tubevault.engine.service import Service

from .i18n import tr

_log = logging.getLogger(__name__)

Done = Callable[[Any], None]


class Tasks(QObject):
    """run() does work on a pool and calls ok or failed back on the UI thread."""

    error = Signal(str)
    _done = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._pool = ThreadPoolExecutor(4, thread_name_prefix="gui")
        self._done.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def run(self, work: Callable[[], Any], ok: Done | None = None,
            failed: Done | None = None) -> None:  # fmt: skip
        def job() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - shown to the user on the UI thread
                if not isinstance(exc, Refused):
                    _log.exception("a task failed")
                self._done.emit((failed or self.report, exc))
            else:
                if ok is not None:
                    self._done.emit((ok, result))

        self._pool.submit(job)

    def report(self, exc: Exception) -> None:
        if isinstance(exc, Refused):
            self.error.emit(str(exc))
        else:
            self.error.emit(tr("Something went wrong: {}. See the log.").format(exc))

    @Slot(object)
    def _deliver(self, pair: tuple[Done, Any]) -> None:
        function, value = pair
        function(value)

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)


class EngineBridge(QObject):
    """Events are published on engine threads; this re-emits them on the UI thread."""

    received = Signal(object)
    _incoming = Signal(object)

    def __init__(self, service: Service) -> None:
        super().__init__()
        self._incoming.connect(self._forward, Qt.ConnectionType.QueuedConnection)
        self._unsubscribe = service.subscribe(self._publish)

    def _publish(self, event: Event) -> None:
        self._incoming.emit(event)

    @Slot(object)
    def _forward(self, event: Event) -> None:
        self.received.emit(event)

    def close(self) -> None:
        self._unsubscribe()
