"""Pure rules for building Sim payloads, run IDs, and retry/poll schedules (section 9)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from .models import ArchiveItem, to_iso
from .settings import SimField

SIM_FIELDS: Final[tuple[SimField, ...]] = (
    "event",
    "video_id",
    "url",
    "title",
    "channel",
    "duration_s",
    "rights_basis",
    "license",
    "description",
    "completed_at",
)
NEVER_SENT_NOTE: Final = "file paths, file contents, logs, rights_evidence"
MAX_DESCRIPTION_CHARS: Final = 4000
MAX_EXECUTE_ATTEMPTS: Final = 5
EXECUTE_BACKOFF_S: Final[tuple[int, ...]] = (10, 30, 60, 120, 300)
NETWORK_RETRY_DELAY_S: Final = 10
MISSING_KEY_DELAY_S: Final = 60
POLL_INITIAL_DELAY_S: Final = 10
POLL_MAX_DELAY_S: Final = 300
POLL_MAX_AGE_S: Final = 3600


def run_id_for(archive_item_id: str) -> str:
    """The idempotency ID for one archive item. Created once and never changed."""
    return f"tubevault-{archive_item_id}"


def mapped_sim_fields(
    input_map: Mapping[SimField, str | None],
) -> list[tuple[SimField, str | None]]:
    """Each allowed field paired with the outgoing key name, or None when omitted."""
    return [(field, input_map.get(field, field)) for field in SIM_FIELDS]


def build_sim_payload(
    item: ArchiveItem,
    description: str | None,
    input_map: Mapping[SimField, str | None],
) -> dict[str, Any]:
    """Build the execute request body. Never includes paths, file data, logs or evidence."""
    duration = (
        int(item.duration_s)
        if item.duration_s is not None and item.duration_s.is_integer()
        else item.duration_s
    )
    raw: dict[SimField, Any] = {
        "event": "archive.completed",
        "video_id": item.video_id,
        "url": item.canonical_url,
        "title": item.title,
        "channel": item.channel,
        "duration_s": duration,
        "rights_basis": item.rights_basis.value,
        "license": item.license_raw,
        "description": description[:MAX_DESCRIPTION_CHARS] if description is not None else None,
        "completed_at": to_iso(item.completed_at),
    }
    outgoing: dict[str, Any] = {}
    for field, target in mapped_sim_fields(input_map):
        if target is not None:
            if target in outgoing:
                raise ValueError(f"input_map sends two fields to {target!r}")
            outgoing[target] = raw[field]
    return {"input": outgoing, "async": True}


def execute_retry_delay_s(attempt: int, retry_after_s: float | None) -> float:
    """Seconds to wait after a 429 or 5xx response. attempt is 1-based."""
    if retry_after_s is not None:
        return max(0.0, retry_after_s)
    index = min(max(0, attempt - 1), len(EXECUTE_BACKOFF_S) - 1)
    return float(EXECUTE_BACKOFF_S[index])


def next_poll_time(
    now: datetime,
    started_at: datetime,
    previous_delay_s: float | None,
    retry_after_s: float | None = None,
) -> tuple[datetime, float] | None:
    """Return (next_at, delay_s), or None once the 1-hour polling window has expired."""
    elapsed = (now - started_at).total_seconds()
    remaining = POLL_MAX_AGE_S - elapsed
    if remaining <= 0:
        return None
    if previous_delay_s is None:
        delay = float(POLL_INITIAL_DELAY_S)
    else:
        delay = min(float(POLL_MAX_DELAY_S), max(float(POLL_INITIAL_DELAY_S), previous_delay_s * 2))
    if retry_after_s is not None:
        delay = max(delay, retry_after_s)
    wait = min(delay, remaining)
    return now + timedelta(seconds=wait), delay
