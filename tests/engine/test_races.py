"""Two things changing one job, or one file name, at the same moment (sections 3, 4.7, 5.4)."""

from __future__ import annotations

import contextlib
import threading
from datetime import datetime
from pathlib import Path

import pytest

from fakes.world import A, B, World
from tubevault.domain.models import ControlRequest, Job, JobFilter, JobState
from tubevault.engine.events import QueueState
from tubevault.engine.service import Service
from tubevault.infra.files import FileStore

RESET = "ERROR: [download] Got error: Connection reset by peer"


def second(world: World) -> Service:
    """The command line, running beside the window."""
    return Service(
        world.paths,
        default_library=world.library,
        runner=world.tools,
        runtime=world.runtime(),
        which=world.tools.which,
    )


def test_two_formats_saved_at_the_same_moment_keep_their_own_file(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = [world.add_ready(A, format_key=key) for key in ("v1080", "v720")]
    together = threading.Barrier(2, timeout=0.5)
    picked_together: list[Path] = []
    move_into_place = FileStore.move_into_place

    def meet_then_move(self: FileStore, source: Path, target: Path) -> None:
        # Both workers have picked a name by now, unless one waits for the other to finish.
        with contextlib.suppress(threading.BrokenBarrierError):
            together.wait()
            picked_together.append(target)
        move_into_place(self, source, target)

    monkeypatch.setattr(FileStore, "move_into_place", meet_then_move)
    saved: dict[str, Path] = {}
    failures: list[Exception] = []

    def save(job: Job) -> None:
        source = world.staging(job) / "video.mkv"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(job.format_key.value.encode())
        try:
            saved[job.format_key.value] = world.service._archiver.move(job, source)
        except Exception as exc:  # noqa: BLE001 - reported by the assertion below
            failures.append(exc)
        finally:
            world.service._db.release_thread()

    workers = [threading.Thread(target=save, args=(job,)) for job in jobs]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(10)

    assert failures == []
    assert picked_together == [], "a name must be picked and filled by one job at a time"
    assert len(set(saved.values())) == 2, "both formats were given one file name"
    assert {key: path.read_bytes().decode() for key, path in saved.items()} == {
        "v1080": "v1080",
        "v720": "v720",
    }
    assert [world.job(job).final_path for job in jobs] == [str(saved["v1080"]), str(saved["v720"])]


def test_a_name_that_another_program_takes_at_the_last_moment_is_not_a_failure(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = world.add_ready()
    move_into_place = FileStore.move_into_place
    taken: list[Path] = []

    def take_the_name_first(self: FileStore, source: Path, target: Path) -> None:
        if not taken:
            taken.append(target)
            target.write_bytes(b"not ours")
        move_into_place(self, source, target)

    monkeypatch.setattr(FileStore, "move_into_place", take_the_name_first)
    world.tick()
    assert world.state(job) is JobState.COMPLETED, world.job(job).error_detail
    assert taken[0].read_bytes() == b"not ours"
    [item] = world.items()
    assert world.service.media_path(item) != taken[0]
    assert world.service.media_path(item).stat().st_size == item.size_bytes
    assert len(world.media()) == 2


@pytest.mark.parametrize(
    ("request_", "state"),
    [(ControlRequest.CANCEL, JobState.CANCELLED), (ControlRequest.PAUSE, JobState.PAUSED)],
)
def test_a_request_from_another_process_counts_even_if_the_download_fails_first(
    world: World, request_: ControlRequest, state: JobState
) -> None:
    job = world.add_ready()
    other = second(world)

    def ask() -> None:
        if request_ is ControlRequest.CANCEL:
            other.cancel(job.id)
        else:
            other.pause(job.id)

    # The connection drops before the next look at the requests, half a second later.
    world.tools.during("download", ask)
    world.tools.fail("download", RESET)
    world.tick()
    assert world.state(job) is state
    assert world.job(job).control_request is None
    assert world.staging(job).exists() == (state is JobState.PAUSED)

    world.advance(600)
    world.run()
    assert world.state(job) is state, "the job must not be tried again behind the user's back"
    assert world.tools.steps().count("download") == 1
    assert world.media() == []
    other.close()


def test_a_cancel_from_another_process_counts_even_if_reading_the_details_ends_first(
    world: World,
) -> None:
    job = world.add()
    other = second(world)
    world.tools.during("probe", lambda: other.cancel(job.id))
    world.run()
    assert world.state(job) is JobState.CANCELLED
    assert world.tools.steps().count("download") == 0
    other.close()


def test_a_pause_from_another_process_does_not_undo_a_finished_download(world: World) -> None:
    job = world.add_ready()
    other = second(world)
    world.tools.during("inspect", lambda: other._jobs.request_control(job.id, ControlRequest.PAUSE))
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.job(job).control_request is None
    assert len(world.media()) == 1
    other.close()


def test_retry_now_at_the_moment_the_wait_ends_does_not_stop_the_queue(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.configure(job_gap_seconds=0)
    job, later = world.add_ready(A), world.add_ready(B)
    world.tools.fail("download", RESET)
    world.tick()
    assert world.state(job) is JobState.RETRY_WAIT
    world.advance(10)
    due_retries = world.service._jobs.due_retries

    def retry_now_after_the_list_was_read(now: datetime) -> list[Job]:
        due = due_retries(now)
        world.service.retry_now(job.id)  # The window's button, pressed on another thread.
        return due

    monkeypatch.setattr(world.service._jobs, "due_retries", retry_now_after_the_list_was_read)
    world.tick()
    monkeypatch.undo()
    assert world.service.queue_status.state is not QueueState.STOPPED
    world.run()
    assert [world.state(each) for each in (job, later)] == [JobState.COMPLETED] * 2


def test_waiting_for_the_gap_between_downloads_does_not_reread_the_queue(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second_job = world.add_ready(A), world.add_ready(B)
    world.tick()
    assert world.state(first) is JobState.COMPLETED
    reads: list[JobFilter | None] = []
    list_jobs = world.service._jobs.list_jobs

    def counted(job_filter: JobFilter | None = None) -> list[Job]:
        reads.append(job_filter)
        return list_jobs(job_filter)

    monkeypatch.setattr(world.service._jobs, "list_jobs", counted)
    for _ in range(18):  # Nine of the ten seconds, one tick every half second.
        world.advance(0.5)
        assert world.tick() == 0
        assert world.service.standstill() is None, "a video is still waiting"
    assert reads == []
    world.advance(1)
    assert world.tick() == 1
    assert world.state(second_job) is JobState.COMPLETED
