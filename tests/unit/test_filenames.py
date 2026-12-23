from __future__ import annotations

from datetime import date

import pytest

from tubevault.domain.filenames import PathTooLong, media_name, safe_component

DAY = date(2026, 1, 15)


def name(title: str, *, max_chars: int = 200, label: str | None = None) -> str:
    return media_name(
        title=title,
        video_id="AAAAAAAAAAA",
        upload_date=DAY,
        extension="mkv",
        max_chars=max_chars,
        label=label,
    )


def test_a_name_has_the_date_title_id_and_label() -> None:
    assert name("Example lecture") == "2026-01-15 - Example lecture [AAAAAAAAAAA].mkv"
    assert name("X", label="v1080") == "2026-01-15 - X [AAAAAAAAAAA] (v1080).mkv"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('a/b\\c:d*e?f"g<h>i|j', "a_b_c_d_e_f_g_h_i_j"),
        ("../../etc/passwd", ".._.._etc_passwd"),
        ("..", "fallback"),
        ("  spaces   inside  ", "spaces inside"),
        ("ends with dots. . .", "ends with dots"),
        ("tab\tand\x00null\x7f", "tab_and_null_"),
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        ("com1", "_com1"),
        ("COM\u00b9", "_COM\u00b9"),
        ("console", "console"),
        ("exe\u202egpj.mkv", "exegpj.mkv"),
        ("e\u0301", "\u00e9"),
        ("", "fallback"),
        ("\ud800x", "?x".replace("?", "_")),
        ("日本語", "日本語"),
    ],
)
def test_names_are_safe_on_every_system(text: str, expected: str) -> None:
    assert safe_component(text, fallback="fallback") == expected


@pytest.mark.parametrize("letter", ["a", "日", "😀", "e\u0301"])
def test_long_titles_are_cut_to_fit(letter: str) -> None:
    result = name(letter * 500, max_chars=120)
    assert len(result.encode("utf-16-le")) // 2 <= 120
    assert result.endswith(" [AAAAAAAAAAA].mkv")
    long = name(letter * 500, max_chars=10_000)
    assert len(long.encode()) <= 240


def test_a_library_that_is_too_deep_is_refused() -> None:
    with pytest.raises(PathTooLong):
        name("Example lecture", max_chars=38)


def test_a_title_of_nothing_but_dots_gets_a_name() -> None:
    assert name("...") == "2026-01-15 - Untitled [AAAAAAAAAAA].mkv"
