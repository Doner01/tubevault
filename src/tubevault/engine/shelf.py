"""Looking after items that are already in the library."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from tubevault.domain.models import ArchiveItem, VaultStatus
from tubevault.infra.files import FileStore, sha256_file
from tubevault.infra.repositories import ArchiveRepository, NotFound

from .archiver import Archiver
from .results import Refused
from .runtime import Runtime

_log = logging.getLogger(__name__)

_GONE = "That entry is no longer in the archive."


class Shelf:
    def __init__(
        self,
        archive: ArchiveRepository,
        archiver: Archiver,
        files: Callable[[], FileStore],
        runtime: Runtime,
    ) -> None:
        self._archive = archive
        self._archiver = archiver
        self._files = files
        self._runtime = runtime

    def check(self, item: ArchiveItem) -> ArchiveItem:
        """Note whether the media file is still there."""
        problem: OSError | None = None
        try:
            present = self._files().media_path(item).is_file()
        except OSError as exc:
            # A file that can't be looked at, or lies outside the library, is shown as missing.
            # Nothing is lost: the next check clears the mark once the file can be seen again.
            present, problem = False, exc
        if present == (item.missing_since is None):
            return item
        try:
            self._archive.set_missing(item.id, None if present else self._runtime.now())
            if problem is not None:  # Said once, when the mark is set, not at every look.
                _log.warning("archive item %s is marked missing: %s", item.id, problem)
            return self._archive.get(item.id)
        except NotFound:
            # Removed since it was listed, so there is nothing left to mark. This is a look at
            # a list in the background, not something the user asked for: it is no error.
            return item

    def relocate(self, item_id: str, chosen: Path) -> ArchiveItem:
        """Point an item at its moved file, which must be inside the library and unchanged."""
        item = self._item(item_id)
        files = self._files()
        try:
            path = chosen.resolve(strict=True)
            rel_path = path.relative_to(files.library.resolve()).as_posix()
            same = path.stat().st_size == item.size_bytes and sha256_file(path) == item.sha256
        except ValueError as exc:
            raise Refused("Choose a file inside the library folder.") from exc
        except OSError as exc:
            raise Refused(f"That file can't be read: {exc}") from exc
        if not same:
            raise Refused("That is not the file that was saved. Its size or contents differ.")
        if rel_path != item.rel_path and self._archive.path_taken(rel_path):
            raise Refused("Another entry already uses that file.")
        try:
            self._archive.set_location(item_id, rel_path)
        except NotFound as exc:  # Removed while the file was being read.
            raise Refused(_GONE) from exc
        self._rewrite_exports(item_id)
        return self._item(item_id)

    def remove(self, item_id: str, *, delete_file: bool) -> None:
        """Forget an item. The study note stays, because it may hold the user's own text."""
        item = self._item(item_id)
        if delete_file:
            try:
                self._files().media_path(item).unlink(missing_ok=True)
            except OSError as exc:
                raise Refused(f"The file could not be deleted: {exc}") from exc
        self._archive.delete(item_id)
        self._rewrite_jsonl()

    def note_path(self, item: ArchiveItem) -> Path | None:
        if item.vault_rel_path is None:
            return None
        library = self._files().library
        path = library / item.vault_rel_path
        if not path.resolve().is_relative_to(library.resolve()) or not path.is_file():
            return None
        return path

    def export_note(self, item_id: str) -> ArchiveItem:
        return self._archiver.write_note(self._item(item_id))

    def note_problems(self) -> int:
        return len(self._archive.with_vault_status(VaultStatus.ERROR))

    def _item(self, item_id: str) -> ArchiveItem:
        """The entry may have been removed since the user last saw it."""
        try:
            return self._archive.get(item_id)
        except NotFound as exc:
            raise Refused(_GONE) from exc

    def _rewrite_exports(self, item_id: str) -> None:
        self.export_note(item_id)
        self._rewrite_jsonl()

    def _rewrite_jsonl(self) -> None:
        try:
            self._archiver.rebuild_jsonl()
        except OSError as exc:
            raise Refused(f"The entry changed, but archive.jsonl was not written: {exc}") from exc
