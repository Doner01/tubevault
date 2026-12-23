"""Whole tasks from start to end, and running the queue."""

from __future__ import annotations

import json
import signal
from pathlib import Path

import pytest

from fakes.terminal import Cli
from fakes.tools import metadata
from fakes.world import GB, A, B, C, link
from tubevault.cli.schema import ArchiveOut, JobsOut
from tubevault.domain.models import JobState
from tubevault.engine.health import DiskStatus
from tubevault.infra.db import DatabaseError

STANDARD = "Standard YouTube License"
CHANNEL = "UC" + "x" * 22
GONE = "ERROR: [youtube] AAAAAAAAAAA: Video unavailable"
BOT = "ERROR: [youtube] AAAAAAAAAAA: Sign in to confirm you're not a bot"
TOO_MANY = "ERROR: unable to download video data: HTTP Error 429: Too Many Requests"


def test_add_run_search_and_export(cli: Cli) -> None:
    added = cli("add", link(A), link(B), "--format", "v720", "--loudness", "off")
    assert added.code == 0
    assert added.out.count("Added") == 2

    ran = cli("run", "--until-idle")
    assert ran.code == 0
    assert "Saved: Lecture AAAAAAAAAAA" in ran.out
    assert "2 saved, 0 failed, 0 need a rights review." in ran.err

    found = cli("archive", "search", "lecture", "--json")
    assert found.code == 0
    archive = ArchiveOut.model_validate_json(found.out)
    assert archive.total == 2
    assert {item.video_id for item in archive.items} == {A, B}
    assert all(item.path.is_file() for item in archive.items)
    assert {(item.format, item.loudness) for item in archive.items} == {("v720", "off")}

    lines = cli.world.library / "archive.jsonl"
    lines.unlink()
    exported = cli("export")
    assert exported.code == 0
    assert "Study notes: 2 of 2 written" in exported.err
    assert len(lines.read_text(encoding="utf-8").splitlines()) == 2


def test_nothing_to_do_ends_at_once(cli: Cli) -> None:
    assert cli("run", "--until-idle").code == 0
    assert cli.world.now.second == 0


@pytest.mark.parametrize(
    ("missing", "message"), [("ffmpeg", "ffmpeg or ffprobe"), ("yt-dlp", "yt-dlp isn't installed")]
)
def test_run_ends_with_3_if_a_program_is_missing(cli: Cli, missing: str, message: str) -> None:
    cli.world.tools.installed.remove(missing)
    cli("add", link(A))
    ran = cli("run", "--until-idle")
    assert ran.code == 3
    assert message in ran.err
    assert "tubevault doctor" in ran.err


def test_run_ends_with_4_if_rights_are_missing_and_says_how_to_go_on(cli: Cli) -> None:
    cli.world.tools.videos[A] = metadata(A, license=STANDARD)
    cli("add", link(A))
    ran = cli("run", "--until-idle")
    assert ran.code == 4
    assert "Needs a rights review: Lecture AAAAAAAAAAA" in ran.out
    assert "--public-domain" in ran.err

    confirmed = cli("add", link(A), "--public-domain", "Published in 1920")
    assert confirmed.code == 0
    assert "Rights confirmed" in confirmed.out
    assert cli("run", "--until-idle").code == 0
    assert cli.world.items()[0].rights_evidence == "Published in 1920"


def test_the_rights_hint_works_as_printed_whatever_quality_was_chosen(cli: Cli) -> None:
    cli.world.tools.videos[A] = metadata(A, license=STANDARD)
    cli("add", link(A), "--format", "best")
    cli("add", link(A), "--format", "v720")
    assert cli("run", "--until-idle").code == 4

    confirmed = cli("add", link(A), "--public-domain", "Published in 1920")
    assert confirmed.code == 0
    assert confirmed.out.count("Rights confirmed") == 2
    assert "Added" not in confirmed.out
    assert "tubevault run" in confirmed.err
    assert cli("run", "--until-idle").code == 0
    assert {item.format_key.value for item in cli.world.items()} == {"best", "v720"}


