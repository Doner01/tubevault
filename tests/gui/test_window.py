"""T25 to T30, screenshots of every page and card state, and the 500 job timing."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QDesktopServices, QImage, QImageReader
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QProgressBar,
    QScrollArea,
    QTableView,
    QToolButton,
    QWidget,
)
from pytestqt.qtbot import QtBot

from fakes.tools import metadata
from fakes.world import GB, NOW, A, B, World, link
from tubevault.domain.errors import POLICIES, ErrorCode
from tubevault.domain.models import ArchiveItem, Job, JobState, Progress, RightsBasis, Stage
from tubevault.engine.events import JobChanged, JobProgressed
from tubevault.gui import theme
from tubevault.gui.dialogs import BatchDialog, RightsDialog, TermsDialog
from tubevault.gui.job_list import JobCard
from tubevault.gui.main_window import ARCHIVE, PLAYER, SETTINGS, VAULT, MainWindow
from tubevault.gui.tasks import Done, Tasks
from tubevault.gui.theme import app_icon, apply, qss


class InlineTasks(Tasks):
    """Runs work at once, unless the test holds it back."""

    def __init__(self) -> None:
        super().__init__()
        self.held: list[Callable[[], None]] | None = None

    def run(self, work: Callable[[], Any], ok: Done | None = None,
            failed: Done | None = None) -> None:  # fmt: skip
        def job() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - same contract as Tasks
                (failed or self.report)(exc)
            else:
                if ok is not None:
                    ok(result)

        if self.held is None:
            job()
        else:
            self.held.append(job)


class Gui:
    def __init__(self, world: World, qtbot: QtBot) -> None:
        self.world = world
        self.tasks = InlineTasks()
        self.window = MainWindow(world.service, self.tasks)
        qtbot.addWidget(self.window)
        self.window.resize(1280, 800)
        self.window.show()
        self.window.activateWindow()
        self.window.start()
        self.pump()

    def pump(self) -> None:
        for _ in range(3):
            QApplication.processEvents()

    def tick(self) -> None:
        self.world.tick()
        self.pump()

    def show(self, *jobs: Job) -> None:
        self.window.queue_vm.load(list(jobs))
        self.pump()

    def card(self, job: Job) -> JobCard:
        card = self.window.queue_page.list.card(job.id)
        assert card is not None
        return card


@pytest.fixture
def make_gui(tmp_path: Path, qtbot: QtBot) -> Iterator[Callable[..., Gui]]:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    apply(app)
    made: list[Gui] = []

    def build(*, terms: bool = True, missing: str = "") -> Gui:
        world = World(tmp_path)
        assert world.service.acquire()
        if terms:
            world.configure(tos_acknowledged_at=NOW)
        world.tools.installed.discard(missing)
        made.append(Gui(world, qtbot))
        return made[-1]

    yield build
    for gui in made:
        gui.window.shutdown()
        gui.world.close()


def state_of(widget: QWidget, card: JobCard) -> bool | None:
    """None if hidden, otherwise whether it is enabled."""
    return widget.isEnabled() if widget.isVisibleTo(card) else None


# T25: the matrix in section 6.3


@pytest.mark.parametrize(
    ("state", "stage", "pause", "cancel", "extra"),
    [
        (JobState.PROBING, None, False, True, []),
        (JobState.NEEDS_REVIEW, None, None, True, ["reviewButton"]),
        (JobState.QUEUED, None, True, True, []),
        (JobState.RUNNING, Stage.DOWNLOAD, True, True, []),
        (JobState.RUNNING, Stage.VERIFY, False, True, []),
        (JobState.RUNNING, Stage.FINALIZE, False, False, []),
        (JobState.PAUSED, None, True, True, []),
        (JobState.RETRY_WAIT, None, True, True, ["retry_nowButton"]),
        (JobState.FAILED, None, None, True, ["retryButton"]),
        (JobState.COMPLETED, None, None, None, []),
    ],
)
def test_t25_card_buttons(
    make_gui: Callable[..., Gui],
    make_job: Callable[..., Job],
    state: JobState,
    stage: Stage | None,
    pause: bool | None,
    cancel: bool | None,
    extra: list[str],
) -> None:
    gui = make_gui()
    job = make_job(state=state, stage=stage, rights_basis=RightsBasis.CREATIVE_COMMONS)
    gui.show(job)
    card = gui.card(job)
    assert card.objectName() == f"job_{job.id}"
    assert state_of(card.pause_button, card) == pause
    assert state_of(card.cancel_button, card) == cancel
    assert card.log_button.isEnabled()
    for name in ("reviewButton", "retry_nowButton", "retryButton"):
        assert (card.findChild(QWidget, name) is not None) == (name in extra)
    if state is JobState.PAUSED:
        assert card.pause_button.text() == "Resume"
    if state is JobState.FAILED:
        assert card.cancel_button.text() == "Dismiss"


# T26


def test_t26_add_is_disabled_with_a_reason(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    bar = gui.window.add_bar
    bar.url.setText("https://youtube.com.evil.example/watch?v=AAAAAAAAAAA")
    assert not bar.add_button.isEnabled()
    assert bar.add_button.toolTip()
    bar.url.setText(link(A))
    assert bar.add_button.isEnabled()


@pytest.mark.parametrize(("terms", "missing", "word"), [(False, "", "terms"),
                                                       (True, "yt-dlp", "yt-dlp")])  # fmt: skip
def test_t26_add_needs_the_notice_and_ytdlp(
    make_gui: Callable[..., Gui],
    terms: bool, missing: str, word: str,
) -> None:  # fmt: skip
    gui = make_gui(terms=terms, missing=missing)
    bar = gui.window.add_bar
    bar.url.setText(link(A))
    assert not bar.add_button.isEnabled()
    assert word in bar.add_button.toolTip()


# T27


def test_t27_markup_in_titles_is_literal(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    title = "<b>bold</b> <img src=x>"
    gui.world.tools.videos[A] = metadata(A, title=title)
    job = gui.world.add_ready(A)
    gui.pump()
    card = gui.card(job)
    assert card.title.textFormat() is Qt.TextFormat.PlainText
    assert card.title.full_text() == title
    assert "<b>" not in card.title.toolTip()
    for label in card.findChildren(QLabel):
        assert label.textFormat() is Qt.TextFormat.PlainText


# T28


def test_t28_pausing_until_the_engine_says_so(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    job = gui.world.add_ready(A)
    gui.pump()
    card = gui.card(job)
    gui.tasks.held = []
    card.pause_button.click()
    assert card.stage.full_text() == "Pausing..."
    assert not card.pause_button.isEnabled()

    held, gui.tasks.held = gui.tasks.held, None
    for work in held:
        work()
    gui.pump()
    assert card.pause_button.text() == "Resume"
    assert card.pause_button.isEnabled()


# T29


def test_t29_status_bar(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    bar = gui.window.status_bar
    assert "2026.12.12" in bar.ytdlp.text()
    gui.world.add_ready(A)
    gui.pump()
    assert bar.queue.text() == "0 running, 1 waiting"
    gui.world.free = 1 * GB
    gui.window.health_vm.refresh_disk()
    assert bar.disk.property("tone") == "danger"
    assert "below the reserve" in bar.disk.text()


# T30


def focused() -> QWidget:
    widget = QApplication.focusWidget()
    assert widget is not None
    return widget


def test_t30_keyboard_only(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    url = gui.window.add_bar.url
    url.setFocus()
    QTest.keyClicks(url, link(A))
    QTest.keyClick(url, Qt.Key.Key_Return)
    gui.tick()
    (job,) = gui.world.jobs()
    card = gui.card(job)
    for _ in range(40):
        if isinstance(focused(), JobCard):
            break
        QTest.keyClick(focused(), Qt.Key.Key_Tab)
    assert focused() is card

    QTest.keyClick(card, Qt.Key.Key_L)
    gui.pump()
    assert gui.window.log_drawer.isVisible()
    QTest.keyClick(focused(), Qt.Key.Key_Escape)
    gui.pump()

    QTest.keyClick(card, Qt.Key.Key_P)
    gui.pump()
    assert gui.world.state(job) is JobState.PAUSED
    QTest.keyClick(card, Qt.Key.Key_P)
    gui.pump()
    assert gui.world.state(job) is JobState.QUEUED
    QTest.keyClick(card, Qt.Key.Key_Delete)
    gui.pump()
    assert gui.world.state(job) is JobState.CANCELLED


# Screenshots, to be looked at by a person


def test_screenshots(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job], tmp_path: Path
) -> None:
    gui = make_gui()
    folder = Path(os.environ.get("TUBEVAULT_SHOTS") or tmp_path / "shots")
    folder.mkdir(parents=True, exist_ok=True)

    def shot(name: str) -> None:
        gui.pump()
        assert gui.window.grab().save(str(folder / f"{name}.png"))

    for index, name in enumerate(("queue_empty", "archive", "vault", "player", "settings")):
        gui.window.sidebar.select(index)
        shot(name)
    gui.window.sidebar.select(0)
    for state in JobState:
        if state is JobState.CANCELLED:
            continue
        job = make_job(
            state=state,
            title=f"An example lecture that is {state.value}",
            channel="Example Channel",
            rights_basis=None if state is JobState.NEEDS_REVIEW else RightsBasis.CREATIVE_COMMONS,
            stage=Stage.DOWNLOAD if state is JobState.RUNNING else None,
            error_code="NETWORK" if state is JobState.FAILED else None,
            progress=Progress(percent=40, speed_bps=2e6, eta_s=65)
            if state is JobState.RUNNING
            else None,
        )
        gui.show(job)
        shot(f"card_{state.value}")


# The style sheet names its icons by path, and Qt says nothing if one is missing


def test_icons_in_the_style_sheet_exist() -> None:
    icons = set(re.findall(r'url\("(.+?)"\)', qss()))
    assert len(icons) == 3
    for icon in icons:
        assert not QImage(icon).isNull(), icon


# The window icon is found by path as well, and the taskbar needs its small sizes


def test_the_app_icon_has_every_size(qapp: QApplication) -> None:
    folder = Path(theme.__file__).parent / "icons"
    picture = QImage(str(folder / "app.png"))
    assert (picture.width(), picture.height()) == (256, 256)
    reader = QImageReader(str(folder / "app.ico"))
    sizes: list[int] = []
    for index in range(reader.imageCount()):
        assert reader.jumpToImage(index)
        image = reader.read()
        assert not image.isNull(), index
        assert image.width() == image.height()
        sizes.append(image.width())
    assert sorted(sizes) == [16, 24, 32, 48, 64, 256]
    icon = app_icon()
    assert {size.width() for size in icon.availableSizes()} == set(sizes)
    assert not icon.pixmap(16, 16).isNull()


# 500 jobs


def test_500_jobs_keep_the_ui_quick(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job]
) -> None:
    gui = make_gui()
    jobs = [
        make_job(
            video_id=f"{n:011d}",
            title=f"Lecture {n}",
            queue_pos=n,
            rights_basis=RightsBasis.CREATIVE_COMMONS,
            state=JobState.RUNNING if n < 3 else JobState.QUEUED,
            stage=Stage.DOWNLOAD if n < 3 else None,
        )
        for n in range(500)
    ]
    vm, page = gui.window.queue_vm, gui.window.queue_page

    def timed(work: Callable[[], object]) -> None:
        start = time.perf_counter()
        work()
        QApplication.processEvents()
        assert time.perf_counter() - start < 0.05

    timed(lambda: vm.load(jobs))
    assert len(page.list.cards) < 20
    for job in jobs[:3]:
        vm.apply(JobProgressed(job.id, Progress(percent=50)))
    timed(vm.flush)
    for row in range(0, 500, 37):
        timed(partial(page.list.ensure_visible, row))


# Review hardening: behaviour found by reading and looking at the window


def release(gui: Gui) -> None:
    """Runs what the test held back."""
    held, gui.tasks.held = gui.tasks.held or [], None
    for job in held:
        job()
    gui.pump()


def saved_item(gui: Gui) -> ArchiveItem:
    gui.world.add_ready()
    gui.world.run()
    gui.pump()
    return gui.world.items()[0]


def note_opened(opened: list[object], url: object) -> bool:
    """Stands in for QDesktopServices.openUrl, so nothing opens on the screen."""
    opened.append(url)
    return True


def delete_closed_dialogs() -> None:
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def test_a_playlist_loaded_twice_lists_each_video_once(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    entries = [{"id": f"{n:011d}", "title": f"Lecture {n}", "duration": 60} for n in range(3)]
    gui.world.tools.playlist = {"id": "PL" + "a" * 32, "title": "Course", "entries": entries}
    gui.tasks.held = []
    url = "https://www.youtube.com/playlist?list=PL" + "a" * 32
    dialog = BatchDialog(gui.world.service, gui.tasks, gui.window.add_bar.options(), None, url)
    dialog.url.returnPressed.emit()
    assert len(gui.tasks.held) == 1
    release(gui)
    assert dialog.entries.count() == 3
    assert dialog.entries.accessibleName()
    assert dialog.checked.accessibleName()
    dialog.deleteLater()


def test_a_second_click_does_not_repeat_a_card_action(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job]
) -> None:
    gui = make_gui()
    job = make_job(state=JobState.FAILED, title="Failed", error_code="NETWORK",
                   rights_basis=RightsBasis.CREATIVE_COMMONS)  # fmt: skip
    gui.show(job)
    retry = gui.card(job).findChild(QAbstractButton, "retryButton")
    assert retry is not None
    gui.tasks.held = []
    retry.click()
    retry.click()
    assert len(gui.tasks.held) == 1
    release(gui)
    gui.tasks.held = []
    retry.click()
    assert len(gui.tasks.held) == 1
    gui.tasks.held = None


def test_an_update_or_export_cannot_be_started_twice(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    window = gui.window
    window.sidebar.select(SETTINGS)
    gui.pump()
    update = window.settings_page.findChild(QAbstractButton, "updateEngine")
    assert update is not None
    gui.tasks.held = []
    update.click()
    update.click()
    assert len(gui.tasks.held) == 1
    assert not update.isEnabled()
    release(gui)
    assert update.isEnabled()

    window.sidebar.select(VAULT)
    gui.pump()
    gui.tasks.held = []
    window.vault_page.all.click()
    window.vault_page.all.click()
    assert len(gui.tasks.held) == 1
    release(gui)
    assert window.vault_page.all.isEnabled()


def test_files_and_the_database_are_read_off_the_ui_thread(
    make_gui: Callable[..., Gui], monkeypatch: pytest.MonkeyPatch
) -> None:
    gui = make_gui(terms=False)
    window, service = gui.window, gui.world.service
    item = saved_item(gui)
    window.player_page._audio.setMuted(True)
    calls: list[str] = []
    opened: list[object] = []

    def spy(name: str) -> None:
        real = getattr(service, name)

        def wrapper(*args: Any) -> Any:
            calls.append(name)
            return real(*args)

        monkeypatch.setattr(service, name, wrapper)

    for name in ("acknowledge_terms", "follow_log", "note_path", "media_path"):
        spy(name)
    monkeypatch.setattr(QDesktopServices, "openUrl", partial(note_opened, opened))
    monkeypatch.setattr(TermsDialog, "exec", lambda _self: 1)

    def held(action: Callable[[], object], name: str) -> None:
        calls.clear()
        gui.tasks.held = []
        action()
        assert calls == [], f"{name} ran on the UI thread"
        release(gui)
        assert name in calls

    held(window.show_terms, "acknowledge_terms")
    assert service.settings.tos_acknowledged_at is not None
    assert window.add_bar.vm.terms_accepted
    held(lambda: window.log_drawer.show_job(item.job_id), "follow_log")
    window.sidebar.select(VAULT)
    gui.pump()
    held(lambda: window.vault_page.select(item.id), "note_path")
    assert window.vault_page.edit.isEnabled()
    assert item.title in window.vault_page.preview.toPlainText()
    held(lambda: window.player_page.load(item), "media_path")
    window.player_page.player.stop()
    window.sidebar.select(ARCHIVE)
    gui.pump()
    window.archive_page.table.selectRow(0)
    held(window.archive_page._open_folder, "media_path")
    assert len(opened) == 1


def test_the_log_of_a_job_that_is_gone_is_refused_quietly(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    gui.window.log_drawer.show_job("00000000-0000-4000-8000-00000000dead")
    gui.pump()
    assert gui.window.toast.message.text() == "There is no job with that ID."


def test_the_player_works_from_the_keyboard(
    make_gui: Callable[..., Gui], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    opened: list[object] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", partial(note_opened, opened))
    gui = make_gui()
    page = gui.window.player_page
    page._audio.setMuted(True)
    gui.window.sidebar.select(PLAYER)
    page.stack.show_state()
    page._path = tmp_path / "video.mkv"
    page._show_problem("unsupported codec")
    gui.pump()
    page.external.setFocus()
    QTest.keyClick(page.external, Qt.Key.Key_Space)
    assert len(opened) == 1
    assert not page.focusPolicy() & Qt.FocusPolicy.TabFocus
    page._state_changed(QMediaPlayer.PlaybackState.PlayingState)
    assert page.play.accessibleName() == page.play.text() == "Pause"
    assert [page.speed.itemData(i) for i in range(page.speed.count())][:: page.speed.count() - 1] \
        == [0.5, 2.0]  # fmt: skip


def test_tasks_take_no_work_after_close() -> None:
    tasks = Tasks()
    tasks.close()
    ran: list[int] = []
    tasks.run(lambda: ran.append(1))
    tasks.close()
    assert ran == []


def test_nothing_fires_after_shutdown(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job], qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    gui = make_gui()
    window = gui.window
    job = gui.world.add_ready()
    window.log_drawer.show_job(job.id)
    window.toast.show_message("Saved")
    window.archive_page.search.setText("lecture")
    got: list[object] = []
    runs: list[object] = []
    window.bridge.received.connect(got.append)
    window.bridge._publish(JobChanged(make_job()))
    monkeypatch.setattr(gui.tasks, "run", lambda *args: runs.append(args))
    window.shutdown()
    qtbot.wait(700)
    assert got == []
    assert runs == []
    timers = window.findChildren(QTimer)
    assert timers
    assert [timer for timer in timers if timer.isActive()] == []


def test_a_closed_dialog_is_not_kept(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job], monkeypatch: pytest.MonkeyPatch
) -> None:
    gui = make_gui()
    window = gui.window
    for kind in (TermsDialog, BatchDialog, RightsDialog):
        monkeypatch.setattr(kind, "exec", lambda _self: 0)
    job = make_job(state=JobState.NEEDS_REVIEW, title="Needs a review")
    gui.show(job)
    window.show_terms()
    window.open_batch("")
    window.queue_page.act("review", job.id)
    delete_closed_dialogs()
    assert window.findChildren(QDialog) == []


def test_thumbnails_are_kept_small_and_leave_with_their_job(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job], tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    big = tmp_path / "big.png"
    image = QImage(1280, 720, QImage.Format.Format_RGB32)
    image.fill(0)
    assert image.save(str(big))
    gui = make_gui()
    vm = gui.window.queue_vm
    monkeypatch.setattr(gui.world.service, "thumbnail", lambda _job_id: big)
    job = make_job(state=JobState.QUEUED, rights_basis=RightsBasis.CREATIVE_COMMONS)
    gui.show(job)
    kept = vm.thumbnails[job.id]
    assert kept is not None
    assert kept.width() <= 288
    pixmap = gui.card(job).thumb.pixmap()
    assert not pixmap.isNull()
    vm.apply(JobChanged(job.model_copy(update={"state": JobState.CANCELLED})))
    assert job.id not in vm.thumbnails
    other = make_job(state=JobState.QUEUED, rights_basis=RightsBasis.CREATIVE_COMMONS)
    gui.show(other)
    gui.show()
    assert vm.thumbnails == {}


def test_only_the_engine_status_items_are_controls(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    window = gui.window
    bar = window.status_bar
    for shown in (bar.disk, bar.queue):
        # Section 6.5 gives these two nothing to do, so they are not offered as buttons.
        assert shown.focusPolicy() == Qt.FocusPolicy.NoFocus
        assert shown.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert shown.isEnabled(), "still drawn in its own colour"
    for engine in (bar.ytdlp, bar.ffmpeg):
        assert engine.focusPolicy() != Qt.FocusPolicy.NoFocus
        window.sidebar.select(ARCHIVE)
        QTest.mouseClick(engine, Qt.MouseButton.LeftButton)
        assert window.pages.currentIndex() == SETTINGS
    window.sidebar.select(ARCHIVE)
    stops = []
    for _ in range(40):
        QTest.keyClick(focused(), Qt.Key.Key_Tab)
        stops.append(focused().objectName())
    assert "statusYtdlp" in stops
    assert "statusDisk" not in stops
    assert "statusQueue" not in stops


def test_extra_card_buttons_sit_with_the_others(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job]
) -> None:
    gui = make_gui()
    job = make_job(state=JobState.NEEDS_REVIEW, title="Needs a review")
    gui.show(job)
    card = gui.card(job)
    review = card.findChild(QWidget, "reviewButton")
    assert review is not None
    assert review.accessibleName() == "Review rights"
    assert review.geometry().top() == card.cancel_button.geometry().top()
    assert review.height() == card.cancel_button.height()
    # Tab goes left to right, as the row reads.
    order: list[str] = []
    widget = card.nextInFocusChain()
    while widget is not None and card.isAncestorOf(widget):
        if isinstance(widget, QAbstractButton):
            order.append(widget.objectName())
        widget = widget.nextInFocusChain()
    assert order == ["reviewButton", "pauseButton", "cancelButton", "logButton"]


def test_the_queue_scroll_bar_shows_only_when_there_is_more(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job]
) -> None:
    gui = make_gui()
    bar = gui.window.queue_page.list._bar
    gui.show(make_job(state=JobState.QUEUED, rights_basis=RightsBasis.CREATIVE_COMMONS))
    assert not bar.isVisible()
    card = gui.window.queue_page.list.cards[0]
    assert card.width() == gui.window.queue_page.list.width()
    gui.show(*(make_job(state=JobState.QUEUED, queue_pos=n, video_id=f"{n:011d}",
                        rights_basis=RightsBasis.CREATIVE_COMMONS) for n in range(30)))  # fmt: skip
    assert bar.isVisible()
    assert card.width() < gui.window.queue_page.list.width()


def test_archive_columns_fit_their_text(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    saved_item(gui)
    gui.window.sidebar.select(ARCHIVE)
    gui.pump()
    table, model = gui.window.archive_page.table, gui.window.archive_page.model
    assert model.rowCount() == 1
    assert not table.verticalHeader().isVisible()
    metrics = table.fontMetrics()
    for column in range(2, model.columnCount()):
        text = model.data(model.index(0, column))
        assert table.columnWidth(column) >= metrics.horizontalAdvance(text), text
    assert table.columnWidth(1) > 100, "Qt's default width cut channel names off"


def test_no_tab_stop_is_invisible(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    area = gui.window.settings_page.findChild(QScrollArea)
    assert area is not None
    assert area.focusPolicy() is Qt.FocusPolicy.NoFocus


def test_a_job_the_app_paused_says_why(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job]
) -> None:
    gui = make_gui()
    by_app = make_job(state=JobState.PAUSED, error_code=ErrorCode.DISK_LOW, title="No room")
    by_user = make_job(state=JobState.PAUSED, title="My choice")
    gui.show(by_app, by_user)
    reason = POLICIES[ErrorCode.DISK_LOW].message
    assert gui.card(by_app).stage.full_text() == f"Paused: {reason}"
    assert gui.card(by_user).stage.full_text() == "Paused"


def test_the_window_takes_the_queue_once_it_is_free(
    make_gui: Callable[..., Gui], monkeypatch: pytest.MonkeyPatch
) -> None:
    gui = make_gui()
    window = gui.window
    answers = [False, False, True]
    asked: list[bool] = []

    def start() -> bool:
        asked.append(answers[len(asked)])
        return asked[-1]

    monkeypatch.setattr(gui.world.service, "start", start)
    window.run_queue()
    timer = window.queue_timer
    assert asked == [False]
    assert timer.isActive()
    assert timer.interval() == 2000
    timer.timeout.emit()
    assert asked == [False, False]
    assert timer.isActive()
    gui.tasks.held = []
    timer.timeout.emit()
    timer.timeout.emit()
    assert asked == [False, False], "the lock is asked for off the UI thread"
    release(gui)
    assert asked == [False, False, True], "and only once at a time"
    assert not timer.isActive()


def test_waiting_for_the_queue_ends_with_the_window(
    make_gui: Callable[..., Gui], monkeypatch: pytest.MonkeyPatch
) -> None:
    gui = make_gui()
    monkeypatch.setattr(gui.world.service, "start", lambda: False)
    gui.window.run_queue()
    assert gui.window.queue_timer.isActive()
    gui.window.shutdown()
    assert not gui.window.queue_timer.isActive()


def test_choosing_a_folder_or_file_keeps_what_was_typed(
    make_gui: Callable[..., Gui], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gui = make_gui()
    page = gui.window.settings_page
    service = gui.world.service
    gui.window.sidebar.select(SETTINGS)
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    program = tmp_path / "ffmpeg-here"
    channel = "UC" + "a" * 22
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(folder))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(program), ""))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: (channel, True))
    page.confirm = lambda *args: True

    def typed() -> tuple[int, float, bool]:
        return page.concurrent.value(), page.reserve.value(), page.sim_enabled.isChecked()

    page.concurrent.setValue(3)
    page.reserve.setValue(42.0)
    page.sim_enabled.setChecked(True)
    page.choose_library()
    assert service.settings.library_dir == folder
    assert page.library.text() == str(folder)
    assert typed() == (3, 42.0, True)
    page.choose_program("ffmpeg")
    assert service.settings.binary_paths["ffmpeg"] == program
    assert typed() == (3, 42.0, True)
    page.add_channel()
    assert [page.channels.item(row).text() for row in range(page.channels.count())] == [channel]
    assert typed() == (3, 42.0, True)
    page.channels.setCurrentRow(0)
    page.remove_channel()
    assert page.channels.count() == 0
    assert typed() == (3, 42.0, True)
    assert service.settings.max_concurrent == 1, "nothing typed was saved without Save settings"


def test_saving_keeps_what_another_process_saved_and_refuses_a_bad_value(
    make_gui: Callable[..., Gui], tmp_path: Path
) -> None:
    gui = make_gui()
    page = gui.window.settings_page
    service = gui.world.service
    channel = "UC" + "b" * 22
    other = World(tmp_path)  # the command line, working on the same folders
    try:
        assert other.service.add_own_channel(channel)
    finally:
        other.service._db.close()
    page.concurrent.setValue(2)
    page.save()
    assert service.settings.max_concurrent == 2
    assert service.settings.own_channel_ids == (channel,)
    assert page.channels.item(0).text() == channel

    page.concurrent.setRange(1, 9)
    page.concurrent.setValue(9)
    gui.tasks.held = []
    page.save()
    assert gui.window.toast.isHidden(), "the engine checks the value, off the UI thread"
    release(gui)
    assert gui.window.toast.message.text().startswith("That value is not valid")
    assert service.settings.max_concurrent == 2


def test_the_log_goes_on_after_a_read_that_failed(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    drawer = gui.window.log_drawer
    job = gui.world.add_ready()
    drawer.show_job(job.id)
    follower = drawer._follower
    assert follower is not None
    answers: list[list[str] | OSError] = [OSError("in use"), OSError("in use"), ["a new line"]]
    told: list[str] = []
    gui.tasks.error.connect(told.append)

    def read() -> list[str]:
        answer = answers.pop(0)
        if isinstance(answer, OSError):
            raise answer
        return answer

    follower.read = read  # type: ignore[method-assign]
    drawer.text.clear()
    drawer.poll()
    drawer.poll()
    assert len(told) == 1, "said once, not on every poll"
    drawer.poll()
    assert drawer.text.toPlainText() == "a new line"


def test_the_disk_is_asked_about_once_at_a_time(make_gui: Callable[..., Gui]) -> None:
    gui = make_gui()
    gui.tasks.held = []
    for _ in range(3):
        gui.window.health_vm.refresh_disk()
    assert len(gui.tasks.held) == 1
    gui.world.free = 1 * GB
    release(gui)
    assert "below the reserve" in gui.window.status_bar.disk.text()
    gui.tasks.held = []
    gui.window.health_vm.refresh_disk()
    assert len(gui.tasks.held) == 1


# Section 6, element by element: there under the listed name, and showing real state


def test_every_listed_element_is_there_and_live(
    make_gui: Callable[..., Gui], make_job: Callable[..., Job]
) -> None:
    gui = make_gui()
    window = gui.window

    def named[W: QWidget](kind: type[W], name: str, inside: QWidget = window) -> W:
        found = inside.findChild(kind, name)
        assert found is not None, name
        return found

    # 6.1 Sidebar
    pages = ("navQueue", "navArchive", "navVault", "navPlayer", "navSettings")
    for index, name in enumerate(pages):
        nav = named(QAbstractButton, name)
        nav.click()
        assert window.pages.currentIndex() == index
    queue = named(QAbstractButton, "navQueue")
    queue.click()
    assert queue.text() == "Active Queue"
    saved_item(gui)
    gui.world.add_ready(B)
    gui.window.queue_vm.refresh()
    gui.pump()
    assert queue.text() == "Active Queue (1)"
    assert named(QAbstractButton, "navArchive").text() == "Completed Archive (1)"
    gui.world.tools.installed.discard("ffmpeg")
    window.health_vm.check()
    assert named(QAbstractButton, "navSettings").text() == "Settings && Engines (!)"
    assert "needs attention" in named(QAbstractButton, "navSettings").accessibleName()
    assert "ffmpeg: " in named(QAbstractButton, "statusFfmpeg").text()
    assert named(QAbstractButton, "statusFfmpeg").property("tone") == "danger"

    # 6.2 Top bar
    bar = window.add_bar
    assert named(QLineEdit, "urlInput") is bar.url
    picker, container = named(QComboBox, "formatPicker"), named(QComboBox, "containerPicker")
    assert picker.currentData() == gui.world.service.settings.default_format.value
    assert container.isVisible()
    picker.setCurrentIndex(picker.findData("a_m4a"))
    assert not container.isVisible(), "an audio preset has one file type"
    assert bar.options().format_key.value == "a_m4a"
    picker.setCurrentIndex(picker.findData("v1080"))
    toggle = named(QCheckBox, "normalizeToggle")
    assert toggle.isChecked()
    toggle.setChecked(False)
    assert bar.options().loudness_preset.value == "off"
    assert named(QAbstractButton, "addButton") is bar.add_button
    batch = named(QAbstractButton, "batchButton")
    assert batch.isEnabled()
    gui.world.tools.installed.discard("yt-dlp")
    window.health_vm.check()
    assert not batch.isEnabled()

    # 6.3 Queue card
    job = make_job(
        state=JobState.RUNNING, stage=Stage.DOWNLOAD, title="A lecture", channel="Its channel",
        duration_s=3725, rights_basis=RightsBasis.OWN_UPLOAD,
        progress=Progress(percent=40, speed_bps=2e6, eta_s=65),
    )  # fmt: skip
    gui.show(job)
    card = named(JobCard, f"job_{job.id}")
    shown = {
        name: named(QLabel, name, card).text()
        for name in ("duration", "title", "channel", "license", "stage", "speed", "eta")
    }
    assert shown == {
        "duration": "1:02:05", "title": "A lecture", "channel": "Its channel",
        "license": "My upload", "stage": "Downloading", "speed": "2.0 MB/s", "eta": "0:01:05 left",
    }  # fmt: skip
    assert named(QLabel, "thumb", card).isVisible()
    progress = named(QProgressBar, "progress", card)
    assert progress.value() == 40
    for name in ("pauseButton", "cancelButton", "logButton"):
        assert named(QToolButton, name, card).isVisible()
    gui.show(make_job(state=JobState.PROBING))
    assert progress.maximum() == 0, "no percentage yet, so the bar only shows activity"
    assert not card.speed.isVisible()
    assert not card.eta.isVisible()

    # 6.4 Completed Archive
    window.sidebar.select(ARCHIVE)
    gui.pump()
    table = named(QTableView, "archiveTable")
    page = window.archive_page
    table.selectRow(0)
    play, relocate = named(QAbstractButton, "playItem"), named(QAbstractButton, "relocateItem")
    assert play.isEnabled()
    assert not relocate.isEnabled()
    gui.world.media()[0].unlink()
    page.model.reload()
    gui.pump()
    table.selectRow(0)
    assert page.model.index(0, 6).data() == "File missing"
    assert not play.isEnabled()
    assert relocate.isEnabled()
