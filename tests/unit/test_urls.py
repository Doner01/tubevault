from __future__ import annotations

import pytest

from tubevault.domain.urls import InvalidUrl, UrlKind, parse_url, playlist_url, video_url

ID = "dQw4w9WgXc_"
CANONICAL = f"https://www.youtube.com/watch?v={ID}"


@pytest.mark.parametrize(
    "url",
    [
        f"https://youtube.com/watch?v={ID}",
        f"https://www.youtube.com/watch?v={ID}&t=42s&feature=share",
        f"https://m.youtube.com/watch?v={ID}",
        f"https://WWW.YouTube.com/watch?v={ID}#comments",
        f"https://www.youtube.com/shorts/{ID}",
        f"https://www.youtube.com/shorts/{ID}/?si=abc",
        f"https://youtu.be/{ID}?si=abc",
        f"  https://youtu.be/{ID}\n",
    ],
)
def test_video_links_become_one_canonical_url(url: str) -> None:
    parsed = parse_url(url)
    assert (parsed.kind, parsed.video_id) == (UrlKind.VIDEO, ID)
    assert parsed.canonical_url == CANONICAL
    assert parsed.playlist_id is None


def test_playlist_link() -> None:
    parsed = parse_url("https://www.youtube.com/playlist?list=PL123_abc-9&si=x")
    assert parsed.kind is UrlKind.PLAYLIST
    assert parsed.canonical_url == "https://www.youtube.com/playlist?list=PL123_abc-9"
    assert parsed.video_id is None


def test_watch_link_with_a_playlist_is_one_video_that_offers_the_playlist() -> None:
    parsed = parse_url(f"https://www.youtube.com/watch?v={ID}&list=PL123&index=2")
    assert (parsed.kind, parsed.canonical_url) == (UrlKind.VIDEO, CANONICAL)
    assert parsed.playlist_id == "PL123"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "not a link",
        ID,
        f"http://www.youtube.com/watch?v={ID}",
        f"https://youtube.com.evil.example/watch?v={ID}",
        f"https://evilyoutube.com/watch?v={ID}",
        f"https://music.youtube.com/watch?v={ID}",
        f"https://youtube.com@evil.example/watch?v={ID}",
        f"https://user:pw@youtube.com/watch?v={ID}",
        f"https://youtube.com:8443/watch?v={ID}",
        f"https://youtube.com./watch?v={ID}",
        f"https://evil.example\\@youtube.com/watch?v={ID}",
        f"https://evil.example/?u=https://youtube.com/watch?v={ID}",
        f"https://\uff59outube.com/watch?v={ID}",
        f"https://www.youtube.com/wat\nch?v={ID}",
        "https://[bad/watch?v=x",
        "https://www.youtube.com/watch",
        "https://www.youtube.com/watch?v=short",
        f"https://www.youtube.com/watch?v={ID}x",
        f"https://www.youtube.com/watch?v={ID}%0A",
        f"https://www.youtube.com/watch?v={ID}&v=BBBBBBBBBBB",
        "https://www.youtube.com/playlist",
        "https://www.youtube.com/playlist?list=PL%20--exec",
        "https://www.youtube.com/@channel",
        f"https://www.youtube.com/live/{ID}",
        "https://youtu.be/",
        f"https://youtu.be/{ID}/extra",
        "https://www.youtube.com/watch?v=" + "a" * 3000,
        "https://www.youtube.com/watch?" + "&".join("a=1" for _ in range(60)),
    ],
)
def test_everything_else_is_rejected_with_a_reason(url: str) -> None:
    with pytest.raises(InvalidUrl) as caught:
        parse_url(url)
    assert str(caught.value)


def test_builders_check_their_input() -> None:
    with pytest.raises(InvalidUrl):
        video_url("--exec=rm -rf")
    with pytest.raises(InvalidUrl):
        playlist_url("a b")
