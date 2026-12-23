"""The settings model (section 5.6). It must never gain a field that holds a secret."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Final, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import Container, EntityId, FormatKey, LoudnessPreset, UtcDateTime

DEFAULT_SIM_WORKFLOW_ID: Final = "554e6342-25e3-46de-941f-2518da971e32"

SimField = Literal[
    "event",
    "video_id",
    "url",
    "title",
    "channel",
    "duration_s",
    "rights_basis",
    "license",
    "description",
    "completed_at",
]
BinaryName = Literal["yt-dlp", "ffmpeg", "ffprobe", "deno"]
ChannelId = Annotated[str, Field(pattern=r"\AUC[A-Za-z0-9_-]{22}\z")]


class _Model(BaseModel):
    # Unknown keys are dropped, so a stray secret in the file is never written back.
    model_config = ConfigDict(frozen=True, extra="ignore")


class SimSettings(_Model):
    """input_map renames a payload field, or drops it when the value is null."""

    enabled: bool = False
    workflow_id: EntityId = DEFAULT_SIM_WORKFLOW_ID
    input_map: dict[SimField, Annotated[str, Field(min_length=1)] | None] = {}

    @model_validator(mode="after")
    def _unique_targets(self) -> SimSettings:
        seen: set[str] = set()
        for field in get_args(SimField):
            target = self.input_map.get(field, field)
            if target is None:
                continue
            if target in seen:
                raise ValueError(f"input_map sends more than one field to {target!r}")
            seen.add(target)
        return self


class Settings(_Model):
    library_dir: Path
    own_channel_ids: tuple[ChannelId, ...] = ()
    default_format: FormatKey = FormatKey.V1080
    default_container: Literal[Container.MKV, Container.MP4] = Container.MKV
    loudness_preset: LoudnessPreset = LoudnessPreset.R128
    max_concurrent: int = Field(default=1, ge=1, le=3)
    job_gap_seconds: int = Field(default=10, ge=0)
    disk_reserve_gb: float = Field(default=5, ge=0, allow_inf_nan=False)
    rate_limit_kbps: int | None = Field(default=None, gt=0)
    binary_paths: dict[BinaryName, Path] = {}
    check_updates: bool = False
    tos_acknowledged_at: UtcDateTime | None = None
    sim: SimSettings = SimSettings()

    @field_validator("library_dir")
    @classmethod
    def _absolute(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("the library folder must be an absolute path")
        return value

    @field_validator("own_channel_ids")
    @classmethod
    def _unique(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(value))
