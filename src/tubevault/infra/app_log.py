"""The app's own log file. Everything written to it goes through the redaction filter."""

from __future__ import annotations

import logging
from contextlib import suppress
from pathlib import Path
from typing import Final

from .redact import Redactor

LOG_NAME: Final = "tubevault.log"
MAX_BYTES: Final = 5_000_000


class _RedactingFormatter(logging.Formatter):
    """Redacts the finished text, so tracebacks are covered too."""

    def __init__(self, redact: Redactor) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._redact = redact

    def format(self, record: logging.LogRecord) -> str:
        return self._redact(super().format(record))


def start_app_log(folder: Path, redact: Redactor, max_bytes: int = MAX_BYTES) -> logging.Handler:
    """Send the app's messages to a file instead of the terminal."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / LOG_NAME
    # Only at startup, and on Windows only if no other TubeVault process has the file open.
    with suppress(OSError):
        if path.stat().st_size >= max_bytes:
            path.replace(path.with_name(f"{LOG_NAME}.1"))
    handler = logging.FileHandler(path, encoding="utf-8", errors="replace", delay=True)
    handler.setFormatter(_RedactingFormatter(redact))
    logger = logging.getLogger("tubevault")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(handler)
    return handler
