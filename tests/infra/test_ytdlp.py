from __future__ import annotations

import json
import shlex
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from conftest import VIDEO_ID
from fakes.runner import FakeClock, FakeProcess, FakeRunner, err, out
from tubevault.domain.classifier import OutcomeKind
from tubevault.domain.errors import ErrorCode
from tubevault.domain.formats import PRESETS
from tubevault.domain.models import Container, FormatKey, Progress
from tubevault.infra.job_log import JobLog
from tubevault.infra.redact import Redactor
from tubevault.infra.tools import ToolFailed
from tubevault.infra.ytdlp import (
    DownloadRequest,
    FileReport,
    FormatsReport,
    MalformedLine,
    MetaReport,
    PostprocessReport,
    ProgressReport,
    ProgressTracker,
    Report,
    YtDlpClient,
    YtDlpTools,
    parse_line,
)

ROOT = Path(__file__).parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"
SPEC_FORMATS = {
    "best": ["-f", "bv*+ba/b"],
    **{
        f"v{h}": ["-f", f"bv*[height<={h}]+ba/b[height<={h}]"] for h in (2160, 1440, 1080, 720, 480)
    },
    "a_m4a": ["-f", "ba[ext=m4a]/ba/b", "-x", "--audio-format", "m4a"],
    "a_opus": ["-f", "ba[acodec^=opus]/ba/b", "-x", "--audio-format", "opus"],
    "a_mp3": ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "0"],
}
SPEC_CONTAINERS = {
    "mkv": shlex.split("--merge-output-format mkv --remux-video mkv"),
    "mp4": shlex.split(
        "--merge-output-format mp4 --remux-video mp4 "
        '-S "vcodec:h264,lang,quality,res,fps,hdr:12,acodec:aac"'
    ),
}


@pytest.fixture
def tools(tmp_path: Path) -> YtDlpTools:
    return YtDlpTools(tmp_path / "yt-dlp", tmp_path / "deno", tmp_path / "ffmpeg dir")


@pytest.fixture
def log(tmp_path: Path) -> Iterator[JobLog]:
    with JobLog(tmp_path / "job.log", Redactor(home=tmp_path / "nobody")) as job_log:
        yield job_log


@pytest.fixture
def staging(tmp_path: Path) -> Path:
    return tmp_path / "library" / ".staging" / "job"


def client(tools: YtDlpTools, tmp_path: Path, *processes: FakeProcess) -> tuple[Any, FakeRunner]:
    runner = FakeRunner(list(processes))
    return YtDlpClient(runner, tools, tmp_path), runner


