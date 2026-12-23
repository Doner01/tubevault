from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from tubevault.domain.models import ArchiveItem, Loudness, LoudnessPreset
from tubevault.export import jsonl

MakeItem = Callable[..., ArchiveItem]


def test_a_line_has_every_field_of_the_specification(make_item: MakeItem, tmp_path: Path) -> None:
    item = make_item(
        upload_date=date(2026, 1, 15),
        duration_s=1830,
        channel_id="UC" + "x" * 22,
        loudness=Loudness(
            status="applied", preset=LoudnessPreset.R128, target_i=-23, input_i=-17.4, mode="linear"
        ),
    )
    jsonl.append(tmp_path / "library" / "archive.jsonl", item)
    line = (tmp_path / "library" / "archive.jsonl").read_text("utf-8")
    assert json.loads(line) == {
        "schema_version": 1,
        "id": item.id,
        "video_id": "AAAAAAAAAAA",
        "url": "https://www.youtube.com/watch?v=AAAAAAAAAAA",
        "title": "Example lecture",
        "channel": "Example Channel",
        "channel_id": "UC" + "x" * 22,
        "upload_date": "2026-01-15",
        "duration_s": 1830.0,
        "file": item.rel_path,
        "size_bytes": 1000,
        "sha256": "a" * 64,
        "format_key": "v1080",
        "container": "mkv",
        "loudness": {
            "status": "applied",
            "preset": "r128",
            "target_i": -23.0,
            "input_i": -17.4,
            "mode": "linear",
        },
        "license_raw": None,
        "rights_basis": "creative_commons",
        "rights_evidence": None,
        "completed_at": "2026-12-22T11:40:00Z",
    }


def test_a_line_cut_short_by_a_crash_does_not_spoil_the_next(
    make_item: MakeItem, tmp_path: Path
) -> None:
    path = tmp_path / "archive.jsonl"
    first, second = make_item(title="Übung\u2028zwei"), make_item()
    path.write_bytes(jsonl.to_line(first) + b'{"id": "half')
    jsonl.append(path, second)
    lines = path.read_bytes().split(b"\n")
    assert json.loads(lines[0])["title"] == "Übung\u2028zwei"
    assert json.loads(lines[2])["id"] == second.id
    assert not jsonl.is_complete(path, {first.id, second.id})
    jsonl.rebuild(path, [first, second])
    assert jsonl.is_complete(path, {first.id, second.id})
    assert [entry.name for entry in tmp_path.iterdir()] == ["archive.jsonl"]


@pytest.mark.parametrize("content", [b"[]\n", b"{}\n", b"\xff\n", b"\n"])
def test_a_damaged_file_is_noticed(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "archive.jsonl"
    assert jsonl.is_complete(path, set())
    assert not jsonl.is_complete(path, {"x"})
    path.write_bytes(content)
    assert not jsonl.is_complete(path, set())


def test_doubled_and_missing_items_are_noticed(make_item: MakeItem, tmp_path: Path) -> None:
    path = tmp_path / "archive.jsonl"
    item, other = make_item(), make_item()
    jsonl.rebuild(path, [item, item])
    assert not jsonl.is_complete(path, {item.id})
    jsonl.rebuild(path, [item])
    assert not jsonl.is_complete(path, {item.id, other.id})
