"""Pausing, resuming and cancelling, at every point where that is possible."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from fakes.tools import Moment
from fakes.world import A, B, World
from tubevault.domain.models import Container, ControlRequest, FormatKey, JobState, LoudnessPreset
from tubevault.engine import checkpoint
from tubevault.engine.checkpoint import Checkpoint
from tubevault.engine.events import Event, JobChanged
from tubevault.engine.service import Refused
from tubevault.infra.files import FileStore

MOMENTS: list[tuple[Moment, int]] = [
    ("download", 1),
    ("merge", 1),
    ("measure", 1),
    ("normalize", 1),
    ("inspect", 2),
]


def test_t15_pause_keeps_the_partial_file_and_resume_continues_it(world: World) -> None:
    job = world.add_ready()
    world.tools.during("download", lambda: world.service.pause(job.id))
    world.run()
    assert world.state(job) is JobState.PAUSED
    assert world.job(job).control_request is None
    [part] = world.parts(job)
    size = part.stat().st_size
    assert size > 0
    assert not world.media()

    world.service.resume(job.id)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    first, second = (argv for step, argv in world.tools.calls if step == "download")
    assert "--continue" in second
    assert first == second, "the second download must use the same staging folder"
    assert str(world.staging(job)) in " ".join(second)
    assert world.tools.resumed_from == [0, size]
    assert world.codes(job)[-5:] == ["STARTED", "PAUSED", "RESUMED", "STARTED", "COMPLETED"]


@pytest.mark.parametrize(("moment", "run"), MOMENTS)
def test_t16_cancel_removes_only_the_staging_of_that_job(
    world: World, moment: Moment, run: int
) -> None:
    other = world.add_ready(B)
    world.tools.during("download", lambda: world.service.pause(other.id))
    world.run()
    job = world.add_ready(A, loudness_preset="r128")
    outside = world.library / "my own file.txt"
    outside.write_text("keep")
    before = sorted(world.staging(other).rglob("*"))

    world.tools.during(moment, lambda: world.service.cancel(job.id), run=run)
    world.run()
    assert world.state(job) is JobState.CANCELLED
    assert not world.staging(job).exists()
    assert sorted(world.staging(other).rglob("*")) == before
    assert before
    assert outside.read_text() == "keep"
    assert world.media() == [outside]
    assert world.items() == []


def test_a_waiting_video_is_cancelled_at_once(world: World) -> None:
    waiting = world.add()
    world.service.cancel(waiting.id)
    assert world.state(waiting) is JobState.CANCELLED
    world.service.cancel(waiting.id)
    world.run()
    assert world.tools.steps() == []
    assert world.codes(waiting).count("CANCELLED") == 1


def test_details_being_read_can_be_cancelled_but_not_paused(world: World) -> None:
    job = world.add()
    refused: list[str] = []

    def act() -> None:
        with pytest.raises(Refused) as caught:
            world.service.pause(job.id)
        refused.append(str(caught.value))
        world.service.cancel(job.id)

    world.tools.during("probe", act)
    world.run()
    assert refused
    assert world.state(job) is JobState.CANCELLED


def test_the_intent_is_saved_before_the_program_is_stopped(world: World) -> None:
    job = world.add_ready()
    seen: list[ControlRequest | None] = []

    def cancel() -> None:
        world.service.cancel(job.id)
        seen.append(world.job(job).control_request)
        assert world.state(job) is JobState.RUNNING
        with pytest.raises(Refused, match="paused"):
            world.service.resume(job.id)

    world.tools.during("download", cancel)
    world.run()
    assert seen == [ControlRequest.CANCEL]
    changes = [e.job for e in world.events if isinstance(e, JobChanged) and e.job.id == job.id]
    assert changes[-1].state is JobState.CANCELLED


def test_cancel_wins_over_an_earlier_pause(world: World) -> None:
    job = world.add_ready()

    def act() -> None:
        world.service.pause(job.id)
        with pytest.raises(Refused, match="still being paused"):
            world.service.resume(job.id)
        world.service.cancel(job.id)

    world.tools.during("download", act)
    world.run()
    assert world.state(job) is JobState.CANCELLED


def test_pause_is_refused_while_the_file_is_checked(world: World) -> None:
    job = world.add_ready(loudness_preset=LoudnessPreset.OFF)

    def act() -> None:
        with pytest.raises(Refused, match="almost done"):
            world.service.pause(job.id)

    world.tools.during("inspect", act)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.job(job).control_request is None


def test_cancel_is_refused_once_the_file_is_being_saved(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = world.add_ready()
    move_into_place = FileStore.move_into_place
    refused: list[bool] = []

    def move(self: FileStore, source: Path, target: Path) -> None:
        # The move itself is a rename on Windows and a replace elsewhere.
        assert source.parent == world.staging(job)
        with pytest.raises(Refused, match="being saved"):
            world.service.cancel(job.id)
        refused.append(True)
        move_into_place(self, source, target)

    monkeypatch.setattr(FileStore, "move_into_place", move)
    world.run()
    assert refused == [True]
    assert world.state(job) is JobState.COMPLETED
    assert world.job(job).control_request is None
    with pytest.raises(Refused, match="already saved"):
        world.service.cancel(job.id)
    with pytest.raises(Refused):
        world.service.pause(job.id)


@pytest.mark.parametrize("moment", ["measure", "normalize"])
def test_a_pause_during_normalizing_does_not_download_again(world: World, moment: Moment) -> None:
    job = world.add_ready(loudness_preset="r128")
    world.tools.during(moment, lambda: world.service.pause(job.id))
    world.run()
    assert world.state(job) is JobState.PAUSED
    world.service.resume(job.id)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.tools.steps().count("download") == 1
    assert world.media()[0].read_bytes().count(b"normalized") == 1


def test_a_pause_just_before_the_download_starts_no_program(world: World) -> None:
    job = world.add_ready()

    def pause_when_running(event: Event) -> None:
        if isinstance(event, JobChanged) and event.job.state is JobState.RUNNING:
            unsubscribe()
            world.service.pause(job.id)

    unsubscribe = world.service.subscribe(pause_when_running)
    world.run()
    assert world.state(job) is JobState.PAUSED
    assert "download" not in world.tools.steps()


def test_a_pause_between_two_stages_starts_no_program(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = world.add_ready(loudness_preset=LoudnessPreset.R128)
    real = checkpoint.save

    def save(staging: Path, done: Checkpoint) -> Checkpoint:
        saved = real(staging, done)
        world.service.pause(job.id)
        return saved

    with monkeypatch.context() as patch:
        patch.setattr(checkpoint, "save", save)
        world.run()
    assert world.state(job) is JobState.PAUSED
    assert "measure" not in world.tools.steps()
    world.service.resume(job.id)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.tools.steps().count("download") == 1


def test_a_waiting_download_can_be_paused_and_resumed(world: World) -> None:
    job = world.add_ready()
    world.service.pause(job.id)
    world.service.pause(job.id)
    world.run()
    assert world.state(job) is JobState.PAUSED
    assert "download" not in world.tools.steps()
    world.service.resume(job.id)
    world.service.resume(job.id)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    with pytest.raises(Refused, match="Only a paused"):
        world.service.resume(job.id)


def _outside(world: World) -> Path:
    outside = world.root / "precious"
    outside.mkdir()
    (outside / "thesis.docx").write_text("years of work")
    return outside


def _link(path: Path, target: Path) -> None:
    """On Windows this makes a junction, which needs no special rights."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(path))
    else:
        path.symlink_to(target, target_is_directory=True)


