from __future__ import annotations

import shlex
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

import pytest

from fakes.runner import FakeProcess, FakeRunner, err, out
from tubevault.domain.errors import ErrorCode
from tubevault.domain.loudness import LOUDNESS_TARGETS, LoudnessMeasurement
from tubevault.domain.models import Container, LoudnessPreset
from tubevault.infra.ffmpeg import (
    FfmpegClient,
    FfmpegTools,
    parse_loudness,
    parse_progress,
    partial_path,
)
from tubevault.infra.job_log import JobLog
from tubevault.infra.process import RunningProcess, StopTimeouts, SubprocessRunner
from tubevault.infra.redact import Redactor
from tubevault.infra.tools import ToolFailed

FIXTURES = Path(__file__).parents[1] / "fixtures"
R128 = LOUDNESS_TARGETS[LoudnessPreset.R128]
LOUD = LOUDNESS_TARGETS[LoudnessPreset.LOUD]
MEASURED = LoudnessMeasurement(-21.79, -14.45, 0.1, -31.79, 0.01)


def fixture(name: str) -> list[str]:
    return (FIXTURES / name).read_text(encoding="utf-8").splitlines()


@pytest.fixture
def log(tmp_path: Path) -> Iterator[JobLog]:
    with JobLog(tmp_path / "job.log", Redactor(home=tmp_path / "nobody")) as job_log:
        yield job_log


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "AAAAAAAAAAA.mkv"
    path.write_bytes(b"video")
    return path


def writing(content: bytes) -> Callable[[list[str]], None]:
    """Make the fake ffmpeg create its output file."""

    def write(argv: list[str]) -> None:
        Path(argv[-1]).write_bytes(content)

    return write


def client(tmp_path: Path, *processes: FakeProcess) -> tuple[FfmpegClient, FakeRunner]:
    runner = FakeRunner(list(processes))
    return FfmpegClient(runner, FfmpegTools(tmp_path / "ffmpeg", tmp_path / "ffprobe")), runner


def test_t12_loudness_is_read_from_noisy_stderr(tmp_path: Path, source: Path, log: JobLog) -> None:
    noisy = [*fixture("ffmpeg_measure.stderr.txt"), "{ not json", '{"other": 1}']
    ffmpeg, runner = client(tmp_path, FakeProcess(err(*noisy)))
    measured = ffmpeg.measure(source, R128, log)
    assert measured == MEASURED
    assert measured.skip_reason is None
    options = (
        "-hide_banner -nostdin -nostats -i @ -map 0:a:0 "
        "-af loudnorm=I=-23:TP=-1:LRA=11:print_format=json -f null -"
    )
    expected = [str(source) if part == "@" else part for part in shlex.split(options)]
    assert runner.calls == [[str(tmp_path / "ffmpeg"), *expected]]


def test_t12_silence_skips_the_second_pass(tmp_path: Path, source: Path, log: JobLog) -> None:
    ffmpeg, _ = client(tmp_path, FakeProcess(err(*fixture("ffmpeg_silent.stderr.txt"))))
    assert ffmpeg.measure(source, R128, log).skip_reason == "The audio is silent."


def test_levels_ffmpeg_would_refuse_also_skip_the_second_pass() -> None:
    too_loud = LoudnessMeasurement(1.2, 3.0, 5.0, -9.0, 0.0)
    assert "outside the range" in (too_loud.skip_reason or "")


@pytest.mark.parametrize("mode", ["linear", "dynamic"])
def test_t12_the_mode_is_recorded_as_reported(
    tmp_path: Path, source: Path, log: JobLog, mode: str
) -> None:
    stderr = "\n".join(fixture("ffmpeg_normalize.stderr.txt"))
    reported = parse_loudness(stderr.splitlines())
    assert reported is not None
    stderr = stderr.replace(f'"{reported["normalization_type"]}"', f'"{mode}"')
    script = [*out(*fixture("ffmpeg_normalize.stdout.txt")), *err(*stderr.splitlines())]
    ffmpeg, runner = client(tmp_path, FakeProcess(script))
    runner.on_start = writing(b"new")
    percents: list[float] = []
    output, used = ffmpeg.normalize(
        source, LOUD, MEASURED, Container.MKV, log, duration_s=12.1, on_percent=percents.append
    )
    assert (output.name, used) == ("AAAAAAAAAAA.norm.partial.mkv", mode)
    assert percents == sorted(percents)
    assert percents[-1] > 95


@pytest.mark.parametrize(
    ("container", "encoder"),
    [
        ("mkv", "aac"),
        ("mp4", "aac"),
        ("m4a", "aac"),
        ("opus", "libopus"),
        ("mp3", "libmp3lame"),
    ],
)
def test_second_pass_command(tmp_path: Path, log: JobLog, container: str, encoder: str) -> None:
    source = tmp_path / f"a.{container}"
    ffmpeg, runner = client(tmp_path, FakeProcess(exit_code=1))
    with pytest.raises(ToolFailed):
        ffmpeg.normalize(
            source,
            LOUD,
            MEASURED,
            Container(container),
            log,
            duration_s=None,
            on_percent=lambda _p: None,
        )
    options = (
        "-hide_banner -nostdin -nostats -y -progress pipe:1 -i @ "
        f"-map 0:v? -map 0:a:0 -map 0:s? -c copy -c:a:0 {encoder} -b:a:0 192k -ar 48000 "
        "-filter:a:0 loudnorm=I=-16:TP=-1.5:LRA=11:measured_I=-21.79:measured_TP=-14.45:"
        "measured_LRA=0.1:measured_thresh=-31.79:offset=0.01:linear=true:print_format=json"
    )
    expected = [str(source) if part == "@" else part for part in shlex.split(options)]
    assert runner.calls == [
        [str(tmp_path / "ffmpeg"), *expected, str(tmp_path / f"a.norm.partial.{container}")]
    ]


