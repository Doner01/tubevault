"""Format presets and the exact yt-dlp arguments they stand for (section 4.5)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from .models import Container, FormatKey

VIDEO_CONTAINERS: Final = (Container.MKV, Container.MP4)
MP4_NOTICE: Final = "MP4 favors compatibility and may choose a lower resolution."


@dataclass(frozen=True)
class FormatPreset:
    key: FormatKey
    label: str
    selector: str
    max_height: int | None = None
    audio_container: Container | None = None
    extra_args: tuple[str, ...] = ()

    @property
    def is_audio(self) -> bool:
        return self.audio_container is not None

    @property
    def containers(self) -> tuple[Container, ...]:
        return VIDEO_CONTAINERS if self.audio_container is None else (self.audio_container,)


def _video(key: FormatKey, height: int) -> FormatPreset:
    return FormatPreset(
        key, f"Up to {height}p", f"bv*[height<={height}]+ba/b[height<={height}]", max_height=height
    )


def _audio(
    key: FormatKey, label: str, selector: str, container: Container, *extra: str
) -> FormatPreset:
    return FormatPreset(key, label, selector, audio_container=container, extra_args=extra)


PRESETS: Final[Mapping[FormatKey, FormatPreset]] = {
    preset.key: preset
    for preset in (
        FormatPreset(FormatKey.BEST, "Best available", "bv*+ba/b"),
        _video(FormatKey.V2160, 2160),
        _video(FormatKey.V1440, 1440),
        _video(FormatKey.V1080, 1080),
        _video(FormatKey.V720, 720),
        _video(FormatKey.V480, 480),
        _audio(FormatKey.A_M4A, "Audio, M4A", "ba[ext=m4a]/ba/b", Container.M4A),
        _audio(FormatKey.A_OPUS, "Audio, Opus", "ba[acodec^=opus]/ba/b", Container.OPUS),
        _audio(FormatKey.A_MP3, "Audio, MP3", "ba/b", Container.MP3, "--audio-quality", "0"),
    )
}

_CONTAINER_ARGS: Final[Mapping[Container, tuple[str, ...]]] = {
    Container.MKV: ("--merge-output-format", "mkv", "--remux-video", "mkv"),
    Container.MP4: (
        "--merge-output-format",
        "mp4",
        "--remux-video",
        "mp4",
        "-S",
        "vcodec:h264,lang,quality,res,fps,hdr:12,acodec:aac",
    ),
}


class UnsupportedContainer(ValueError):
    """The container cannot hold the chosen preset."""


def resolve_container(
    key: FormatKey, requested: Container | None, default: Container = Container.MKV
) -> Container:
    """Return the container to use. A mismatch the user asked for is an error, never a swap."""
    preset = PRESETS[key]
    if requested is None:
        return preset.audio_container or default
    if requested not in preset.containers:
        allowed = " or ".join(preset.containers)
        raise UnsupportedContainer(f"{preset.label} can only be saved as {allowed}.")
    return requested


def format_args(key: FormatKey, container: Container) -> list[str]:
    """The yt-dlp arguments for a preset and container."""
    preset = PRESETS[key]
    resolve_container(key, container)
    args = ["-f", preset.selector]
    if preset.is_audio:
        return [*args, "-x", "--audio-format", container.value, *preset.extra_args]
    return [*args, *_CONTAINER_ARGS[container]]
