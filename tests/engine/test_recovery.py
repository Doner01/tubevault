"""Starting again after a crash (section 8.4)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psutil
import pytest

from fakes.engine_process import FINALIZE
from fakes.world import A, B, World
from tubevault.domain.models import ControlRequest, Job, JobState
from tubevault.engine import checkpoint
from tubevault.engine.active import Interruption
from tubevault.engine.archiver import Archiver
from tubevault.infra.process import process_started_at, stop_orphan
from tubevault.infra.repositories import DuplicateArchiveItem

MOMENTS = ["download", "merge", "measure", "normalize", "inspect", *FINALIZE]
TESTS = Path(__file__).parents[1]


class Crash(BaseException):
    """Ends the worker at once, like a crash of the whole process."""


def crash(*_: object) -> None:
    raise Crash


def assert_archived_once(world: World, job: Job) -> None:
    assert world.state(job) is JobState.COMPLETED
    [item] = world.items()
    [media] = world.media()
    assert world.service.media_path(item) == media
    assert media.stat().st_size == item.size_bytes
    lines = (world.library / "archive.jsonl").read_text("utf-8").splitlines()
    assert [json.loads(line)["id"] for line in lines] == [item.id]
    assert len(list((world.library / "Study Vault").iterdir())) == 1
    assert item.vault_status == "written"
    assert not world.staging(job).exists()


def kill(pid: int) -> None:
    psutil.Process(pid).kill()


def is_gone(process: psutil.Process) -> bool:
    try:
        return not process.is_running() or process.status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


@pytest.mark.parametrize("moment", MOMENTS)
def test_killing_the_engine_leaves_one_archive_row_and_one_file(
    tmp_path: Path, moment: str
) -> None:
    before = World(tmp_path)
    assert before.service.acquire()
    job = before.add_ready(loudness_preset="r128")
    before.close()

    environment = {**os.environ, "PYTHONPATH": str(TESTS)}
    script = str(TESTS / "fakes" / "engine_process.py")
    with (tmp_path / "engine.log").open("w") as log:
        engine = subprocess.Popen(
            [sys.executable, script, str(tmp_path), moment],
            env=environment,
            stdout=log,
            stderr=log,
        )
        deadline = time.monotonic() + 30
        while not (tmp_path / "marker").exists():
            output = (tmp_path / "engine.log").read_text()
            assert engine.poll() is None, f"the engine ended too early: {output}"
            assert time.monotonic() < deadline, f"the engine never got to {moment}: {output}"
            time.sleep(0.02)
        program = None
        if moment not in FINALIZE:
            program = psutil.Process(int((tmp_path / "program.pid").read_text()))
        kill(int((tmp_path / "engine.pid").read_text()))
        engine.wait(10)

    world = World(tmp_path, first_id=2000, stop_orphan=stop_orphan)
    try:
        crashed = world.job(job)
        assert crashed.state is (
            JobState.COMPLETED if moment == "after_commit" else JobState.RUNNING
        )
        assert world.service.acquire(), "the lock of a killed process must be free"
        if program is not None:
            assert is_gone(program), "the program of a killed engine must be stopped"
        assert not list(world.staging_root.rglob("*.norm.partial.*"))
        world.run()
        if moment == "after_commit":
            # Nothing is left to do for this job, so its folder goes once it is a day old.
            assert world.staging(job).exists()
            world.now = datetime.now(UTC) + timedelta(hours=25)
            world.restart()
        assert_archived_once(world, job)
        assert world.media()[0].read_bytes() == b"media AAAAAAAAAAA normalized"
        # Finished work is not repeated.
        repeated = {"download": 1, "merge": 1}.get(moment, 0)
        assert world.tools.steps().count("download") == repeated
    finally:
        world.close()


def test_t21_a_crash_between_the_move_and_the_commit_recovers_to_one_item(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = world.add_ready()
    with monkeypatch.context() as patch:
        patch.setattr(Archiver, "commit", crash)
        with pytest.raises(Crash):
            world.tick()
    assert len(world.media()) == 1
    assert world.items() == []
    world.restart()
    assert_archived_once(world, job)
    world.restart()
    world.run()
    assert_archived_once(world, job)
    assert world.tools.steps().count("download") == 1


def test_a_file_that_changed_after_the_crash_is_not_trusted(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = world.add_ready()
    with monkeypatch.context() as patch:
        patch.setattr(Archiver, "commit", crash)
        with pytest.raises(Crash):
            world.tick()
    [left] = world.media()
    left.write_bytes(b"something else")
    world.restart()
    assert world.state(job) is JobState.QUEUED
    world.run()
    assert world.state(job) is JobState.COMPLETED
    [item] = world.items()
    assert world.service.media_path(item) != left, "an existing file is never overwritten"
    assert left.read_bytes() == b"something else"


def test_t22_a_reused_pid_is_never_killed() -> None:
    bystander = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], stdout=subprocess.DEVNULL
    )
    try:
        started_at = process_started_at(bystander.pid)
        assert started_at is not None
        assert stop_orphan(bystander.pid, started_at - 3600) is False
        assert bystander.poll() is None
        assert stop_orphan(bystander.pid, started_at) is True
        assert bystander.wait(10) != 0
    finally:
        bystander.kill()
        bystander.wait(10)
    assert process_started_at(bystander.pid) is None
    assert stop_orphan(bystander.pid, started_at) is False


def test_t22_recovery_always_passes_the_creation_time_along(world: World) -> None:
    job = world.add_ready()
    world.tools.during("download", crash)
    with pytest.raises(Crash):
        world.tick()
    pid = world.job(job).worker_pid
    world.restart()
    assert world.orphans == [(pid, 1000.0)]
    assert world.job(job).worker_pid is None
    assert world.codes(job)[-1] == "RECOVERED"
    assert len(world.parts(job)) == 1
    world.run()
    assert world.tools.resumed_from == [0, 11]


def test_an_unknown_creation_time_means_the_process_is_left_alone(tmp_path: Path) -> None:
    world = World(tmp_path, process_started_at=lambda _pid: None)
    assert world.service.acquire()
    job = world.add_ready()
    world.tools.during("download", crash)
    with pytest.raises(Crash):
        world.tick()
    world.restart()
    assert world.orphans == []
    assert world.state(job) is JobState.QUEUED
    world.close()


@pytest.mark.parametrize(
    ("request_", "state"),
    [(ControlRequest.CANCEL, JobState.CANCELLED), (ControlRequest.PAUSE, JobState.PAUSED)],
)
def test_a_request_made_before_the_crash_is_still_honoured(
    world: World, request_: ControlRequest, state: JobState
) -> None:
    job = world.add_ready()

    def ask_and_crash() -> None:
        world.service._jobs.request_control(job.id, request_)
        crash()

    world.tools.during("download", ask_and_crash)
    with pytest.raises(Crash):
        world.tick()
    world.restart()
    assert world.state(job) is state
    assert bool(world.parts(job)) is (state is JobState.PAUSED)


def test_a_crash_while_reading_details_just_reads_them_again(world: World) -> None:
    job = world.add()
    world.tools.during("probe", crash)
    with pytest.raises(Crash):
        world.tick()
    world.restart()
    assert len(world.orphans) == 1
    assert world.job(job).worker_pid is None
    world.run()
    assert world.state(job) is JobState.COMPLETED


def test_exports_are_repaired_at_the_next_start(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise PermissionError("OneDrive holds the file")

    job = world.add_ready()
    with monkeypatch.context() as patch:
        patch.setattr("tubevault.export.jsonl.append", refuse)
        patch.setattr("tubevault.export.vault.write_note", refuse)
        world.run()
    assert world.state(job) is JobState.COMPLETED, "a failed export never fails the job"
    assert world.codes(job).count("EXPORT_FAILED") == 2
    assert world.items()[0].vault_status == "pending"
    world.restart()
    assert_archived_once(world, job)


def test_old_staging_is_swept_but_open_jobs_keep_theirs(world: World) -> None:
    job = world.add_ready()
    world.tools.during("download", lambda: world.service.pause(job.id))
    world.run()
    old, recent = (world.staging_root / f"{'0' * 8}-0000-4000-8000-{n:012d}" for n in (901, 902))
    mine = world.staging_root / "my folder"
    for folder in (old, recent, mine):
        folder.mkdir()
        (folder / "file").write_text("x")
    stamp = (world.now - timedelta(hours=25)).timestamp()
    for path in (old / "file", mine / "file", *world.staging(job).rglob("*")):
        os.utime(path, (stamp, stamp))
    os.utime(recent / "file", (world.now.timestamp(), world.now.timestamp()))
    world.restart()
    assert not old.exists()
    assert recent.exists()
    assert mine.exists()
    assert world.parts(job)


def test_closing_stops_a_download_and_the_next_start_continues_it(world: World) -> None:
    job = world.add_ready()

    def close() -> None:
        scheduler = world.service._scheduler
        scheduler._closing = True
        scheduler._interrupt_all(Interruption.SHUTDOWN)

    world.tools.during("download", close)
    world.tick()
    assert world.state(job) is JobState.QUEUED
    assert world.codes(job)[-1] == "STOPPED"
    world.service.close()
    world.service = world.open()
    assert world.service.acquire()
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.tools.resumed_from == [0, 11]


def test_two_versions_of_a_video_get_their_own_file_and_note(world: World) -> None:
    world.add(A, loudness_preset="off")
    world.run()
    world.add(A, loudness_preset="r128")
    world.add(B)
    world.run()
    assert len(world.items()) == len(world.media()) == 3
    assert len({item.vault_rel_path for item in world.items()}) == 3
    assert len({item.rel_path for item in world.items()}) == 3


def test_a_crash_before_the_duplicate_check_never_archives_twice(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The file is in the library, and so is an archive row for it made some other way."""
    job = world.add_ready(loudness_preset="r128")
    with monkeypatch.context() as patch:
        patch.setattr(Archiver, "commit", crash)
        with pytest.raises(Crash):
            world.tick()
    [media] = world.media()
    with monkeypatch.context() as patch:
        patch.setattr(Archiver, "commit", duplicate)
        world.restart()
    assert world.state(job) is JobState.QUEUED
    assert world.media() == [media], "recovery never deletes a file in the library"
    said = [r.getMessage() for r in caplog.records if r.name == "tubevault.engine.recovery"]
    assert len(said) == 1
    assert job.id in said[0]
    assert media.name in said[0]


def test_a_damaged_checkpoint_is_ignored_and_the_log_says_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert checkpoint.load(tmp_path) is None
    assert caplog.records == [], "a job that has not finished anything is not a problem"
    (tmp_path / "checkpoint.json").write_text("{ not json")
    assert checkpoint.load(tmp_path) is None
    assert [(r.levelname, str(tmp_path) in r.getMessage()) for r in caplog.records] == [
        ("WARNING", True)
    ]


def duplicate(*_: object) -> None:
    raise DuplicateArchiveItem


def test_a_failed_recovery_gives_the_lock_back(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.service.close()
    world.service = world.open()
    with monkeypatch.context() as patch:
        patch.setattr(world.service._recovery, "run", crash)
        with pytest.raises(Crash):
            world.service.acquire()
    assert world.service.acquire()
