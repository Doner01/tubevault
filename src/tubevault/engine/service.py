"""The only way the command line and the window talk to TubeVault (section 3)."""

from __future__ import annotations

import os
import shutil
import threading
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Final

from pydantic import ValidationError

from tubevault.domain.classifier import OutcomeKind
from tubevault.domain.errors import POLICIES, ErrorCode
from tubevault.domain.formats import UnsupportedContainer, resolve_container
from tubevault.domain.metadata import PlaylistPreview
from tubevault.domain.models import (
    ArchiveItem,
    ArchiveQuery,
    Batch,
    BatchKind,
    Container,
    ControlRequest,
    FormatKey,
    Job,
    JobEvent,
    JobFilter,
    JobOptions,
    JobState,
    LoudnessPreset,
    OutboxEntry,
    OutboxState,
    RightsBasis,
    VaultStatus,
)
from tubevault.domain.rights import RightsRejected, confirm_rights
from tubevault.domain.settings import Settings
from tubevault.domain.states import InvalidTransition, retry_target
from tubevault.domain.urls import InvalidUrl, ParsedUrl, UrlKind, parse_url
from tubevault.infra.binaries import BinaryHealth, BinaryResolver, HealthStatus
from tubevault.infra.db import Database, DatabaseError
from tubevault.infra.files import FileStore
from tubevault.infra.job_log import JobLog, LogFollower
from tubevault.infra.lock import EngineLock
from tubevault.infra.paths import AppPaths, default_library_dir
from tubevault.infra.process import ProcessRunner, SubprocessRunner
from tubevault.infra.redact import Redactor
from tubevault.infra.repositories import (
    ArchiveRepository,
    BatchRepository,
    DuplicateJob,
    JobRepository,
    NotFound,
    OutboxRepository,
)
from tubevault.infra.secrets import (
    KeychainUnavailable,
    SecretInfo,
    SecretStatus,
    SecretStore,
    redact_secrets,
)
from tubevault.infra.settings_store import SettingsStore
from tubevault.infra.sim import ConnectionResult, SimClient, sim_http_client
from tubevault.infra.thumbnails import Download, ThumbnailCache, download
from tubevault.infra.tools import ToolFailed
from tubevault.infra.updater import UpdateFailed, UpdateResult, YtDlpUpdater, http_client
from tubevault.infra.ytdlp import YtDlpClient

from .archiver import Archiver
from .events import EventBus, Listener, OutboxChanged, QueueStatus, Standstill, Unsubscribe
from .health import DiskLevel, DiskMeter, DiskStatus, HealthMonitor, SystemHealth, problem_code
from .ledger import Ledger
from .live_settings import LiveSettings
from .outbox import OutboxWorker
from .pipeline import Pipeline
from .recovery import Recovery
from .results import AddResult, AddStatus, BatchLine, BatchResult, ExportReport, Refused
from .runtime import Runtime
from .scheduler import Scheduler, check_control
from .shelf import Shelf

if TYPE_CHECKING:
    import httpx

__all__ = [
    "AddResult",
    "AddStatus",
    "BatchLine",
    "BatchResult",
    "BinaryHealth",
    "ConnectionResult",
    "DatabaseError",
    "DiskLevel",
    "DiskStatus",
    "ExportReport",
    "HealthStatus",
    "LogFollower",
    "OutboxEntry",
    "OutboxState",
    "Refused",
    "SecretInfo",
    "SecretStatus",
    "Service",
    "SystemHealth",
    "UpdateResult",
]

_JOIN_S: Final = 5
_BUSY_ELSEWHERE: Final = "TubeVault is already running the queue. Close it first."


