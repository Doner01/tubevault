"""Everything the engine takes from the outside world, so tests can replace it."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from tubevault.infra.files import free_bytes
from tubevault.infra.process import process_started_at, stop_orphan

StartThread = Callable[[str, Callable[[], None]], None]


def _start_thread(name: str, work: Callable[[], None]) -> None:
    threading.Thread(target=work, name=name, daemon=True).start()


@dataclass(frozen=True)
class Runtime:
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    free_bytes: Callable[[Path], int] = free_bytes
    new_id: Callable[[], str] = lambda: str(uuid.uuid4())
    process_started_at: Callable[[int], float | None] = process_started_at
    stop_orphan: Callable[[int, float], bool] = stop_orphan
    start_worker: StartThread = _start_thread
    """Runs a job."""
    start_helper: StartThread = _start_thread
    """Runs a short task, such as waiting for a process to stop."""
