"""Strict YouTube URL parsing. Only URLs rebuilt here are ever passed to yt-dlp."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final
from urllib.parse import parse_qs, urlsplit

_WATCH_HOSTS: Final = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})
_SHORT_HOST: Final = "youtu.be"
_VIDEO_ID: Final = re.compile(r"[A-Za-z0-9_-]{11}")
_PLAYLIST_ID: Final = re.compile(r"[A-Za-z0-9_-]{2,128}")
_UNSAFE: Final = re.compile(r"[\x00-\x20\x7f\\]")
_MAX_LENGTH: Final = 2048


class UrlKind(StrEnum):
    VIDEO = "video"
    PLAYLIST = "playlist"


class InvalidUrl(ValueError):
    """The message is safe to show to the user."""


@dataclass(frozen=True)
class ParsedUrl:
    """For a video, playlist_id is set when the link also names a playlist."""

    kind: UrlKind
    canonical_url: str
    video_id: str | None = None
    playlist_id: str | None = None


def video_url(video_id: str) -> str:
    if not _VIDEO_ID.fullmatch(video_id):
        raise InvalidUrl("That is not a valid YouTube video ID.")
    return f"https://www.youtube.com/watch?v={video_id}"


def playlist_url(playlist_id: str) -> str:
    if not _PLAYLIST_ID.fullmatch(playlist_id):
        raise InvalidUrl("That is not a valid YouTube playlist ID.")
    return f"https://www.youtube.com/playlist?list={playlist_id}"


def parse_url(text: str) -> ParsedUrl:
    """Parse a watch, shorts, youtu.be or playlist link, or raise InvalidUrl."""
    url = text.strip()
    if not url:
        raise InvalidUrl("Paste a YouTube link.")
    if len(url) > _MAX_LENGTH or _UNSAFE.search(url):
        raise InvalidUrl("That link contains characters that are not allowed.")
    try:
        parts = urlsplit(url)
        query = parse_qs(parts.query, keep_blank_values=True, max_num_fields=50)
    except ValueError as exc:
        raise InvalidUrl("That link could not be read.") from exc

    if parts.scheme != "https":
        raise InvalidUrl("The link must start with https://.")
    # Comparing the whole netloc also rejects ports, user names and trailing dots.
    host = parts.netloc.lower()
    if host != _SHORT_HOST and host not in _WATCH_HOSTS:
        raise InvalidUrl("Only youtube.com and youtu.be links are supported.")

    segments = parts.path.strip("/").split("/")
    if host == _SHORT_HOST:
        if len(segments) != 1 or not segments[0]:
            raise InvalidUrl("That link does not point to a video.")
        return _video(segments[0], query)
    if segments == ["watch"]:
        return _video(_single(query, "v"), query)
    if len(segments) == 2 and segments[0] == "shorts":
        return _video(segments[1], query)
    if segments == ["playlist"]:
        playlist_id = _single(query, "list")
        return ParsedUrl(UrlKind.PLAYLIST, playlist_url(playlist_id), playlist_id=playlist_id)
    raise InvalidUrl("Only video, Shorts and playlist links are supported.")


def _single(query: dict[str, list[str]], key: str) -> str:
    values = query.get(key, [])
    if len(values) != 1:
        raise InvalidUrl("That link does not name exactly one video or playlist.")
    return values[0]


def _video(video_id: str, query: dict[str, list[str]]) -> ParsedUrl:
    lists = query.get("list", [])
    playlist_id = lists[0] if len(lists) == 1 and _PLAYLIST_ID.fullmatch(lists[0]) else None
    return ParsedUrl(UrlKind.VIDEO, video_url(video_id), video_id, playlist_id)