def test_t17_a_staging_folder_that_is_a_link_is_never_deleted_through(world: World) -> None:
    job = world.add_ready()
    outside = _outside(world)
    (outside / "lecture.norm.partial.mkv").write_text("named like one of ours")
    world.staging_root.mkdir(parents=True, exist_ok=True)
    _link(world.staging(job), outside)
    world.service.cancel(job.id)
    assert world.state(job) is JobState.CANCELLED
    assert "CLEANUP_FAILED" in world.codes(job)
    assert (outside / "thesis.docx").read_text() == "years of work"
    world.advance(3 * 24 * 3600)
    world.restart()
    assert sorted(path.name for path in outside.iterdir()) == [
        "lecture.norm.partial.mkv",
        "thesis.docx",
    ]


def test_t17_a_linked_staging_root_is_not_used_at_all(world: World) -> None:
    job = world.add_ready()
    outside = _outside(world)
    (outside / job.id).mkdir()
    (outside / job.id / "file").write_text("mine")
    world.library.mkdir(exist_ok=True)
    if world.staging_root.exists():
        world.staging_root.rmdir()
    _link(world.staging_root, outside)
    world.service.cancel(job.id)
    assert (outside / job.id / "file").read_text() == "mine"
    second = world.add_ready(B)
    world.run()
    assert world.state(second) is JobState.FAILED
    assert "download" not in world.tools.steps()


def test_a_failed_download_is_retried_in_another_format(world: World) -> None:
    job = world.add_ready()
    world.tools.fail("download", "ERROR: Requested format is not available")
    world.run()
    failed = world.job(job)
    assert (failed.state, failed.error_detail) == (JobState.FAILED, "Available: 1080p")
    assert world.parts(job)
    changed = world.service.retry(job.id, format_key=FormatKey.A_M4A)
    assert (changed.format_key, changed.container) == (FormatKey.A_M4A, Container.M4A)
    assert not world.staging(job).exists(), "files of the old format must not be continued"
    world.tools.streams = world.tools.streams[1:]
    world.run()
    assert world.state(job) is JobState.COMPLETED
    with pytest.raises(Refused, match="Only a failed"):
        world.service.retry(job.id)


def test_a_retry_cannot_create_a_duplicate(world: World) -> None:
    job = world.add_ready()
    world.tools.fail("download", "ERROR: Requested format is not available")
    world.run()
    world.add(A, format_key="v720")
    with pytest.raises(Refused):
        world.service.retry(job.id, format_key=FormatKey.V720)
    assert world.job(job).format_key is FormatKey.V1080