class Service:
    """Safe to call from any thread. Refused means no, with a reason to show to the user."""

    def __init__(
        self,
        paths: AppPaths,
        *,
        default_library: Path | None = None,
        runner: ProcessRunner | None = None,
        runtime: Runtime | None = None,
        which: Callable[[str], str | None] = shutil.which,
        updater: Callable[[ProcessRunner, Path], UpdateResult] | None = None,
        thumbnails: Download = download,
        secrets: SecretStore | None = None,
        sim_transport: httpx.BaseTransport | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        self._paths = paths
        self._runtime = runtime or Runtime()
        self._runner = runner or SubprocessRunner()
        self._updater = updater or _update_from_github
        self._redact = redactor or Redactor([os.environ.get("SIM_API_KEY", "")])
        self._secrets = secrets or SecretStore()
        for folder in (paths.data_dir, paths.cache_dir, paths.log_dir):
            folder.mkdir(parents=True, exist_ok=True)

        now = self._runtime.now
        self._db = Database(paths.database_file, now=now)
        self.backups = tuple(self._db.migrate())
        self._settings = LiveSettings(
            SettingsStore(paths.settings_file, default_library or default_library_dir())
        )
        self._jobs = JobRepository(self._db, now)
        self._batches = BatchRepository(self._db)
        self._archive = ArchiveRepository(self._db)
        self._outbox = OutboxRepository(self._db, now)
        self._events = EventBus()
        self._sim_http = sim_http_client(sim_transport)
        self._sim_client = SimClient(self._sim_http, now=now)
        self._outbox_worker = OutboxWorker(
            outbox=self._outbox,
            settings=self._settings,
            secrets=self._secrets,
            redact=self._redact,
            client=self._sim_client,
            runtime=self._runtime,
            events=self._events,
        )
        self._disk = DiskMeter(self._runtime.free_bytes, self._settings)
        self._health = HealthMonitor(
            BinaryResolver(
                self._runner, paths.binaries_dir, today=lambda: now().date(), which=which
            ),
            self._settings,
            self._disk,
        )
        self._ledger = Ledger(self._jobs, self._files, self._events)
        self._archiver = Archiver(
            self._db,
            self._jobs,
            self._archive,
            self._files,
            self._runtime,
            self._events,
            outbox=self._outbox,
            settings=self._settings,
        )
        self._scheduler = Scheduler(
            db=self._db,
            jobs=self._jobs,
            ledger=self._ledger,
            archiver=self._archiver,
            pipeline=Pipeline(
                runner=self._runner,
                jobs=self._jobs,
                archive=self._archive,
                archiver=self._archiver,
                health=self._health,
                disk=self._disk,
                settings=self._settings,
                files=self._files,
                open_log=self._open_log,
                work_dir=paths.cache_dir,
                runtime=self._runtime,
                events=self._events,
            ),
            health=self._health,
            disk=self._disk,
            settings=self._settings,
            files=self._files,
            runtime=self._runtime,
            events=self._events,
            outbox=self._outbox_worker,
        )
        self._recovery = Recovery(
            jobs=self._jobs,
            outbox=self._outbox,
            ledger=self._ledger,
            archiver=self._archiver,
            files=self._files,
            gate=self._scheduler.gate,
            runtime=self._runtime,
        )
        self._shelf = Shelf(self._archive, self._archiver, self._files, self._runtime)
        self._thumbnails = ThumbnailCache(paths.cache_dir / "thumbnails", thumbnails)
        self._lock = EngineLock(paths.lock_file)
        self._owner = threading.RLock()
        self._thread: threading.Thread | None = None

    def _files(self) -> FileStore:
        return FileStore(self._settings().library_dir)

    def _open_log(self, job_id: str) -> JobLog:
        return JobLog(self._paths.job_log(job_id), self._redact)

    # Running the queue

    def acquire(self) -> bool:
        """Become the one process that runs the queue, and repair what a crash left behind."""
        with self._owner:
            if self._lock.held:
                return True
            if not self._lock.acquire():
                return False
            try:
                self._recovery.run()
            except BaseException:
                self._lock.release()
                raise
            return True

    def start(self) -> bool:
        """Run the queue in the background. Returns False if another process already does."""
        with self._owner:
            if not self.acquire():
                return False
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._scheduler.run, name="scheduler", daemon=True
                )
                self._thread.start()
            return True

    def tick(self) -> None:
        """Do one step of the queue by hand. start() does this by itself."""
        self._scheduler.tick()

    def close(self) -> None:
        """Stop running jobs so that they continue at the next start. The service ends here."""
        with self._owner:
            ended = self._scheduler.close()
            if self._thread is not None:
                self._thread.join(_JOIN_S)
                ended = ended and not self._thread.is_alive()
            if ended:
                # Otherwise a worker still uses both. The process is ending, which frees them.
                self._sim_http.close()
                self._db.close()
                self._lock.release()

    @contextmanager
    def _as_owner(self) -> Iterator[bool]:
        """Whether this process may act on jobs itself, taking the lock briefly if it is free."""
        if self._lock.held:
            # Don't make others wait here: an update can take minutes, and pausing must not.
            yield True
            return
        with self._owner:
            if self._lock.held:
                yield True
            elif self._lock.acquire():
                try:
                    yield True
                finally:
                    self._lock.release()
            else:
                yield False

    @property
    def queue_status(self) -> QueueStatus:
        return self._scheduler.gate.status

    def standstill(self) -> Standstill | None:
        """Not None once the queue has nothing to do, or can't go on without the user."""
        return self._scheduler.standstill()

    # Adding

    def add_url(self, url: str, opts: JobOptions) -> AddResult:
        """Add one video. Its details and rights are looked up by the queue afterwards."""
        parsed = _parse(url)
        if parsed.kind is UrlKind.PLAYLIST:
            raise Refused("This link is a playlist. Choose which of its videos to add.")
        return self._add(parsed, opts)

    def add_batch(
        self, urls: Sequence[str], opts: JobOptions, *, playlist: PlaylistPreview | None = None
    ) -> BatchResult:
        """Add several videos. A bad link is reported and does not stop the others."""
        self._container(opts)
        batch = Batch(
            id=self._runtime.new_id(),
            kind=BatchKind.PLAYLIST if playlist else BatchKind.BATCH,
            title=playlist.title if playlist else None,
            source_url=f"https://www.youtube.com/playlist?list={playlist.id}" if playlist else None,
            created_at=self._runtime.now(),
        )
        used = False
        lines: list[BatchLine] = []
        for url in urls:
            try:
                parsed = _parse(url)
                if parsed.kind is UrlKind.PLAYLIST:
                    raise Refused("This link is a playlist, not a video.")
                if (found := self._find_existing(parsed, opts)) is None and not used:
                    self._batches.add(batch)
                    used = True
                result = found or self._add(parsed, opts, batch.id)
            except Refused as exc:
                lines.append(BatchLine(url, error=str(exc)))
            else:
                lines.append(BatchLine(url, result))
        return BatchResult(batch if used else None, tuple(lines))

    def _container(self, opts: JobOptions) -> Container:
        try:
            return resolve_container(
                opts.format_key, opts.container, self._settings().default_container
            )
        except UnsupportedContainer as exc:
            raise Refused(str(exc)) from exc

    def _find_existing(self, parsed: ParsedUrl, opts: JobOptions) -> AddResult | None:
        assert parsed.video_id is not None
        choice = (opts.format_key, self._container(opts), opts.loudness_preset)
        item = self._archive.find(parsed.video_id, *choice)
        if item is not None:
            return AddResult(AddStatus.ARCHIVED, item=item, playlist_id=parsed.playlist_id)
        job = self._jobs.find_active(parsed.video_id, *choice)
        if job is not None:
            return AddResult(AddStatus.DUPLICATE, job=job, playlist_id=parsed.playlist_id)
        return None

    def _add(self, parsed: ParsedUrl, opts: JobOptions, batch_id: str | None = None) -> AddResult:
        found = self._find_existing(parsed, opts)
        if found is not None:
            return found
        assert parsed.video_id is not None
        now = self._runtime.now()
        job = Job(
            id=self._runtime.new_id(),
            batch_id=batch_id,
            video_id=parsed.video_id,
            canonical_url=parsed.canonical_url,
            rights_evidence=(opts.public_domain_reason or "").strip() or None,
            format_key=opts.format_key,
            container=self._container(opts),
            loudness_preset=opts.loudness_preset,
            queue_pos=0,
            created_at=now,
            updated_at=now,
        )
        try:
            job = self._jobs.add(job)
        except DuplicateJob:
            # Another process added it between the look-up and now.
            found = self._find_existing(parsed, opts)
            if found is None:
                raise Refused("This video was just added elsewhere. Try again.") from None
            return found
        self._ledger.announce(job.id)
        self._scheduler.wake()
        return AddResult(AddStatus.CREATED, job=job, playlist_id=parsed.playlist_id)

    def expand_playlist(self, url: str) -> PlaylistPreview:
        """List a playlist's videos. This takes a while, so never call it on a UI thread."""
        playlist_id = _parse(url).playlist_id
        if playlist_id is None:
            raise Refused("This link does not name a playlist.")
        status = self.queue_status
        if status.code in (ErrorCode.RATE_LIMITED, ErrorCode.BOT_CHECK):
            raise Refused(status.message, status.code)
        if not self._health.is_known or not self._health.is_current:
            self._health.refresh()
        problem = self._health.probe_problem()
        if problem is not None:
            code = problem_code(problem)
            raise Refused(POLICIES[code].message, code)
        client = YtDlpClient(self._runner, self._health.ytdlp_tools(), self._paths.cache_dir)
        with JobLog(self._paths.log_dir / "playlists.log", self._redact) as log:
            try:
                return client.expand_playlist(playlist_id, log)
            except ToolFailed as exc:
                failed = exc.outcome.kind is OutcomeKind.FAILED
                code = (exc.outcome.code if failed else None) or ErrorCode.UNKNOWN
                if code is ErrorCode.RATE_LIMITED and self._lock.held:
                    self._scheduler.rate_limited()
                raise Refused(POLICIES[code].message, code) from exc

    # Changing jobs

    def set_rights(self, job_id: str, basis: RightsBasis, evidence: str | None) -> Job:
        """Answer the rights question for a video that needs review."""
        job = self._job(job_id)
        try:
            decision = confirm_rights(
                basis,
                evidence,
                license_raw=job.license_raw,
                channel_id=job.channel_id,
                own_channel_ids=self._settings().own_channel_ids,
            )
        except RightsRejected as exc:
            raise Refused(str(exc), ErrorCode.RIGHTS_REQUIRED) from exc
        if job.state is not JobState.NEEDS_REVIEW:
            raise Refused("This video is not waiting for a rights review.")
        return self._queue_again(
            job,
            code="RIGHTS_SET",
            message=decision.explanation,
            rights=(decision.basis, decision.evidence),
        )

    def pause(self, job_id: str) -> None:
        self._control(job_id, ControlRequest.PAUSE)

    def cancel(self, job_id: str) -> None:
        self._control(job_id, ControlRequest.CANCEL)

    def _control(self, job_id: str, request: ControlRequest) -> None:
        job = self._job(job_id)
        with self._as_owner() as owner:
            if not owner:
                check_control(job, request)
                self._jobs.request_control(job_id, request)
            elif request is ControlRequest.PAUSE:
                self._scheduler.pause(job_id)
            else:
                self._scheduler.cancel(job_id)

    def resume(self, job_id: str) -> None:
        """Continue a paused job from its partial files."""
        job = self._job(job_id)
        if job.state is JobState.QUEUED:
            return
        if job.state is JobState.RUNNING and job.control_request is ControlRequest.PAUSE:
            raise Refused("The download is still being paused. Try again in a moment.")
        if job.state is not JobState.PAUSED:
            raise Refused("Only a paused download can be resumed.")
        self._queue_again(job, code="RESUMED", message="Resumed")

    def retry(
        self,
        job_id: str,
        *,
        format_key: FormatKey | None = None,
        container: Container | None = None,
        loudness_preset: LoudnessPreset | None = None,
    ) -> Job:
        """Try a failed job again, optionally in another quality or without normalizing."""
        job = self._job(job_id)
        if job.state is not JobState.FAILED:
            raise Refused("Only a failed download can be retried.")
        key = format_key or job.format_key
        # Keep the container unless the new format needs another one.
        keeps_kind = container is None and key is job.format_key
        opts = JobOptions(
            format_key=key,
            container=job.container if keeps_kind else container,
            loudness_preset=loudness_preset or job.loudness_preset,
        )
        found = self._find_existing(_parse(job.canonical_url), opts)
        if found is not None:
            raise Refused(POLICIES[ErrorCode.DUPLICATE].message, ErrorCode.DUPLICATE)
        new_container = self._container(opts)
        if (key, new_container) != (job.format_key, job.container):
            self._ledger.delete_staging(job_id)
        return self._queue_again(
            job,
            code="RETRIED",
            message="Trying again",
            choice=(key, new_container, opts.loudness_preset),
        )

    def _queue_again(
        self,
        job: Job,
        *,
        code: str,
        message: str,
        rights: tuple[RightsBasis | None, str | None] | None = None,
        choice: tuple[FormatKey, Container, LoudnessPreset] | None = None,
    ) -> Job:
        basis, evidence = rights or (job.rights_basis, job.rights_evidence)
        key, container, loudness = choice or (job.format_key, job.container, job.loudness_preset)
        try:
            moved = self._ledger.move(
                job.id,
                retry_target(has_rights=basis is not None),
                code=code,
                message=message,
                rights_basis=basis,
                rights_evidence=evidence,
                rights_confirmed_at=self._runtime.now() if rights else job.rights_confirmed_at,
                format_key=key,
                container=container,
                loudness_preset=loudness,
                attempt=0,
            )
        except DuplicateJob as exc:
            raise Refused(POLICIES[ErrorCode.DUPLICATE].message, ErrorCode.DUPLICATE) from exc
        except InvalidTransition as exc:
            raise Refused("The job has just changed. Look at it again.") from exc
        self._scheduler.wake()
        return moved

    def retry_now(self, job_id: str) -> Job:
        """Skip the wait before the next attempt."""
        job = self._job(job_id)
        if job.state is not JobState.RETRY_WAIT:
            raise Refused("This download is not waiting to retry.")
        try:
            moved = self._ledger.move(
                job_id, JobState.QUEUED, code="RETRYING", message="Trying again"
            )
        except InvalidTransition as exc:
            raise Refused("The job has just changed. Look at it again.") from exc
        self._scheduler.wake()
        return moved

    def move_job(self, job_id: str, before_id: str | None) -> None:
        """Change the order in which waiting videos download."""
        if self._job(job_id).state is not JobState.QUEUED:
            raise Refused("Only a waiting video can be moved.")
        self._jobs.move_before(job_id, before_id)
        self._scheduler.wake()

    # The library

    def check_item(self, item: ArchiveItem) -> ArchiveItem:
        return self._shelf.check(item)

    def relocate_item(self, item_id: str, chosen: Path) -> ArchiveItem:
        return self._shelf.relocate(item_id, chosen)

    def remove_item(self, item_id: str, *, delete_file: bool) -> None:
        self._shelf.remove(item_id, delete_file=delete_file)

    def note_path(self, item: ArchiveItem) -> Path | None:
        return self._shelf.note_path(item)

    def export_note(self, item_id: str) -> ArchiveItem:
        return self._shelf.export_note(item_id)

    def note_problems(self) -> int:
        return self._shelf.note_problems()

    def thumbnail(self, job_id: str) -> Path | None:
        """This may use the network, so never call it on a UI thread."""
        job = self._job(job_id)
        path = self._thumbnails.get(job.video_id)
        if path is not None and job.thumbnail_path != str(path):
            self._jobs.set_details(job_id, thumbnail_path=str(path))
        return path

    def disk_status(self) -> DiskStatus:
        return self._disk.read()

    # Reading

    def _job(self, job_id: str) -> Job:
        try:
            return self._jobs.get(job_id)
        except NotFound as exc:
            raise Refused("There is no job with that ID.") from exc

    def get_job(self, job_id: str) -> Job:
        return self._job(job_id)

    def list_jobs(self, flt: JobFilter) -> list[Job]:
        return self._jobs.list_jobs(flt)

    def job_events(self, job_id: str) -> list[JobEvent]:
        return self._jobs.events(job_id)

    def search_archive(self, query: ArchiveQuery) -> list[ArchiveItem]:
        return self._archive.search(query)

    def count_archive(self, query: ArchiveQuery) -> int:
        return self._archive.count(query)

    def media_path(self, item: ArchiveItem) -> Path:
        return self._files().media_path(item)

    def read_log(self, job_id: str, tail: int = 500) -> list[str]:
        """The last lines of what the programs printed, across one log rotation."""
        path = self._paths.job_log(self._job(job_id).id)
        lines: deque[str] = deque(maxlen=max(0, tail))
        for part in (path.with_name(f"{path.name}.1"), path):
            try:
                with part.open(encoding="utf-8", errors="replace") as handle:
                    lines.extend(line.rstrip("\n") for line in handle)
            except FileNotFoundError:
                continue
        return list(lines)

    def follow_log(self, job_id: str) -> LogFollower:
        """Read a job's log and keep up with it while the job runs."""
        return LogFollower(self._paths.job_log(self._job(job_id).id))

    @property
    def paths(self) -> AppPaths:
        """Where TubeVault keeps its settings, database and logs."""
        return self._paths

    def health(self) -> SystemHealth:
        """The last check of the programs, with a fresh look at the disk."""
        return self._health.last()

    def check_health(self) -> SystemHealth:
        """Check every program again. This can take a while."""
        health = self._health.refresh()
        self._scheduler.wake()
        return health

    def subscribe(self, fn: Listener) -> Unsubscribe:
        return self._events.subscribe(fn)

    # Settings and upkeep

    @property
    def settings(self) -> Settings:
        return self._settings()

    @property
    def corrupt_settings_copy(self) -> Path | None:
        """Where a damaged settings file was moved, or None if it was fine."""
        return self._settings.corrupt_copy

    def acknowledge_terms(self) -> None:
        """Remember that the user has read the notice about YouTube's terms."""
        self.change_settings(tos_acknowledged_at=self._runtime.now())

    def add_own_channel(self, channel_id: str) -> bool:
        """Call only after the user confirmed controlling it. False if it was already there."""
        self._settings.reload(library_in_use=self._scheduler.has_active)
        known = self._settings().own_channel_ids
        if channel_id in known:
            return False
        self.change_settings(own_channel_ids=(*known, channel_id))
        return True

    def change_settings(self, **changes: object) -> None:
        """Change only the named settings, on top of what is on disk now.

        Anything another process saved meanwhile is kept, which saving a whole Settings object
        that was read earlier would not do. An invalid value is refused and nothing is saved.
        """
        self._settings.reload(library_in_use=self._scheduler.has_active)
        values = self._settings().model_dump() | changes
        try:
            settings = Settings.model_validate(values)
        except ValidationError as exc:
            raise Refused(f"That value is not valid: {exc.errors()[0]['msg']}") from exc
        self.save_settings(settings)

    def save_settings(self, settings: Settings) -> None:
        moved = settings.library_dir != self._settings().library_dir
        if moved and self._scheduler.has_active:
            raise Refused("Pause running downloads before you change the library folder.")
        self._settings.save(settings)
        self._scheduler.wake()

    def update_ytdlp(self) -> UpdateResult:
        """Install the newest yt-dlp. Only ever called because the user asked for it."""
        with self._as_owner() as owner:
            if not owner:
                raise Refused(_BUSY_ELSEWHERE)
            with self._scheduler.reserved():
                try:
                    result = self._updater(self._runner, self._paths.binaries_dir)
                except UpdateFailed as exc:
                    raise Refused(str(exc)) from exc
                self._health.refresh()
        return result

    def rebuild_exports(self, *, notes: bool = True, jsonl: bool = True) -> ExportReport:
        """Write archive.jsonl and the study notes again. The user's own text is kept."""
        items = self._archive.all()
        problems: list[ArchiveItem] = []
        try:
            if jsonl:
                self._archiver.rebuild_jsonl()
        except OSError as exc:
            raise Refused(f"archive.jsonl could not be written: {exc}") from exc
        if notes:
            written = [self._archiver.write_note(item) for item in items]
            problems = [item for item in written if item.vault_status is not VaultStatus.WRITTEN]
        done = len(items) - len(problems) if notes else 0
        return ExportReport(len(items), done, tuple(problems))

    # Optional Sim hook

    def sim_key_status(self) -> SecretInfo:
        """Where the Sim API key comes from, never the key itself."""
        return self._secrets.status()

    def set_sim_key(self, key: str) -> SecretInfo:
        """Store the Sim API key in the OS keychain and register it for log redaction."""
        try:
            self._secrets.set_sim_key(key)
        except (ValueError, KeychainUnavailable) as exc:
            raise Refused(str(exc)) from exc
        self._redact.add(key.strip())
        return self._secrets.status()

    def clear_sim_key(self) -> SecretInfo:
        """Remove the Sim API key from the OS keychain."""
        try:
            self._secrets.delete_sim_key()
        except KeychainUnavailable as exc:
            raise Refused(str(exc)) from exc
        return self._secrets.status()

    def test_sim_connection(self) -> ConnectionResult:
        """Read-only check against Sim. Never executes the workflow or blocks downloads."""
        key = redact_secrets(self._secrets, self._redact.add)
        if key is None:
            return ConnectionResult(
                False, None, "Sim API key is not set. Set SIM_API_KEY or save it in Settings."
            )
        result = self._sim_client.test_connection(self._settings().sim.workflow_id, api_key=key)
        return ConnectionResult(result.ok, result.http_status, self._redact(result.message))

    def list_outbox(self) -> list[OutboxEntry]:
        """All Sim delivery records, newest first."""
        return self._outbox.all()

    def resend_outbox(self, entry_id: str, *, confirmed: bool = False) -> OutboxEntry:
        """Re-queue an uncertain Sim delivery with the same run ID after confirmation."""
        try:
            entry = self._outbox.get(entry_id)
        except NotFound as exc:
            raise Refused("There is no Sim delivery with that ID.") from exc
        if entry.state is not OutboxState.UNCERTAIN:
            raise Refused("Only an uncertain Sim delivery can be sent again.")
        if not confirmed:
            raise Refused("Confirm that sending this entry again may run the Sim workflow twice.")
        self._outbox_worker.reset_entry(entry_id)
        self._outbox.update(
            entry_id,
            OutboxState.PENDING,
            attempts=0,
            next_attempt_at=self._runtime.now(),
            http_status=None,
            last_error=None,
        )
        updated = self._outbox.get(entry_id)
        self._events.publish(OutboxChanged(updated))
        self._scheduler.wake()
        return updated


def _parse(url: str) -> ParsedUrl:
    try:
        return parse_url(url)
    except InvalidUrl as exc:
        raise Refused(str(exc)) from exc


def _update_from_github(runner: ProcessRunner, folder: Path) -> UpdateResult:
    with http_client() as client:
        return YtDlpUpdater(client, runner, folder).update()
