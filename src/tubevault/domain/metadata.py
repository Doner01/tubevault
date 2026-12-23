"""What yt-dlp reports about a video or playlist, reduced to the fields TubeVault uses."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Final

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from .models import VideoId

_LIVE_STATUSES: Final = frozenset({"is_live", "is_upcoming", "post_live"})


def _parse_date(value: object) -> object:
    """yt-dlp writes YYYYMMDD. A date it cannot give properly is treated as unknown."""
    if not isinstance(value, str):
        return value
    for pattern in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    return None


Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Bytes = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class _Reported(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class Chapter(_Reported):
    start_time: Seconds
    title: str | None = None


class FormatInfo(_Reported):
    format_id: str
    ext: str | None = None
    height: int | None = None
    vcodec: str | None = None
    acodec: str | None = None
    filesize: Bytes | None = None
    filesize_approx: Bytes | None = None

    @property
    def has_video(self) -> bool:
        return self.height is not None and self.vcodec != "none"

    @property
    def has_audio(self) -> bool:
        return self.acodec is not None and self.acodec != "none"


class VideoMetadata(_Reported):
    id: VideoId
    title: str
    channel: str | None = None
    channel_id: str | None = None
    duration: Seconds | None = None
    upload_date: Annotated[date | None, BeforeValidator(_parse_date)] = None
    license: str | None = None
    live_status: str | None = None
    thumbnail: str | None = None
    description: str | None = None
    chapters: tuple[Chapter, ...] | None = None
    formats: tuple[FormatInfo, ...] | None = None

    @property
    def is_live(self) -> bool:
        """True for a stream that is running, planned or still being processed."""
        return self.live_status in _LIVE_STATUSES

    @property
    def available_heights(self) -> tuple[int, ...]:
        """Video heights on offer, tallest first."""
        heights = {f.height for f in self.formats or () if f.has_video and f.height}
        return tuple(sorted(heights, reverse=True))

    @property
    def has_audio(self) -> bool | None:
        """Whether YouTube offers any sound, or None if the format list does not say."""
        known = [f.has_audio for f in self.formats or () if f.acodec is not None]
        return any(known) if known else None


class PlaylistEntry(_Reported):
    id: VideoId
    title: str | None = None
    channel: str | None = None
    duration: Seconds | None = None


class PlaylistPreview(_Reported):
    """skipped counts entries that no longer point to a usable video."""

    id: str
    title: str | None = None
    entries: tuple[PlaylistEntry, ...] = ()
    skipped: int = 0
