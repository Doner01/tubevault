"""The terms notice, rights review, batch adding and the log drawer."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDockWidget,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tubevault.domain.metadata import PlaylistPreview
from tubevault.domain.models import Job, JobOptions, RightsBasis
from tubevault.domain.rights import TERMS_NOTICE, TERMS_URL
from tubevault.domain.urls import InvalidUrl, UrlKind, parse_url
from tubevault.engine.results import BatchResult
from tubevault.engine.service import LogFollower, Service

from . import present
from .common import Ask, ask, button, plain_label
from .i18n import tr
from .tasks import Tasks

PLAYLIST_WARNING_AT = 50


class TermsDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("termsDialog")
        self.setWindowTitle(tr("Before you start"))
        layout = QVBoxLayout(self)
        layout.addWidget(plain_label(tr(TERMS_NOTICE), wrap=True))
        layout.addWidget(button(tr("Read YouTube's Terms"), "termsLink",
                                lambda: QDesktopServices.openUrl(QUrl(TERMS_URL))))  # fmt: skip
        self.check = QCheckBox(tr("I have read and understood this"))
        self.check.setObjectName("termsCheck")
        layout.addWidget(self.check)
        self.ok = button(tr("Continue"), "termsContinue", self.accept)
        self.ok.setEnabled(False)
        self.check.toggled.connect(self.ok.setEnabled)
        layout.addWidget(self.ok)


class RightsDialog(QDialog):
    """Offers only the two declarations. There is no way to download without one."""

    def __init__(self, job: Job, parent: QWidget | None = None, confirm: Ask = ask) -> None:
        super().__init__(parent)
        self.setObjectName("rightsDialog")
        self.setWindowTitle(tr("Review rights"))
        self.choice: tuple[RightsBasis, str | None] | None = None
        self._job, self._confirm = job, confirm
        layout = QVBoxLayout(self)
        layout.addWidget(plain_label(job.title or job.canonical_url, "rightsTitle", wrap=True))
        layout.addWidget(plain_label(job.channel or tr("Unknown channel"), "rightsChannel"))
        license_text = job.license_raw or tr("No license listed")
        layout.addWidget(plain_label(tr("License: {}").format(license_text), wrap=True))
        self.own = button(tr("This is my channel"), "ownChannel", self._own)
        self.own.setEnabled(job.channel_id is not None)
        layout.addWidget(self.own)
        self.reason = QLineEdit()
        self.reason.setObjectName("publicDomainReason")
        self.reason.setPlaceholderText(tr("Why is it public domain? Reason or source"))
        self.reason.setAccessibleName(self.reason.placeholderText())
        layout.addWidget(self.reason)
        self.public = button(tr("Public domain"), "publicDomain", self._public)
        self.public.setEnabled(False)
        self.reason.textChanged.connect(lambda text: self.public.setEnabled(bool(text.strip())))
        layout.addWidget(self.public)
        layout.addWidget(button(tr("Close"), "closeRights", self.reject))

    def _own(self) -> None:
        question = tr("Do you control the channel {}?").format(self._job.channel or "")
        if self._confirm(self, tr("Add your channel"), question):
            self.choice = (RightsBasis.OWN_UPLOAD, None)
            self.accept()

    def _public(self) -> None:
        self.choice = (RightsBasis.PUBLIC_DOMAIN, self.reason.text().strip())
        self.accept()


def check_lines(text: str) -> list[tuple[str, str]]:
    """(link, "valid", "duplicate" or why it is invalid) for each line."""
    seen: set[str] = set()
    results: list[tuple[str, str]] = []
    for line in filter(None, (raw.strip() for raw in text.splitlines())):
        try:
            parsed = parse_url(line)
        except InvalidUrl as exc:
            results.append((line, str(exc)))
            continue
        if parsed.kind is UrlKind.PLAYLIST or parsed.video_id is None:
            results.append((line, tr("This is a playlist. Use the Playlist tab.")))
        else:
            results.append((line, "duplicate" if parsed.video_id in seen else "valid"))
            seen.add(parsed.video_id)
    return results


class BatchDialog(QDialog):
    def __init__(
        self,
        service: Service,
        tasks: Tasks,
        options: JobOptions,
        parent: QWidget | None = None,
        playlist_url: str = "",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("batchDialog")
        self.setWindowTitle(tr("Add several videos"))
        self.resize(640, 480)
        self._service, self._tasks, self._options = service, tasks, options
        self._preview: PlaylistPreview | None = None

        self.tabs = QTabWidget()
        paste = QWidget()
        paste_layout = QVBoxLayout(paste)
        self.links = QPlainTextEdit()
        self.links.setObjectName("batchLinks")
        self.links.setAccessibleName(tr("Links, one per line"))
        self.links.setTabChangesFocus(True)
        self.checked = QListWidget()
        self.checked.setObjectName("batchResults")
        self.checked.setAccessibleName(tr("Checked links"))
        paste_layout.addWidget(self.links)
        paste_layout.addWidget(self.checked)
        self.links.textChanged.connect(self._check)
        self.tabs.addTab(paste, tr("Paste links"))

        playlist = QWidget()
        playlist_layout = QVBoxLayout(playlist)
        row = QHBoxLayout()
        self.url = QLineEdit(playlist_url)
        self.url.setObjectName("playlistUrl")
        self.url.setAccessibleName(tr("Playlist link"))
        self.url.returnPressed.connect(self.load_playlist)
        row.addWidget(self.url)
        self.load_button = button(tr("Load"), "loadPlaylist", self.load_playlist)
        row.addWidget(self.load_button)
        playlist_layout.addLayout(row)
        self.note = plain_label(tr("Rights: Checked when added"), "playlistNote", wrap=True)
        playlist_layout.addWidget(self.note)
        self.entries = QListWidget()
        self.entries.setObjectName("playlistEntries")
        self.entries.setAccessibleName(tr("Videos in the playlist"))
        self.entries.itemChanged.connect(lambda _: self._update_add())
        playlist_layout.addWidget(self.entries)
        self.tabs.addTab(playlist, tr("Playlist"))

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        self.summary = plain_label(name="batchSummary", wrap=True)
        layout.addWidget(self.summary)
        self.add_button = button(tr("Add selected"), "batchAdd", self.add)
        layout.addWidget(self.add_button)
        self.tabs.currentChanged.connect(lambda _: self._update_add())
        if playlist_url:
            self.tabs.setCurrentIndex(1)
            self.load_playlist()
        self._update_add()

    def _check(self) -> None:
        self.checked.clear()
        for link, result in check_lines(self.links.toPlainText()):
            label = {"valid": tr("Valid"), "duplicate": tr("Duplicate")}.get(result)
            self.checked.addItem(f"{label or tr('Invalid: ') + result} - {link}")
        self._update_add()

    def load_playlist(self) -> None:
        if not self.load_button.isEnabled():
            return  # Enter in the field while the first load is still running
        url = self.url.text().strip()
        self.load_button.setEnabled(False)
        self.entries.clear()
        self.note.setText(tr("Loading..."))

        def failed(exc: Exception) -> None:
            self.load_button.setEnabled(True)
            self.note.setText(str(exc))

        self._tasks.run(lambda: self._service.expand_playlist(url), self._show_playlist, failed)

    def _show_playlist(self, preview: PlaylistPreview) -> None:
        self._preview = preview
        self.load_button.setEnabled(True)
        for entry in preview.entries:
            title = entry.title or entry.id
            item = QListWidgetItem(f"{title}  ({present.duration(entry.duration)})")
            item.setData(Qt.ItemDataRole.UserRole, entry.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.entries.addItem(item)
        self._update_add()

    def selected(self) -> Sequence[str]:
        if self.tabs.currentIndex() == 0:
            checked = check_lines(self.links.toPlainText())
            return [link for link, result in checked if result == "valid"]
        items = (self.entries.item(i) for i in range(self.entries.count()))
        return [
            f"https://www.youtube.com/watch?v={item.data(Qt.ItemDataRole.UserRole)}"
            for item in items
            if item.checkState() is Qt.CheckState.Checked
        ]

    def _update_add(self) -> None:
        count = len(self.selected())
        self.add_button.setEnabled(count > 0)
        if self.tabs.currentIndex() == 1 and self._preview is not None:
            text = tr("Rights: Checked when added")
            if count > PLAYLIST_WARNING_AT:
                warning = tr("Warning: {} videos selected. This will take a long time.")
                text += "\n" + warning.format(count)
            self.note.setText(text)

    def add(self) -> None:
        links = list(self.selected())
        playlist = self._preview if self.tabs.currentIndex() == 1 else None
        self.add_button.setEnabled(False)

        def done(result: BatchResult) -> None:
            errors = [f"{line.url}: {line.error}" for line in result.lines if line.error]
            if errors:
                self.summary.setText("\n".join(errors[:10]))
                self.add_button.setEnabled(True)
            else:
                self.accept()

        def failed(exc: Exception) -> None:
            self.summary.setText(str(exc))
            self.add_button.setEnabled(True)

        self._tasks.run(
            lambda: self._service.add_batch(links, self._options, playlist=playlist), done, failed
        )


class LogDrawer(QDockWidget):
    def __init__(self, service: Service, tasks: Tasks, parent: QWidget) -> None:
        super().__init__(tr("Log"), parent)
        self.setObjectName("logDrawer")
        self._service, self._tasks = service, tasks
        self._follower: LogFollower | None = None
        self._job_id = ""
        self._reading = False
        self._told = False
        body = QWidget()
        layout = QVBoxLayout(body)
        self.text = QPlainTextEdit()
        self.text.setObjectName("logText")
        self.text.setReadOnly(True)
        self.text.setTabChangesFocus(True)
        self.text.setMaximumBlockCount(2000)
        self.text.setAccessibleName(tr("Job log"))
        layout.addWidget(self.text)
        row = QHBoxLayout()
        row.addWidget(button(tr("Copy"), "copyLog", self.copy))
        row.addWidget(button(tr("Open file"), "openLog", self.open_file))
        row.addWidget(button(tr("Close"), "closeLog", self.dismiss))
        layout.addLayout(row)
        self.setWidget(body)
        self._timer = QTimer(self, interval=500, timeout=self.poll)
        self._return_to: QWidget | None = None
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.dismiss)
        self.hide()

    def show_job(self, job_id: str) -> None:
        self._return_to = QApplication.focusWidget()
        self._job_id = job_id
        self._follower = None
        self._reading = False
        self._told = False
        self.text.clear()
        self.show()
        self.text.setFocus()

        def ready(follower: LogFollower) -> None:
            if job_id == self._job_id and self.isVisible():
                self._follower = follower
                self._timer.start()
                self.poll()

        self._tasks.run(lambda: self._service.follow_log(job_id), ready)

    def dismiss(self) -> None:
        """Close and give the keyboard back to where it was."""
        self.hide()
        if self._return_to is not None:
            self._return_to.setFocus()

    def poll(self) -> None:
        follower = self._follower
        if follower is None or self._reading:
            return
        if not self.isVisible():
            self._timer.stop()
            return
        self._reading = True

        def done(lines: list[str]) -> None:
            if follower is not self._follower:
                return
            self._reading = False
            if lines:
                self.text.appendPlainText("\n".join(lines[-2000:]))

        def failed(exc: Exception) -> None:
            if follower is not self._follower:
                return
            self._reading = False  # the next poll tries again, for example once the file is free
            if not self._told:
                self._told = True  # said once, not twice a second
                self._tasks.report(exc)

        self._tasks.run(follower.read, done, failed)

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.text.toPlainText())

    def open_file(self) -> None:
        path = self._service.paths.job_log(self._job_id)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
