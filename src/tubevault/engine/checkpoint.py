"""What a job has finished so far, kept in its staging folder (sections 5.1 and 8.4).

It lets a paused or crashed job skip work that is already done, and stops audio from being
normalized twice.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, ValidationError

from tubevault.domain.models import Loudness
from tubevault.infra.files import write_atomic

_log = logging.getLogger(__name__)
_NAME: Final = "checkpoint.json"


class VerifiedFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    size_bytes: int
    sha256: str
    duration_s: float | None = None
    height: int | None = None
    vcodec: str | None = None
    acodec: str | None = None


class Checkpoint(BaseModel):
    """loudness is set once normalization is done or skipped, and verified once checked."""

    model_config = ConfigDict(frozen=True)

    file: str
    loudness: Loudness | None = None
    verified: VerifiedFile | None = None


def save(staging: Path, checkpoint: Checkpoint) -> Checkpoint:
    write_atomic(staging / _NAME, checkpoint.model_dump_json().encode())
    return checkpoint


def load(staging: Path) -> Checkpoint | None:
    """Return None if there is none, or it cannot be trusted."""
    try:
        return Checkpoint.model_validate_json((staging / _NAME).read_bytes())
    except (FileNotFoundError, NotADirectoryError):
        return None  # Nothing was finished yet, which is how every job starts.
    except ValidationError as exc:
        # A damaged file proves nothing, so the job does its steps again instead of failing.
        _log.warning("the checkpoint in %s is damaged and was ignored: %s", staging, exc)
        return None
