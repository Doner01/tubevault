from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from tubevault.domain.formats import PRESETS
from tubevault.domain.models import ArchiveItem, ArchiveQuery, FormatKey, RightsBasis
from tubevault.engine.service import Service

from .. import present
from ..common import Ask, StateStack, ask, button
from ..i18n import tr
from ..tasks import Tasks

PAGE = 100
_Index = QModelIndex | QPersistentModelIndex
_HEADERS = ("Title", "Channel", "Rights", "Format", "Size", "Saved", "Status")
_RIGHTS = {
    RightsBasis.OWN_UPLOAD: "My upload",
    RightsBasis.CREATIVE_COMMONS: "CC BY",
    RightsBasis.PUBLIC_DOMAIN: "Public domain (declared)",
}


class ArchiveModel(QAbstractTableModel):
    """Reads the archive a page at a time, in the background."""

    loaded = Signal()

    def __init__(self, service: Service, tasks: Tasks) -> None:
        super().__init__()
        self._service, self._tasks = service, tasks
        self.items: list[ArchiveItem] = []
        self.query = ArchiveQuery(limit=PAGE)
        self.total = 0
        self.busy = False
        self.error = ""
        self._generation = 0

    def reload(self, query: ArchiveQuery | None = None) -> None:
        self.query = query or self.query
        self._generation += 1
        self.beginResetModel()
        self.items, self.total, self.error = [], 0, ""
        self.endResetModel()
        self._fetch()

    def _fetch(self) -> None:
        generation = self._generation
        query = self.query.model_copy(update={"offset": len(self.items)})
        self.busy = True

        def work() -> tuple[list[ArchiveItem], int]:
            found = self._service.search_archive(query)
            return [self._service.check_item(i) for i in found], self._service.count_archive(query)

        def done(result: tuple[list[ArchiveItem], int]) -> None:
            if generation != self._generation:
                return
            found, self.total = result
            self.busy = False
            if found:
                first = len(self.items)
                self.beginInsertRows(QModelIndex(), first, first + len(found) - 1)
                self.items += found
                self.endInsertRows()
            self.loaded.emit()

        def failed(exc: Exception) -> None:
            if generation != self._generation:
                return
            self.busy, self.error = False, tr("The archive could not be read: {}").format(exc)
            self.loaded.emit()

        self._tasks.run(work, done, failed)

    def canFetchMore(self, parent: _Index) -> bool:
        return not parent.isValid() and not self.busy and len(self.items) < self.total

    def fetchMore(self, parent: _Index) -> None:
        self._fetch()

    def rowCount(self, parent: _Index | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.items)

    def columnCount(self, parent: _Index | None = None) -> int:
        return len(_HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation,
                   role: int = Qt.ItemDataRole.DisplayRole) -> Any:  # fmt: skip
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return tr(_HEADERS[section])
        return None

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        item = self.items[index.row()]
        return (
            item.title,
            item.channel or "",
            tr(_RIGHTS[item.rights_basis]),
            f"{PRESETS[item.format_key].label} ({item.container.value})",
            present.size(item.size_bytes),
            item.completed_at.astimezone().strftime("%Y-%m-%d"),
            tr("File missing") if item.missing_since else "",
        )[index.column()]


