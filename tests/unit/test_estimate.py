from __future__ import annotations

import pytest

from tubevault.domain.estimate import estimate_bytes
from tubevault.domain.metadata import VideoMetadata
from tubevault.domain.models import FormatKey

MB = 1_000_000
AUDIO = {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "filesize": 10 * MB}


def video(height: int, size: int | None, **more: object) -> dict[str, object]:
    base = {"format_id": str(height), "height": height, "vcodec": "avc1", "acodec": "none"}
    return base | {"filesize": size} | more


def metadata(*formats: dict[str, object]) -> VideoMetadata:
    return VideoMetadata.model_validate({"id": "AAAAAAAAAAA", "title": "T", "formats": formats})


def test_listed_sizes_are_added_up() -> None:
    found = metadata(video(720, 50 * MB), video(1080, 80 * MB), video(1080, 90 * MB), AUDIO)
    assert estimate_bytes(FormatKey.V1080, found, 100) == 100 * MB
    assert estimate_bytes(FormatKey.V720, found, 100) == 60 * MB
    assert estimate_bytes(FormatKey.BEST, found, 100) == 100 * MB
    assert estimate_bytes(FormatKey.A_MP3, found, 100) == 10 * MB


def test_an_approximate_size_counts() -> None:
    found = metadata(video(1080, None, filesize_approx=70 * MB), AUDIO)
    assert estimate_bytes(FormatKey.V1080, found, 100) == 80 * MB


def test_a_single_file_with_sound_needs_no_extra_audio() -> None:
    assert estimate_bytes(FormatKey.V1080, metadata(video(360, 30 * MB, acodec="mp4a")), 100) == (
        30 * MB
    )


@pytest.mark.parametrize(
    ("key", "rate"),
    [
        (FormatKey.V480, 0.6),
        (FormatKey.V720, 0.6),
        (FormatKey.V1080, 1),
        (FormatKey.V1440, 2),
        (FormatKey.V2160, 4),
        (FormatKey.BEST, 4),
        (FormatKey.A_OPUS, 0.05),
    ],
)
def test_unknown_sizes_are_guessed_from_the_duration(key: FormatKey, rate: float) -> None:
    unknown = metadata(video(480, None), AUDIO | {"filesize": None})
    for found in (None, unknown):
        assert estimate_bytes(key, found, 100) == pytest.approx(100 * rate * MB)


def test_without_any_facts_a_gigabyte_is_assumed() -> None:
    assert estimate_bytes(FormatKey.V1080, None, None) == 1000 * MB
