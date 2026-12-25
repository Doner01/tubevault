"""The library folder: staging, final names, moves and safe deletion (sections 5.4 and 8.2)."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
import tempfile
from collections.abc import Callable, Collection, Iterator
from datetime import datetime
from pathlib import Path
from typing import Final
from uuid import UUID

from tubevault.domain.filenames import MAX_PATH_CHARS, media_name, safe_component
from tubevault.domain.models import ArchiveItem, Job

STAGING_NAME: Final = ".staging"
VAULT_NAME: Final = "Study Vault"
JSONL_NAME: Final = "archive.jsonl"
_OWN_NAMES: Final = frozenset({STAGING_NAME, VAULT_NAME.casefold(), JSONL_NAME})
_CHUNK: Final = 1024 * 1024


class UnsafePath(OSError):
    """A path leads outside the library, for example through a link. Nothing was changed."""


def write_atomic(path: Path, content: bytes) -> None:
    """Replace a file in one step, so a crash leaves either the old or the new version."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem[:20]}-", suffix=".tmp")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def sha256_file(path: Path, on_chunk: Callable[[], None] = lambda: None) -> str:
    """Hash a file. on_chunk runs between chunks and may raise to stop early."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            on_chunk()
            digest.update(chunk)
    return digest.hexdigest()


def free_bytes(folder: Path) -> int:
    return shutil.disk_usage(folder).free


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


class FileStore:
    def __init__(self, library: Path) -> None:
        self.library = library
        self.staging_root = library / STAGING_NAME
        self.jsonl = library / JSONL_NAME
        self.vault = library / VAULT_NAME

    def prepare(self) -> None:
        """Create the library if needed. Raises OSError if it cannot be used."""
        self.staging_root.mkdir(parents=True, exist_ok=True)
        self._check_staging_root()

    def staging(self, job_id: str) -> Path:
        return self.staging_root / str(UUID(job_id))

    def create_staging(self, job_id: str) -> Path:
        self.prepare()
        folder = self.staging(job_id)
        folder.mkdir(exist_ok=True)
        self._check_staging(folder)
        return folder

    def delete_staging(self, job_id: str) -> None:
        """Delete one job's staging folder and nothing else. Links are never followed."""
        folder = self.staging(job_id)
        if not folder.exists() and not _is_link(folder):
            return
        self._check_staging(folder)
        shutil.rmtree(folder)

    def staging_size(self, job_id: str) -> int:
        return sum(info.st_size for info in _file_stats(self.staging(job_id)))

    def clean_up(self, open_jobs: Collection[str], older_than: datetime) -> list[str]:
        """Delete half-normalized files, and old staging folders that no open job uses.

        Returns a message for each folder that could not be cleaned.
        """
        problems: list[str] = []
        if not self.staging_root.is_dir():
            return problems
        self._check_staging_root()
        for folder in sorted(self.staging_root.iterdir()):
            try:
                job_id = str(UUID(folder.name))
            except ValueError:
                continue
            if job_id != folder.name:
                continue
            try:
                self._check_staging(folder)
                for partial in folder.glob("*.norm.partial.*"):
                    partial.unlink(missing_ok=True)
                newest = max(
                    (info.st_mtime for info in _file_stats(folder)), default=folder.stat().st_mtime
                )
                if job_id not in open_jobs and newest < older_than.timestamp():
                    shutil.rmtree(folder)
            except OSError as exc:
                problems.append(f"{folder.name}: {exc}")
        return problems

    def choose_media_path(
        self,
        job: Job,
        extension: str,
        *,
        is_taken: Callable[[str], bool],
        other_versions: bool,
    ) -> Path:
        """Pick a name that nothing uses yet. is_taken checks paths the archive remembers."""
        folder = self.library / self._channel_folder(job.channel)
        folder.mkdir(parents=True, exist_ok=True)
        self._check_inside(folder)
        labels = self._labels(job, other_versions=other_versions)
        for label in labels:
            path = folder / media_name(
                title=job.title or "",
                video_id=job.video_id,
                upload_date=job.upload_date,
                extension=extension,
                max_chars=MAX_PATH_CHARS - len(str(folder).encode("utf-16-le")) // 2 - 1,
                label=label,
            )
            if not path.exists() and not path.is_symlink() and not is_taken(self.relative(path)):
                return path
        raise AssertionError("labels never run out")

    @staticmethod
    def _labels(job: Job, *, other_versions: bool) -> Iterator[str | None]:
        if not other_versions:
            yield None
        yield job.format_key.value
        full = f"{job.format_key.value} {job.loudness_preset.value}"
        yield full
        number = 2
        while True:
            yield f"{full} {number}"
            number += 1

    @staticmethod
    def _channel_folder(channel: str | None) -> str:
        name = safe_component(channel or "", fallback="Unknown channel")
        return f"{name}_" if name.casefold() in _OWN_NAMES else name

    def move_into_place(self, source: Path, target: Path) -> None:
        """Both paths are on one disk, so the move is atomic."""
        self._check_inside(target.parent)
        if target.exists():
            raise FileExistsError(f"{target.name} already exists")
        if sys.platform == "win32":
            # Unlike replace, this fails if another job took the name since the check above.
            source.rename(target)
        else:
            source.replace(target)

    def relative(self, path: Path) -> str:
        return path.relative_to(self.library).as_posix()

    def media_path(self, item: ArchiveItem) -> Path:
        path = self.library / item.rel_path
        self._check_inside(path)
        return path

    def _check_inside(self, path: Path) -> None:
        if not path.resolve().is_relative_to(self.library.resolve()):
            raise UnsafePath(f"{path} is outside the library")

    def _check_staging_root(self) -> None:
        if _is_link(self.staging_root):
            raise UnsafePath(f"{self.staging_root} is a link, so it is not used")

    def _check_staging(self, folder: Path) -> None:
        self._check_staging_root()
        if _is_link(folder) or folder.resolve().parent != self.staging_root.resolve():
            raise UnsafePath(f"{folder} is a link, so it is not used")


def _file_stats(folder: Path) -> Iterator[os.stat_result]:
    """Regular files only. A file may vanish while yt-dlp is working."""
    for root, _, names in os.walk(folder):
        for name in names:
            try:
                info = Path(root, name).lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield info
