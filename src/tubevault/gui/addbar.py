from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from tubevault.domain.formats import MP4_NOTICE, PRESETS, VIDEO_CONTAINERS
from tubevault.domain.models import Container, FormatKey, JobOptions, LoudnessPreset
from tubevault.domain.urls import parse_url
from tubevault.engine.results import AddResult
from tubevault.engine.service import Service

from .common import button, plain_label, set_tone
from .i18n import tr
from .tasks import Tasks
from .viewmodels import AddBarVM

URL_ROOM = 160
"""The link field's hint needs this width. With less beside the choices, it gets its own line."""


class AddBar(QWidget):
    added = Signal(object)
    batch_wanted = Signal(str)
    terms_wanted = Signal()

    def __init__(self, service: Service, tasks: Tasks, vm: AddBarVM) -> None:
        super().__init__()
        self.setObjectName("addBar")
        self._service, self._tasks, self.vm = service, tasks, vm
        self._busy = False
        self.url = QLineEdit()
        self.url.setObjectName("urlInput")
        self.url.setPlaceholderText(tr("Paste a YouTube link"))
        self.url.setAccessibleName(tr("YouTube link"))
        self.format = QComboBox()
        self.format.setObjectName("formatPicker")
        self.format.setAccessibleName(tr("Quality"))
        for preset in PRESETS.values():
            self.format.addItem(tr(preset.label), preset.key.value)
        self.container = QComboBox()
        self.container.setObjectName("containerPicker")
        self.container.setAccessibleName(tr("File type"))
        for container in VIDEO_CONTAINERS:
            self.container.addItem(container.value.upper(), container.value)
        self.normalize = QCheckBox(tr("Normalize loudness"))
        self.normalize.setObjectName("normalizeToggle")
        self.add_button = button(tr("Add to Queue"), "addButton", self.add)
        self.batch_button = button(tr("Batch/Playlist"), "batchButton",
                                   lambda: self.batch_wanted.emit(""))  # fmt: skip
        self.terms_button = button(tr("Read the notice"), "termsButton", self.terms_wanted.emit)
        self.reason = plain_label(name="urlReason", wrap=True)

        self._row = QHBoxLayout()
        self._row.addWidget(self.url, 1)
        self._choices = QHBoxLayout()
        for widget in (self.format, self.container, self.normalize, self.add_button,
                       self.batch_button, self.terms_button):  # fmt: skip
            self._choices.addWidget(widget)
        self._row.addLayout(self._choices)
        self._row.setAlignment(self._choices, Qt.AlignmentFlag.AlignLeft)
        self._outer = QVBoxLayout(self)
        self._outer.addLayout(self._row)
        self._outer.addWidget(self.reason)

        self.url.textChanged.connect(vm.set_url)
        self.url.returnPressed.connect(self.add)
        self.format.currentIndexChanged.connect(lambda _: self.update_state())
        self.container.currentIndexChanged.connect(lambda _: self.update_state())
        vm.changed.connect(self.update_state)
        self.load_defaults()

    def load_defaults(self) -> None:
        settings = self._service.settings
        self.format.setCurrentIndex(self.format.findData(settings.default_format.value))
        self.container.setCurrentIndex(
            self.container.findData(settings.default_container.value)
        )
        self.normalize.setChecked(settings.loudness_preset is not LoudnessPreset.OFF)
        self.update_state()

    def options(self) -> JobOptions:
        key = FormatKey(self.format.currentData())
        preset = self._service.settings.loudness_preset
        if not self.normalize.isChecked():
            preset = LoudnessPreset.OFF
        elif preset is LoudnessPreset.OFF:
            preset = LoudnessPreset.R128
        audio = PRESETS[key].is_audio
        container = None if audio else Container(self.container.currentData())
        return JobOptions(format_key=key, container=container, loudness_preset=preset)

    def update_state(self) -> None:
        audio = PRESETS[FormatKey(self.format.currentData())].is_audio
        self.container.setVisible(not audio)
        blocked = self.vm.blocked_reason
        self.add_button.setEnabled(not blocked and not self._busy)
        self.add_button.setToolTip(blocked)
        self.add_button.setAccessibleDescription(blocked)
        self.batch_button.setEnabled(self.vm.terms_accepted and self._health_ok())
        self.terms_button.setVisible(not self.vm.terms_accepted)
        message = self.vm.url_reason
        if not message and not audio and self.container.currentData() == Container.MP4.value:
            message = tr(MP4_NOTICE)
        self.reason.setText(message)
        self.reason.setVisible(bool(message))
        set_tone(self.reason, "danger" if self.vm.url_reason else "")
        self._fit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        """One line while the link field has room; in a narrow window it goes above the rest."""
        margins = self._outer.contentsMargins()
        spare = (
            self.width() - margins.left() - margins.right()
            - self._row.spacing() - self._choices.sizeHint().width()
        )  # fmt: skip
        wanted = (
            QBoxLayout.Direction.LeftToRight if spare >= URL_ROOM
            else QBoxLayout.Direction.TopToBottom
        )  # fmt: skip
        if self._row.direction() != wanted:
            self._row.setDirection(wanted)

    def _health_ok(self) -> bool:
        return self.vm.ytdlp_ok

    def add(self) -> None:
        if self._busy or self.vm.blocked_reason:
            return
        url = self.vm.url
        if self.vm.url_state == "valid playlist":
            self.batch_wanted.emit(url)
            return
        options = self.options()
        playlist = parse_url(url).playlist_id
        self._busy = True
        self.update_state()

        def done(result: AddResult) -> None:
            self._busy = False
            self.url.clear()
            self.update_state()
            self.added.emit((result, playlist))

        def failed(exc: Exception) -> None:
            self._busy = False
            self.update_state()
            self._tasks.report(exc)

        self._tasks.run(lambda: self._service.add_url(url, options), done, failed)
