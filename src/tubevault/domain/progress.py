"""Turns per-stream byte counts into one percentage that never moves backward."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .models import Progress


@dataclass
class _Stream:
    downloaded: float = 0
    total: float | None = None
    finished: bool = False


class DownloadProgress:
    """Video and audio download one after another, so the total is summed over both streams."""

    def __init__(self) -> None:
        self._streams: dict[str, _Stream] = {}
        self._percent: float | None = None

    def expect(self, sizes: Mapping[str, float | None]) -> None:
        """Declare the streams about to download. None means the size is unknown."""
        for format_id, size in sizes.items():
            self._streams.setdefault(format_id, _Stream()).total = size

    def update(
        self,
        format_id: str,
        *,
        downloaded: float | None,
        total: float | None,
        finished: bool = False,
        speed_bps: float | None = None,
        eta_s: float | None = None,
    ) -> Progress:
        """Record one report. A total of None keeps the size that is already known, if any."""
        stream = self._streams.setdefault(format_id, _Stream())
        if downloaded is not None:
            stream.downloaded = downloaded
        if total is not None:
            stream.total = total
        if finished:
            stream.finished = True
            stream.total = stream.downloaded

        done = sum(s.downloaded for s in self._streams.values())
        totals = [s.total for s in self._streams.values() if s.total is not None]
        expected = sum(totals) if len(totals) == len(self._streams) else None
        return Progress(
            percent=self._next_percent(done, expected),
            downloaded_bytes=int(done),
            expected_bytes=None if expected is None else int(expected),
            speed_bps=speed_bps,
            eta_s=eta_s,
        )

    def _next_percent(self, done: float, expected: float | None) -> float | None:
        if all(s.finished for s in self._streams.values()):
            self._percent = 100.0
        elif expected:
            # A size can be an underestimate, so 100 is kept for when everything has finished.
            current = min(99.0, 100 * done / expected)
            self._percent = max(current, self._percent or 0)
        else:
            return None
        return self._percent