class ArchivePage(QWidget):
    play_wanted = Signal(object)
    note_wanted = Signal(object)
    changed = Signal()

    def __init__(self, service: Service, tasks: Tasks) -> None:
        super().__init__()
        self.setObjectName("archivePage")
        self._service, self._tasks = service, tasks
        self.confirm: Ask = ask
        self.model = ArchiveModel(service, tasks)
        self.search = QLineEdit()
        self.search.setObjectName("archiveSearch")
        self.search.setPlaceholderText(tr("Search title or channel"))
        self.search.setAccessibleName(tr("Search the archive"))
        self.rights = QComboBox()
        self.rights.setObjectName("rightsFilter")
        self.rights.setAccessibleName(tr("Filter by rights"))
        self.rights.addItem(tr("All rights"), None)
        for basis, label in _RIGHTS.items():
            self.rights.addItem(tr(label), basis.value)
        self.format = QComboBox()
        self.format.setObjectName("formatFilter")
        self.format.setAccessibleName(tr("Filter by format"))
        self.format.addItem(tr("All formats"), None)
        for preset in PRESETS.values():
            self.format.addItem(tr(preset.label), preset.key.value)
        self.table = QTableView()
        self.table.setObjectName("archiveTable")
        self.table.setAccessibleName(tr("Saved videos"))
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setTabKeyNavigation(False)
        self.table.setShowGrid(False)  # the style sheet draws the lines between rows
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 180)  # room for a channel name; the user can drag it
        for column in range(2, len(_HEADERS)):  # short, fixed wording that must not be cut off
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)  # Qt's rows are cramped
        self.stack = StateStack(self.table, tr("No saved videos found."), self.model.reload)

        self.actions_row = [
            button(tr("Play"), "playItem", self._play),
            button(tr("Open folder"), "openFolder", self._open_folder),
            button(tr("Open note"), "openNote", self._open_note),
            button(tr("Copy attribution"), "copyAttribution", self._copy),
            button(tr("Relocate"), "relocateItem", self._relocate),
            button(tr("Remove"), "removeItem", self._remove),
        ]
        filters = QHBoxLayout()
        filters.addWidget(self.search, 1)
        filters.addWidget(self.rights)
        filters.addWidget(self.format)
        actions = QHBoxLayout()
        for each in self.actions_row:
            actions.addWidget(each)
        actions.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(filters)
        layout.addWidget(self.stack, 1)
        layout.addLayout(actions)

        self._debounce = QTimer(self, singleShot=True, interval=250, timeout=self.apply_filters)
        self.search.textChanged.connect(lambda _: self._debounce.start())
        self.rights.currentIndexChanged.connect(lambda _: self.apply_filters())
        self.format.currentIndexChanged.connect(lambda _: self.apply_filters())
        self.model.loaded.connect(self.update_state)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self.update_state())
        self.update_state()

    def apply_filters(self) -> None:
        rights, key = self.rights.currentData(), self.format.currentData()
        self.model.reload(
            ArchiveQuery(
                text=self.search.text(),
                rights_basis=RightsBasis(rights) if rights else None,
                format_key=FormatKey(key) if key else None,
                limit=PAGE,
            )
        )
        self.update_state()

    def current(self) -> ArchiveItem | None:
        rows = self.table.selectionModel().selectedRows()
        return self.model.items[rows[0].row()] if rows else None

    def update_state(self) -> None:
        model = self.model
        self.stack.show_state(
            loading=model.busy and not model.items,
            error=model.error,
            empty=not model.items,
        )
        item = self.current()
        for each in self.actions_row:
            each.setEnabled(item is not None)
        play, folder, note, _copy, relocate, _remove = self.actions_row
        if item is not None:
            missing = item.missing_since is not None
            play.setEnabled(not missing)
            folder.setEnabled(not missing)
            note.setEnabled(item.vault_rel_path is not None)
            relocate.setEnabled(missing)

    def _play(self) -> None:
        if item := self.current():
            self.play_wanted.emit(item)

    def _open_folder(self) -> None:
        if item := self.current():
            self._tasks.run(
                lambda: self._service.media_path(item).parent,
                lambda folder: QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))),
            )

    def _open_note(self) -> None:
        if item := self.current():
            self.note_wanted.emit(item)

    def _copy(self) -> None:
        if item := self.current():
            QGuiApplication.clipboard().setText(item.attribution or "")

    def _done(self, _: object = None) -> None:
        self.model.reload()
        self.changed.emit()

    def _relocate(self) -> None:
        item = self.current()
        if item is None:
            return
        chosen, _ = QFileDialog.getOpenFileName(
            self, tr("Find the file"), str(self._service.settings.library_dir)
        )
        if chosen:
            self._tasks.run(
                lambda: self._service.relocate_item(item.id, Path(chosen)), self._done
            )

    def _remove(self) -> None:
        item = self.current()
        if item is None:
            return
        question = tr('Remove "{}" from the archive?').format(item.title)
        if not self.confirm(self, tr("Remove entry"), question):
            return
        delete = self.confirm(
            self, tr("Delete the file"), tr("Also delete the video file from disk?")
        )
        self._tasks.run(
            lambda: self._service.remove_item(item.id, delete_file=delete), self._done
        )