def test_a_reason_with_another_quality_adds_that_quality(cli: Cli) -> None:
    cli.world.tools.videos[A] = metadata(A, license=STANDARD)
    cli("add", link(A), "--format", "best")
    cli("run", "--until-idle")
    added = cli("add", link(A), "--public-domain", "Published in 1920", "--format", "v720")
    assert "Added" in added.out
    assert cli("run", "--until-idle").code == 4, "the first one still waits for its review"
    assert [item.format_key.value for item in cli.world.items()] == ["v720"]


def test_pausing_a_video_in_review_is_refused_while_the_queue_runs_elsewhere(cli: Cli) -> None:
    cli.world.tools.videos[A] = metadata(A, license=STANDARD)
    cli("add", link(A))
    cli("run", "--until-idle")
    assert cli.world.service.acquire()
    paused = cli("pause", cli.world.jobs()[0].id)
    assert paused.code == 2
    assert "Only a waiting or running download can be paused." in paused.err


def test_run_ends_with_5_if_a_video_fails_even_if_another_needs_review(cli: Cli) -> None:
    cli.world.tools.fail("probe", GONE)
    cli.world.tools.videos[B] = metadata(B, license=STANDARD)
    cli("add", link(A), link(B), link(C))
    ran = cli("run", "--until-idle")
    assert ran.code == 5
    assert "Failed: AAAAAAAAAAA" in ran.out
    assert "no longer available" in ran.out
    assert "1 saved, 1 failed, 1 need a rights review." in ran.err
    assert cli("run", "--until-idle").code == 4, "an old failure is not counted again"


def test_run_ends_with_5_if_youtube_asks_for_verification(cli: Cli) -> None:
    cli.world.tools.fail("download", BOT)
    cli("add", link(A), link(B))
    ran = cli("run", "--until-idle")
    assert ran.code == 5
    assert "asking for verification" in ran.err


def test_run_ends_with_6_if_a_video_does_not_fit(cli: Cli) -> None:
    cli.world.free = 5 * GB + 1
    cli("add", link(A), link(B))
    ran = cli("run", "--until-idle")
    assert ran.code == 6
    assert "Waiting: Lecture AAAAAAAAAAA" in ran.out
    assert "Needs 5.2 GB free" in ran.out
    cli.world.free = 500 * GB
    assert cli("run", "--until-idle").code == 0, "the old reason must not count any more"


def test_run_ends_with_6_if_the_disk_fills_up(cli: Cli) -> None:
    cli("add", link(A))

    def fill_disk() -> None:
        cli.world.free = 2 * GB
        cli.world.advance(5)
        assert cli.opened is not None
        cli.opened.tick()

    cli.world.tools.during("download", fill_disk)
    ran = cli("run", "--until-idle")
    assert ran.code == 6
    assert "Paused: Lecture" in ran.out