def spec_command(section: str) -> list[str]:
    """Read a command straight from the spec, so the test cannot repeat a mistake in the code."""
    text = (ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")
    block = text.split(f"### {section}", 1)[1].split("```text\n", 1)[1].split("```", 1)[0]
    block = block.replace("<format arguments from 4.5>", "@FORMAT@")
    return shlex.split(block.replace("<ABSOLUTE staging/job_id>", "<staging>"))


def fill(argv: list[str], values: dict[str, str]) -> list[str]:
    for mark, value in values.items():
        argv = [part.replace(mark, value) for part in argv]
    return argv


@pytest.mark.parametrize("limit", [None, 500])
@pytest.mark.parametrize(
    ("key", "container"),
    [(preset.key, container) for preset in PRESETS.values() for container in preset.containers],
)
def test_t01_download_command_matches_the_spec(
    tools: YtDlpTools,
    tmp_path: Path,
    staging: Path,
    log: JobLog,
    key: FormatKey,
    container: Container,
    limit: int | None,
) -> None:
    ytdlp, runner = client(tools, tmp_path, FakeProcess(out('@@FILE@@"/x.mkv"')))
    ytdlp.download(DownloadRequest(VIDEO_ID, key, container, staging, limit), log, lambda _r: None)

    expected = spec_command("4.4 Download")
    at = expected.index("@FORMAT@")
    rate = ["--limit-rate", f"{limit}K"] if limit else []
    chosen = [
        *rate,
        *SPEC_FORMATS[key],
        *([] if PRESETS[key].is_audio else SPEC_CONTAINERS[container]),
    ]
    expected = [*expected[:at], *chosen, *expected[at + 1 :]]
    expected[0] = str(tools.ytdlp)
    values = {
        "<path>": str(tools.deno),
        "<dir>": str(tools.ffmpeg_dir),
        "<staging>": str(staging),
        "<url>": URL,
    }
    assert runner.calls == [fill(expected, values)]


def test_t01_probe_commands_match_the_spec(tools: YtDlpTools, tmp_path: Path, log: JobLog) -> None:
    details = json.dumps({"id": VIDEO_ID, "title": "t", "entries": []})
    ytdlp, runner = client(tools, tmp_path, FakeProcess(out(details)), FakeProcess(out(details)))
    ytdlp.probe(VIDEO_ID, log)
    ytdlp.expand_playlist("PL123", log)
    base = spec_command("4.3 Metadata probe")
    base[0] = str(tools.ytdlp)
    video = fill(base, {"<path>": str(tools.deno), "<url>": URL})
    playlist = fill(
        base, {"<path>": str(tools.deno), "<url>": "https://www.youtube.com/playlist?list=PL123"}
    )
    at = playlist.index("--no-playlist")
    playlist[at : at + 1] = ["--yes-playlist", "--flat-playlist"]
    assert runner.calls == [video, playlist]


def test_a_relative_staging_folder_is_refused(
    tools: YtDlpTools, tmp_path: Path, log: JobLog
) -> None:
    ytdlp, _ = client(tools, tmp_path)
    request = DownloadRequest(VIDEO_ID, FormatKey.BEST, Container.MKV, Path("staging"))
    with pytest.raises(ValueError, match="absolute"):
        ytdlp.download(request, log, lambda _r: None)


def test_t02_real_output_from_both_streams_becomes_typed_reports(
    tools: YtDlpTools, tmp_path: Path, staging: Path, log: JobLog
) -> None:
    stdout = (FIXTURES / "ytdlp_two_streams.stdout.txt").read_text(encoding="utf-8").splitlines()
    stderr = (FIXTURES / "ytdlp_two_streams.stderr.txt").read_text(encoding="utf-8").splitlines()
    reports: list[Report] = []
    ytdlp, _ = client(tools, tmp_path, FakeProcess([*out(*stdout), *err(*stderr)]))
    request = DownloadRequest(VIDEO_ID, FormatKey.BEST, Container.MKV, staging)
    assert ytdlp.download(request, log, reports.append) == Path("/tmp/o1/m.mkv")

    kinds = [type(report) for report in reports]
    assert kinds == [
        MetaReport,
        FormatsReport,
        *[ProgressReport] * 4,
        FileReport,
        *[PostprocessReport] * 6,
    ]
    assert reports[7] == PostprocessReport(status="started", postprocessor="Merger")
    assert isinstance(reports[1], FormatsReport)
    assert [f.format_id for f in reports[1].formats] == ["0", "1"]


def track(*lines: str) -> list[Progress]:
    tracker = ProgressTracker()
    reports = [parse_line(line) for line in lines]
    return [p for r in reports if r is not None and (p := tracker.feed(r)) is not None]


def test_t03_missing_fields_parse_and_make_the_bar_indeterminate() -> None:
    report = parse_line('@@PROG@@{"status": "downloading", "downloaded_bytes": 5}|"137"')
    assert report == ProgressReport(format_id="137", status="downloading", downloaded_bytes=5)
    assert parse_line('@@PROG@@{}|"137"') == ProgressReport(format_id="137")
    (progress,) = track('@@PROG@@{"status": "downloading", "downloaded_bytes": 5}|"137"')
    assert (progress.percent, progress.speed_bps, progress.eta_s) == (None, None, None)


def test_t04_two_streams_through_the_parser() -> None:
    mb = 1_000_000
    lines = [
        '@@FMTS@@[{"format_id": "137", "filesize": 90000000}, '
        '{"format_id": "140", "filesize_approx": 10000000}]'
    ]
    for format_id, size in (("137", 90), ("140", 10)):
        for done in range(0, size + 1, 5):
            status = "finished" if done == size else "downloading"
            data = {"status": status, "downloaded_bytes": done * mb}
            lines.append(f'@@PROG@@{json.dumps(data)}|"{format_id}"')
    percents = [p.percent for p in track(*lines)]
    assert None not in percents
    assert percents == sorted(p for p in percents if p is not None)
    assert percents[-1] == 100


@pytest.mark.parametrize("name", ["ytdlp_two_streams", "ytdlp_single_file"])
def test_t04_real_output_ends_at_100(name: str) -> None:
    text = (FIXTURES / f"{name}.stdout.txt").read_text(encoding="utf-8")
    percents = [p.percent for p in track(*text.splitlines()) if p.percent is not None]
    assert percents == sorted(percents)
    assert percents[-1] == 100


def test_the_first_fragment_estimate_does_not_jump_the_bar_ahead() -> None:
    early = '{"downloaded_bytes": 834, "total_bytes_estimate": 2502.0, "fragment_index": 0}'
    later = '{"downloaded_bytes": 9000, "total_bytes_estimate": 90000.0, "fragment_index": 1}'
    percents = [p.percent for p in track(f'@@PROG@@{early}|"0"', f'@@PROG@@{later}|"0"')]
    assert percents == [None, 10]


def test_an_exact_size_beats_a_running_estimate() -> None:
    formats = '@@FMTS@@[{"format_id": "0", "filesize": 1000}]'
    estimate = '{"downloaded_bytes": 100, "total_bytes_estimate": 200, "fragment_index": 1}'
    (progress,) = track(formats, f'@@PROG@@{estimate}|"0"')
    assert progress.percent == 10


BAD_LINES = [
    "@@PROG@@",
    '@@PROG@@{"status": "downl',
    '@@PROG@@{"downloaded_bytes": 5}',
    '@@PROG@@{"downloaded_bytes": 5}|NA',
    '@@PROG@@{"downloaded_bytes": -5}|"1"',
    '@@PROG@@{"speed": NaN}|"1"',
    '@@PROG@@[1]|"1"',
    "@@FMTS@@[{}]",
    "@@FMTS@@7",
    '@@FILE@@"/x.mkv" extra',
    "@@FILE@@null",
    "@@POST@@{\ufffd}",
    "@@META@@" + "[" * 100_000,
]


@pytest.mark.parametrize("line", BAD_LINES, ids=range(len(BAD_LINES)))
def test_t05_damaged_lines_are_recognised(line: str) -> None:
    with pytest.raises(MalformedLine):
        parse_line(line)


@pytest.mark.parametrize("line", ["", "[youtube] ok", "@@", "@@NOPE@@{}", "x @@PROG@@{}"])
def test_ordinary_lines_are_left_alone(line: str) -> None:
    assert parse_line(line) is None


def test_t05_damaged_lines_are_logged_and_do_not_fail_the_job(
    tools: YtDlpTools, tmp_path: Path, staging: Path, log: JobLog
) -> None:
    script = [*out(*BAD_LINES[:4]), *err("\ufffd\ufffd"), *out('@@FILE@@"/x.mkv"')]
    ytdlp, _ = client(tools, tmp_path, FakeProcess(script))
    request = DownloadRequest(VIDEO_ID, FormatKey.BEST, Container.MKV, staging)
    assert ytdlp.download(request, log, lambda _r: None) == Path("/x.mkv")
    text = (tmp_path / "job.log").read_text(encoding="utf-8")
    assert text.count("skipped an unreadable line") == 4
    assert '@@PROG@@{"status": "downl\n' in text
    assert text.startswith("$ ")


def test_a_failed_download_is_classified(
    tools: YtDlpTools, tmp_path: Path, staging: Path, log: JobLog
) -> None:
    script = err("ERROR: unable to download video data: HTTP Error 429: Too Many Requests")
    ytdlp, _ = client(tools, tmp_path, FakeProcess(script, exit_code=1), FakeProcess())
    request = DownloadRequest(VIDEO_ID, FormatKey.BEST, Container.MKV, staging)
    with pytest.raises(ToolFailed) as failed:
        ytdlp.download(request, log, lambda _r: None)
    assert failed.value.outcome.code is ErrorCode.RATE_LIMITED
    with pytest.raises(ToolFailed) as failed:
        ytdlp.download(request, log, lambda _r: None)
    assert failed.value.outcome.kind is OutcomeKind.FAILED
    assert "without naming a file" in (failed.value.outcome.detail or "")


def test_an_error_while_reporting_stops_the_download(
    tools: YtDlpTools, tmp_path: Path, staging: Path, log: JobLog
) -> None:
    process = FakeProcess(out('@@META@@{"id": "x"}'))
    ytdlp, _ = client(tools, tmp_path, process)

    def fail(_report: Report) -> None:
        raise RuntimeError("bug")

    request = DownloadRequest(VIDEO_ID, FormatKey.BEST, Container.MKV, staging)
    with pytest.raises(RuntimeError, match="bug"):
        ytdlp.download(request, log, fail)
    assert process.stopped


def test_probe_reads_the_details(tools: YtDlpTools, tmp_path: Path, log: JobLog) -> None:
    details = {
        "id": VIDEO_ID,
        "title": "Лекция 1",
        "channel_id": "UC1",
        "duration": 1830,
        "upload_date": "20260115",
        "license": "Creative Commons Attribution license (reuse allowed)",
        "live_status": "not_live",
        "chapters": [{"start_time": 0.0, "title": "Intro", "end_time": 5}],
        "formats": [
            {"format_id": "sb0", "height": 90, "vcodec": "none"},
            {"format_id": "136", "height": 720, "vcodec": "avc1"},
            {"format_id": "137", "height": 1080, "vcodec": "avc1", "filesize": 10},
            {"format_id": "140", "vcodec": "none", "acodec": "mp4a"},
        ],
        "surprise": {"new": "field"},
    }
    script = [*err("WARNING: something"), *out("noise", json.dumps(details))]
    ytdlp, _ = client(tools, tmp_path, FakeProcess(script))
    metadata = ytdlp.probe(VIDEO_ID, log)
    assert (metadata.title, metadata.upload_date) == ("Лекция 1", date(2026, 1, 15))
    assert metadata.available_heights == (1080, 720)
    assert not metadata.is_live


@pytest.mark.parametrize(
    ("status", "live"),
    [
        ("is_live", True),
        ("is_upcoming", True),
        ("post_live", True),
        ("was_live", False),
        ("not_live", False),
        (None, False),
    ],
)
def test_live_streams_are_recognised(
    tools: YtDlpTools, tmp_path: Path, log: JobLog, status: str | None, live: bool
) -> None:
    details = {"id": VIDEO_ID, "title": "t", "live_status": status, "upload_date": "someday"}
    ytdlp, _ = client(tools, tmp_path, FakeProcess(out(json.dumps(details))))
    metadata = ytdlp.probe(VIDEO_ID, log)
    assert metadata.is_live is live
    assert metadata.upload_date is None


@pytest.mark.parametrize(
    "stdout",
    ["", "null", "{broken", '{"id": "AAAAAAAAAAA"}', '{"id": "BBBBBBBBBBB", "title": "t"}'],
)
def test_unusable_details_fail_cleanly(
    tools: YtDlpTools, tmp_path: Path, log: JobLog, stdout: str
) -> None:
    ytdlp, _ = client(tools, tmp_path, FakeProcess(out(stdout)))
    with pytest.raises(ToolFailed) as failed:
        ytdlp.probe(VIDEO_ID, log)
    assert failed.value.outcome.code is ErrorCode.UNKNOWN


def test_a_failed_or_hanging_probe_is_classified(
    tools: YtDlpTools, tmp_path: Path, log: JobLog
) -> None:
    private = err(f"ERROR: [youtube] {VIDEO_ID}: Private video. Sign in")
    hanging = FakeProcess(clock=FakeClock())
    ytdlp, _ = client(tools, tmp_path, FakeProcess(private, exit_code=1), hanging)
    with pytest.raises(ToolFailed) as failed:
        ytdlp.probe(VIDEO_ID, log)
    assert failed.value.outcome.code is ErrorCode.ACCESS_RESTRICTED
    with pytest.raises(ToolFailed) as failed:
        ytdlp.probe(VIDEO_ID, log)
    assert failed.value.outcome.code is ErrorCode.NETWORK
    assert hanging.stopped


def test_playlists_skip_unusable_entries(tools: YtDlpTools, tmp_path: Path, log: JobLog) -> None:
    details = {
        "title": "Course",
        "entries": [{"id": VIDEO_ID, "title": "One", "duration": 5}, None, {"id": "bad"}],
    }
    ytdlp, _ = client(
        tools, tmp_path, FakeProcess(out(json.dumps(details))), FakeProcess(out("{}"))
    )
    preview = ytdlp.expand_playlist("PL123", log)
    assert (preview.title, [e.title for e in preview.entries]) == ("Course", ["One"])
    assert preview.skipped == 2
    with pytest.raises(ToolFailed):
        ytdlp.expand_playlist("PL123", log)
