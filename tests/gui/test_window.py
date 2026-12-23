"""T25 to T30, screenshots of every page and card state, and the 500 job timing."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget
from pytestqt.qtbot import QtBot

from fakes.tools import metadata
from fakes.world import GB, NOW, A, World, link
from tubevault.domain.models import Job, JobState, Progress, RightsBasis, Stage
from tubevault.engine.events import JobProgressed
from tubevault.gui.job_list import JobCard
from tubevault.gui.main_window import MainWindow
from tubevault.gui.tasks import Done, Tasks
from tubevault.gui.theme import qss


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
    QApplication.instance().setStyleSheet(qss())  # type: ignore[union-attr]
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
