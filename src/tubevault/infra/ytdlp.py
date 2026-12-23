"""Builds yt-dlp commands and reads their output (sections 4.3 to 4.5)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from tubevault.domain.classifier import Evidence, Outcome, OutcomeKind, Tool
from tubevault.domain.errors import ErrorCode
from tubevault.domain.formats import format_args
from tubevault.domain.metadata import PlaylistEntry, PlaylistPreview, VideoMetadata
from tubevault.domain.models import Container, FormatKey, Progress
from tubevault.domain.progress import DownloadProgress
from tubevault.domain.urls import playlist_url, video_url

from .job_log import JobLog
from .process import Line, ProcessRunner
from .tools import OnStart, ToolFailed, capture, stream

PROBE_TIMEOUT_S: Final = 120
PLAYLIST_TIMEOUT_S: Final = 600

_BASE: Final = ("--ignore-config", "--no-plugin-dirs")
_TEXT: Final = ("--no-color", "--encoding", "utf-8")
_REPORTS: Final = (
    "--progress-template",
    "download:@@PROG@@%(progress.{status,downloaded_bytes,total_bytes,total_bytes_estimate,"
    "speed,eta,fragment_index,fragment_count})j|%(info.format_id)j",
    "--progress-template",
    "postprocess:@@POST@@%(progress.{status,postprocessor})j",
    "--print",
    "before_dl:@@META@@%(.{id,title,license,ext,filesize_approx})j",
    "--print",
    "before_dl:@@FMTS@@%(requested_formats.:.{format_id,filesize,filesize_approx,height})j",
    "--print",
    "after_move:@@FILE@@%(filepath)j",
)


@dataclass(frozen=True)
class YtDlpTools:
    ytdlp: Path
    deno: Path
    ffmpeg_dir: Path


@dataclass(frozen=True)
class DownloadRequest:
    video_id: str
    format_key: FormatKey
    container: Container
    staging_dir: Path
    rate_limit_kbps: int | None = None


def probe_args(tools: YtDlpTools, url: str) -> list[str]:
    return [str(tools.ytdlp), *_BASE, "--no-playlist", *_probe_tail(tools, url)]


def playlist_args(tools: YtDlpTools, url: str) -> list[str]:
    selection = ("--yes-playlist", "--flat-playlist")
    return [str(tools.ytdlp), *_BASE, *selection, *_probe_tail(tools, url)]


def _probe_tail(tools: YtDlpTools, url: str) -> list[str]:
    return [*_TEXT, "--dump-single-json", "--js-runtimes", f"deno:{tools.deno}", "--", url]


def download_args(tools: YtDlpTools, request: DownloadRequest, url: str) -> list[str]:
    if not request.staging_dir.is_absolute():
        raise ValueError("the staging folder must be an absolute path")
    limit = request.rate_limit_kbps
    return [
        str(tools.ytdlp),
        *_BASE,
        "--no-playlist",
        *_TEXT,
        *("--newline", "--progress", "--no-simulate", "--progress-delta", "0.5"),
        *("--continue", "--part", "--sleep-requests", "1"),
        *("--js-runtimes", f"deno:{tools.deno}"),
        *("--ffmpeg-location", str(tools.ffmpeg_dir)),
        *("-P", f"home:{request.staging_dir}", "-P", "temp:tmp"),
        *("-o", "%(id)s.%(ext)s"),
        *(("--limit-rate", f"{limit}K") if limit else ()),
        *format_args(request.format_key, request.container),
        *_REPORTS,
        "--",
        url,
    ]


Amount = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class _Report(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class ProgressReport(_Report):
    """yt-dlp leaves out fields it does not know, so all of them are optional."""

    format_id: str | None = None
    status: str | None = None
    downloaded_bytes: Amount | None = None
    total_bytes: Amount | None = None
    total_bytes_estimate: Amount | None = None
    speed: Amount | None = None
    eta: Amount | None = None
    fragment_index: int | None = None
    fragment_count: int | None = None

    @property
    def usable_total(self) -> float | None:
        """Before the first fragment is done, yt-dlp's estimate is far too small to use."""
        if self.total_bytes is not None:
            return self.total_bytes
        started = self.fragment_index is None or self.fragment_index > 0
        return self.total_bytes_estimate if started else None


class PostprocessReport(_Report):
    status: str | None = None
    postprocessor: str | None = None


class MetaReport(_Report):
    id: str | None = None
    title: str | None = None
    license: str | None = None
    ext: str | None = None
    filesize_approx: Amount | None = None


class RequestedFormat(_Report):
    format_id: str
    filesize: Amount | None = None
    filesize_approx: Amount | None = None
    height: int | None = None


class FormatsReport(_Report):
    """Empty when a single file holds everything."""

    formats: tuple[RequestedFormat, ...] = ()


class FileReport(_Report):
    path: Path


Report = ProgressReport | PostprocessReport | MetaReport | FormatsReport | FileReport


class MalformedLine(ValueError):
    """A line had a known prefix but its content could not be read."""


