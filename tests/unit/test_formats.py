from __future__ import annotations

import pytest

from tubevault.domain.formats import PRESETS, UnsupportedContainer, format_args, resolve_container
from tubevault.domain.models import Container, FormatKey

MKV = "--merge-output-format mkv --remux-video mkv"
MP4 = (
    "--merge-output-format mp4 --remux-video mp4 "
    "-S vcodec:h264,lang,quality,res,fps,hdr:12,acodec:aac"
)
HEIGHTS = {"v2160": 2160, "v1440": 1440, "v1080": 1080, "v720": 720, "v480": 480}


def test_every_key_has_a_preset() -> None:
    assert set(PRESETS) == set(FormatKey)


@pytest.mark.parametrize(("container", "tail"), [(Container.MKV, MKV), (Container.MP4, MP4)])
@pytest.mark.parametrize(
    ("key", "selector"),
    [
        ("best", "bv*+ba/b"),
        *((k, f"bv*[height<={h}]+ba/b[height<={h}]") for k, h in HEIGHTS.items()),
    ],
)
def test_video_arguments(key: str, selector: str, container: Container, tail: str) -> None:
    assert format_args(FormatKey(key), container) == ["-f", selector, *tail.split()]


@pytest.mark.parametrize(
    ("key", "container", "expected"),
    [
        ("a_m4a", "m4a", "-f ba[ext=m4a]/ba/b -x --audio-format m4a"),
        ("a_opus", "opus", "-f ba[acodec^=opus]/ba/b -x --audio-format opus"),
        ("a_mp3", "mp3", "-f ba/b -x --audio-format mp3 --audio-quality 0"),
    ],
)
def test_audio_arguments(key: str, container: str, expected: str) -> None:
    assert format_args(FormatKey(key), Container(container)) == expected.split()


def test_default_containers() -> None:
    assert resolve_container(FormatKey.V720, None) is Container.MKV
    assert resolve_container(FormatKey.V720, None, Container.MP4) is Container.MP4
    assert resolve_container(FormatKey.A_MP3, None, Container.MP4) is Container.MP3


@pytest.mark.parametrize(
    ("key", "container"),
    [(FormatKey.V1080, Container.MP3), (FormatKey.A_MP3, Container.MKV)],
)
def test_a_mismatch_is_an_error_not_a_swap(key: FormatKey, container: Container) -> None:
    with pytest.raises(UnsupportedContainer):
        format_args(key, container)
