"""Builds ffmpeg and ffprobe commands and reads their output (section 4.6)."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, ValidationError

from tubevault.domain.classifier import Evidence, Outcome, OutcomeKind, Tool
from tubevault.domain.errors import ErrorCode
from tubevault.domain.loudness import LoudnessMeasurement, LoudnessTarget
from tubevault.domain.models import Container

from .job_log import JobLog
from .process import Line, ProcessRunner
from .tools import OnStart, ToolFailed, capture, stream

FFPROBE_TIMEOUT_S: Final = 60

_QUIET: Final = ("-hide_banner", "-nostdin", "-nostats")
_ENCODERS: Final[Mapping[Container, str]] = {
    Container.MKV: "aac",
    Container.MP4: "aac",
    Container.M4A: "aac",
    Container.OPUS: "libopus",
    Container.MP3: "libmp3lame",
}


@dataclass(frozen=True)
class FfmpegTools:
    ffmpeg: Path
    ffprobe: Path


class _Reported(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class MediaStream(_Reported):
    codec_type: str | None = None
    codec_name: str | None = None
    height: int | None = None
    disposition: dict[str, int] = {}


class MediaFormat(_Reported):
    duration: float | None = None
    size: int | None = None


class MediaInfo(_Reported):
    streams: tuple[MediaStream, ...] = ()
    format: MediaFormat = MediaFormat()

    @property
    def video(self) -> MediaStream | None:
        """The main video stream. Cover art is stored as video but does not count."""
        return next(
            (
                s
                for s in self.streams
                if s.codec_type == "video" and not s.disposition.get("attached_pic")
            ),
            None,
        )

    @property
    def audio(self) -> MediaStream | None:
        return next((s for s in self.streams if s.codec_type == "audio"), None)


def _target_options(target: LoudnessTarget) -> str:
    return f"I={target.integrated:g}:TP={target.true_peak:g}:LRA={target.loudness_range:g}"


def measure_args(ffmpeg: Path, source: Path, target: LoudnessTarget) -> list[str]:
    audio_filter = f"loudnorm={_target_options(target)}:print_format=json"
    return [
        *(str(ffmpeg), *_QUIET, "-i", str(source), "-map", "0:a:0"),
        *("-af", audio_filter, "-f", "null", "-"),
    ]


def normalize_args(
    ffmpeg: Path,
    source: Path,
    output: Path,
    target: LoudnessTarget,
    measured: LoudnessMeasurement,
    container: Container,
) -> list[str]:
    audio_filter = (
        f"loudnorm={_target_options(target)}"
        f":measured_I={measured.input_i:g}:measured_TP={measured.input_tp:g}"
        f":measured_LRA={measured.input_lra:g}:measured_thresh={measured.input_thresh:g}"
        f":offset={measured.target_offset:g}:linear=true:print_format=json"
    )
    return [
        *(str(ffmpeg), *_QUIET, "-y", "-progress", "pipe:1", "-i", str(source)),
        *("-map", "0:v?", "-map", "0:a:0", "-map", "0:s?", "-c", "copy"),
        *("-c:a:0", _ENCODERS[container], "-b:a:0", "192k", "-ar", "48000"),
        *("-filter:a:0", audio_filter, str(output)),
    ]


def ffprobe_args(ffprobe: Path, source: Path) -> list[str]:
    show = ("-show_format", "-show_streams")
    return [str(ffprobe), "-v", "error", "-print_format", "json", *show, "-i", str(source)]


def partial_path(source: Path) -> Path:
    """Where the second pass writes before the result replaces the source."""
    return source.with_name(f"{source.stem}.norm.partial{source.suffix}")


def parse_loudness(lines: Iterable[str]) -> dict[str, str] | None:
    """Find the last loudness report in ffmpeg's noisy stderr."""
    text = "\n".join(lines)
    start = text.rfind("{")
    while start >= 0:
        try:
            value, _ = json.JSONDecoder().raw_decode(text, start)
        except ValueError:
            value = None
        if isinstance(value, dict) and {"input_i", "normalization_type"} <= value.keys():
            return {str(key): str(item) for key, item in value.items()}
        start = text.rfind("{", 0, start)
    return None


