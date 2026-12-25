from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

from tubevault import APP_NAME
from tubevault.domain.models import ArchiveItem, Job
from tubevault.engine.events import Event, OutboxChanged
from tubevault.engine.results import AddResult, AddStatus
from tubevault.engine.service import Service

from .addbar import AddBar
from .chrome import Sidebar, StatusBar
from .common import Toast
from .dialogs import BatchDialog, LogDrawer, TermsDialog
from .i18n import tr
from .pages.archive import ArchivePage
from .pages.player import PlayerPage
from .pages.queue import QueuePage
from .pages.settings import SettingsPage
from .pages.vault import VaultPage
from .tasks import EngineBridge, Tasks
from .viewmodels import AddBarVM, HealthVM, LibraryVM, QueueVM

QUEUE, ARCHIVE, VAULT, PLAYER, SETTINGS = range(5)


class MainWindow(QMainWindow):
    """Wires pages to view models. Nothing here decides what the engine may do."""

    def __init__(self, service: Service, tasks: Tasks) -> None:
        super().__init__()
        self.setObjectName("mainWindow")
        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(1100, 700)
        self.service, self.tasks = service, tasks
        self.bridge = EngineBridge(service)
        self.queue_vm = QueueVM(service, tasks)
        self.health_vm = HealthVM(service, tasks)
        self.library_vm = LibraryVM(service, tasks)

        self.sidebar = Sidebar()
        self.add_bar = AddBar(service, tasks, AddBarVM(service, self.health_vm))
        self.queue_page = QueuePage(service, tasks, self.queue_vm, self.health_vm)
        self.archive_page = ArchivePage(service, tasks)
        self.vault_page = VaultPage(service, tasks)
        self.player_page = PlayerPage(service, tasks)
        self.settings_page = SettingsPage(service, tasks, self.health_vm)
        self.pages = QStackedWidget()
        for page in (self.queue_page, self.archive_page, self.vault_page,
                     self.player_page, self.settings_page):  # fmt: skip
            self.pages.addWidget(page)
        self.toast = Toast(self)
        self.status_bar = StatusBar()
        self.setStatusBar(self.status_bar)
        self.log_drawer = LogDrawer(service, tasks, self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.log_drawer)

        central = QWidget()
        row = QHBoxLayout(central)
        row.addWidget(self.sidebar)
        column = QVBoxLayout()
        column.addWidget(self.add_bar)
        column.addWidget(self.pages, 1)
        column.addWidget(self.toast)
        row.addLayout(column, 1)
        self.setCentralWidget(central)
        self.queue_timer = QTimer(self, interval=2000, timeout=self._take_queue)
        self._taking_queue = False
        self._connect()
        self.add_bar.url.setFocus()  # typing starts in the link field, not in the status bar

    def _connect(self) -> None:
        self.bridge.received.connect(self._on_event)
        self.tasks.error.connect(self.toast.show_message)
        self.sidebar.selected.connect(self.show_page)
        self.status_bar.engine_clicked.connect(lambda: self.sidebar.select(SETTINGS))
        self.queue_page.settings_wanted.connect(lambda: self.sidebar.select(SETTINGS))
        self.queue_page.log_wanted.connect(self.log_drawer.show_job)
        self.add_bar.added.connect(self._added)
        self.add_bar.batch_wanted.connect(self.open_batch)
        self.add_bar.terms_wanted.connect(self.show_terms)
        self.archive_page.play_wanted.connect(self.play)
        self.archive_page.note_wanted.connect(self._open_note)
        self.archive_page.changed.connect(self.library_vm.refresh)
        self.vault_page.changed.connect(self.library_vm.refresh)
        self.settings_page.saved.connect(self._settings_saved)
        self.queue_vm.status_changed.connect(self._refresh_chrome)
        self.queue_vm.completed.connect(self._completed)
        self.health_vm.changed.connect(self._refresh_chrome)
        self.library_vm.changed.connect(self._refresh_chrome)

    def start(self) -> None:
        """Begin reading. Nothing here blocks, so the window shows at once."""
        self._refresh_chrome()
        self.queue_vm.refresh()
        self.health_vm.check()
        self.library_vm.refresh()

    def run_queue(self) -> None:
        """Run the queue here. While another process runs it, ask again until that has ended."""
        if not self.service.start():
            self.queue_timer.start()

    def _take_queue(self) -> None:
        if self._taking_queue:
            return
        self._taking_queue = True

        def done(started: bool) -> None:
            self._taking_queue = False
            if started:
                self.queue_timer.stop()

        def failed(exc: Exception) -> None:
            # Asking again every two seconds would only repeat the same message.
            self._taking_queue = False
            self.queue_timer.stop()
            self.tasks.report(exc)

        self.tasks.run(self.service.start, done, failed)

    def show_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        if index == ARCHIVE:
            self.archive_page.apply_filters()
        elif index == VAULT:
            self.vault_page.reload()
        elif index == SETTINGS:
            self.settings_page.refresh_sim_key()
            self.settings_page.refresh_outbox()

    def _on_event(self, event: Event) -> None:
        self.queue_vm.apply(event)
        self.health_vm.apply(event)
        self.library_vm.apply(event)
        if isinstance(event, OutboxChanged):
            self.settings_page.refresh_outbox()

    def _refresh_chrome(self) -> None:
        self.sidebar.set_badge(QUEUE, self.queue_vm.open_count)
        self.sidebar.set_badge(ARCHIVE, self.library_vm.total)
        self.sidebar.set_badge(VAULT, problem=self.library_vm.error_count > 0)
        self.sidebar.set_badge(SETTINGS, problem=self.health_vm.has_problem)
        self.status_bar.update_health(self.health_vm)
        self.status_bar.update_queue(self.queue_vm)

    def show_terms(self) -> None:
        dialog = TermsDialog(self)
        accepted = dialog.exec()
        dialog.deleteLater()
        if accepted:
            self.tasks.run(self.service.acknowledge_terms, lambda _: self.add_bar.update_state())

    def open_batch(self, playlist_url: str) -> None:
        dialog = BatchDialog(
            self.service, self.tasks, self.add_bar.options(), self, playlist_url
        )
        accepted = dialog.exec()
        dialog.deleteLater()
        if accepted:
            self.add_bar.url.clear()
            self.queue_vm.refresh()

    def _added(self, payload: tuple[AddResult, str | None]) -> None:
        result, playlist = payload
        self.queue_vm.refresh()
        if result.status is AddStatus.ARCHIVED and result.item is not None:
            item = result.item
            self.toast.show_message(tr("Already archived"), lambda: self.play(item))
        elif result.status is AddStatus.DUPLICATE and result.job is not None:
            job = result.job
            self.toast.show_message(tr("Already in the queue"), lambda: self._reveal(job.id))
        elif playlist:
            url = f"https://www.youtube.com/playlist?list={playlist}"
            self.toast.show_message(
                tr("Added. Open offers the whole playlist."), lambda: self.open_batch(url)
            )

    def _reveal(self, job_id: str) -> None:
        self.sidebar.select(QUEUE)
        if job_id in self.queue_vm.order:
            self.queue_page.list.ensure_visible(self.queue_vm.order.index(job_id))

    def _completed(self, job: Job) -> None:
        self.library_vm.refresh()
        self.toast.show_message(
            tr("Saved: {}").format(job.title or job.video_id),
            lambda: self.sidebar.select(ARCHIVE),
        )

    def play(self, item: ArchiveItem) -> None:
        self.sidebar.select(PLAYER)
        self.player_page.load(item)

    def _open_note(self, item: ArchiveItem) -> None:
        self.vault_page.select(item.id)
        self.sidebar.select(VAULT)

    def _settings_saved(self) -> None:
        self.add_bar.load_defaults()
        self.health_vm.check()

    def shutdown(self) -> None:
        self.bridge.close()
        self.queue_vm.close()
        self.health_vm.close()
        self.player_page.player.stop()
        for timer in self.findChildren(QTimer):
            timer.stop()
        self.tasks.close()
