"""Tests for Shelf: missing checks, relocate, remove, and note helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from fakes.world import A, B, World
from tubevault.domain.models import VaultStatus
from tubevault.engine.results import Refused


def test_check_marks_missing_and_restores_when_back(world: World) -> None:
    world.add_ready(A)
    world.run()
    [item] = world.items()
    media = world.service.media_path(item)
    assert world.service.check_item(item).missing_since is None

    saved = media.read_bytes()
    media.unlink()
    missing = world.service.check_item(item)
    assert missing.missing_since == world.now
    assert world.service.check_item(missing).missing_since == world.now

    media.write_bytes(saved)
    restored = world.service.check_item(missing)
    assert restored.missing_since is None


def test_relocate_validates_location_contents_and_conflicts(
    world: World, tmp_path: Path
) -> None:
    world.add_ready(A)
    world.add_ready(B)
    world.run()
    items = {item.video_id: item for item in world.items()}
    first, second = items[A], items[B]
    first_media = world.service.media_path(first)
    second_media = world.service.media_path(second)

    outside = tmp_path / "outside.mkv"
    outside.write_bytes(first_media.read_bytes())
    with pytest.raises(Refused, match="inside the library"):
        world.service.relocate_item(first.id, outside)

    with pytest.raises(Refused, match="can't be read"):
        world.service.relocate_item(first.id, world.library / "missing.mkv")

    tampered = world.library / "tampered.mkv"
    tampered.write_bytes(b"different")
    with pytest.raises(Refused, match="size or contents"):
        world.service.relocate_item(first.id, tampered)

    second_media.write_bytes(first_media.read_bytes())
    second_copy = world.library / "dup.mkv"
    second_copy.write_bytes(first_media.read_bytes())
    # Same content as first, but pointing at second's registered path must fail.
    with pytest.raises(Refused, match="Another entry"):
        world.service.relocate_item(first.id, second_media)

    moved = world.library / "Moved" / "lecture.mkv"
    moved.parent.mkdir()
    first_media.rename(moved)
    updated = world.service.relocate_item(first.id, moved)
    assert updated.rel_path == "Moved/lecture.mkv"
    assert updated.missing_since is None
    assert world.service.media_path(updated) == moved
    # Same path again is allowed (idempotent).
    assert world.service.relocate_item(first.id, moved).rel_path == "Moved/lecture.mkv"


def test_remove_keeps_study_note_and_optionally_deletes_media(world: World) -> None:
    world.add_ready(A)
    world.run()
    [item] = world.items()
    media = world.service.media_path(item)
    note = world.service.note_path(item)
    assert note is not None
    assert note.is_file()

    world.service.remove_item(item.id, delete_file=False)
    assert world.items() == []
    assert media.is_file()
    assert note.is_file()

    world.add_ready(B)
    world.run()
    [second] = world.items()
    second_media = world.service.media_path(second)
    world.service.remove_item(second.id, delete_file=True)
    assert not second_media.exists()


def test_note_path_export_and_problem_count(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.add_ready(A)
    world.run()
    [item] = world.items()
    assert world.service.note_path(item.model_copy(update={"vault_rel_path": None})) is None
    escaped = item.model_copy(update={"vault_rel_path": "../escape.md"})
    assert world.service.note_path(escaped) is None
    assert world.service.note_problems() == 0

    note = world.service.note_path(item)
    assert note is not None
    note.write_text("broken note without markers", encoding="utf-8")
    broken = world.service.export_note(item.id)
    assert broken.vault_status is VaultStatus.ERROR
    assert world.service.note_problems() == 1

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr("tubevault.export.jsonl.rebuild", refuse)
    with pytest.raises(Refused, match=r"archive\.jsonl was not written"):
        world.service.remove_item(item.id, delete_file=False)


def test_remove_reports_delete_error(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.add_ready(A)
    world.run()
    [item] = world.items()

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "unlink", refuse)
    with pytest.raises(Refused, match="could not be deleted"):
        world.service.remove_item(item.id, delete_file=True)
