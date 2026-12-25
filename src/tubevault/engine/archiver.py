"""Moves a finished file into the library and records it (section 8.3, steps 3 to 5)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from tubevault.domain.errors import POLICIES, ErrorCode
from tubevault.domain.metadata import VideoMetadata
from tubevault.domain.models import (
    ArchiveItem,
    EventLevel,
    Job,
    JobState,
    OutboxEntry,
    OutboxState,
    VaultStatus,
)
from tubevault.domain.rights import attribution_text
from tubevault.domain.settings import Settings
from tubevault.domain.sim import build_sim_payload, run_id_for
from tubevault.export import jsonl, vault
from tubevault.infra.db import Database
from tubevault.infra.files import FileStore
from tubevault.infra.repositories import ArchiveRepository, JobRepository, OutboxRepository

from .checkpoint import Checkpoint
from .events import ArchiveChanged, EventBus, OutboxChanged
from .runtime import Runtime

_log = logging.getLogger(__name__)


class Archiver:
    def __init__(
        self,
        db: Database,
        jobs: JobRepository,
        archive: ArchiveRepository,
        files: Callable[[], FileStore],
        runtime: Runtime,
        events: EventBus,
        *,
        outbox: OutboxRepository | None = None,
        settings: Callable[[], Settings] | None = None,
    ) -> None:
        self._db = db
        self._jobs = jobs
        self._archive = archive
        self._files = files
        self._runtime = runtime
        self._events = events
        self._outbox = outbox
        self._settings = settings
        self._export_lock = threading.Lock()
        self._place_lock = threading.Lock()

    def move(self, job: Job, source: Path) -> Path:
        """Save the target path first, so a crash after the move can be repaired."""
        files = self._files()
        # One job at a time: a name is only taken once its file is there, and two formats of
        # one video that finish together would otherwise both pick the same free name.
        with self._place_lock:
            for last_name in (False, False, True):
                target = files.choose_media_path(
                    job,
                    source.suffix.removeprefix("."),
                    is_taken=self._archive.path_taken,
                    other_versions=self._archive.has_video(job.video_id),
                )
                self._jobs.set_final_path(job.id, str(target))
                try:
                    self._move_patiently(files, source, target)
                except FileExistsError:
                    # Another program took the name since it was picked. That file is left
                    # alone, and the next free name is used instead of failing the job.
                    if last_name:
                        raise
                else:
                    return target
        raise AssertionError("the last name either works or raises")

    def _move_patiently(self, files: FileStore, source: Path, target: Path) -> None:
        delays = iter(POLICIES[ErrorCode.PERMISSION].retry_delays_s)
        while True:
            try:
                files.move_into_place(source, target)
            except PermissionError:
                # Antivirus software may hold a new file for a moment.
                delay = next(delays, None)
                if delay is None:
                    raise
                self._runtime.sleep(delay)
            else:
                return

    def commit(self, job: Job, target: Path, done: Checkpoint) -> ArchiveItem:
        """Record the item and complete the job in one transaction, then write the exports."""
        files = self._files()
        assert done.verified is not None
        assert job.rights_basis is not None
        title = job.title or job.video_id
        item = ArchiveItem(
            id=self._runtime.new_id(),
            job_id=job.id,
            video_id=job.video_id,
            canonical_url=job.canonical_url,
            title=title,
            channel=job.channel,
            channel_id=job.channel_id,
            upload_date=job.upload_date,
            duration_s=job.duration_s if job.duration_s is not None else done.verified.duration_s,
            format_key=job.format_key,
            container=job.container,
            loudness_preset=job.loudness_preset,
            loudness=done.loudness,
            height=done.verified.height,
            vcodec=done.verified.vcodec,
            acodec=done.verified.acodec,
            rel_path=files.relative(target),
            size_bytes=done.verified.size_bytes,
            sha256=done.verified.sha256,
            license_raw=job.license_raw,
            rights_basis=job.rights_basis,
            rights_evidence=job.rights_evidence,
            attribution=attribution_text(title, job.channel, job.canonical_url, job.rights_basis),
            completed_at=self._runtime.now(),
        )
        outbox_entry = self._build_outbox(job, item)
        with self._db.transaction():
            self._archive.add(item)
            self._jobs.transition(
                job.id, JobState.COMPLETED, code="COMPLETED", message="Saved to the library"
            )
            if outbox_entry is not None:
                assert self._outbox is not None
                self._outbox.add(outbox_entry)
        self._after_commit(job.id, item, outbox_entry)
        return item

    def _build_outbox(self, job: Job, item: ArchiveItem) -> OutboxEntry | None:
        if self._outbox is None or self._settings is None:
            return None
        sim = self._settings().sim
        if not sim.enabled:
            return None
        metadata = VideoMetadata.model_validate(job.metadata) if job.metadata else None
        payload = build_sim_payload(item, metadata.description if metadata else None, sim.input_map)
        now = self._runtime.now()
        return OutboxEntry(
            id=self._runtime.new_id(),
            archive_item_id=item.id,
            run_id=run_id_for(item.id),
            payload=payload,
            state=OutboxState.PENDING,
            next_attempt_at=now,
            created_at=now,
            updated_at=now,
        )

    def _after_commit(
        self, job_id: str, item: ArchiveItem, outbox_entry: OutboxEntry | None = None
    ) -> None:
        """Nothing here may fail the job. Whatever does not work is repaired at the next start."""
        files = self._files()
        try:
            with self._export_lock:
                jsonl.append(files.jsonl, item)
        except OSError as exc:
            self._warn(job_id, "EXPORT_FAILED", f"archive.jsonl could not be updated: {exc}")
        item = self.write_note(item)
        try:
            files.delete_staging(job_id)
        except OSError as exc:
            self._warn(job_id, "CLEANUP_FAILED", f"Temporary files could not be deleted: {exc}")
        self._events.publish(ArchiveChanged(item))
        if outbox_entry is not None:
            self._events.publish(OutboxChanged(outbox_entry))

    def write_note(self, item: ArchiveItem) -> ArchiveItem:
        """Create or update an item's study note and record how that went."""
        with self._export_lock:
            return self._write_note(item)

    def _write_note(self, item: ArchiveItem) -> ArchiveItem:
        files = self._files()
        rel_path = item.vault_rel_path or self._note_rel_path(item)
        metadata = self._metadata(item)
        try:
            vault.write_note(
                files.library / rel_path,
                item,
                metadata.description if metadata else None,
                (metadata.chapters if metadata else None) or (),
            )
            status = VaultStatus.WRITTEN
        except vault.BrokenNote as exc:
            status = VaultStatus.ERROR
            self._warn(item.job_id, "NOTE_CONFLICT", f"{exc} A new copy was saved beside it.")
        except OSError as exc:
            status = VaultStatus.PENDING
            self._warn(item.job_id, "EXPORT_FAILED", f"The study note could not be written: {exc}")
        self._archive.set_vault(item.id, status, rel_path)
        return self._archive.get(item.id)

    def _note_rel_path(self, item: ArchiveItem) -> str:
        """One note per item, even when two formats of a video share a file name."""
        name = vault.note_name(item)
        stem = name.removesuffix(".md")
        number = 1
        while True:
            rel_path = vault.note_rel_path(name)
            if self._archive.note_owner(rel_path) in (None, item.id):
                return rel_path
            number += 1
            name = f"{stem} {number}.md"

    def _metadata(self, item: ArchiveItem) -> VideoMetadata | None:
        raw = self._jobs.get(item.job_id).metadata
        return VideoMetadata.model_validate(raw) if raw else None

    def repair_exports(self) -> None:
        """Finish exports that were cut short."""
        files = self._files()
        try:
            if not jsonl.is_complete(files.jsonl, self._archive.ids()):
                self.rebuild_jsonl()
        except OSError:
            _log.exception("archive.jsonl could not be repaired")
        for item in self._archive.with_vault_status(VaultStatus.PENDING):
            self.write_note(item)

    def rebuild_jsonl(self) -> int:
        with self._export_lock:
            items = self._archive.all()
            jsonl.rebuild(self._files().jsonl, items)
        return len(items)

    def _warn(self, job_id: str, code: str, message: str) -> None:
        _log.warning("%s: %s", code, message)
        self._jobs.add_event(job_id, EventLevel.WARNING, code, message)
