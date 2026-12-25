"""What the queue does after an error: retry one job, wait as a whole, or stop (section 8)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest

from fakes.tools import Step, metadata
from fakes.world import GB, A, B, C, World
from tubevault.domain.errors import ErrorCode
from tubevault.domain.models import Job, JobState, LoudnessPreset
from tubevault.engine.events import DiskChanged, QueueChanged, QueueState, QueueStatus
from tubevault.engine.health import DiskLevel
from tubevault.infra.db import DatabaseError
from tubevault.infra.files import FileStore

TOO_MANY = "ERROR: unable to download video data: HTTP Error 429: Too Many Requests"
RESET = "ERROR: [download] Got error: Connection reset by peer"
NO_DNS = "ERROR: Unable to download webpage: [Errno -3] Temporary failure in name resolution"
BOT = "ERROR: [youtube] AAAAAAAAAAA: Sign in to confirm you're not a bot"


def problem(world: World, job: Job) -> tuple[JobState, str | None]:
    current = world.job(job)
    return current.state, current.error_code


def run_until_later(world: World, job: Job) -> float:
    """Run what is due, and return how many seconds the job then has to wait."""
    world.tick()
    due = world.job(job).next_attempt_at
    assert due is not None
    return (due - world.now).total_seconds()


# Disk


def test_t18_low_disk_before_the_start_starts_nothing(world: World) -> None:
    job = world.add_ready()
    world.free = 5 * GB + 200_000_000  # 100 MB times 2.1, plus the reserve, is 5.21 GB.
    world.advance(10)
    world.run()
    assert problem(world, job) == (JobState.QUEUED, ErrorCode.DISK_LOW)
    assert world.job(job).error_detail == "Needs 5.2 GB free. 5.2 GB is free."
    assert "download" not in world.tools.steps()
    world.free = 5 * GB + 210_000_000
    world.advance(10)
    world.run()
    assert problem(world, job) == (JobState.COMPLETED, None)


def test_t18_low_disk_during_a_download_pauses_every_job(world: World) -> None:
    jobs = [world.add_ready(video) for video in (A, B, C)]

    def fill_disk() -> None:
        world.free = 2 * GB
        world.advance(5)
        world.service.tick()

    world.tools.during("download", fill_disk)
    world.run()
    assert [problem(world, job) for job in jobs] == [(JobState.PAUSED, ErrorCode.DISK_LOW)] * 3
    assert len(world.parts(jobs[0])) == 1
    assert world.tools.steps().count("download") == 1
    levels = [event.disk.level for event in world.events if isinstance(event, DiskChanged)]
    assert levels == [DiskLevel.OK, DiskLevel.BELOW_RESERVE]

    world.free = 500 * GB
    for job in jobs:
        world.service.resume(job.id)
    world.run()
    assert {world.state(job) for job in jobs} == {JobState.COMPLETED}
    assert world.tools.resumed_from[1] > 0


def test_low_disk_during_the_final_check_keeps_the_finished_file(world: World) -> None:
    job = world.add_ready(loudness_preset="r128")

    def fill_disk() -> None:
        world.free = 2 * GB
        world.advance(5)
        world.service.tick()

    world.tools.during("inspect", fill_disk, run=2)
    world.run()
    assert problem(world, job) == (JobState.PAUSED, ErrorCode.DISK_LOW)
    assert "VERIFY_FAILED" not in world.codes(job)

    world.free = 500 * GB
    world.service.resume(job.id)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.tools.steps().count("download") == 1
    assert world.tools.steps().count("normalize") == 1


def test_a_full_disk_pauses_every_job_and_keeps_partial_files(world: World) -> None:
    jobs = [world.add_ready(video) for video in (A, B)]
    world.tools.fail("download", "ERROR: unable to write data: [Errno 28] No space left on device")
    world.run()
    assert [problem(world, job) for job in jobs] == [(JobState.PAUSED, ErrorCode.DISK_FULL)] * 2
    assert len(world.parts(jobs[0])) == 1


def test_the_disk_is_blamed_before_the_error_text(world: World) -> None:
    job = world.add_ready()

    def fill_disk() -> None:
        world.free = GB

    world.tools.during("download", fill_disk)
    world.tools.fail("download", "ERROR: something odd")
    world.run()
    assert problem(world, job) == (JobState.PAUSED, ErrorCode.DISK_LOW)


def test_running_downloads_reserve_the_space_they_still_need(world: World) -> None:
    world.configure(max_concurrent=2, job_gap_seconds=0)
    first, second = world.add_ready(A), world.add_ready(B)
    world.free = 5 * GB + 300_000_000  # Enough for either one, but not for both.
    world.service.tick()
    assert [world.state(job) for job in (first, second)] == [JobState.RUNNING, JobState.QUEUED]
    assert world.job(second).error_code == ErrorCode.DISK_LOW


def test_a_small_video_may_pass_one_that_does_not_fit(world: World) -> None:
    big = world.add_ready(A)
    small = world.add_ready(B, format_key="a_m4a")
    world.tools.streams = world.tools.streams[1:]
    world.free = 5 * GB + 100_000_000
    world.advance(10)
    world.run()
    assert world.state(big) is JobState.QUEUED
    assert world.state(small) is JobState.COMPLETED


# Limits set by YouTube


def test_t19_a_429_makes_the_whole_queue_wait_15_30_and_60_minutes(world: World) -> None:
    world.configure(max_concurrent=2, job_gap_seconds=0)
    jobs = [world.add_ready(video) for video in (A, B, C)]
    world.tools.fail("download", TOO_MANY, times=4)
    for minutes in (15, 30, 60):
        downloads = world.tools.steps().count("download")
        world.tick()
        status = world.service.queue_status
        assert (status.state, status.code) == (QueueState.WAITING, ErrorCode.RATE_LIMITED)
        assert status.until == world.now + timedelta(minutes=minutes)
        assert world.tools.steps().count("download") == downloads + 1
        assert world.state(jobs[0]) is JobState.RETRY_WAIT
        assert all(world.state(job) is not JobState.RUNNING for job in jobs)

        world.advance(minutes * 60 - 1)
        assert world.tick() == 0, "nothing may start during the wait"
        world.advance(1)
    world.tick()
    assert world.service.queue_status.state is QueueState.BLOCKED
    assert [problem(world, job) for job in jobs] == [(JobState.PAUSED, ErrorCode.RATE_LIMITED)] * 3
    assert world.tools.steps().count("download") == 4
    world.advance(24 * 3600)
    assert world.tick() == 0

    world.service.resume(jobs[0].id)
    world.run()
    assert world.state(jobs[0]) is JobState.COMPLETED
    assert world.service.queue_status == QueueStatus()


def test_a_running_download_waits_with_the_one_that_got_a_429(world: World) -> None:
    world.configure(max_concurrent=2, job_gap_seconds=0)
    first, second = world.add_ready(A), world.add_ready(B)
    world.service.tick()
    assert len(world.workers) == 2
    world.tools.fail("download", TOO_MANY)
    for work in world.workers:
        work()
    world.workers.clear()
    for job in (first, second):
        assert problem(world, job) == (JobState.RETRY_WAIT, ErrorCode.RATE_LIMITED)
        assert world.job(job).next_attempt_at == world.now + timedelta(minutes=15)
    world.advance(15 * 60)
    world.run()
    assert len(world.items()) == 2


def test_a_429_while_reading_details_waits_too(world: World) -> None:
    job = world.add()
    world.tools.fail("probe", TOO_MANY)
    assert run_until_later(world, job) == 15 * 60
    assert world.state(job) is JobState.PROBING
    other = world.add(B)
    world.advance(60)
    assert world.tick() == 0
    world.advance(14 * 60)
    world.run()
    assert [world.state(j) for j in (job, other)] == [JobState.COMPLETED] * 2


def test_a_success_makes_the_next_wait_short_again(world: World) -> None:
    job = world.add_ready()
    world.tools.fail("download", TOO_MANY)
    assert run_until_later(world, job) == 15 * 60
    world.advance(15 * 60)
    world.run()
    other = world.add_ready(B)
    world.tools.fail("download", TOO_MANY)
    assert run_until_later(world, other) == 15 * 60


def test_a_wait_survives_a_restart(world: World) -> None:
    job = world.add_ready()
    world.tools.fail("download", TOO_MANY, times=2)
    world.tick()
    world.advance(5 * 60)
    world.restart()
    assert world.tick() == 0
    status = world.service.queue_status
    assert (status.state, status.until) == (
        QueueState.WAITING,
        world.now + timedelta(minutes=10),
    )
    world.advance(10 * 60)
    assert run_until_later(world, job) == 30 * 60


def test_a_bot_check_stops_the_queue_at_once(world: World) -> None:
    first, second = world.add_ready(A), world.add_ready(B)
    world.tools.fail("download", BOT)
    world.run()
    for job in (first, second):
        assert problem(world, job) == (JobState.PAUSED, ErrorCode.BOT_CHECK)
    assert world.service.queue_status.state is QueueState.BLOCKED
    world.advance(24 * 3600)
    assert world.tick() == 0
    states = [event.status.state for event in world.events if isinstance(event, QueueChanged)]
    assert states == [QueueState.BLOCKED]


def test_a_bot_check_while_reading_details_fails_that_video(world: World) -> None:
    job = world.add()
    world.tools.fail("probe", BOT)
    world.run()
    assert problem(world, job) == (JobState.FAILED, ErrorCode.BOT_CHECK)


# Connection problems and one-off errors


@pytest.mark.parametrize("step", ["probe", "download"])
def test_a_bad_connection_is_retried_after_10_60_and_300_seconds(world: World, step: Step) -> None:
    job = world.add_ready() if step == "download" else world.add()
    world.tools.fail(step, RESET, times=4)
    for seconds in (10, 60, 300):
        assert run_until_later(world, job) == seconds
        world.advance(seconds - 1)
        assert world.tick() == 0
        world.advance(1)
    world.tick()
    assert problem(world, job) == (JobState.FAILED, ErrorCode.NETWORK)
    if step == "download":
        assert world.tools.resumed_from == [0, 11, 22, 33], "partial files must be kept"
        assert len(world.parts(job)) == 1

    world.service.retry(job.id)
    world.tools.fail(step, RESET)
    world.advance(10)
    assert run_until_later(world, job) == 10, "the user's retry starts the count again"


def test_without_a_connection_the_queue_shares_one_wait(world: World) -> None:
    world.configure(max_concurrent=1, job_gap_seconds=0)
    jobs = [world.add_ready(video) for video in (A, B)]
    world.tools.fail("download", NO_DNS, times=4)
    for number, seconds in enumerate((10, 60, 300), start=1):
        world.tick()
        assert world.service.queue_status.code == ErrorCode.NETWORK
        assert world.tools.steps().count("download") == number
        world.advance(seconds)
    world.tick()
    assert world.service.queue_status.state is QueueState.BLOCKED
    assert {world.state(job) for job in jobs} == {JobState.FAILED, JobState.PAUSED}


def test_an_unknown_error_is_tried_once_more(world: World) -> None:
    job = world.add_ready()
    world.tools.fail("download", "ERROR: something odd", times=2)
    assert run_until_later(world, job) == 10
    world.run()
    assert problem(world, job) == (JobState.FAILED, ErrorCode.UNKNOWN)
    assert "something odd" in (world.job(job).error_detail or "")
    assert world.tools.steps().count("download") == 2


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("ERROR: [youtube] AAAAAAAAAAA: Private video", ErrorCode.ACCESS_RESTRICTED),
        ("ERROR: [youtube] AAAAAAAAAAA: Video unavailable", ErrorCode.VIDEO_UNAVAILABLE),
        ("ERROR: This video is DRM protected", ErrorCode.DRM_PROTECTED),
    ],
)
def test_hopeless_errors_are_not_retried(world: World, text: str, code: ErrorCode) -> None:
    job = world.add()
    world.tools.fail("probe", text)
    world.run()
    assert problem(world, job) == (JobState.FAILED, code)
    assert world.tools.steps() == ["probe"]


def test_a_stalled_download_is_stopped_and_retried(world: World) -> None:
    job = world.add_ready()

    def stall() -> None:
        world.advance(5)
        world.service.tick()  # The partial file grew, which counts as a sign of life.
        world.advance(179)
        world.service.tick()
        assert world.service._scheduler._active[job.id].reason is None
        world.advance(5)
        world.service.tick()

    world.tools.during("download", stall)
    world.tick()
    assert problem(world, job) == (JobState.RETRY_WAIT, ErrorCode.STALLED)
    world.advance(10)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.tools.resumed_from == [0, 11]


# Normalizing and checking the result


def test_ffmpeg_gets_a_second_chance(world: World) -> None:
    job = world.add_ready(loudness_preset="r128")
    world.tools.fail("normalize", "Error while encoding")
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.tools.steps().count("normalize") == 2


def test_after_ffmpeg_fails_twice_the_download_is_kept(world: World) -> None:
    job = world.add_ready(loudness_preset="r128")
    world.tools.fail("measure", "Error while decoding", times=2)
    world.run()
    assert problem(world, job) == (JobState.FAILED, ErrorCode.FFMPEG_FAILED)
    assert (world.staging(job) / f"{A}.mkv").exists()
    world.service.retry(job.id, loudness_preset=None)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.tools.steps().count("download") == 1


def test_a_failed_job_can_be_saved_without_normalizing(world: World) -> None:
    job = world.add_ready(loudness_preset="r128")
    world.tools.fail("measure", "Error while decoding", times=2)
    world.run()
    world.service.retry(job.id, loudness_preset=LoudnessPreset.OFF)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.tools.steps().count("download") == 1
    [item] = world.items()
    assert item.loudness is not None
    assert item.loudness.status == "off"


def test_silence_is_archived_without_normalizing(world: World) -> None:
    job = world.add_ready(loudness_preset="r128")
    world.tools.loudness["input_i"] = "-inf"
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert "LOUDNESS_SKIPPED" in world.codes(job)
    assert "normalize" not in world.tools.steps()


def wrong_duration(world: World) -> None:
    world.tools.duration = 50


def no_video(world: World) -> None:
    world.tools.streams = world.tools.streams[1:]


def no_audio(world: World) -> None:
    world.tools.streams = world.tools.streams[:1]


def unreadable(world: World) -> None:
    world.tools.fail("inspect", "Invalid data found when processing input", times=2)


@pytest.mark.parametrize("spoil", [wrong_duration, no_video, no_audio, unreadable])
def test_a_bad_file_is_downloaded_once_more_and_never_archived(
    world: World, spoil: Callable[[World], None]
) -> None:
    job = world.add_ready(loudness_preset="off")
    spoil(world)
    world.run()
    assert problem(world, job) == (JobState.FAILED, ErrorCode.VERIFY_FAILED)
    assert world.job(job).error_detail
    assert world.tools.resumed_from == [0, 0], "the second try must start from nothing"
    assert world.media() == []
    assert world.items() == []
    assert not world.staging(job).exists()


def test_a_video_that_never_had_audio_is_archived_with_a_warning(world: World) -> None:
    world.tools.videos[A] = metadata(
        A, formats=[{"format_id": "137", "height": 1080, "vcodec": "avc1", "acodec": "none"}]
    )
    no_audio(world)
    job = world.add(loudness_preset="r128")
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert "NO_AUDIO" in world.codes(job)


def test_a_two_percent_shorter_file_is_not_accepted_but_one_percent_is(world: World) -> None:
    world.tools.videos |= {A: metadata(A, duration=1000), B: metadata(B, duration=1000)}
    world.tools.duration = 991
    good = world.add(A)
    world.run()
    world.tools.duration = 980
    bad = world.add(B)
    world.run()
    assert (world.state(good), world.state(bad)) == (JobState.COMPLETED, JobState.FAILED)


# The order and pace of the queue


def test_downloads_keep_a_gap_and_the_order_of_the_queue(world: World) -> None:
    first, second = world.add_ready(A), world.add_ready(B)
    world.tick()
    assert [world.state(job) for job in (first, second)] == [
        JobState.COMPLETED,
        JobState.QUEUED,
    ]
    world.advance(9)
    assert world.tick() == 0
    world.advance(1)
    assert world.tick() == 1
    assert world.state(second) is JobState.COMPLETED


def test_no_more_downloads_run_at_once_than_the_settings_allow(world: World) -> None:
    world.configure(max_concurrent=2, job_gap_seconds=0)
    for video in (A, B, C):
        world.add_ready(video)
    world.service.tick()
    assert len(world.jobs(JobState.RUNNING)) == 2
    world.service.tick()
    assert len(world.jobs(JobState.RUNNING)) == 2


# Things that should never happen


def test_a_bug_in_one_job_does_not_stop_the_queue(world: World) -> None:
    first, second = world.add_ready(A), world.add_ready(B)

    def explode() -> None:
        raise ZeroDivisionError("a bug")

    world.tools.during("download", explode)
    world.tick()
    assert problem(world, first) == (JobState.RETRY_WAIT, ErrorCode.UNKNOWN)
    world.run()
    assert [world.state(job) for job in (first, second)] == [JobState.COMPLETED] * 2


def test_a_database_error_stops_the_queue_and_leaves_the_file_alone(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = world.add_ready()

    def broken(*_: object) -> None:
        raise DatabaseError("the disk is broken")

    with monkeypatch.context() as patch:
        patch.setattr(world.service._jobs, "set_stage", broken)
        world.tick()
    status = world.service.queue_status
    assert (status.state, status.code) == (QueueState.STOPPED, ErrorCode.DB_ERROR)
    world.advance(60)
    assert world.tick() == 0
    with sqlite3.connect(world.paths.database_file) as raw:
        assert raw.execute("SELECT count(*) FROM jobs").fetchone() == (1,)
    raw.close()
    world.restart()
    world.run()
    assert world.state(job) is JobState.COMPLETED


def test_a_bug_in_the_scheduler_stops_it_in_a_known_state(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> None:
        raise ZeroDivisionError("a bug")

    monkeypatch.setattr(world.service._scheduler, "_watch", broken)
    world.tick()
    assert world.service.queue_status.code == ErrorCode.UNKNOWN


# Missing programs


@pytest.mark.parametrize("missing", ["ffmpeg", "ffprobe"])
def test_t20_a_missing_ffmpeg_holds_the_job_before_any_download(world: World, missing: str) -> None:
    world.tools.installed.discard(missing)
    job = world.add()
    world.run()
    status = world.service.queue_status
    assert (status.state, status.code) == (QueueState.HELD, ErrorCode.FFMPEG_MISSING)
    assert world.state(job) is JobState.QUEUED
    assert world.tools.steps() == ["probe"], "details can still be read"

    world.tools.installed.add(missing)
    world.advance(30)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.service.queue_status.state is QueueState.READY


@pytest.mark.parametrize(
    ("missing", "code"),
    [("yt-dlp", ErrorCode.YTDLP_MISSING), ("deno", ErrorCode.JS_RUNTIME_MISSING)],
)
def test_without_yt_dlp_or_deno_nothing_starts(world: World, missing: str, code: ErrorCode) -> None:
    world.tools.installed.discard(missing)
    job = world.add()
    world.run()
    assert world.service.queue_status.code == code
    assert world.state(job) is JobState.PROBING
    assert world.tools.steps() == []
    world.tools.installed.add(missing)
    assert world.service.check_health().program("yt-dlp").usable
    world.run()
    assert world.state(job) is JobState.COMPLETED


# Trouble with the library folder


def busy(times: int) -> Callable[..., None]:
    """Like antivirus software that holds a new file for a moment."""
    real = FileStore.move_into_place
    left = [times]

    def move(self: FileStore, source: Path, target: Path) -> None:
        if left[0]:
            left[0] -= 1
            raise PermissionError(13, "in use")
        real(self, source, target)

    return move


def test_a_file_held_by_antivirus_is_moved_a_little_later(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = world.add_ready()
    monkeypatch.setattr(FileStore, "move_into_place", busy(5))
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert (len(world.slept), sum(world.slept)) == (5, 10)


def test_a_library_that_stays_locked_fails_the_job_but_keeps_the_file(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = world.add_ready()
    with monkeypatch.context() as patch:
        patch.setattr(FileStore, "move_into_place", busy(6))
        world.run()
    assert problem(world, job) == (JobState.FAILED, ErrorCode.PERMISSION)
    assert world.job(job).final_path is None
    world.service.retry(job.id)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.tools.steps().count("download") == 1


def test_an_unplugged_library_drive_holds_the_download(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = world.add_ready()

    def gone(_folder: Path) -> int:
        raise FileNotFoundError("E:")

    with monkeypatch.context() as patch:
        patch.setattr(world.service._disk, "_free_bytes", gone)
        world.advance(10)
        world.run()
        assert world.service.health().disk.level is DiskLevel.UNAVAILABLE
        assert world.service.health().has_problem
    assert problem(world, job) == (JobState.QUEUED, ErrorCode.PERMISSION)
    world.advance(10)
    world.run()
    assert world.state(job) is JobState.COMPLETED


def test_a_program_that_fails_only_once_is_retried(world: World) -> None:
    job = world.add_ready()
    world.tools.fail(
        "download",
        "WARNING: [youtube] No supported JavaScript runtime could be found",
        "ERROR: [youtube] AAAAAAAAAAA: Requested format is not available",
    )
    assert run_until_later(world, job) == 30
    world.advance(30)
    world.run()
    assert world.state(job) is JobState.COMPLETED


def test_a_job_that_was_waiting_to_retry_can_be_paused_and_cancelled(world: World) -> None:
    job = world.add_ready()
    world.tools.fail("download", RESET)
    world.tick()
    world.service.pause(job.id)
    world.advance(600)
    assert world.tick() == 0
    assert world.state(job) is JobState.PAUSED
    world.service.cancel(job.id)
    assert not world.staging(job).exists()


def test_a_missing_output_file_is_an_error(world: World) -> None:
    job = world.add_ready()
    world.tools.silent_about_file = True
    world.run()
    assert problem(world, job) == (JobState.FAILED, ErrorCode.UNKNOWN)
    assert world.media() == []


def _paused_by_the_user(world: World, job: Job) -> None:
    """A code on a paused job says the app paused it, as for a full disk. This one has none."""
    world.service.pause(job.id)
    paused = world.job(job)
    assert (paused.state, paused.error_code, paused.error_detail) == (JobState.PAUSED, None, None)


def test_a_retry_wait_paused_by_the_user_no_longer_carries_the_old_error(world: World) -> None:
    job = world.add_ready()
    world.tools.fail("download", RESET)
    world.tick()
    assert problem(world, job) == (JobState.RETRY_WAIT, ErrorCode.NETWORK)
    _paused_by_the_user(world, job)
    world.service.resume(job.id)
    world.run()
    assert problem(world, job) == (JobState.COMPLETED, None)


def test_a_download_waiting_for_space_paused_by_the_user_no_longer_says_so(world: World) -> None:
    job = world.add_ready()
    world.free = 5 * GB + 200_000_000
    world.advance(10)
    world.run()
    assert problem(world, job) == (JobState.QUEUED, ErrorCode.DISK_LOW)
    _paused_by_the_user(world, job)
    world.advance(10)
    world.run()
    assert problem(world, job) == (JobState.PAUSED, None), "a paused job is not looked at"
    world.free = 500 * GB
    world.service.resume(job.id)
    world.run()
    assert problem(world, job) == (JobState.COMPLETED, None)