@pytest.mark.parametrize(
    ("process", "writes", "code"),
    [
        (FakeProcess(err("Conversion failed!"), exit_code=1), b"half", ErrorCode.FFMPEG_FAILED),
        (FakeProcess(err("No space left on device"), exit_code=1), b"half", ErrorCode.DISK_FULL),
        (FakeProcess(err(*fixture("ffmpeg_normalize.stderr.txt"))), b"", ErrorCode.FFMPEG_FAILED),
        (FakeProcess(err("no report")), b"new", ErrorCode.FFMPEG_FAILED),
    ],
    ids=["fails", "disk-full", "empty-file", "no-report"],
)
def test_a_failed_second_pass_removes_only_its_partial_file(
    tmp_path: Path, source: Path, log: JobLog, process: FakeProcess, writes: bytes, code: ErrorCode
) -> None:
    ffmpeg, runner = client(tmp_path, process)
    runner.on_start = writing(writes)
    with pytest.raises(ToolFailed) as failed:
        ffmpeg.normalize(
            source, R128, MEASURED, Container.MKV, log, duration_s=1, on_percent=lambda _p: None
        )
    assert failed.value.outcome.code is code
    assert not partial_path(source).exists()
    assert source.read_bytes() == b"video"


def test_a_missing_loudness_report_fails(tmp_path: Path, source: Path, log: JobLog) -> None:
    incomplete = '{"input_i": "-20", "normalization_type": "linear"}'
    ffmpeg, _ = client(tmp_path, FakeProcess(err("nothing")), FakeProcess(err(incomplete)))
    for _ in range(2):
        with pytest.raises(ToolFailed) as failed:
            ffmpeg.measure(source, R128, log)
        assert failed.value.outcome.code is ErrorCode.FFMPEG_FAILED


def test_progress_lines() -> None:
    assert parse_progress("out_time_us=5000000", 10) == 50
    assert parse_progress("out_time_us=99000000", 10) == 100
    assert parse_progress("out_time_us=-5", 10) == 0
    for line in ("out_time_us=N/A", "out_time_ms=5000000", "progress=continue", ""):
        assert parse_progress(line, 10) is None
    assert parse_progress("out_time_us=5000000", None) is None


def test_inspect_reads_streams(tmp_path: Path, source: Path, log: JobLog) -> None:
    cover = (
        '{"streams": [{"codec_type": "video", "disposition": {"attached_pic": 1}}], "format": {}}'
    )
    ffmpeg, runner = client(
        tmp_path,
        FakeProcess(out(*fixture("ffprobe.stdout.txt"))),
        FakeProcess(out(cover)),
        FakeProcess(exit_code=1),
        FakeProcess(out("nonsense")),
    )
    info = ffmpeg.inspect(source, log)
    assert info.video is not None
    assert info.audio is not None
    assert (info.video.height, info.video.codec_name, info.audio.codec_name) == (240, "h264", "aac")
    assert info.format.duration == pytest.approx(12, abs=0.2)
    assert runner.calls[0][-2:] == ["-i", str(source)]
    only_cover = ffmpeg.inspect(source, log)
    assert (only_cover.video, only_cover.audio) == (None, None)
    for _ in range(2):
        with pytest.raises(ToolFailed):
            ffmpeg.inspect(source, log)


def test_relative_paths_are_refused(tmp_path: Path, log: JobLog) -> None:
    ffmpeg, _ = client(tmp_path)
    with pytest.raises(ValueError, match="absolute"):
        ffmpeg.measure(Path("-version.mkv"), R128, log)


class PythonRunner:
    """Runs a fake program with Python, because a .py file is not a program on Windows."""

    def __init__(self) -> None:
        self._runner = SubprocessRunner(StopTimeouts(interrupt=0.4, terminate=0.4, kill=5))

    def start(self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> RunningProcess:
        return self._runner.start([sys.executable, *argv], cwd=cwd, env=env)


@pytest.fixture
def real_pipes() -> FfmpegClient:
    fake = Path(__file__).parents[1] / "fakes" / "fake_ffmpeg.py"
    return FfmpegClient(PythonRunner(), FfmpegTools(fake, fake))


def test_t07_both_passes_survive_a_flood_on_stderr(
    real_pipes: FfmpegClient, source: Path, log: JobLog
) -> None:
    percents: list[float] = []
    measured = real_pipes.measure(source, LOUD, log)
    assert measured == MEASURED
    output, mode = real_pipes.normalize(
        source, LOUD, measured, Container.MKV, log, duration_s=10, on_percent=percents.append
    )
    assert (output.read_bytes(), mode, percents) == (b"half and the rest", "linear", [50, 100])


def test_t08_stopping_the_second_pass_removes_its_partial_file(
    real_pipes: FfmpegClient, tmp_path: Path, log: JobLog
) -> None:
    source = tmp_path / "endless.mkv"
    source.write_bytes(b"video")
    started: list[RunningProcess] = []
    with pytest.raises(ToolFailed):
        real_pipes.normalize(
            source,
            LOUD,
            MEASURED,
            Container.MKV,
            log,
            duration_s=10,
            on_percent=lambda _p: started[0].stop(),
            on_start=started.append,
        )
    assert started[0].wait(0) != 0
    assert not partial_path(source).exists()
    assert source.read_bytes() == b"video"
