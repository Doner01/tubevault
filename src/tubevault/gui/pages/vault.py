from __future__ import annotations

import re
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
        layout = QVBoxLayout(self)
        layout.addWidget(self.stack, 1)
        layout.addLayout(row)
        self.list.currentRowChanged.connect(lambda _: self._show())
        self._wanted = ""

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
        path = self._service.note_path(item) if item else None
        self.edit.setEnabled(path is not None)
        self.one.setEnabled(item is not None)
        if path is None:
            self.preview.setPlainText(tr("There is no note to show.") if item else "")
            return
        row = self.list.currentRow()

        def done(text: str) -> None:
            if self.list.currentRow() == row:
                self.preview.show_note(text)

        def failed(exc: Exception) -> None:
            self.preview.setPlainText(tr("The note can't be read: {}").format(exc))

        self._tasks.run(lambda: path.read_text(encoding="utf-8", errors="replace"), done, failed)

    def _follow(self, url: QUrl) -> None:
        if url.scheme() == "https":
            QDesktopServices.openUrl(url)

    def _edit(self) -> None:
        item = self.current()
        if item and (path := self._service.note_path(item)):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _exported(self, _: object) -> None:
        self.reload()
        self.changed.emit()

    def _export_one(self) -> None:
        if item := self.current():
            self._wanted = item.id
            self._tasks.run(lambda: self._service.export_note(item.id), self._exported)

    def _export_all(self) -> None:
        self._tasks.run(lambda: self._service.rebuild_exports(jsonl=False), self._exported)
