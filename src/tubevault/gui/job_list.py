"""The queue's cards. Only as many widgets exist as fit on screen, so long queues stay fast."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, Qt, Signal
from PySide6.QtGui import (
    QDrag,
    QDragEnterEvent,
    QDropEvent,
    QKeyEvent,
    QMouseEvent,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QProgressBar,
    QScrollBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tubevault.domain.models import JobState

from . import present
from .common import ElidedLabel, plain_label, set_tone
from .i18n import tr
from .viewmodels import QueueVM

MIME = "application/x-tubevault-job"
Action = Callable[[str, str], None]
"""(action, job_id)"""
_ENDED = frozenset({JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED})


class JobCard(QFrame):
    def __init__(self, vm: QueueVM, act: Action) -> None:
        super().__init__()
        self.setObjectName("card")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.job_id = ""
        self._vm, self._act = vm, act
        self._drag_from: QPoint | None = None
        self._extras: tuple[tuple[str, str], ...] = ()

        self.thumb = plain_label(name="thumb")
        self.thumb.setFixedSize(144, 81)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.duration = plain_label(name="duration")
        self.title = ElidedLabel("title")
        self.channel = ElidedLabel("channel")
        self.license = plain_label(name="license")
        self.stage = ElidedLabel("stage")
        self.speed = plain_label(name="speed")
        self.eta = plain_label(name="eta")
        self.progress = QProgressBar()
        self.progress.setObjectName("progress")
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName(tr("Download progress"))
        # A job that has ended shows no bar. Its place stays, so the other lines do not move.
        policy = self.progress.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.progress.setSizePolicy(policy)
        self.pause_button = self._tool("pauseButton", "pause")
        self.cancel_button = self._tool("cancelButton", "cancel")
        self.log_button = self._tool("logButton", "log")
        self.log_button.setText(tr("Log"))
        self.log_button.setAccessibleName(tr("Log"))

        layout = QHBoxLayout(self)
        left = QVBoxLayout()
        left.addWidget(self.thumb)
        left.addWidget(self.duration, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addLayout(left)
        middle = QVBoxLayout()
        middle.addWidget(self.title)
        line = QHBoxLayout()
        line.addWidget(self.channel, 1)
        line.addWidget(self.license)
        middle.addLayout(line)
        middle.addWidget(self.progress)
        status = QHBoxLayout()
        status.addWidget(self.stage, 1)
        status.addWidget(self.speed)
        status.addWidget(self.eta)
        middle.addLayout(status)
        self._buttons = QHBoxLayout()
        self._buttons.addStretch()
        self._extra_box = QHBoxLayout()
        self._buttons.addLayout(self._extra_box)
        for tool in (self.pause_button, self.cancel_button, self.log_button):
            self._buttons.addWidget(tool)
        middle.addLayout(self._buttons)
        layout.addLayout(middle, 1)

    def _tool(self, name: str, action: str) -> QToolButton:
        tool = QToolButton()
        tool.setObjectName(name)
        tool.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        tool.clicked.connect(lambda _=False: self._trigger(action))
        return tool

    def _trigger(self, action: str) -> None:
        # Pause is disabled for a moment; keep the keyboard user on this card.
        focused = QApplication.focusWidget()
        had_focus = focused is not None and self.isAncestorOf(focused)
        self._act(action, self.job_id)
        if had_focus and action == "pause":
            self.setFocus()

    def bind(self, job_id: str) -> None:
        self.job_id = job_id
        self.setObjectName(f"job_{job_id}")
        self.refresh()

    def refresh(self) -> None:
        job = self._vm.jobs[self.job_id]
        title = job.title or job.canonical_url
        self.title.set_full_text(title)
        self.channel.set_full_text(job.channel or "")
        self.setAccessibleName(title)
        self.duration.setText(present.duration(job.duration_s))
        tag, tone = present.license_tag(job)
        self.license.setText(tag)
        set_tone(self.license, tone)

        image = self._vm.thumbnail(job.id)
        if image is None or image.isNull():
            self.thumb.setPixmap(QPixmap())
            self.thumb.setText(tr("No preview yet"))
        else:
            self.thumb.setPixmap(
                QPixmap.fromImage(image).scaled(
                    self.thumb.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

        progress = self._vm.progress_of(job.id)
        percent = progress.percent if progress else None
        busy = job.state is JobState.RUNNING or job.state is JobState.PROBING
        if percent is None and busy:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 100)
            self.progress.setValue(int(percent or 0))
        self.progress.setVisible(job.state not in _ENDED)

        waiting = self._vm.pending.get(job.id)
        line_text = present.stage_line(job, datetime.now(UTC))
        self.stage.set_full_text(waiting[0] if waiting else line_text)
        rates = present.speed_and_eta(job, progress)
        for label, text in zip((self.speed, self.eta), rates or ("", ""), strict=True):
            label.setText(text)
            label.setVisible(rates is not None)

        state = present.buttons(job)
        for tool, enabled, text in (
            (self.pause_button, state.pause, state.pause_text),
            (self.cancel_button, state.cancel, state.cancel_text),
        ):
            tool.setVisible(enabled is not None)
            tool.setEnabled(bool(enabled) and waiting is None)
            tool.setText(text)
            tool.setAccessibleName(text)
        self._set_extras(state.extra)

    def _set_extras(self, extras: tuple[tuple[str, str], ...]) -> None:
        if extras == self._extras:
            return
        self._extras = extras
        while (item := self._extra_box.takeAt(0)) is not None:
            if widget := item.widget():
                widget.hide()
                widget.deleteLater()
        # The same kind of button as its neighbours, and Tab reaches it in reading order:
        # straight after the card itself, so before Pause, Cancel and Log.
        previous: QWidget = self
        for action, text in extras:
            tool = self._tool(f"{action}Button", action)
            tool.setText(text)
            tool.setAccessibleName(text)
            self._extra_box.addWidget(tool)
            QWidget.setTabOrder(previous, tool)
            previous = tool

    def keyPressEvent(self, event: QKeyEvent) -> None:
        keys = {Qt.Key.Key_P: self.pause_button, Qt.Key.Key_Delete: self.cancel_button,
                Qt.Key.Key_L: self.log_button}  # fmt: skip
        target = keys.get(Qt.Key(event.key()))
        if target is not None and target.isVisibleTo(self) and target.isEnabled():
            target.click()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._drag_from = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        start = self._drag_from
        job = self._vm.jobs.get(self.job_id)
        if start is None or job is None or job.state is not JobState.QUEUED:
            return
        moved = (event.position().toPoint() - start).manhattanLength()
        if moved < QApplication.startDragDistance():
            return
        self._drag_from = None
        data = QMimeData()
        data.setData(MIME, self.job_id.encode())
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.exec(Qt.DropAction.MoveAction)


class JobList(QWidget):
    bound = Signal()

    def __init__(self, vm: QueueVM, act: Action) -> None:
        super().__init__()
        self.setObjectName("jobList")
        self.setAcceptDrops(True)
        self._vm, self._act = vm, act
        self._area = QWidget()
        self._bar = QScrollBar(Qt.Orientation.Vertical)
        self._bar.setAccessibleName(tr("Scroll the queue"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._area, 1)
        layout.addWidget(self._bar)
        self.cards: list[JobCard] = [self._new_card()]
        self.row_height = self.cards[0].sizeHint().height() + 8
        self._bar.valueChanged.connect(lambda _: self.arrange())
        vm.reset.connect(lambda: self.arrange(rebind=True))
        vm.changed.connect(self._changed)
        QApplication.instance().focusChanged.connect(self._follow_focus)

    def _new_card(self) -> JobCard:
        card = JobCard(self._vm, self._act)
        card.setParent(self._area)
        card.installEventFilter(self)
        card.hide()
        return card

    def arrange(self, *, rebind: bool = False) -> None:
        order = self._vm.order
        height = max(self._area.height(), self.row_height)
        visible = height // self.row_height + 2
        while len(self.cards) < visible:
            self.cards.append(self._new_card())
            rebind = True
        self._bar.setPageStep(height)
        self._bar.setSingleStep(self.row_height // 3)
        self._bar.setRange(0, max(0, len(order) * self.row_height - height))
        if self._bar.isHidden() == (self._bar.maximum() > 0):
            # Shown only when there is more than fits; the cards take the freed width.
            self._bar.setVisible(self._bar.maximum() > 0)
            self.layout().activate()
        top = self._bar.value() // self.row_height
        used: set[int] = set()
        for row in range(top, min(top + len(self.cards), len(order))):
            # A row always uses the same card, so focus stays put while scrolling.
            index = row % len(self.cards)
            card = self.cards[index]
            used.add(index)
            if rebind or card.job_id != order[row]:
                card.bind(order[row])
            y = row * self.row_height - self._bar.value()
            card.setGeometry(0, y, self._area.width(), self.row_height - 8)
            card.show()
        for index, card in enumerate(self.cards):
            if index not in used:
                card.hide()
                card.job_id = ""
                card.setObjectName("card")
        self.bound.emit()

    def card(self, job_id: str) -> JobCard | None:
        return next((c for c in self.cards if c.job_id == job_id), None)

    def _changed(self, job_id: str) -> None:
        card = self.card(job_id)
        if card is not None and job_id in self._vm.jobs:
            card.refresh()

    def refresh_countdowns(self) -> None:
        for card in self.cards:
            job = self._vm.jobs.get(card.job_id)
            if job is not None and job.state is JobState.RETRY_WAIT:
                card.refresh()

    def ensure_visible(self, row: int) -> None:
        top = row * self.row_height
        if top < self._bar.value():
            self._bar.setValue(top)
        elif top + self.row_height > self._bar.value() + self._area.height():
            self._bar.setValue(top + self.row_height - self._area.height())

    def _follow_focus(self, _old: QWidget | None, new: QWidget | None) -> None:
        """Scroll to whichever card the keyboard has moved into."""
        for card in self.cards:
            if new is not None and card.job_id in self._vm.jobs and card.isAncestorOf(new):
                self.ensure_visible(self._vm.order.index(card.job_id))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if not isinstance(watched, JobCard) or watched.job_id not in self._vm.jobs:
            return False
        row = self._vm.order.index(watched.job_id)
        if isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress:
            step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(Qt.Key(event.key()))
            if step is None:
                return False
            target = max(0, min(len(self._vm.order) - 1, row + step))
            if event.modifiers() & Qt.KeyboardModifier.AltModifier:
                self._move(row, target)
            else:
                self.ensure_visible(target)
                self.arrange()
                if card := self.card(self._vm.order[target]):
                    card.setFocus()
            return True
        return False

    def _move(self, row: int, target: int) -> None:
        order = self._vm.order
        if row != target and self._vm.jobs[order[row]].state is JobState.QUEUED:
            after = target + 1 if target > row else target
            self._vm.move(order[row], order[after] if after < len(order) else None)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.layout().activate()
        self.arrange()

    def wheelEvent(self, event: QWheelEvent) -> None:
        self._bar.setValue(self._bar.value() - event.angleDelta().y())

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        job_id = bytes(event.mimeData().data(MIME).data()).decode()
        row = (int(event.position().y()) + self._bar.value()) // self.row_height
        order = self._vm.order
        if job_id in order:
            self._vm.move(job_id, order[row] if 0 <= row < len(order) else None)
            event.acceptProposedAction()