def test_run_ends_with_6_if_the_library_cannot_be_read(
    cli: Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli("add", link(A))
    monkeypatch.setattr("tubevault.engine.health.DiskMeter.read", _unreadable)
    assert cli("run", "--until-idle").code == 6


def _unreadable(_self: object) -> DiskStatus:
    return DiskStatus(None, 5 * GB)


def test_run_ends_with_1_if_the_database_fails(cli: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise DatabaseError("disk I/O error")

    cli("add", link(A))
    monkeypatch.setattr("tubevault.engine.scheduler.Scheduler._start_work", fail)
    assert cli("run").code == 1, "it ends even without --until-idle"


def test_run_waits_for_a_rate_limit_to_pass(cli: Cli) -> None:
    cli.world.tools.fail("download", TOO_MANY)
    cli("add", link(A))
    started = cli.world.now
    ran = cli("run", "--until-idle")
    assert ran.code == 0
    assert (cli.world.now - started).total_seconds() >= 900
    assert "limiting requests" in ran.err
    assert "Until " in ran.err
    assert "The queue is running again." in ran.err


def test_only_one_process_runs_the_queue(cli: Cli) -> None:
    assert cli.world.service.acquire()
    ran = cli("run", "--until-idle")
    assert ran.code == 1
    assert "already running" in ran.err


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_stopping_run_keeps_the_download_for_next_time(cli: Cli, number: signal.Signals) -> None:
    before = signal.getsignal(number)
    cli("add", link(A))
    # Raised while yt-dlp is downloading. The command stops it before it ends.
    cli.world.tools.during("download", lambda: signal.raise_signal(number))
    ran = cli("run")
    assert ran.code == 130
    assert "continues from here" in ran.err
    assert signal.getsignal(number) is before
    assert cli("run", "--until-idle").code == 0
    assert len(cli.world.items()) == 1


def test_a_video_saved_just_before_ctrl_c_is_still_shown(cli: Cli) -> None:
    def press_once_it_is_saved() -> None:
        if cli.world.items():
            signal.raise_signal(signal.SIGINT)

    cli("add", link(A))
    cli.while_waiting.extend([press_once_it_is_saved] * 20)
    ran = cli("run")
    assert ran.code == 130
    assert "Saved: Lecture AAAAAAAAAAA" in ran.out


def test_a_second_ctrl_c_ends_at_once(cli: Cli) -> None:
    def press_twice() -> None:
        signal.raise_signal(signal.SIGINT)
        signal.raise_signal(signal.SIGINT)

    cli.while_waiting.append(press_twice)
    assert cli("run").code == 130


def test_ctrl_c_in_any_other_command_is_130(cli: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(*_: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("tubevault.engine.service.Service.check_health", interrupt)
    assert cli("doctor").code == 130


def test_a_terminal_shows_progress_and_a_pipe_does_not(cli: Cli) -> None:
    cli("add", link(A), link(B))
    piped = cli("run", "--until-idle")
    assert "\r" not in piped.out + piped.err
    cli("add", link(C))
    shown = cli("run", "--until-idle", answer="")
    assert "\rStarting: Lecture CCCCCCCCCCC" in shown.err
    assert "\r" not in shown.out


def test_jobs_added_while_it_runs_are_picked_up(cli: Cli) -> None:
    cli("add", link(A))

    def add_beside() -> None:
        cli.world.add(B)

    cli.while_waiting.append(add_beside)
    assert cli("run", "--until-idle").code == 0
    assert len(cli.world.items()) == 2


def test_a_job_paused_from_another_terminal_is_announced(cli: Cli) -> None:
    cli("add", link(A))
    job = cli.world.jobs()[0]
    cli.world.tools.during("download", lambda: _pause_beside(cli, job.id))
    ran = cli("run", "--until-idle")
    assert ran.code == 0
    assert "Paused: Lecture AAAAAAAAAAA" in ran.out
    listed = JobsOut.model_validate_json(cli("list", "--json").out)
    assert [job.state for job in listed.jobs] == [JobState.PAUSED]


def _pause_beside(cli: Cli, job_id: str) -> None:
    """The other process writes its request down. The queue finds it at its next tick."""
    cli.world.service.pause(job_id)
    assert cli.opened is not None
    cli.opened.tick()


def test_adding_a_channel_answers_its_waiting_reviews(cli: Cli) -> None:
    cli.world.tools.videos[A] = metadata(A, license=STANDARD)
    cli.world.tools.videos[B] = metadata(B, license=STANDARD, channel_id="UC" + "y" * 22)
    cli("add", link(A), link(B))
    assert cli("run", "--until-idle").code == 4
    added = cli("channels", "add", CHANNEL, "--yes")
    assert added.code == 0
    assert "Rights confirmed: Lecture AAAAAAAAAAA" in added.err
    assert "BBBBBBBBBBB" not in added.err
    assert cli("run", "--until-idle").code == 4
    assert [item.rights_basis for item in cli.world.items()] == ["own_upload"]


def test_json_is_plain_ascii(cli: Cli) -> None:
    cli.world.tools.videos[A] = metadata(A, title="Лекция 1")
    cli("add", link(A))
    cli("run", "--until-idle")
    out = cli("archive", "search", "лекция", "--json").out
    assert out.isascii()
    assert json.loads(out)["items"][0]["title"] == "Лекция 1"


def test_a_long_list_of_files_is_written_where_it_says(cli: Cli) -> None:
    cli("add", link(A))
    cli("run", "--until-idle")
    lines = cli("archive", "search", "").out.splitlines()
    assert Path(lines[2].strip()).is_file()
