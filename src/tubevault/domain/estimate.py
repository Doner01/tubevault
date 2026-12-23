"""Guesses how much disk space a job needs before it starts (section 8.1)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from .formats import PRESETS
from .metadata import FormatInfo, VideoMetadata
from .models import FormatKey

SPACE_FACTOR: Final = 2.1
"""Merging and normalizing each need their input and output on disk at the same time."""

_MB: Final = 1_000_000
_UNKNOWN_BYTES: Final = 1_000 * _MB
_AUDIO_RATE: Final = 0.05
_VIDEO_RATES: Final = ((720, 0.6), (1080, 1.0), (1440, 2.0))
_TOP_RATE: Final = 4.0


def estimate_bytes(key: FormatKey, metadata: VideoMetadata | None, duration_s: float | None) -> int:
    """Use the sizes YouTube lists. If any is missing, multiply the duration by a typical rate."""
    listed = _listed_size(key, metadata.formats or ()) if metadata else None
    if listed is not None:
        return int(listed)
    if duration_s is None:
        return _UNKNOWN_BYTES
    return int(duration_s * _rate(key) * _MB)


def _rate(key: FormatKey) -> float:
    preset = PRESETS[key]
    if preset.is_audio:
        return _AUDIO_RATE
    if preset.max_height is None:
        return _TOP_RATE
    return next((rate for height, rate in _VIDEO_RATES if preset.max_height <= height), _TOP_RATE)


def _listed_size(key: FormatKey, formats: Iterable[FormatInfo]) -> float | None:
    """yt-dlp makes the real choice later, so take the largest file it could pick."""
    preset = PRESETS[key]
    formats = tuple(formats)
    audio = _largest(f for f in formats if not f.has_video and f.has_audio)
    if preset.is_audio:
        return audio
    limit = preset.max_height
    videos = [f for f in formats if f.has_video and (limit is None or (f.height or 0) <= limit)]
    tallest = max((f.height or 0 for f in videos), default=0)
    video = _largest(f for f in videos if f.height == tallest)
    if video is None:
        return None
    if audio is None:
        return video if all(f.has_audio for f in videos if f.height == tallest) else None
    return video + audio


def _largest(formats: Iterable[FormatInfo]) -> float | None:
    """The largest listed size, or None if any size is unknown."""
    sizes = [f.filesize if f.filesize is not None else f.filesize_approx for f in formats]
    known = [size for size in sizes if size is not None]
    return max(known) if known and len(known) == len(sizes) else None