def parse_line(text: str) -> Report | None:
    """Read one line from either stream. None means it is ordinary output."""
    if not text.startswith("@@"):
        return None
    prefix, separator, body = text[2:].partition("@@")
    if not separator or prefix not in {"PROG", "POST", "META", "FMTS", "FILE"}:
        return None
    try:
        value, end = json.JSONDecoder().raw_decode(body)
        rest = body[end:]
        if prefix == "PROG":
            if not rest.startswith("|"):
                raise MalformedLine("the format ID is missing")
            return ProgressReport.model_validate({**value, "format_id": json.loads(rest[1:])})
        if rest.strip():
            raise MalformedLine("unexpected text after the data")
        if prefix == "POST":
            return PostprocessReport.model_validate(value)
        if prefix == "META":
            return MetaReport.model_validate(value)
        if prefix == "FMTS":
            return FormatsReport(formats=value or ())
        return FileReport(path=value)
    except (ValueError, TypeError, RecursionError) as exc:
        raise MalformedLine(str(exc)) from exc


class ProgressTracker:
    """Combines reports from one download into progress for the user."""

    def __init__(self) -> None:
        self._progress = DownloadProgress()
        self._exact: set[str] = set()

    def feed(self, report: Report) -> Progress | None:
        if isinstance(report, FormatsReport):
            self._exact = {f.format_id for f in report.formats if f.filesize is not None}
            self._progress.expect(
                {
                    f.format_id: f.filesize if f.filesize is not None else f.filesize_approx
                    for f in report.formats
                }
            )
            return None
        if not isinstance(report, ProgressReport):
            return None
        format_id = report.format_id or ""
        total = report.usable_total
        if report.total_bytes is None and format_id in self._exact:
            total = None  # The exact size is already known, which beats a running estimate.
        return self._progress.update(
            format_id,
            downloaded=report.downloaded_bytes,
            total=total,
            finished=report.status == "finished",
            speed_bps=report.speed,
            eta_s=report.eta,
        )


class YtDlpClient:
    def __init__(self, runner: ProcessRunner, tools: YtDlpTools, work_dir: Path) -> None:
        self._runner = runner
        self._tools = tools
        self._work_dir = work_dir

    def probe(self, video_id: str, log: JobLog, on_start: OnStart | None = None) -> VideoMetadata:
        """Read a video's details without downloading it."""
        argv = probe_args(self._tools, video_url(video_id))
        evidence, data = self._capture_json(argv, log, PROBE_TIMEOUT_S, on_start)
        try:
            metadata = VideoMetadata.model_validate(data)
        except ValidationError as exc:
            raise _unreadable(evidence, f"{exc.error_count()} fields were not valid") from exc
        if metadata.id != video_id:
            raise _unreadable(evidence, "the details belong to a different video")
        return metadata

    def expand_playlist(
        self, playlist_id: str, log: JobLog, on_start: OnStart | None = None
    ) -> PlaylistPreview:
        """List a playlist's videos. These entries carry no reliable license data."""
        argv = playlist_args(self._tools, playlist_url(playlist_id))
        evidence, data = self._capture_json(argv, log, PLAYLIST_TIMEOUT_S, on_start)
        raw_entries = data.get("entries")
        if not isinstance(raw_entries, list):
            raise _unreadable(evidence, "the playlist has no list of videos")
        entries: list[PlaylistEntry] = []
        for raw in raw_entries:
            try:
                entries.append(PlaylistEntry.model_validate(raw))
            except ValidationError:
                log.write("[tubevault] skipped a playlist entry that is not a usable video")
        title = data.get("title")
        return PlaylistPreview(
            id=playlist_id,
            title=title if isinstance(title, str) else None,
            entries=tuple(entries),
            skipped=len(raw_entries) - len(entries),
        )

    def download(
        self,
        request: DownloadRequest,
        log: JobLog,
        on_report: Callable[[Report], None],
        on_start: OnStart | None = None,
        on_output: Callable[[], None] = lambda: None,
    ) -> Path:
        """Download into the staging folder and return the finished file.

        on_output runs for every line, so a caller can notice a download that has gone quiet.
        """
        argv = download_args(self._tools, request, video_url(request.video_id))
        files: list[Path] = []

        def on_line(line: Line) -> bool:
            on_output()
            try:
                report = parse_line(line.text)
            except MalformedLine as exc:
                log.write(f"[tubevault] skipped an unreadable line: {exc}")
                return True
            if report is None:
                return False
            if isinstance(report, FileReport):
                files.append(report.path)
            on_report(report)
            return True

        evidence = stream(
            self._runner,
            Tool.YTDLP,
            argv,
            cwd=request.staging_dir,
            log=log,
            on_line=on_line,
            on_start=on_start,
        )
        if evidence.exit_code != 0:
            raise ToolFailed(evidence)
        if not files:
            raise _unreadable(evidence, "yt-dlp finished without naming a file")
        return files[-1]

    def _capture_json(
        self, argv: list[str], log: JobLog, timeout: float, on_start: OnStart | None
    ) -> tuple[Evidence, dict[str, Any]]:
        evidence, stdout = capture(
            self._runner,
            Tool.YTDLP,
            argv,
            cwd=self._work_dir,
            log=log,
            timeout=timeout,
            on_start=on_start,
        )
        if evidence.exit_code != 0:
            raise ToolFailed(evidence)
        text = next((line for line in reversed(stdout) if line.startswith("{")), "")
        try:
            data = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise _unreadable(evidence, "yt-dlp did not return readable details") from exc
        return evidence, data


def _unreadable(evidence: Evidence, detail: str) -> ToolFailed:
    return ToolFailed(evidence, Outcome(OutcomeKind.FAILED, ErrorCode.UNKNOWN, detail))
