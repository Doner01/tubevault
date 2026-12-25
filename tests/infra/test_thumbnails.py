from __future__ import annotations

import logging
from pathlib import Path

import pytest

from tubevault.infra.thumbnails import ThumbnailCache


def test_a_preview_is_fetched_once_and_then_kept(tmp_path: Path) -> None:
    asked: list[str] = []

    def fetch(url: str) -> bytes | None:
        asked.append(url)
        return b"picture"

    cache = ThumbnailCache(tmp_path / "thumbnails", fetch)
    path = cache.get("AAAAAAAAAAA")
    assert path is not None
    assert path.read_bytes() == b"picture"
    assert cache.get("AAAAAAAAAAA") == path
    assert asked == ["https://i.ytimg.com/vi/AAAAAAAAAAA/mqdefault.jpg"]


def test_a_preview_that_cannot_be_saved_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    blocker = tmp_path / "cache"
    blocker.write_text("a file where the folder should be")
    cache = ThumbnailCache(blocker / "thumbnails", lambda _url: b"picture")
    with caplog.at_level(logging.WARNING, logger="tubevault.infra.thumbnails"):
        assert cache.get("AAAAAAAAAAA") is None
    assert "could not be saved" in caplog.text
