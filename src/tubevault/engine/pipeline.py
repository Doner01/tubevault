"""Runs one job through its stages on a worker thread (sections 4.3 to 4.6 and 8.3)."""

from __future__ import annotations

import errno
from collections.abc import Callable
from pathlib import Path
from typing import Final

from tubevault.domain.classifier import OutcomeKind
from tubevault.domain.errors import POLICIES, ErrorCode
from tubevault.domain.formats import PRESETS
from tubevault.domain.loudness import LOUDNESS_TARGETS
from tubevault.domain.metadata import VideoMetadata
from tubevault.domain.models import (
    EventLevel,
    Job,
    Loudness,
    LoudnessPreset,
    Progress,
    Stage,
)
from tubevault.domain.settings import Settings
from tubevault.infra.ffmpeg import FfmpegClient, MediaInfo
from tubevault.infra.files import FileStore, sha256_file
from tubevault.infra.job_log import JobLog
from tubevault.infra.process import ProcessRunner, RunningProcess
from tubevault.infra.repositories import ArchiveRepository, JobRepository
from tubevault.infra.tools import ToolFailed
from tubevault.infra.ytdlp import (
    DownloadRequest,
    PostprocessReport,
    ProgressTracker,
    Report,
    YtDlpClient,
)

from . import checkpoint
from .active import ActiveJob
from .archiver import Archiver
from .checkpoint import Checkpoint, VerifiedFile
from .events import EventBus, JobChanged, JobProgressed
from .health import DiskMeter, HealthMonitor
from .runtime import Runtime

_SAVE_PROGRESS_EVERY_S: Final = 1.0
_WINDOWS_DISK_FULL: Final = 112


class JobFailed(Exception):
    def __init__(self, code: ErrorCode, detail: str | None = None) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class _NotVerified(Exception):
    """The finished file is not what was asked for."""


def os_error_code(exc: OSError) -> ErrorCode:
    if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) == _WINDOWS_DISK_FULL:
        return ErrorCode.DISK_FULL
    if isinstance(exc, PermissionError):
        return ErrorCode.PERMISSION
    return ErrorCode.UNKNOWN


class Pipeline:
    def __init__(
        self,
        *,
        runner: ProcessRunner,
        jobs: JobRepository,
        archive: ArchiveRepository,
        archiver: Archiver,
        health: HealthMonitor,
        disk: DiskMeter,
        settings: Callable[[], Settings],
        files: Callable[[], FileStore],
        open_log: Callable[[str], JobLog],
        work_dir: Path,
        runtime: Runtime,
        events: EventBus,
    ) -> None:
        self._runner = runner
        self._jobs = jobs
        self._archive = archive
        self._archiver = archiver
        self._health = health
        self._disk = disk
        self._settings = settings
        self._files = files
        self._open_log = open_log
        self._work_dir = work_dir
        self._runtime = runtime
        self._events = events

    def probe(self, active: ActiveJob) -> VideoMetadata:
        """Read a video's details. Raises Interrupted or JobFailed."""
        job = self._jobs.get(active.job_id)
        client = YtDlpClient(self._runner, self._health.ytdlp_tools(), self._work_dir)
        with self._open_log(job.id) as log:
            metadata = self._guard(
                active, lambda: client.probe(job.video_id, log, self._attach(active))
            )
        if metadata.is_live:
            raise JobFailed(ErrorCode.LIVE_NOT_SUPPORTED)
        return metadata

    def run(self, active: ActiveJob) -> None:
        """Download, normalize, check and archive. Raises Interrupted or JobFailed."""
        job = self._jobs.get(active.job_id)
        with self._open_log(job.id) as log:
            self._guard(active, lambda: self._run_twice(_JobRun(self, active, job, log)))

    def _run_twice(self, run: _JobRun) -> None:
        """A file that fails its checks is downloaded once more from the start."""
        try:
            run.all_stages()
        except _NotVerified as exc:
            message = f"{exc} Downloading it again."
            self._jobs.add_event(run.job.id, EventLevel.WARNING, ErrorCode.VERIFY_FAILED, message)
            self._files().delete_staging(run.job.id)
            try:
                run.all_stages()
            except _NotVerified as again:
                raise JobFailed(ErrorCode.VERIFY_FAILED, str(again)) from again

    def _attach(self, active: ActiveJob) -> Callable[[RunningProcess], None]:
        def attach(process: RunningProcess) -> None:
            started_at = self._runtime.process_started_at(process.pid)
            self._jobs.set_worker(active.job_id, process.pid, started_at)
            active.attach(process)

        return attach

    def _guard[T](self, active: ActiveJob, work: Callable[[], T]) -> T:
        """Explain a failure in the order of section 8: intent, disk, error text, exit code."""
        try:
            active.check()
            result = work()
        except ToolFailed as exc:
            active.check()
            if self._disk.read().is_critical:
                raise JobFailed(ErrorCode.DISK_LOW) from exc
            outcome = exc.outcome
            if outcome.kind is not OutcomeKind.FAILED or outcome.code is None:
                raise JobFailed(ErrorCode.UNKNOWN, outcome.detail) from exc
            raise JobFailed(outcome.code, outcome.detail) from exc
        except OSError as exc:
            active.check()
            raise JobFailed(os_error_code(exc), str(exc)) from exc
        return result


