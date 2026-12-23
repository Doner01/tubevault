"""Data types shared by every layer."""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field


class JobState(StrEnum):
    PROBING = "probing"
    NEEDS_REVIEW = "needs_review"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    RETRY_WAIT = "retry_wait"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Stage(StrEnum):
    DOWNLOAD = "download"
    MERGE = "merge"
    MEASURE = "measure"
    NORMALIZE = "normalize"
    VERIFY = "verify"
    FINALIZE = "finalize"


class RightsBasis(StrEnum):
    OWN_UPLOAD = "own_upload"
    CREATIVE_COMMONS = "creative_commons"
    PUBLIC_DOMAIN = "public_domain"


class FormatKey(StrEnum):
    BEST = "best"
    V2160 = "v2160"
    V1440 = "v1440"
    V1080 = "v1080"
    V720 = "v720"
    V480 = "v480"
    A_M4A = "a_m4a"
    A_OPUS = "a_opus"
    A_MP3 = "a_mp3"


class Container(StrEnum):
    MKV = "mkv"
    MP4 = "mp4"
    M4A = "m4a"
    OPUS = "opus"
    MP3 = "mp3"


class LoudnessPreset(StrEnum):
    OFF = "off"
    R128 = "r128"
    LOUD = "loud"


class BatchKind(StrEnum):
    PLAYLIST = "playlist"
    BATCH = "batch"


class ControlRequest(StrEnum):
    PAUSE = "pause"
    CANCEL = "cancel"


class EventLevel(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class VaultStatus(StrEnum):
    PENDING = "pending"
    WRITTEN = "written"
    ERROR = "error"


class OutboxState(StrEnum):
    PENDING = "pending"
    SENDING = "sending"
    ACCEPTED = "accepted"
    COMPLETED = "completed"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


def _utc_seconds(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(microsecond=0)


def _uuid4_text(value: str) -> str:
    parsed = UUID(value)
    if parsed.version != 4 or str(parsed) != value:
        raise ValueError("must be a lowercase, hyphenated UUID4")
    return value


UtcDateTime = Annotated[AwareDatetime, AfterValidator(_utc_seconds)]
"""An aware timestamp, normalised to UTC with whole seconds so stored text sorts by time."""

EntityId = Annotated[str, AfterValidator(_uuid4_text)]
VideoId = Annotated[str, Field(pattern=r"\A[A-Za-z0-9_-]{11}\z")]


def to_iso(value: datetime) -> str:
    """Format a timestamp the way the database and exports store it."""
    if value.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return _utc_seconds(value).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class JobOptions(_Frozen):
    """What the user picked when adding a video. No container means the preset's default."""

    format_key: FormatKey = FormatKey.V1080
    container: Container | None = None
    loudness_preset: LoudnessPreset = LoudnessPreset.R128
    public_domain_reason: str | None = None


class Progress(_Frozen):
    """A percent of None means the total is unknown, so the bar is indeterminate."""

    percent: float | None = Field(default=None, ge=0, le=100)
    downloaded_bytes: int | None = Field(default=None, ge=0)
    expected_bytes: int | None = Field(default=None, ge=0)
    speed_bps: float | None = Field(default=None, ge=0)
    eta_s: float | None = Field(default=None, ge=0)


class Loudness(_Frozen):
    status: Literal["applied", "skipped", "off"]
    preset: LoudnessPreset
    target_i: float | None = None
    input_i: float | None = None
    mode: str | None = None
    reason: str | None = None


class Batch(_Frozen):
    id: EntityId
    kind: BatchKind
    title: str | None = None
    source_url: str | None = None
    created_at: UtcDateTime


class Job(_Frozen):
    id: EntityId
    batch_id: EntityId | None = None
    video_id: VideoId
    canonical_url: str
    title: str | None = None
    channel: str | None = None
    channel_id: str | None = None
    duration_s: float | None = None
    upload_date: date | None = None
    thumbnail_path: str | None = None
    metadata: dict[str, Any] | None = None
    license_raw: str | None = None
    rights_basis: RightsBasis | None = None
    rights_evidence: str | None = None
    rights_confirmed_at: UtcDateTime | None = None
    format_key: FormatKey
    container: Container
    loudness_preset: LoudnessPreset
    state: JobState = JobState.PROBING
    stage: Stage | None = None
    progress: Progress | None = None
    queue_pos: int
    attempt: int = Field(default=0, ge=0)
    next_attempt_at: UtcDateTime | None = None
    error_code: str | None = None
    error_detail: str | None = None
    control_request: ControlRequest | None = None
    worker_pid: int | None = None
    worker_started_at: float | None = None
    final_path: str | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class JobEvent(_Frozen):
    id: int
    job_id: EntityId
    ts: UtcDateTime
    level: EventLevel
    code: str
    message: str


class ArchiveItem(_Frozen):
    id: EntityId
    job_id: EntityId
    video_id: VideoId
    canonical_url: str
    title: str
    channel: str | None = None
    channel_id: str | None = None
    upload_date: date | None = None
    duration_s: float | None = None
    format_key: FormatKey
    container: Container
    loudness_preset: LoudnessPreset
    loudness: Loudness | None = None
    height: int | None = None
    vcodec: str | None = None
    acodec: str | None = None
    rel_path: str
    size_bytes: int = Field(gt=0)
    sha256: str = Field(pattern=r"\A[0-9a-f]{64}\z")
    license_raw: str | None = None
    rights_basis: RightsBasis
    rights_evidence: str | None = None
    attribution: str | None = None
    vault_rel_path: str | None = None
    vault_status: VaultStatus = VaultStatus.PENDING
    missing_since: UtcDateTime | None = None
    completed_at: UtcDateTime


class OutboxEntry(_Frozen):
    id: EntityId
    archive_item_id: EntityId
    run_id: str
    payload: dict[str, Any]
    state: OutboxState = OutboxState.PENDING
    attempts: int = Field(default=0, ge=0)
    next_attempt_at: UtcDateTime | None = None
    http_status: int | None = None
    last_error: str | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class JobFilter(_Frozen):
    states: frozenset[JobState] | None = None
    batch_id: EntityId | None = None


class ArchiveQuery(_Frozen):
    text: str = ""
    rights_basis: RightsBasis | None = None
    format_key: FormatKey | None = None
    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0)
