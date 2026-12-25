"""The service as a whole: threads, two processes at once, settings, logs and updates."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from fakes.world import A, B, World
from tubevault.domain.models import ControlRequest, JobState
from tubevault.engine.events import (
    ArchiveChanged,
    DiskChanged,
    Event,
    EventBus,
    HealthChanged,
    JobProgressed,
    QueueChanged,
    QueueState,
    QueueStatus,
)
from tubevault.engine.service import Refused, Service, UpdateResult
from tubevault.infra.lock import EngineLock
from tubevault.infra.process import ProcessRunner
from tubevault.infra.updater import UpdateFailed


def second(world: World) -> Service:
    """The command line, running beside the window."""
    return Service(
        world.paths,
        default_library=world.library,
        runner=world.tools,
        runtime=world.runtime(),
        which=world.tools.which,
    )


def test_the_queue_runs_in_the_background_with_real_threads(world: World) -> None:
    world.service.close()
    threads = replace(
        world.runtime(),
        start_worker=lambda name, work: threading.Thread(target=work, name=name).start(),
        start_helper=lambda name, work: threading.Thread(target=work, name=name).start(),
    )
    service = Service(
        world.paths,
        default_library=world.library,
        runner=world.tools,
        runtime=threads,
        which=world.tools.which,
    )
    world.service = service
    done = threading.Event()
    service.subscribe(lambda event: done.set() if isinstance(event, ArchiveChanged) else None)
    assert service.start()
    assert service.start(), "starting twice is harmless"
    job = world.add()
    assert done.wait(20)
    service.close()
    world.service = world.open()
    assert world.state(job) is JobState.COMPLETED


def test_closing_waits_for_a_running_download(world: World) -> None:
    world.service.close()
    started, stopped = threading.Event(), threading.Event()
    service = Service(
        world.paths,
        default_library=world.library,
        runner=world.tools,
        runtime=replace(
            world.runtime(),
            start_worker=lambda name, work: threading.Thread(target=work, name=name).start(),
        ),
        which=world.tools.which,
    )
    world.service = service

    def wait_until_stopped() -> None:
        started.set()
        while service._scheduler._active[job.id].reason is None:
            stopped.wait(0.01)

    world.tools.during("download", wait_until_stopped)
    service.start()
    job = world.add()
    assert started.wait(20)
    service.close()
    world.service = world.open()
    assert world.state(job) is JobState.QUEUED
    assert world.service.acquire(), "closing must free the lock"


def test_only_one_process_runs_the_queue(world: World) -> None:
    other = second(world)
    assert other.acquire() is False
    assert other.start() is False
    world.service.close()
    assert other.acquire() is True
    other.close()
    world.service = world.open()


def test_another_process_can_pause_and_cancel_what_runs_here(world: World) -> None:
    first, waiting = world.add_ready(A), world.add_ready(B)
    other = second(world)

    def from_the_command_line() -> None:
        other.pause(first.id)
        other.cancel(waiting.id)
        assert world.job(first).control_request is ControlRequest.PAUSE
        assert world.state(first) is JobState.RUNNING
        world.service.tick()

    world.tools.during("download", from_the_command_line)
    world.run()
    assert world.state(first) is JobState.PAUSED
    assert world.state(waiting) is JobState.CANCELLED
    other.resume(first.id)
    world.advance(10)
    world.run()
    assert world.state(first) is JobState.COMPLETED
    other.close()


def test_an_impossible_request_from_another_process_is_dropped(world: World) -> None:
    job = world.add()
    other = second(world)
    # Details are still to be read, which can't be paused.
    with pytest.raises(Refused, match="Only a waiting or running download"):
        other.pause(job.id)
    assert world.job(job).control_request is None
    # The state may also change after the other process looked at it.
    other._jobs.request_control(job.id, ControlRequest.PAUSE)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.job(job).control_request is None
    other.close()


def test_without_a_running_queue_requests_take_effect_at_once(world: World) -> None:
    job = world.add_ready()
    world.service.close()
    world.service = world.open()
    world.service.pause(job.id)
    assert world.state(job) is JobState.PAUSED
    world.service.cancel(job.id)
    assert world.state(job) is JobState.CANCELLED
    assert world.service.acquire(), "the lock is only borrowed"


def test_a_setting_changed_by_another_process_is_noticed(world: World) -> None:
    other = second(world)
    changed = other.settings.model_validate(other.settings.model_dump() | {"max_concurrent": 3})
    other.save_settings(changed)
    assert world.service.settings.max_concurrent != 3
    world.tick()
    assert world.service.settings.max_concurrent == 3
    other.close()


def test_the_library_does_not_move_while_a_download_runs(world: World, tmp_path: Path) -> None:
    job = world.add_ready()
    elsewhere = tmp_path / "elsewhere"

    def move() -> None:
        with pytest.raises(Refused, match="Pause running downloads"):
            world.configure(library_dir=elsewhere)
        other = second(world)
        other.save_settings(
            other.settings.model_validate(other.settings.model_dump() | {"library_dir": elsewhere})
        )
        other.close()
        world.service.tick()
        assert world.service.settings.library_dir == world.library

    world.tools.during("download", move)
    world.tick()
    assert world.state(job) is JobState.COMPLETED
    assert world.media()
    world.tick()
    assert world.service.settings.library_dir == elsewhere


def test_a_damaged_settings_file_is_reported(world: World) -> None:
    world.service.close()
    world.paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
    world.paths.settings_file.write_text("{ not json")
    world.service = world.open()
    assert world.service.corrupt_settings_copy is not None
    assert world.service.corrupt_settings_copy.read_text() == "{ not json"


def test_listeners_hear_about_progress_health_and_the_archive(world: World) -> None:
    world.add(loudness_preset="r128")
    world.run()
    kinds = {type(event) for event in world.events}
    assert {JobProgressed, HealthChanged, DiskChanged, ArchiveChanged} <= kinds
    percents = [e.progress.percent for e in world.events if isinstance(e, JobProgressed)]
    assert percents[-1] == 50


def test_a_broken_listener_hurts_nobody_else() -> None:
    bus, heard = EventBus(), list[Event]()

    def broken(_event: Event) -> None:
        raise ZeroDivisionError("a bug in the window")

    bus.subscribe(broken)
    leave = bus.subscribe(heard.append)
    event = QueueChanged(QueueStatus())
    bus.publish(event)
    leave()
    leave()
    bus.publish(event)
    assert heard == [event]


def test_the_log_shows_its_last_lines(world: World) -> None:
    job = world.add()
    assert world.service.read_log(job.id) == []
    world.run()
    everything = world.service.read_log(job.id)
    assert len(everything) > 3
    assert world.service.read_log(job.id, tail=2) == everything[-2:]
    assert world.service.read_log(job.id, tail=0) == []


Updater = Callable[[ProcessRunner, Path], UpdateResult]


def with_updater(world: World, updater: Updater) -> None:
    world.service.close()
    world.service = Service(
        world.paths,
        default_library=world.library,
        runner=world.tools,
        runtime=world.runtime(),
        which=world.tools.which,
        updater=updater,
    )
    assert world.service.acquire()


def test_yt_dlp_is_only_updated_while_nothing_runs(world: World) -> None:
    folders: list[Path] = []

    def update(_runner: ProcessRunner, folder: Path) -> UpdateResult:
        folders.append(folder)
        world.service.tick()
        assert world.workers == [], "the queue must wait for the update"
        return UpdateResult("2026.12.12", folder / "yt-dlp")

    with_updater(world, update)
    job = world.add_ready()

    def try_now() -> None:
        with pytest.raises(Refused, match="Wait until nothing is running"):
            world.service.update_ytdlp()

    world.tools.during("download", try_now)
    world.run()
    assert world.state(job) is JobState.COMPLETED
    world.add(B)
    world.service.update_ytdlp()
    assert folders == [world.paths.binaries_dir]
    world.run()
    assert len(world.items()) == 2


def test_other_buttons_work_during_an_update(world: World) -> None:
    def update(_runner: ProcessRunner, folder: Path) -> UpdateResult:
        pausing = threading.Thread(target=lambda: world.service.pause(job.id), daemon=True)
        pausing.start()
        pausing.join(1)
        assert not pausing.is_alive(), "pausing must not wait for the update"
        return UpdateResult("2026.12.12", folder / "yt-dlp")

    with_updater(world, update)
    job = world.add_ready()
    world.service.update_ytdlp()
    assert world.state(job) is JobState.PAUSED


def test_a_failed_update_is_explained_and_the_queue_goes_on(world: World) -> None:
    def update(_runner: ProcessRunner, _folder: Path) -> UpdateResult:
        raise UpdateFailed("The download is damaged.")

    with_updater(world, update)
    with pytest.raises(Refused, match="damaged"):
        world.service.update_ytdlp()
    world.add()
    world.run()
    assert len(world.items()) == 1


def test_yt_dlp_is_not_updated_under_another_process(world: World) -> None:
    other = second(world)
    with pytest.raises(Refused, match="already running"):
        other.update_ytdlp()
    other.close()


def test_exports_can_be_rebuilt_and_problems_are_listed(world: World) -> None:
    for video in (A, B):
        world.add(video)
    world.run()
    journal = world.library / "archive.jsonl"
    journal.write_text("damaged")
    note = world.library / (world.items()[0].vault_rel_path or "")
    note.write_text("all mine now")
    report = world.service.rebuild_exports()
    assert (report.items, report.notes_written, len(report.note_problems)) == (2, 1, 1)
    assert note.read_text() == "all mine now"
    assert note.with_name(f"{note.stem}.new.md").exists()
    assert len(journal.read_text("utf-8").splitlines()) == 2
    assert world.service.rebuild_exports(notes=False).note_problems == ()


def test_the_lock_can_be_taken_again_after_its_release(tmp_path: Path) -> None:
    one, two = EngineLock(tmp_path / "engine.lock"), EngineLock(tmp_path / "engine.lock")
    assert one.acquire()
    assert one.acquire()
    assert not two.acquire()
    one.release()
    one.release()
    assert two.acquire()
    two.release()


def test_the_queue_starts_ready(world: World) -> None:
    assert world.service.queue_status.state is QueueState.READY


def test_a_change_to_the_settings_keeps_what_another_process_saved(world: World) -> None:
    other = second(world)
    world.configure(disk_reserve_gb=7)
    assert other.add_own_channel("UC" + "z" * 22)
    assert not other.add_own_channel("UC" + "z" * 22)
    other.acknowledge_terms()
    world.service.tick()
    settings = world.service.settings
    assert settings.disk_reserve_gb == 7
    assert settings.own_channel_ids == ("UC" + "z" * 22,)
    assert settings.tos_acknowledged_at == world.now
    with pytest.raises(Refused, match="not valid"):
        other.add_own_channel("my channel")
    other.close()


def test_the_queue_is_not_at_rest_while_ytdlp_is_replaced(world: World) -> None:
    world.add()
    world.service.tick()
    assert world.service.standstill() is None, "a worker is running"
    world.run()
    assert world.service.standstill() is not None
    with world.service._scheduler.reserved():
        assert world.service.standstill() is None


def test_changing_one_setting_keeps_what_another_process_saved_since(world: World) -> None:
    other = second(world)
    assert world.service.settings.own_channel_ids == ()
    assert other.add_own_channel("UC" + "z" * 22)

    world.service.change_settings(max_concurrent=3, job_gap_seconds=0)
    for service in (world.service, second(world)):
        settings = service.settings
        assert settings.own_channel_ids == ("UC" + "z" * 22,), "a stale copy was saved over it"
        assert (settings.max_concurrent, settings.job_gap_seconds) == (3, 0)
        if service is not world.service:
            service.close()

    with pytest.raises(Refused, match="not valid"):
        world.service.change_settings(max_concurrent=9)
    assert world.service.settings.max_concurrent == 3
    other.close()
