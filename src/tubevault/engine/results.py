"""What the service answers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from tubevault.domain.errors import ErrorCode
from tubevault.domain.models import ArchiveItem, Batch, Job


class Refused(Exception):
    """The request can't be done now. The message is safe to show to the user."""

    def __init__(self, message: str, code: ErrorCode | None = None) -> None:
        super().__init__(message)
        self.code = code


class AddStatus(StrEnum):
    CREATED = "created"
    DUPLICATE = "duplicate"
    """An unfinished job already covers it. job is that one."""
    ARCHIVED = "archived"
    """It is already in the library. item says where."""


@dataclass(frozen=True)
class AddResult:
    status: AddStatus
    job: Job | None = None
    item: ArchiveItem | None = None
    playlist_id: str | None = None
    """Set if the link also named a playlist, so the user can be offered all of it."""


@dataclass(frozen=True)
class BatchLine:
    """One link from a batch. Exactly one of result and error is set."""

    url: str
    result: AddResult | None = None
    error: str | None = None


@dataclass(frozen=True)
class BatchResult:
    batch: Batch | None
    """None if no link led to a new job."""
    lines: tuple[BatchLine, ...]

    @property
    def created(self) -> tuple[Job, ...]:
        return tuple(
            line.result.job
            for line in self.lines
            if line.result and line.result.job and line.result.status is AddStatus.CREATED
        )


@dataclass(frozen=True)
class ExportReport:
    items: int
    notes_written: int = 0
    note_problems: tuple[ArchiveItem, ...] = ()
    """Items whose note was left alone. A fresh copy may be beside it."""
