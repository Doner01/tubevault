from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from tubevault.domain.models import Job, to_iso

TASHKENT = timezone(timedelta(hours=5))


def test_timestamps_become_utc_whole_seconds(make_job: Callable[..., Job]) -> None:
    local = datetime(2026, 12, 22, 16, 40, 0, 987654, tzinfo=TASHKENT)
    assert to_iso(local) == "2026-12-22T11:40:00Z"
    assert to_iso(make_job(created_at=local).created_at) == "2026-12-22T11:40:00Z"


def test_naive_timestamps_are_refused(make_job: Callable[..., Job]) -> None:
    naive = datetime(2026, 12, 22)
    with pytest.raises(ValueError, match="timezone-aware"):
        to_iso(naive)
    with pytest.raises(ValidationError):
        make_job(created_at=naive)


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": "1"},
        {"id": "00000000-0000-1000-8000-000000000001"},
        {"id": "0B8E6C1E-3D0F-4A55-9A43-6F0D0F7C2B11"},
        {"video_id": "AAAAAAAAAAA\n"},
        {"video_id": "too-short"},
        {"surprise": 1},
    ],
)
def test_bad_job_values_are_refused(
    make_job: Callable[..., Job], overrides: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        make_job(**overrides)
