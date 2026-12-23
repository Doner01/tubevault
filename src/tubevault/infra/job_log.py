"""The per-job log: the command that ran and everything it printed, with secrets removed."""

from __future__ import annotations

import os
import shlex
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from types import TracebackType
from typing import Final, Self

from .redact import Redactor

MAX_LOG_BYTES: Final = 5_000_000


class LogFollower:
    """Reads a log, then what was added to it since, also when a new file was started."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._old = path.with_name(path.name + ".1")
        self._file_id: int | None = None
        self._position = 0
        self._rest = b""

    def read(self) -> list[str]:
        """The new complete lines. The first call returns everything there is."""
        try:
            with self._path.open("rb") as handle:
                file_id = os.fstat(handle.fileno()).st_ino
                if file_id != self._file_id:
                    self._rest += self._read_old()
                    self._file_id, self._position = file_id, 0
                handle.seek(self._position)
                added = handle.read()
        except FileNotFoundError:
            return []
        self._position += len(added)
        *lines, self._rest = (self._rest + added).split(b"\n")
        return [line.removesuffix(b"\r").decode("utf-8", "replace") for line in lines]

    def _read_old(self) -> bytes:
        """What the file that was just put aside had left to read."""
        try:
            with self._old.open("rb") as handle:
                handle.seek(self._position)
                return handle.read()
        except FileNotFoundError:
            return b""


class JobLog:
    """Appends to one file. At the size limit the file becomes <name>.1 and a new one starts."""

    def __init__(self, path: Path, redact: Redactor, max_bytes: int = MAX_LOG_BYTES) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._redact = redact
        self._max_bytes = max_bytes
        self._file = path.open("ab")

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()

    def command(self, argv: Sequence[str]) -> None:
        self.write(f"$ {shlex.join(argv)}")

    def write(self, text: str) -> None:
        self._file.write(self._redact(text).encode("utf-8", "replace") + b"\n")
        self._file.flush()
        if self._file.tell() >= self._max_bytes:
            self._file.close()
            # Windows refuses while someone reads the log. The next line tries again.
            with suppress(OSError):
                self._path.replace(self._path.with_name(self._path.name + ".1"))
            self._file = self._path.open("ab")

    def close(self) -> None:
        self._file.close()