class _JobRun:
    """One attempt at one job."""

    def __init__(self, pipeline: Pipeline, active: ActiveJob, job: Job, log: JobLog) -> None:
        self._p = pipeline
        self._active = active
        self._log = log
        self._ffmpeg = FfmpegClient(pipeline._runner, pipeline._health.ffmpeg_tools())
        self._attach = pipeline._attach(active)
        self._saved_at: float | None = None
        self._staging = Path()
        self.job = job

    def all_stages(self) -> None:
        self._staging = self._p._files().create_staging(self.job.id)
        done = checkpoint.load(self._staging)
        if done is None or not self._can_reuse(done):
            done = self._download()
        if done.loudness is None:
            done = self._normalize(done)
        done = self._verify(done)
        self._finalize(done)

    def _can_reuse(self, done: Checkpoint) -> bool:
        """The user may have changed the loudness since this file was made."""
        if done.loudness is not None and done.loudness.preset is not self.job.loudness_preset:
            return False
        return (self._staging / done.file).is_file()

    def _enter(self, stage: Stage) -> None:
        self._active.check()
        self._active.stage = stage
        self._active.touch()
        self._saved_at = None
        self._p._jobs.set_stage(self.job.id, stage)
        self._p._events.publish(JobChanged(self._p._jobs.get(self.job.id)))

    def _report(self, progress: Progress) -> None:
        now = self._p._runtime.monotonic()
        if self._saved_at is None or now - self._saved_at >= _SAVE_PROGRESS_EVERY_S:
            self._saved_at = now
            self._p._jobs.set_progress(self.job.id, progress)
        self._p._events.publish(JobProgressed(self.job.id, progress))

    def _download(self) -> Checkpoint:
        self._enter(Stage.DOWNLOAD)
        tracker = ProgressTracker()

        def on_report(report: Report) -> None:
            if isinstance(report, PostprocessReport):
                if report.status == "started" and self._active.stage is Stage.DOWNLOAD:
                    self._begin_merge()
                return
            progress = tracker.feed(report)
            if progress is not None:
                self._report(progress)

        client = YtDlpClient(self._p._runner, self._p._health.ytdlp_tools(), self._p._work_dir)
        job = self.job
        path = client.download(
            DownloadRequest(
                job.video_id,
                job.format_key,
                job.container,
                self._staging,
                self._p._settings().rate_limit_kbps,
            ),
            self._log,
            on_report,
            on_start=self._attach,
            on_output=self._active.touch,
        )
        if path.parent.resolve() != self._staging.resolve() or not path.is_file():
            raise JobFailed(ErrorCode.UNKNOWN, "yt-dlp named a file that is not there")
        return checkpoint.save(self._staging, Checkpoint(file=path.name))

    def _begin_merge(self) -> None:
        """An interruption is noticed when yt-dlp stops, so it is not checked here."""
        self._active.stage = Stage.MERGE
        self._p._jobs.set_stage(self.job.id, Stage.MERGE)
        self._p._events.publish(JobChanged(self._p._jobs.get(self.job.id)))

    def _normalize(self, done: Checkpoint) -> Checkpoint:
        preset = self.job.loudness_preset
        target = LOUDNESS_TARGETS.get(preset)
        if target is None:
            return self._remember(done, Loudness(status="off", preset=LoudnessPreset.OFF))
        source = self._staging / done.file
        self._enter(Stage.MEASURE)
        info = self._ffmpeg.inspect(source, self._log, self._attach)
        if info.audio is None:
            return self._skip(done, "The video has no audio.")
        measured = self._retry_once(
            lambda: self._ffmpeg.measure(source, target, self._log, self._attach)
        )
        if measured.skip_reason:
            return self._skip(done, measured.skip_reason)
        self._enter(Stage.NORMALIZE)
        partial, mode = self._retry_once(
            lambda: self._ffmpeg.normalize(
                source,
                target,
                measured,
                self.job.container,
                self._log,
                duration_s=info.format.duration,
                on_percent=lambda percent: self._report(Progress(percent=percent)),
                on_start=self._attach,
            )
        )
        # The source stays until the checkpoint names the new file. A crash in between only
        # repeats this stage, and never normalizes the same audio twice.
        normalized = source.with_name(f"{source.stem}.normalized{source.suffix}")
        partial.replace(normalized)
        done = checkpoint.save(
            self._staging,
            Checkpoint(
                file=normalized.name,
                loudness=Loudness(
                    status="applied",
                    preset=preset,
                    target_i=target.integrated,
                    input_i=measured.input_i,
                    mode=mode,
                ),
            ),
        )
        source.unlink(missing_ok=True)
        return done

    def _skip(self, done: Checkpoint, reason: str) -> Checkpoint:
        self._p._jobs.add_event(
            self.job.id, EventLevel.WARNING, "LOUDNESS_SKIPPED", f"Volume left as it is. {reason}"
        )
        preset = self.job.loudness_preset
        return self._remember(done, Loudness(status="skipped", preset=preset, reason=reason))

    def _remember(self, done: Checkpoint, loudness: Loudness) -> Checkpoint:
        return checkpoint.save(self._staging, done.model_copy(update={"loudness": loudness}))

    def _retry_once[T](self, work: Callable[[], T]) -> T:
        for _ in range(POLICIES[ErrorCode.FFMPEG_FAILED].max_retries):
            try:
                return work()
            except ToolFailed as exc:
                self._active.check()
                if exc.outcome.code is not ErrorCode.FFMPEG_FAILED:
                    raise
                self._p._jobs.add_event(
                    self.job.id,
                    EventLevel.WARNING,
                    ErrorCode.FFMPEG_FAILED,
                    "ffmpeg failed, so this step is repeated once.",
                )
        return work()

    def _verify(self, done: Checkpoint) -> Checkpoint:
        self._enter(Stage.VERIFY)
        path = self._staging / done.file
        size = path.stat().st_size
        if size == 0:
            raise _NotVerified("The file is empty.")
        try:
            info = self._ffmpeg.inspect(path, self._log, self._attach)
        except ToolFailed as exc:
            self._active.check()  # A check that was stopped says nothing about the file.
            if exc.outcome.code is not ErrorCode.FFMPEG_FAILED:
                raise
            raise _NotVerified("ffprobe can't read the file.") from exc
        self._check_content(path, info)
        verified = VerifiedFile(
            size_bytes=size,
            sha256=sha256_file(path, self._active.check),
            duration_s=info.format.duration,
            height=info.video.height if info.video else None,
            vcodec=info.video.codec_name if info.video else None,
            acodec=info.audio.codec_name if info.audio else None,
        )
        return checkpoint.save(self._staging, done.model_copy(update={"verified": verified}))

    def _check_content(self, path: Path, info: MediaInfo) -> None:
        job = self.job
        preset = PRESETS[job.format_key]
        if path.suffix != f".{job.container}":
            raise _NotVerified(f"The file is {path.suffix or 'unnamed'}, not .{job.container}.")
        if not preset.is_audio and info.video is None:
            raise _NotVerified("The file has no video.")
        if info.audio is None:
            metadata = VideoMetadata.model_validate(job.metadata) if job.metadata else None
            if preset.is_audio or (metadata is not None and metadata.has_audio):
                raise _NotVerified("The file has no audio.")
            self._p._jobs.add_event(
                job.id, EventLevel.WARNING, "NO_AUDIO", "This video has no audio."
            )
        if job.duration_s is None:
            return
        actual = info.format.duration
        if actual is None:
            raise _NotVerified("The file does not say how long it is.")
        if abs(actual - job.duration_s) > max(2.0, job.duration_s * 0.01):
            raise _NotVerified(
                f"The file lasts {actual:.0f} seconds instead of {job.duration_s:.0f}."
            )

    def _finalize(self, done: Checkpoint) -> None:
        job = self.job
        if self._p._archive.find(job.video_id, job.format_key, job.container, job.loudness_preset):
            raise JobFailed(ErrorCode.DUPLICATE)
        self._active.begin_saving()
        self._active.stage = Stage.FINALIZE
        self._p._jobs.set_stage(job.id, Stage.FINALIZE)
        self._p._events.publish(JobChanged(self._p._jobs.get(job.id)))
        try:
            target = self._p._archiver.move(job, self._staging / done.file)
        except ValueError as exc:  # The library folder's path is too long.
            raise JobFailed(ErrorCode.PERMISSION, str(exc)) from exc
        self._p._archiver.commit(self._p._jobs.get(job.id), target, done)
