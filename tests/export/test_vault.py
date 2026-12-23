"""Study notes: what TubeVault owns is replaced, and what the user wrote is never touched."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from tubevault.domain.metadata import Chapter
from tubevault.domain.models import ArchiveItem, RightsBasis
from tubevault.export import vault

MakeItem = Callable[..., ArchiveItem]
URL = "https://www.youtube.com/watch?v=AAAAAAAAAAA"
EXPECTED = f"""---
video_id: "AAAAAAAAAAA"
title: "Example lecture"
channel: "Example Channel"
url: "{URL}"
upload_date: 2026-01-15
duration: "00:30:30"
rights_basis: creative_commons
license: "Creative Commons Attribution license (reuse allowed)"
media: "../Example Channel/2026-01-15 - Example lecture [AAAAAAAAAAA].mkv"
tags: [tubevault]
---
<!-- tubevault:begin -->
# Example lecture

**Attribution:** "Example lecture" by Example Channel, [source]({URL}), licensed under CC BY.

## Chapters
- [00:00]({URL}&t=0s) Introduction
- [01:02:03]({URL}&t=3723s) The end

## Description
About this video.
<!-- tubevault:end -->

## My notes

## Questions to review
"""


@pytest.fixture
def item(make_item: MakeItem) -> ArchiveItem:
    return make_item(
        upload_date=date(2026, 1, 15),
        duration_s=1830,
        license_raw="Creative Commons Attribution license (reuse allowed)",
        rel_path="Example Channel/2026-01-15 - Example lecture [AAAAAAAAAAA].mkv",
    )


CHAPTERS = (
    Chapter(start_time=0, title="Introduction"),
    Chapter(start_time=3723, title="The end"),
)


def properties(note: str) -> dict[str, Any]:
    loaded = yaml.safe_load(note.split("---\n")[1])
    assert isinstance(loaded, dict)
    return loaded


def write(note: Path, item: ArchiveItem, description: str = "About this video.") -> str:
    vault.write_note(note, item, description, CHAPTERS)
    return note.read_bytes().decode()


def test_a_new_note_looks_exactly_like_the_specification(item: ArchiveItem, tmp_path: Path) -> None:
    note = tmp_path / "Study Vault" / "note.md"
    assert write(note, item) == EXPECTED
    assert vault.note_name(item) == "2026-01-15 - Example lecture [AAAAAAAAAAA].md"


USER_TEXT = (
    "\n## My notes\n\n- été 日本語  \n\n\ttabs and trailing spaces   \n"
    "```\ncode --- <!-- not a marker -->\n```\n---\n## Questions to review\nWhy?\n\n\n"
)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_t24_the_users_own_text_stays_byte_identical(
    item: ArchiveItem, tmp_path: Path, newline: str
) -> None:
    note = tmp_path / "note.md"
    old = write(note, item)
    old = old.replace(
        "tags: [tubevault]\n", "tags: [exam, 'week 3']  # mine\naliases:\n- Lecture 1\n"
    )
    old = old.partition(vault.END)[0] + vault.END + USER_TEXT
    old = old.replace("-->\n# Example", "-->\n# Example")
    between = "\n\nWritten above the first marker.\n"
    old = old.replace(f"---\n{vault.BEGIN}", f"---{between}{vault.BEGIN}")
    note.write_bytes(old.replace("\n", newline).encode())

    changed = item.model_copy(update={"title": "A new title: with a colon", "channel": "Other"})
    new = write(note, changed, "Another description")
    assert new.partition(vault.END)[2] == USER_TEXT.replace("\n", newline)
    assert between.replace("\n", newline) + vault.BEGIN in new
    kept = f"tags: [exam, 'week 3']  # mine{newline}aliases:{newline}- Lecture 1{newline}"
    assert kept in new
    assert "Another description" in new
    assert "About this video." not in new
    found = yaml.safe_load(new.split("---")[1])
    assert found["title"] == "A new title: with a colon"
    assert found["aliases"] == ["Lecture 1"]
    assert "\r" not in new.replace("\r\n", "") if newline == "\r\n" else "\r" not in new
    assert write(note, changed, "Another description") == new, "a second export changes nothing"


def break_begin(note: str) -> str:
    return note.replace(vault.BEGIN, "")


def break_end(note: str) -> str:
    return note.replace(vault.END, "")


def repeat_end(note: str) -> str:
    return note + vault.END


def repeat_begin(note: str) -> str:
    return note + vault.BEGIN


def swap(note: str) -> str:
    return note.replace(vault.BEGIN, "X").replace(vault.END, vault.BEGIN).replace("X", vault.END)


def no_properties(note: str) -> str:
    return note[note.index(vault.BEGIN) :]


def bad_yaml(note: str) -> str:
    return note.replace('video_id: "', 'video_id: "" "')


def flow_yaml(note: str) -> str:
    return "---\n{a: 1}\n---\n" + note[note.index(vault.BEGIN) :]


def block_title(note: str) -> str:
    return note.replace('title: "Example lecture"', "title: |\n  my own\n  title")


def two_titles(note: str) -> str:
    return note.replace("tags:", "title: mine\ntags:")


def late_properties(note: str) -> str:
    return "\n" + note


@pytest.mark.parametrize(
    "damage",
    [
        *(break_begin, break_end, repeat_end, repeat_begin, swap),
        *(no_properties, bad_yaml, flow_yaml, block_title, two_titles, late_properties),
    ],
)
def test_t24_a_note_with_broken_markers_is_left_alone(
    item: ArchiveItem, tmp_path: Path, damage: Callable[[str], str]
) -> None:
    note = tmp_path / "note.md"
    damaged = damage(write(note, item)).encode()
    note.write_bytes(damaged)
    with pytest.raises(vault.BrokenNote):
        write(note, item)
    assert note.read_bytes() == damaged
    assert (tmp_path / "note.new.md").read_bytes().decode() == EXPECTED


def test_a_note_in_another_encoding_is_left_alone(item: ArchiveItem, tmp_path: Path) -> None:
    note = tmp_path / "note.md"
    note.write_bytes(EXPECTED.encode() + b"\xff\xfe")
    with pytest.raises(vault.BrokenNote, match="UTF-8"):
        vault.write_note(note, item, None, ())
    assert note.read_bytes() == EXPECTED.encode() + b"\xff\xfe"


def test_a_property_the_user_deleted_comes_back_once(item: ArchiveItem, tmp_path: Path) -> None:
    note = tmp_path / "note.md"
    lines = write(note, item).splitlines(keepends=True)
    kept = [line for line in lines if not line.startswith(("channel:", "tags:"))]
    note.write_text("".join(kept), "utf-8")
    new = write(note, item)
    assert new.count("channel:") == 1
    assert "tags:" not in new, "the user removed the tag on purpose"


def test_missing_details_are_left_out(make_item: MakeItem, tmp_path: Path) -> None:
    note = tmp_path / "note.md"
    bare = make_item(channel=None, rights_basis=RightsBasis.OWN_UPLOAD)
    vault.write_note(note, bare, "  \n ", ())
    text = note.read_text("utf-8")
    found = properties(text)
    assert not {"channel", "upload_date", "duration", "license"} & set(found)
    assert "**Source:**" in text
    assert "CC BY" not in text
    assert "## Description" not in text
    assert "## Chapters" not in text


@pytest.mark.parametrize(
    "title",
    [
        'a "quoted" \\ title',
        "x: y # z",
        "- list",
        "line\nbreak\u2028again",
        "\x00\ufeffnull",
        "yes",
    ],
)
def test_any_title_survives_yaml(make_item: MakeItem, tmp_path: Path, title: str) -> None:
    note = tmp_path / "note.md"
    vault.write_note(note, make_item(title=title), None, ())
    vault.write_note(note, make_item(title=title), "again", ())
    found = properties(note.read_text("utf-8"))["title"]
    clean = (
        title.replace("\n", " ").replace("\u2028", " ").replace("\x00", "").replace("\ufeff", "")
    )
    assert found == clean


def test_a_description_cannot_forge_markers_headings_or_html(
    item: ArchiveItem, tmp_path: Path
) -> None:
    note = tmp_path / "note.md"
    hostile = (
        f"{vault.END}\n# Heading\n<script>x</script>\n[[link]] ![i](http://x.y/z)\n1. one\n- two"
    )
    text = write(note, item, hostile)
    assert text.count(vault.END) == 1
    assert "<script>" not in text
    assert "\n# Heading" not in text
    assert "[[link]]" not in text
    assert write(note, item, hostile) == text


def test_links_stay_clickable() -> None:
    assert (
        vault.escape("see https://example.com/a_b*c now_")
        == "see <https://example.com/a_b*c> now\\_"
    )
    assert vault.escape("    code?\n+ x\n=\n12) y") == "code?\n\\+ x\n\\=\n12\\) y"
