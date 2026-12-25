from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QSlider, QVBoxLayout, QWidget

from tubevault.domain.models import ArchiveItem
from tubevault.engine.service import Service

from ..common import StateStack, button, plain_label
from ..i18n import tr
from ..tasks import Tasks

SEEK_MS = 10_000
SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)


class PlayerPage(QWidget):
    def __init__(self, service: Service, tasks: Tasks) -> None:
        super().__init__()
        self.setObjectName("playerPage")
        # It takes the keys after a video is opened, but it is not a stop for Tab.
        # While it holds them, the style sheet draws the focus ring around the page.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._service, self._tasks = service, tasks
        self.current_item: ArchiveItem | None = None
        self._path: Path | None = None
        self.player = QMediaPlayer(self)
        self._audio = QAudioOutput(self)
        self.player.setAudioOutput(self._audio)
        video = QVideoWidget()
        video.setObjectName("video")
        self.player.setVideoOutput(video)

        self.title = plain_label(name="playerTitle", wrap=True)
        self.problem = plain_label(name="playerProblem", wrap=True)
        self.external = button(tr("Open in system player"), "openExternal", self._open_external)
        self.play = button(tr("Play"), "playPause", self.toggle)
        self.seek = self._slider("seekSlider", tr("Position"))
        self.volume = self._slider("volumeSlider", tr("Volume"))
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setMaximumWidth(140)
        self.speed = QComboBox()
        self.speed.setObjectName("speedPicker")
        self.speed.setAccessibleName(tr("Speed"))
        for speed in SPEEDS:
            self.speed.addItem(f"{speed:g}x", speed)
        self.speed.setCurrentIndex(SPEEDS.index(1.0))

        content = QWidget()
        inner = QVBoxLayout(content)
        inner.addWidget(self.title)
        inner.addWidget(video, 1)
        inner.addWidget(self.problem)
        inner.addWidget(self.external)
        controls = QHBoxLayout()
        controls.addWidget(self.play)
        controls.addWidget(self.seek, 1)
        controls.addWidget(self.volume)
        controls.addWidget(self.speed)
        inner.addLayout(controls)
        hint = tr("Choose a video in the archive to play it.")
        self.stack = StateStack(content, hint, self.toggle)
        QVBoxLayout(self).addWidget(self.stack)
        self.stack.show_state(empty=True)
        self._show_problem("")

        self.volume.valueChanged.connect(lambda v: self._audio.setVolume(v / 100))
        self._audio.setVolume(0.8)
        self.speed.currentIndexChanged.connect(
            lambda _: self.player.setPlaybackRate(self.speed.currentData())
        )
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.seek.actionTriggered.connect(
            lambda _: self.player.setPosition(self.seek.sliderPosition())
        )
        self.player.durationChanged.connect(lambda ms: self.seek.setRange(0, ms))
        self.player.positionChanged.connect(self._moved)
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.errorOccurred.connect(lambda _e, text: self._show_problem(text))
        for key, action in (
            (Qt.Key.Key_Space, self._space),
            (Qt.Key.Key_Left, lambda: self._step(-SEEK_MS)),
            (Qt.Key.Key_Right, lambda: self._step(SEEK_MS)),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)

    def _slider(self, name: str, label: str) -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setObjectName(name)
        slider.setAccessibleName(label)
        return slider

    def load(self, item: ArchiveItem) -> None:
        self.current_item = item
        self._path = None
        self.title.setText(item.title)
        self._show_problem("")
        self.stack.show_state()
        self.setFocus()

        def ready(path: Path) -> None:
            if self.current_item is item:
                self._path = path
                self.player.setSource(QUrl.fromLocalFile(str(path)))
                self.player.play()

        self._tasks.run(lambda: self._service.media_path(item), ready)

    def _space(self) -> None:
        # Space is play and pause, except on the one button it would otherwise never press.
        if self.external.hasFocus():
            self.external.click()
        else:
            self.toggle()

    def toggle(self) -> None:
        if self.player.playbackState() is QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _step(self, ms: int) -> None:
        self.player.setPosition(max(0, self.player.position() + ms))

    def _moved(self, ms: int) -> None:
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)

    def _state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state is QMediaPlayer.PlaybackState.PlayingState
        self.play.setText(tr("Pause") if playing else tr("Play"))
        self.play.setAccessibleName(self.play.text())

    def _show_problem(self, text: str) -> None:
        self.problem.setText(tr("This file can't be played here: {}").format(text) if text else "")
        self.problem.setVisible(bool(text))
        self.external.setVisible(bool(text))

    def _open_external(self) -> None:
        if self._path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._path)))
