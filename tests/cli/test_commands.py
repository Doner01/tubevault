"""Each command by itself: what it prints, what it refuses and how it ends."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
import typer

from fakes.terminal import Cli
from fakes.tools import metadata
from fakes.world import GB, NOW, A, B, C, link
from tubevault import __version__
from tubevault.cli.adding import parse_ranges, pick
from tubevault.cli.doctor import install_hint
from tubevault.cli.exits import ExitCode, exit_code
from tubevault.cli.schema import DoctorOut, JobsOut, LogOut, PlaylistOut
from tubevault.cli.text import clean, duration, progress, short_ids, size
from tubevault.domain.errors import ErrorCode
from tubevault.domain.models import Job, JobState, Progress, RightsBasis, Stage
from tubevault.engine.service import BinaryHealth, HealthStatus, Service, UpdateResult
from tubevault.infra.db import DatabaseError
from tubevault.infra.updater import UpdateFailed

CHANNEL = "UC" + "x" * 22
PLAYLIST = "https://www.youtube.com/playlist?list=PL" + "a" * 32
GONE = "ERROR: [youtube] AAAAAAAAAAA: Video unavailable"


def with_playlist(cli: Cli, *videos: str) -> None:
    entries = [{"id": video, "title": f"Lecture {video}", "duration": 65} for video in videos]
    cli.world.tools.playlist = {"id": "PL" + "a" * 32, "title": "Course", "entries": entries}


def failed_job(cli: Cli) -> Job:
    cli.world.tools.fail("probe", GONE)
    cli("add", link(A))
    assert cli("run", "--until-idle").code == 5
    return cli.world.jobs(JobState.FAILED)[0]


# Usage


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["archive"],
        ["nonsense"],
        ["add"],
        ["add", link(A), "--format", "8k"],
        ["add", link(A), "--loudness", "deafening"],
        ["add", "https://example.com/watch?v=AAAAAAAAAAA"],
        ["add", PLAYLIST],
        ["add", link(A), "--format", "a_mp3", "--container", "mkv"],
        ["add", link(A), "--public-domain", " "],
        ["add", link(A), link(B), "--public-domain", "Old"],
        ["batch", "no such file.txt"],
        ["playlist", link(A)],
        ["playlist", PLAYLIST, "--select", "5-1"],
        ["playlist", PLAYLIST, "--select", "1", "--all"],
        ["playlist", PLAYLIST, "--all", "--json"],
        ["playlist", PLAYLIST, "--select", "7"],
        ["list", "--state", "asleep"],
        ["log", "12345678"],
        ["log", "12345678", "--follow", "--json"],
        ["pause", "12345678"],
        ["resume", "12345678"],
        ["cancel", "12345678"],
        ["retry", "12345678"],
        ["archive", "search"],
        ["archive", "search", "x", "--limit", "0"],
        ["channels", "add", CHANNEL],
        ["channels", "add", "my channel", "--yes"],
    ],
    ids=" ".join,
)
def test_bad_usage_is_2_and_changes_nothing(cli: Cli, argv: list[str]) -> None:
    with_playlist(cli, A)
    result = cli(*argv)
    assert result.code == 2
    assert result.err
    assert result.out == ""
    assert cli.world.jobs() == []
    assert cli.world.service.settings.own_channel_ids == ()


def test_help_and_version_do_not_open_anything(cli: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.world, "open", None)
    assert cli("--version").out == f"tubevault {__version__}\n"
    shown = cli("--help")
    assert shown.code == 0
    for command in ("add", "batch", "playlist", "list", "log", "run", "doctor", "export"):
        assert f"\n  {command} " in shown.out
    assert cli("add", "-h").code == 0


def test_help_never_calls_a_download_legal(cli: Cli) -> None:
    pages = [cli(*words, "--help").out for words in ([], ["add"], ["run"], ["channels", "add"])]
    assert not any(word in page.lower() for page in pages for word in ("legal", "complian"))


# The notice about YouTube's terms


@pytest.mark.parametrize(
    "argv", [["add", link(A)], ["playlist", PLAYLIST], ["run"], ["retry", "1234"], ["resume", "1"]]
)
def test_the_notice_comes_before_anything_else(new_cli: Cli, argv: list[str]) -> None:
    result = new_cli(*argv)
    assert result.code == 2
    assert "Terms of Service separately restrict" in result.err
    assert new_cli.world.jobs() == []
    assert new_cli.world.tools.calls == []


def test_the_notice_is_shown_once(new_cli: Cli) -> None:
    declined = new_cli("add", link(A), answer="\n")
    assert declined.code == 2
    assert new_cli.world.jobs() == []
    accepted = new_cli("add", link(A), answer="y\n")
    assert accepted.code == 0
    assert "Terms of Service" in accepted.err
    again = new_cli("add", link(B))
    assert again.code == 0
    assert "Terms of Service" not in again.err


def test_reading_needs_no_notice(new_cli: Cli) -> None:
    for argv in (["list"], ["doctor"], ["archive", "search", ""], ["export"]):
        assert new_cli(*argv).code == 0


# Adding


def test_adding_twice_and_adding_what_is_saved(cli: Cli) -> None:
    cli("add", link(A))
    again = cli("add", link(A))
    assert (again.code, "Already in the queue" in again.out) == (0, True)
    cli("run", "--until-idle")
    saved = cli("add", link(A))
    assert (saved.code, "Already saved: Lecture" in saved.out) == (0, True)


def test_one_bad_link_does_not_stop_the_others(cli: Cli) -> None:
    result = cli("add", "nonsense", link(A))
    assert result.code == 2
    assert "nonsense: " in result.err
    assert len(cli.world.jobs()) == 1


def test_options_come_from_the_settings_unless_given(cli: Cli) -> None:
    cli.world.configure(default_format="v480", default_container="mp4", loudness_preset="loud")
    cli("add", link(A))
    cli("add", link(B), "--format", "a_opus", "--loudness", "off")
    chosen = [(job.format_key, job.container, job.loudness_preset) for job in cli.world.jobs()]
    assert chosen == [("v480", "mp4", "loud"), ("a_opus", "opus", "off")]


def test_a_reason_for_a_video_that_is_not_in_review_is_not_silently_lost(cli: Cli) -> None:
    cli("add", link(A))
    result = cli("add", link(A), "--public-domain", "Old")
    assert result.code == 0
    assert "The reason was not saved" in result.err


def test_a_video_link_that_names_a_playlist_says_so(cli: Cli) -> None:
    result = cli("add", f"{link(A)}&list=PL{'a' * 32}")
    assert "also names a playlist" in result.err


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_batch_reads_files_from_any_windows_editor(cli: Cli, tmp_path: Path, encoding: str) -> None:
    file = tmp_path / "links.txt"
    text = f"# Лекции\r\n\r\n{link(A)}  # first\r\n{link(B)}#t=5\r\n  # nothing\r\n"
    file.write_bytes(text.encode(encoding))
    result = cli("batch", str(file))
    assert result.code == 0
    assert [job.video_id for job in cli.world.jobs()] == [A, B]
    assert len({job.batch_id for job in cli.world.jobs()}) == 1


def test_batch_reports_bad_lines_and_adds_the_rest(cli: Cli, tmp_path: Path) -> None:
    file = tmp_path / "links.txt"
    file.write_text(f"nonsense\n{link(A)}\n{PLAYLIST}\n")
    result = cli("batch", str(file))
    assert result.code == 2
    assert "nonsense: " in result.err
    assert "playlist, not a video" in result.err
    assert len(cli.world.jobs()) == 1


@pytest.mark.parametrize("content", [b"\xff\xfe\x00", b"caf\xe9"])
def test_batch_refuses_a_file_it_cannot_read(cli: Cli, tmp_path: Path, content: bytes) -> None:
    file = tmp_path / "links.txt"
    file.write_bytes(content)
    result = cli("batch", str(file))
    assert result.code == 2
    assert "UTF-8" in result.err


def test_an_empty_batch_is_bad_usage(cli: Cli, tmp_path: Path) -> None:
    file = tmp_path / "links.txt"
    file.write_text("# nothing\n")
    assert cli("batch", str(file)).code == 2


# Playlists


def test_a_playlist_is_only_listed_until_something_is_chosen(cli: Cli) -> None:
    with_playlist(cli, A, B, C)
    listed = cli("playlist", PLAYLIST)
    assert listed.code == 0
    assert "   2      1:05  Lecture BBBBBBBBBBB" in listed.out
    assert "--select" in listed.err
    assert cli.world.jobs() == []
    document = PlaylistOut.model_validate_json(cli("playlist", PLAYLIST, "--json").out)
    assert [(entry.number, entry.video_id) for entry in document.entries] == [
        (1, A),
        (2, B),
        (3, C),
    ]


@pytest.mark.parametrize(
    ("choice", "videos"), [(["--all"], [A, B, C]), (["--select", "3,1-2,1"], [C, A, B])]
)
def test_chosen_playlist_videos_are_added(cli: Cli, choice: list[str], videos: list[str]) -> None:
    with_playlist(cli, A, B, C)
    result = cli("playlist", PLAYLIST, *choice, "--format", "v720")
    assert result.code == 0
    assert [job.video_id for job in cli.world.jobs()] == videos
    assert {job.format_key for job in cli.world.jobs()} == {"v720"}


def test_a_playlist_needs_ytdlp(cli: Cli) -> None:
    cli.world.tools.installed.remove("yt-dlp")
    assert cli("playlist", PLAYLIST).code == 3


def test_a_playlist_that_fails_is_1(cli: Cli) -> None:
    cli.world.tools.fail("playlist", GONE)
    assert cli("playlist", PLAYLIST).code == 1


@pytest.mark.parametrize("text", ["", "a", "1-", "-3", "0", "1,,2", "3-1", "1-2-3", "9999999", "²"])
def test_bad_selections(text: str) -> None:
    with pytest.raises(typer.BadParameter):
        parse_ranges(text)


def test_a_selection_keeps_its_order_and_must_fit() -> None:
    assert pick(parse_ranges(" 4 , 1 - 3,2"), 4) == [4, 1, 2, 3]
    with pytest.raises(typer.BadParameter, match="has 4 videos"):
        pick(parse_ranges("1-5"), 4)


# The queue


def test_list_hides_what_is_done(cli: Cli) -> None:
    failed_job(cli)
    cli("add", link(B))
    cli("run", "--until-idle")
    shown = cli("list")
    assert "failed" in shown.out
    assert "no longer available" in shown.out
    assert "Lecture BBBBBBBBBBB" not in shown.out
    done = cli("list", "--state", "completed", "--state", "cancelled", "--json")
    jobs = JobsOut.model_validate_json(done.out).jobs
    assert [(job.video_id, job.state) for job in jobs] == [(B, JobState.COMPLETED)]
    assert "metadata" not in done.out


def test_list_shows_how_far_a_running_download_is(cli: Cli) -> None:
    assert cli.world.service.acquire()
    cli.world.add_ready()
    shown: list[str] = []
    cli.world.tools.during("measure", lambda: shown.append(cli("list").out))
    cli.world.run()
    assert "running" in shown[0]
    assert "Measuring loudness" in shown[0]


def test_an_empty_list_says_so_without_touching_stdout(cli: Cli) -> None:
    result = cli("list")
    assert (result.code, result.out, result.err) == (0, "", "Nothing to show.\n")


def test_pause_resume_cancel(cli: Cli) -> None:
    job = cli.world.add_ready()
    assert "Paused: Lecture" in cli("pause", job.id).err
    assert cli.world.state(job) is JobState.PAUSED
    assert cli("resume", job.id.upper()).code == 0
    assert cli.world.state(job) is JobState.QUEUED
    assert "Cancelled: Lecture" in cli("cancel", job.id).err
    assert cli.world.state(job) is JobState.CANCELLED
    refused = cli("resume", job.id)
    assert (refused.code, refused.out) == (2, "")
    assert "Only a paused download can be resumed." in refused.err


def test_a_request_to_a_running_queue_is_passed_on(cli: Cli) -> None:
    assert cli.world.service.acquire()
    job = cli.world.add_ready()
    assert "Pausing: Lecture" in cli("pause", job.id).err
    assert "Cancelling: Lecture" in cli("cancel", job.id).err


def test_retry_with_another_format(cli: Cli) -> None:
    job = failed_job(cli)
    assert cli("retry", job.id, "--format", "v720", "--loudness", "off").code == 0
    assert (cli.world.job(job).format_key, cli.world.job(job).loudness_preset) == ("v720", "off")
    assert cli("run", "--until-idle").code == 0


def test_an_id_can_be_shortened_unless_it_is_ambiguous(cli: Cli) -> None:
    first, _ = cli.world.add(A), cli.world.add(B)
    ambiguous = cli("pause", first.id[:8])
    assert ambiguous.code == 2
    assert "More than one job" in ambiguous.err
    assert cli("log", first.id[:-1]).code == 2
    assert cli("log", first.id).code == 0


def test_short_ids_name_only_one_job() -> None:
    ids = ["aaaaaaaaaa1x", "aaaaaaaaaa2x", "bbbbbbbbbbbx"]
    assert short_ids(ids) == {
        ids[0]: "aaaaaaaaaa1",
        ids[1]: "aaaaaaaaaa2",
        ids[2]: "bbbbbbbb",
    }


# Logs


def test_log_shows_events_and_output(cli: Cli) -> None:
    job = failed_job(cli)
    shown = cli("log", job.id)
    assert shown.code == 0
    assert GONE in shown.out
    assert "2026-12-22T11:4" in shown.out
    assert GONE not in cli("log", job.id, "--tail", "0").out
    document = LogOut.model_validate_json(cli("log", job.id, "--json").out)
    assert GONE in document.lines
    assert document.job.id == job.id
    assert document.events


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["unix", "windows"])
def test_log_follows_a_job_to_its_end(cli: Cli, newline: str) -> None:
    assert cli.world.service.acquire()
    job = cli.world.add(A)
    path = cli.world.paths.job_log(job.id)

    def write(text: str) -> Callable[[], None]:
        def act() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline=newline) as handle:
                handle.write(text)

        return act

    def finish() -> None:
        write("last\n")()
        cli.world.service.cancel(job.id)

    cli.while_waiting += [write("first\nsec"), write("ond\n"), finish]
    result = cli("log", job.id, "--follow")
    assert result.code == 0
    lines = result.out.splitlines()
    assert [line for line in lines if line in ("first", "second", "last")] == [
        "first",
        "second",
        "last",
    ]
    assert sum("Cancelled" in line for line in lines) == 1


def test_following_a_finished_job_just_shows_its_log(cli: Cli) -> None:
    job = failed_job(cli)
    shown = cli("log", job.id, "--follow", "--tail", "1")
    assert shown.code == 0
    assert shown.out.count(GONE) == 1


# Channels


@pytest.mark.parametrize(("answer", "code", "count"), [("y\n", 0, 1), ("n\n", 2, 0), ("", 2, 0)])
def test_a_channel_needs_a_confirmation(cli: Cli, answer: str, code: int, count: int) -> None:
    result = cli("channels", "add", CHANNEL, answer=answer)
    assert "Do you control the channel" in result.err
    assert result.code == code
    with closing(cli.world.open()) as reopened:
        assert len(reopened.settings.own_channel_ids) == count


def test_the_confirmation_is_asked_once(cli: Cli) -> None:
    cli("channels", "add", CHANNEL, "--yes")
    again = cli("channels", "add", CHANNEL)
    assert again.code == 0
    with closing(cli.world.open()) as reopened:
        assert reopened.settings.own_channel_ids == (CHANNEL,)


def test_a_review_answered_elsewhere_does_not_stop_the_others(
    cli: Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    for video in (A, B):
        cli.world.tools.videos[video] = metadata(video, license="Standard YouTube License")
    cli("add", link(A), link(B))
    cli("run", "--until-idle")
    original = Service.set_rights
    calls: list[str] = []

    def answered(self: Service, job_id: str, basis: RightsBasis, evidence: str | None) -> Job:
        calls.append(job_id)
        if len(calls) == 1:
            self.cancel(job_id)
        return original(self, job_id, basis, evidence)

    monkeypatch.setattr(Service, "set_rights", answered)
    result = cli("channels", "add", CHANNEL, "--yes")
    assert result.code == 0
    assert "not waiting for a rights review" in result.err
    assert "Rights confirmed: Lecture BBBBBBBBBBB" in result.err


# Library


def test_search_text_and_limits(cli: Cli) -> None:
    cli("add", link(A), link(B))
    cli("run", "--until-idle")
    limited = cli("archive", "search", "lecture", "--limit", "1")
    assert "1 of 2 shown." in limited.err
    assert "Example Channel, 1:40, v1080" in limited.out
    cli.world.media()[1].unlink()
    assert "The file is missing." in cli("archive", "search", "").out
    nothing = cli("archive", "search", "nonsense")
    assert (nothing.code, nothing.out, nothing.err) == (0, "", "0 found.\n")


@pytest.mark.parametrize(
    ("flags", "jsonl", "notes"),
    [
        ([], True, True),
        (["--vault"], False, True),
        (["--jsonl"], True, False),
        (["--vault", "--jsonl"], True, True),
    ],
)
def test_export_writes_what_was_asked(cli: Cli, flags: list[str], jsonl: bool, notes: bool) -> None:
    cli("add", link(A))
    cli("run", "--until-idle")
    note = next(cli.world.library.rglob("*.md"))
    lines = cli.world.library / "archive.jsonl"
    note.unlink()
    lines.unlink()
    result = cli("export", *flags)
    assert result.code == 0
    assert (lines.exists(), note.exists()) == (jsonl, notes)
    assert ("archive.jsonl" in result.err, "Study notes" in result.err) == (jsonl, notes)


def test_export_says_which_notes_it_left_alone(cli: Cli) -> None:
    cli("add", link(A))
    cli("run", "--until-idle")
    note = next(cli.world.library.rglob("*.md"))
    note.write_text("I removed the markers.", encoding="utf-8")
    result = cli("export", "--vault")
    assert result.code == 1
    assert "Left unchanged: " in result.err
    assert note.read_text(encoding="utf-8") == "I removed the markers."


# Doctor


def test_doctor_when_all_is_well(cli: Cli) -> None:
    shown = cli("doctor")
    assert (shown.code, shown.err) == (0, "Ready to download.\n")
    for name in ("yt-dlp", "ffmpeg", "ffprobe", "deno", "disk"):
        assert f"{name:<7}  ok" in shown.out
    document = DoctorOut.model_validate_json(cli("doctor", "--json").out)
    assert document.ok
    assert document.terms_acknowledged_at == NOW
    assert document.library_dir == cli.world.library


@pytest.mark.parametrize("name", ["yt-dlp", "ffmpeg", "ffprobe", "deno"])
def test_doctor_is_3_without_a_program_and_says_what_to_do(cli: Cli, name: str) -> None:
    cli.world.tools.installed.remove(name)
    shown = cli("doctor")
    assert shown.code == 3
    assert f"{name:<7}  missing" in shown.out
    assert "nstall it" in shown.out
    result = cli("doctor", "--json")
    assert result.code == 3
    assert not DoctorOut.model_validate_json(result.out).ok


@pytest.mark.parametrize(("free", "code"), [(3 * GB, 6), (7 * GB, 0)])
def test_doctor_is_6_below_the_reserve_and_only_warns_near_it(
    cli: Cli, free: int, code: int
) -> None:
    cli.world.free = free
    shown = cli("doctor")
    assert shown.code == code
    assert ("too low" in shown.out, "getting low" in shown.out) == (code == 6, code == 0)


def test_doctor_reports_an_unreadable_library(cli: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_folder: Path) -> int:
        raise PermissionError

    runtime = cli.world.runtime()
    object.__setattr__(runtime, "free_bytes", refuse)
    monkeypatch.setattr(cli.world, "runtime", lambda: runtime)
    shown = cli("doctor")
    assert shown.code == 6
    assert "can't be read" in shown.out


def test_an_outdated_ytdlp_is_only_a_warning(cli: Cli) -> None:
    cli.world.advance(100 * 86400)
    shown = cli("doctor")
    assert shown.code == 0
    assert "yt-dlp   outdated" in shown.out
    assert "--update-ytdlp" in shown.out


def test_doctor_can_update_ytdlp(cli: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    def update(*_: object) -> UpdateResult:
        return UpdateResult("2026.12.20", Path("yt-dlp"))

    def fail(*_: object) -> UpdateResult:
        raise UpdateFailed("GitHub could not be reached. Check your connection.")

    monkeypatch.setattr("tubevault.engine.service._update_from_github", update)
    assert "yt-dlp 2026.12.20 is installed." in cli("doctor", "--update-ytdlp").err
    monkeypatch.setattr("tubevault.engine.service._update_from_github", fail)
    failed = cli("doctor", "--update-ytdlp")
    assert failed.code == 1
    assert "could not be reached" in failed.err


@pytest.mark.parametrize(
    ("system", "name", "expected"),
    [
        ("win32", "ffprobe", "winget install Gyan.FFmpeg"),
        ("win32", "deno", "winget install DenoLand.Deno"),
        ("darwin", "ffmpeg", "brew install ffmpeg"),
        ("linux", "deno", "https://docs.deno.com"),
        ("linux", "yt-dlp", "tubevault doctor --update-ytdlp"),
    ],
)
def test_install_hints(system: str, name: str, expected: str) -> None:
    program = BinaryHealth(name, HealthStatus.MISSING)  # type: ignore[arg-type]
    assert expected in install_hint(program, system)


# Errors and safety


def test_unexpected_errors_are_1_without_a_traceback(
    cli: Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(error: Exception) -> Callable[..., None]:
        def act(*_: object) -> None:
            raise error

        return act

    target = "tubevault.engine.service.Service.list_jobs"
    monkeypatch.setattr(target, fail(DatabaseError("disk I/O error")))
    broken = cli("list")
    assert (broken.code, "disk I/O error" in broken.err) == (1, True)
    monkeypatch.setattr(target, fail(RuntimeError("a bug")))
    bug = cli("list")
    assert (bug.code, bug.err) == (1, "Unexpected error: RuntimeError: a bug\n")


def test_a_damaged_settings_file_is_reported(cli: Cli) -> None:
    cli.world.paths.settings_file.write_text("{")
    result = cli("list")
    assert result.code == 0
    assert "settings.json.bad" in result.err


def test_a_title_cannot_control_the_terminal(cli: Cli) -> None:
    evil = "\x1b[31mred\x07 \u202egnp.exe\nsecond\x9b2J"
    cli.world.tools.videos[A] = metadata(A, title=evil)
    cli("add", link(A))
    ran = cli("run", "--until-idle", answer="")
    found = cli("archive", "search", "")
    for text in (ran.out, ran.err.replace("\r", ""), found.out):
        assert not set(text) & set("\x1b\x07\u202e\x9b")
    assert "[31mred gnp.exe second2J" in found.out


@pytest.mark.parametrize(
    ("value", "text"), [(999, "999 B"), (1_500_000, "2 MB"), (5 * GB, "5.0 GB")]
)
def test_sizes(value: int, text: str) -> None:
    assert size(value) == text


@pytest.mark.parametrize(
    ("stage", "now", "text"),
    [
        (None, None, "Starting"),
        (Stage.MERGE, Progress(), "Joining"),
        (Stage.DOWNLOAD, Progress(percent=45.4, speed_bps=3_200_000, eta_s=125), None),
    ],
)
def test_progress_text(stage: Stage | None, now: Progress | None, text: str | None) -> None:
    assert progress(stage, now) == (text or "Downloading 45% 3 MB/s 2:05 left")


def test_durations() -> None:
    assert [duration(s) for s in (None, 5, 65.4, 3725)] == ["?", "0:05", "1:05", "1:02:05"]


def test_clean_keeps_ordinary_text() -> None:
    assert clean("Лекция № 5\tµs 数学") == "Лекция № 5 µs 数学"


def test_every_error_code_has_an_exit_code() -> None:
    used = {code: exit_code(code) for code in ErrorCode}
    assert used[ErrorCode.FFMPEG_MISSING] is ExitCode.DEPENDENCY
    assert used[ErrorCode.RIGHTS_REQUIRED] is ExitCode.REVIEW
    assert used[ErrorCode.DISK_FULL] is ExitCode.DISK
    assert used[ErrorCode.UNKNOWN] is ExitCode.ERROR


@pytest.mark.parametrize(("argument", "code"), [("--version", 0), ("nonsense", 2)])
def test_the_real_program_passes_its_exit_code_on(argument: str, code: int) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "tubevault", argument], capture_output=True, text=True, check=False
    )
    assert done.returncode == code
    assert (done.stdout == "") is (code == 2)
