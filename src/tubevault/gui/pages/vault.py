from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtWidgets import (
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from tubevault.domain.models import ArchiveItem, ArchiveQuery, VaultStatus
from tubevault.engine.service import Service

from ..common import StateStack, button
from ..i18n import tr
from ..tasks import Tasks

_HIDDEN = re.compile(r"\A---\n.*?\n---\n|<!-- tubevault:(begin|end) -->", re.DOTALL)


class Preview(QTextBrowser):
    """Loads no pictures or other resources at all, so nothing is fetched."""

    def loadResource(self, kind: int, url: QUrl | str) -> Any:
        return None

    def show_note(self, text: str) -> None:
        features = (
            QTextDocument.MarkdownFeature.MarkdownDialectGitHub
            | QTextDocument.MarkdownFeature.MarkdownNoHTML
        )
        self.document().setMarkdown(_HIDDEN.sub("", text.replace("\r\n", "\n")), features)


class VaultPage(QWidget):
    changed = Signal()

    def __init__(self, service: Service, tasks: Tasks) -> None:
        super().__init__()
        self.setObjectName("vaultPage")
        self._service, self._tasks = service, tasks
        self.items: list[ArchiveItem] = []
        self.list = QListWidget()
        self.list.setObjectName("vaultList")
        self.list.setAccessibleName(tr("Study notes"))
        self.preview = Preview()
        self.preview.setObjectName("vaultPreview")
        self.preview.setAccessibleName(tr("Note preview"))
        self.preview.setOpenLinks(False)
        self.preview.anchorClicked.connect(self._follow)
        split = QSplitter()
        split.addWidget(self.list)
        split.addWidget(self.preview)
        split.setStretchFactor(1, 2)
        self.stack = StateStack(split, tr("No study notes yet."), self.reload)
        self.edit = button(tr("Open in editor"), "editNote", self._edit)
        self.one = button(tr("Re-export"), "exportNote", self._export_one)
        self.all = button(tr("Re-export all"), "exportAll", self._export_all)
        row = QHBoxLayout()
        for each in (self.edit, self.one, self.all):
            row.addWidget(each)
        row.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.stack, 1)
        layout.addLayout(row)
        self.list.currentRowChanged.connect(lambda _: self._show())
        self._wanted = ""
        self._note: Path | None = None
        self._exporting = False

    def reload(self) -> None:
        self.stack.show_state(loading=True)

        def work() -> list[ArchiveItem]:
            found: list[ArchiveItem] = []
            while True:
                page = self._service.search_archive(ArchiveQuery(limit=1000, offset=len(found)))
                found += page
                if len(page) < 1000:
                    return found

        def failed(exc: Exception) -> None:
            self.stack.show_state(error=tr("The notes could not be read: {}").format(exc))

        self._tasks.run(work, self._show_list, failed)

    def _show_list(self, items: list[ArchiveItem]) -> None:
        self.items = items
        self.list.clear()
        for item in items:
            mark = {
                VaultStatus.ERROR: tr(" (needs attention)"),
                VaultStatus.PENDING: tr(" (not written yet)"),
            }.get(item.vault_status, "")
            self.list.addItem(QListWidgetItem(item.title + mark))
        self.stack.show_state(empty=not items)
        self.select(self._wanted)

    def select(self, item_id: str) -> None:
        self._wanted = item_id
        row = next((i for i, item in enumerate(self.items) if item.id == item_id), 0)
        if self.items:
            self.list.setCurrentRow(row)
        self._show()

    def current(self) -> ArchiveItem | None:
        row = self.list.currentRow()
        return self.items[row] if 0 <= row < len(self.items) else None

    def _show(self) -> None:
        item = self.current()
        self._note = None
        self.edit.setEnabled(False)
        self.one.setEnabled(item is not None and not self._exporting)
        if item is None:
            self.preview.setPlainText("")
            return

        def work() -> tuple[Path, str] | None:
            path = self._service.note_path(item)
            return (path, path.read_text(encoding="utf-8", errors="replace")) if path else None

        def done(found: tuple[Path, str] | None) -> None:
            if self.current() is not item:
                return
            if found is None:
                self.preview.setPlainText(tr("There is no note to show."))
                return
            self._note = found[0]
            self.edit.setEnabled(True)
            self.preview.show_note(found[1])

        def failed(exc: Exception) -> None:
            if self.current() is item:
                self.preview.setPlainText(tr("The note can't be read: {}").format(exc))

        self._tasks.run(work, done, failed)

    def _follow(self, url: QUrl) -> None:
        if url.scheme() == "https":
            QDesktopServices.openUrl(url)

    def _edit(self) -> None:
        if self._note is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._note)))

    def _export(self, work: Callable[[], object]) -> None:
        """One export at a time: the buttons are off until it has finished."""
        if self._exporting:
            return
        self._exporting = True
        self.one.setEnabled(False)
        self.all.setEnabled(False)

        def finished(problem: Exception | None = None) -> None:
            self._exporting = False
            self.all.setEnabled(True)
            self.one.setEnabled(self.current() is not None)
            if problem is None:
                self.reload()
                self.changed.emit()
            else:
                self._tasks.report(problem)

        self._tasks.run(work, lambda _: finished(), finished)

    def _export_one(self) -> None:
        if item := self.current():
            self._wanted = item.id
            self._export(lambda: self._service.export_note(item.id))

    def _export_all(self) -> None:
        self._export(lambda: self._service.rebuild_exports(jsonl=False))