def parse_progress(text: str, duration_s: float | None) -> float | None:
    """Percent done from one -progress line, or None if the line does not say."""
    key, _, value = text.partition("=")
    if key != "out_time_us" or not duration_s:
        return None
    try:
        return min(100.0, max(0.0, int(value) / 1_000_000 / duration_s * 100))
    except ValueError:
        return None  # ffmpeg prints N/A until the first frame is written.


class FfmpegClient:
    """Source paths must be absolute, so ffmpeg can never read one as an option."""

    def __init__(self, runner: ProcessRunner, tools: FfmpegTools) -> None:
        self._runner = runner
        self._tools = tools

    def inspect(self, source: Path, log: JobLog, on_start: OnStart | None = None) -> MediaInfo:
        """Read a file's streams and duration with ffprobe."""
        argv = ffprobe_args(self._tools.ffprobe, _absolute(source))
        evidence, stdout = capture(
            self._runner,
            Tool.FFMPEG,
            argv,
            cwd=source.parent,
            log=log,
            timeout=FFPROBE_TIMEOUT_S,
            on_start=on_start,
        )
        if evidence.exit_code != 0:
            raise ToolFailed(evidence)
        try:
            return MediaInfo.model_validate_json("\n".join(stdout))
        except ValidationError as exc:
            raise _failed(evidence, "ffprobe did not return readable details") from exc

    def measure(
        self,
        source: Path,
        target: LoudnessTarget,
        log: JobLog,
        on_start: OnStart | None = None,
    ) -> LoudnessMeasurement:
        """First pass. Check skip_reason on the result before starting the second."""
        argv = measure_args(self._tools.ffmpeg, _absolute(source), target)
        evidence = self._stream(argv, source, log, lambda _line: False, on_start)
        report = _loudness_report(evidence)
        try:
            return LoudnessMeasurement(
                **{name: float(report[name]) for name in LoudnessMeasurement.__annotations__}
            )
        except (KeyError, ValueError) as exc:
            raise _failed(evidence, "the loudness report is incomplete") from exc

    def normalize(
        self,
        source: Path,
        target: LoudnessTarget,
        measured: LoudnessMeasurement,
        container: Container,
        log: JobLog,
        *,
        duration_s: float | None,
        on_percent: Callable[[float], None],
        on_start: OnStart | None = None,
    ) -> tuple[Path, str]:
        """Second pass. Returns the new file and the mode ffmpeg reports it used.

        If anything goes wrong, or the process is stopped, the partial file is removed.
        """
        output = partial_path(_absolute(source))
        argv = normalize_args(self._tools.ffmpeg, source, output, target, measured, container)
        highest = 0.0

        def on_line(line: Line) -> bool:
            nonlocal highest
            if line.stream != "stdout":
                return False
            percent = parse_progress(line.text, duration_s)
            if percent is not None and percent >= highest:
                highest = percent
                on_percent(percent)
            return True

        try:
            evidence = self._stream(argv, source, log, on_line, on_start)
            report = _loudness_report(evidence)
            if not output.is_file() or output.stat().st_size == 0:
                raise _failed(evidence, "ffmpeg finished without writing a file")
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        return output, report["normalization_type"]

    def _stream(
        self,
        argv: list[str],
        source: Path,
        log: JobLog,
        on_line: Callable[[Line], bool],
        on_start: OnStart | None,
    ) -> Evidence:
        evidence = stream(
            self._runner,
            Tool.FFMPEG,
            argv,
            cwd=source.parent,
            log=log,
            on_line=on_line,
            on_start=on_start,
        )
        if evidence.exit_code != 0:
            raise ToolFailed(evidence)
        return evidence


def _absolute(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("media paths must be absolute")
    return path


def _loudness_report(evidence: Evidence) -> dict[str, Any]:
    report = parse_loudness(evidence.lines)
    if report is None:
        raise _failed(evidence, "ffmpeg did not report the loudness")
    return report


def _failed(evidence: Evidence, detail: str) -> ToolFailed:
    return ToolFailed(evidence, Outcome(OutcomeKind.FAILED, ErrorCode.FFMPEG_FAILED, detail))
