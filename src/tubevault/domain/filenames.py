"""File names that are safe on Windows, macOS and Linux (section 5.4)."""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Final

MAX_PATH_CHARS: Final = 239
_MAX_NAME_BYTES: Final = 240  # Linux allows 255; the rest is kept for suffixes such as .new.md.
_MIN_TITLE_CHARS: Final = 8
_FORBIDDEN: Final = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f-\x9f]')
# Marks that change the reading direction can disguise a file's real extension.
_DIRECTION: Final = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_RESERVED: Final = re.compile(
    r"(con|prn|aux|nul|conin\$|conout\$|(com|lpt)[0-9\u00b9\u00b2\u00b3])\s*(\..*)?", re.IGNORECASE
)


class PathTooLong(ValueError):
    """The library folder's own path leaves no room for a file name."""


def safe_component(text: str, *, fallback: str, max_chars: int = 80) -> str:
    """Turn untrusted text into one folder name."""
    name = _shorten(_clean(text), max_chars, _MAX_NAME_BYTES) or fallback
    return f"_{name}" if _RESERVED.fullmatch(name) else name


def media_name(
    *,
    title: str,
    video_id: str,
    upload_date: date | None,
    extension: str,
    max_chars: int,
    label: str | None = None,
) -> str:
    """Build '<date> - <title> [<id>] (<label>).<ext>', trimming only the title."""
    head = f"{upload_date.isoformat()} - " if upload_date else ""
    tail = f" [{video_id}]{f' ({label})' if label else ''}.{extension}"
    room = max_chars - len(head) - len(tail)
    if room < _MIN_TITLE_CHARS:
        raise PathTooLong("The library folder's path is too long. Choose a shorter one.")
    byte_room = _MAX_NAME_BYTES - len((head + tail).encode())
    name = f"{head}{_shorten(_clean(title), room, byte_room) or 'Untitled'}{tail}"
    return f"_{name}" if _RESERVED.fullmatch(name) else name


def _clean(text: str) -> str:
    text = text.encode("utf-8", "replace").decode("utf-8")
    text = _DIRECTION.sub("", unicodedata.normalize("NFC", text))
    return _trim(" ".join(_FORBIDDEN.sub("_", text).split()))


def _trim(text: str) -> str:
    return text.strip().rstrip(". ")


def _shorten(text: str, max_units: int, max_bytes: int) -> str:
    """Cut to fit both limits. Windows counts UTF-16 units and Linux counts UTF-8 bytes."""
    while text and (
        len(text.encode("utf-16-le")) // 2 > max_units or len(text.encode()) > max_bytes
    ):
        text = text[:-1]
    return _trim(text)
