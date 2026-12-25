"""Small preview pictures, fetched only from YouTube's thumbnail host."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Final

import httpx

from .files import write_atomic

_log = logging.getLogger(__name__)

HOST: Final = "i.ytimg.com"
MAX_BYTES: Final = 2 * 1024 * 1024

Download = Callable[[str], bytes | None]


def download(url: str) -> bytes | None:
    """The body, or None if it can't be had. Redirects are not followed."""
    try:
        with (
            httpx.Client(timeout=15, follow_redirects=False) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code != 200:
                return None
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    return None
            return bytes(body)
    except httpx.HTTPError:
        # A preview is decoration and being offline is normal, so the row keeps its placeholder.
        return None


class ThumbnailCache:
    def __init__(self, folder: Path, fetch: Download = download) -> None:
        self._folder = folder
        self._fetch = fetch

    def get(self, video_id: str) -> Path | None:
        """video_id must already be validated, as every job's is."""
        path = self._folder / f"{video_id}.jpg"
        if path.is_file():
            return path
        body = self._fetch(f"https://{HOST}/vi/{video_id}/mqdefault.jpg")
        if not body or len(body) > MAX_BYTES:
            return None
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            write_atomic(path, body)
        except OSError as exc:
            _log.warning("the preview of %s could not be saved: %s", video_id, exc)
            return None
        return path
