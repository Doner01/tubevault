"""The shapes of --json output. Scripts rely on them, so only ever add fields."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from tubevault.domain.models import (
    ArchiveItem,
    Container,
    EventLevel,
    FormatKey,
    Job,
    JobEvent,
    JobState,
    LoudnessPreset,
    RightsBasis,
    Stage,
    UtcDateTime,
)
from tubevault.engine.service import DiskLevel, HealthStatus, SecretStatus


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class _Document(_Out):
    schema_version: Literal[1] = 1


class JobOut(_Out):
    id: str
    video_id: str
    url: str
    title: str | None
    channel: str | None
    channel_id: str | None
    duration_s: float | None
    state: JobState
    stage: Stage | None
    percent: float | None
    format: FormatKey
    container: Container
    loudness: LoudnessPreset
    license: str | None
    rights_basis: RightsBasis | None
    error_code: str | None
    error_detail: str | None
    next_attempt_at: UtcDateTime | None
    created_at: UtcDateTime
    updated_at: UtcDateTime

    @classmethod
    def of(cls, job: Job) -> JobOut:
        return cls(
            id=job.id,
            video_id=job.video_id,
            url=job.canonical_url,
            title=job.title,
            channel=job.channel,
            channel_id=job.channel_id,
            duration_s=job.duration_s,
            state=job.state,
            stage=job.stage,
            percent=job.progress.percent if job.progress else None,
            format=job.format_key,
            container=job.container,
            loudness=job.loudness_preset,
            license=job.license_raw,
            rights_basis=job.rights_basis,
            error_code=job.error_code,
            error_detail=job.error_detail,
            next_attempt_at=job.next_attempt_at,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )


class JobsOut(_Document):
    jobs: list[JobOut]


class EventOut(_Out):
    ts: UtcDateTime
    level: EventLevel
    code: str
    message: str


class LogOut(_Document):
    job: JobOut
    events: list[EventOut]
    lines: list[str]

    @classmethod
    def of(cls, job: Job, events: list[JobEvent], lines: list[str]) -> LogOut:
        shown = [EventOut.model_validate(event) for event in events]
        return cls(job=JobOut.of(job), events=shown, lines=lines)


class ItemOut(_Out):
    id: str
    video_id: str
    url: str
    title: str
    channel: str | None
    upload_date: date | None
    duration_s: float | None
    format: FormatKey
    container: Container
    loudness: LoudnessPreset
    height: int | None
    path: Path
    size_bytes: int
    sha256: str
    license: str | None
    rights_basis: RightsBasis
    rights_evidence: str | None
    attribution: str | None
    missing: bool
    """Whether the file is no longer where it was saved."""
    completed_at: UtcDateTime

    @classmethod
    def of(cls, item: ArchiveItem, path: Path) -> ItemOut:
        return cls(
            id=item.id,
            video_id=item.video_id,
            url=item.canonical_url,
            title=item.title,
            channel=item.channel,
            upload_date=item.upload_date,
            duration_s=item.duration_s,
            format=item.format_key,
            container=item.container,
            loudness=item.loudness_preset,
            height=item.height,
            path=path,
            size_bytes=item.size_bytes,
            sha256=item.sha256,
            license=item.license_raw,
            rights_basis=item.rights_basis,
            rights_evidence=item.rights_evidence,
            attribution=item.attribution,
            missing=not path.is_file(),
            completed_at=item.completed_at,
        )


class ArchiveOut(_Document):
    total: int
    """How many videos match. items may hold fewer."""
    items: list[ItemOut]


class PlaylistEntryOut(_Out):
    number: int
    """What --select expects."""
    video_id: str
    url: str
    title: str | None
    channel: str | None
    duration_s: float | None


class PlaylistOut(_Document):
    id: str
    title: str | None
    skipped: int
    entries: list[PlaylistEntryOut]


class ProgramOut(_Out):
    name: str
    status: HealthStatus
    version: str | None
    path: Path | None
    detail: str | None


class DiskOut(_Out):
    level: DiskLevel
    free_bytes: int | None
    reserve_bytes: int


class DoctorOut(_Document):
    ok: bool
    """Whether downloads can run. An outdated yt-dlp is only a warning."""
    programs: list[ProgramOut]
    disk: DiskOut
    library_dir: Path
    settings_file: Path
    log_dir: Path
    own_channel_ids: list[str]
    terms_acknowledged_at: UtcDateTime | None
    sim_enabled: bool = False
    sim_key_source: SecretStatus = SecretStatus.NOT_SET


class SimTestOut(_Document):
    ok: bool
    http_status: int | None
    key_source: SecretStatus
    workflow_id: str
    message: str
