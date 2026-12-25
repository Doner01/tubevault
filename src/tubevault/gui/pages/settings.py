from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from tubevault.domain.formats import PRESETS, VIDEO_CONTAINERS
from tubevault.domain.settings import BinaryName, SimField
from tubevault.domain.sim import NEVER_SENT_NOTE, SIM_FIELDS, mapped_sim_fields
from tubevault.engine.service import (
    BinaryHealth,
    ConnectionResult,
    HealthStatus,
    OutboxEntry,
    OutboxState,
    SecretInfo,
    SecretStatus,
    Service,
)

from .. import present
from ..common import Ask, ask, button, plain_label, set_tone
from ..i18n import tr
from ..tasks import Tasks
from ..viewmodels import HealthVM

PROGRAMS: tuple[BinaryName, ...] = ("yt-dlp", "ffmpeg", "ffprobe", "deno")


def _heading(text: str) -> QLabel:
    label = plain_label(text)
    label.setProperty("heading", True)  # the style sheet shows it as the title of a section
    return label


class EngineRow(QFrame):
    def __init__(self, name: BinaryName, page: SettingsPage) -> None:
        super().__init__()
        self.name = name
        self.setObjectName(f"engine_{name}")
        self.status = plain_label(tr("Checking"), "engineStatus")
        self.details = plain_label(name="engineDetails", wrap=True)
        row = QHBoxLayout(self)
        row.addWidget(plain_label(name))
        row.addWidget(self.status)
        row.addWidget(self.details, 1)
        self.update_button = None
        if name == "yt-dlp":
            self.update_button = button(tr("Update"), "updateEngine", page.update_ytdlp)
            row.addWidget(self.update_button)
        else:
            row.addWidget(button(tr("How to install"), "howTo", lambda: page.how_to(name)))
        row.addWidget(button(tr("Choose file"), "chooseFile", lambda: page.choose_program(name)))

    def show_health(self, program: BinaryHealth) -> None:
        self.status.setText(tr(program.status.value))
        good = program.status is HealthStatus.OK
        set_tone(self.status, "success" if good else "warning" if program.usable else "danger")
        facts = (program.version, str(program.path or ""), program.detail)
        self.details.setText("  ".join(f for f in facts if f))
        if self.update_button:
            missing = program.status is HealthStatus.MISSING
            self.update_button.setText(tr("Install") if missing else tr("Update"))


class SettingsPage(QWidget):
    saved = Signal()

    def __init__(self, service: Service, tasks: Tasks, health: HealthVM) -> None:
        super().__init__()
        self.setObjectName("settingsPage")
        self._service, self._tasks, self._health = service, tasks, health
        self.confirm: Ask = ask
        body = QWidget()
        layout = QVBoxLayout(body)
        self.rows = {name: EngineRow(name, self) for name in PROGRAMS}
        for row in self.rows.values():
            layout.addWidget(row)

        form = QFormLayout()
        self.library = plain_label(name="libraryDir", wrap=True)
        folder = QHBoxLayout()
        folder.addWidget(self.library, 1)
        folder.addWidget(button(tr("Choose folder"), "chooseLibrary", self.choose_library))
        form.addRow(tr("Library folder"), folder)
        self.format = QComboBox()
        for preset in PRESETS.values():
            self.format.addItem(tr(preset.label), preset.key.value)
        self.container = QComboBox()
        for container in VIDEO_CONTAINERS:
            self.container.addItem(container.value.upper(), container.value)
        self.loudness = QComboBox()
        self.loudness.addItem(tr("Off"), "off")
        self.loudness.addItem(tr("EBU R128"), "r128")
        self.loudness.addItem(tr("Louder, for headphones and laptops"), "loud")
        self.concurrent = QSpinBox()
        self.concurrent.setRange(1, 3)
        self.reserve = QDoubleSpinBox()
        self.reserve.setRange(0, 10000)
        self.reserve.setSuffix(" GB")
        for label, field, name in (
            (tr("Default quality"), self.format, "defaultFormat"),
            (tr("Default file type"), self.container, "defaultContainer"),
            (tr("Loudness"), self.loudness, "defaultLoudness"),
            (tr("Downloads at once"), self.concurrent, "maxConcurrent"),
            (tr("Disk space to keep free"), self.reserve, "diskReserve"),
        ):
            field.setObjectName(name)
            field.setAccessibleName(label)
            form.addRow(label, field)
        layout.addLayout(form)
        save = button(tr("Save settings"), "saveSettings", self.save)
        layout.addWidget(save, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(_heading(tr("My channels")))
        self.channels = QListWidget()
        self.channels.setObjectName("channelList")
        self.channels.setAccessibleName(tr("My channels"))
        self.channels.setMaximumHeight(120)
        layout.addWidget(self.channels)
        row2 = QHBoxLayout()
        row2.addWidget(button(tr("Add channel"), "addChannel", self.add_channel))
        row2.addWidget(button(tr("Remove channel"), "removeChannel", self.remove_channel))
        row2.addStretch(1)
        layout.addLayout(row2)
        self._build_sim_section(layout)
        scroll = QScrollArea()
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # it shows no focus ring; its fields do
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        QVBoxLayout(self).addWidget(scroll)
        health.changed.connect(self.show_health)
        self.load()

    def _build_sim_section(self, layout: QVBoxLayout) -> None:
        layout.addWidget(_heading(tr("Sim hook")))
        self.sim_enabled = QCheckBox(tr("Send completed archive notifications to Sim"))
        self.sim_enabled.setObjectName("simEnabled")
        self.sim_enabled.setAccessibleName(self.sim_enabled.text())
        layout.addWidget(self.sim_enabled)

        sim_form = QFormLayout()
        self.sim_workflow_id = QLineEdit()
        self.sim_workflow_id.setObjectName("simWorkflowId")
        self.sim_workflow_id.setAccessibleName(tr("Sim workflow ID"))
        sim_form.addRow(tr("Workflow ID"), self.sim_workflow_id)
        self.sim_fields_sent = plain_label(name="simFieldsSent", wrap=True)
        sim_form.addRow(tr("Fields sent"), self.sim_fields_sent)
        layout.addLayout(sim_form)

        never = tr("Never sent: {}.").format(NEVER_SENT_NOTE)
        layout.addWidget(plain_label(never, name="simNeverSent", wrap=True))
        grid = QGridLayout()
        self.sim_field_checks: dict[SimField, QCheckBox] = {}
        self.sim_field_names: dict[SimField, QLineEdit] = {}
        for row_index, field in enumerate(SIM_FIELDS):
            check = QCheckBox(field)
            check.setObjectName(f"simFieldSend_{field}")
            check.setAccessibleName(tr("Send field {}").format(field))
            check.setChecked(True)
            rename = QLineEdit()
            rename.setObjectName(f"simFieldName_{field}")
            rename.setPlaceholderText(field)
            rename.setAccessibleName(tr("Output name for {}").format(field))
            check.toggled.connect(rename.setEnabled)
            check.toggled.connect(self._update_fields_preview)
            rename.textChanged.connect(self._update_fields_preview)
            grid.addWidget(check, row_index, 0)
            grid.addWidget(rename, row_index, 1)
            self.sim_field_checks[field] = check
            self.sim_field_names[field] = rename
        layout.addLayout(grid)

        key_row = QHBoxLayout()
        key_row.addWidget(plain_label(tr("API key")))
        self.sim_key_status = plain_label(tr("Not set"), "simKeyStatus")
        key_row.addWidget(self.sim_key_status)
        key_row.addStretch(1)
        layout.addLayout(key_row)

        self.sim_keychain_note = plain_label(name="simKeychainNote", wrap=True)
        set_tone(self.sim_keychain_note, "warning")
        self.sim_keychain_note.hide()
        layout.addWidget(self.sim_keychain_note)

        entry_row = QHBoxLayout()
        self.sim_key_input = QLineEdit()
        self.sim_key_input.setObjectName("simKeyInput")
        self.sim_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.sim_key_input.setPlaceholderText(tr("Enter API key (never shown after saving)"))
        self.sim_key_input.setAccessibleName(tr("Sim API key"))
        self.save_sim_key_button = button(tr("Save key"), "saveSimKey", self.save_sim_key)
        self.clear_sim_key_button = button(tr("Remove key"), "clearSimKey", self.clear_sim_key)
        entry_row.addWidget(self.sim_key_input, 1)
        entry_row.addWidget(self.save_sim_key_button)
        entry_row.addWidget(self.clear_sim_key_button)
        layout.addLayout(entry_row)

        test_row = QHBoxLayout()
        self.test_sim_button = button(
            tr("Test connection"), "testSimConnection", self.test_sim_connection
        )
        self.sim_test_result = plain_label(name="simTestResult", wrap=True)
        test_row.addWidget(self.test_sim_button)
        test_row.addWidget(self.sim_test_result, 1)
        layout.addLayout(test_row)

        layout.addWidget(_heading(tr("Sim deliveries")))
        self.sim_outbox = QListWidget()
        self.sim_outbox.setObjectName("simOutbox")
        self.sim_outbox.setAccessibleName(tr("Sim deliveries"))
        self.sim_outbox.setMaximumHeight(160)
        self.sim_outbox.currentItemChanged.connect(lambda *_: self._update_resend_button())
        layout.addWidget(self.sim_outbox)

        outbox_row = QHBoxLayout()
        self.resend_sim_button = button(tr("Send again"), "resendSimOutbox", self.resend_selected)
        self.resend_sim_button.setEnabled(False)
        outbox_row.addWidget(self.resend_sim_button)
        outbox_row.addWidget(button(tr("Refresh"), "refreshSimOutbox", self.refresh_outbox))
        outbox_row.addStretch(1)
        layout.addLayout(outbox_row)

    def load(self) -> None:
        settings = self._service.settings
        self._show_library()
        for box, value in (
            (self.format, settings.default_format.value),
            (self.container, settings.default_container.value),
            (self.loudness, settings.loudness_preset.value),
        ):
            box.setCurrentIndex(box.findData(value))
        self.concurrent.setValue(settings.max_concurrent)
        self.reserve.setValue(settings.disk_reserve_gb)
        self._show_channels()
        self.sim_enabled.setChecked(settings.sim.enabled)
        self.sim_workflow_id.setText(settings.sim.workflow_id)
        for field in SIM_FIELDS:
            check = self.sim_field_checks[field]
            rename = self.sim_field_names[field]
            if field in settings.sim.input_map:
                mapped = settings.sim.input_map[field]
                check.setChecked(mapped is not None)
                rename.setText("" if mapped is None or mapped == field else mapped)
            else:
                check.setChecked(True)
                rename.setText("")
            rename.setEnabled(check.isChecked())
        self._update_fields_preview()
        self.refresh_sim_key()
        self.refresh_outbox()

    def _show_library(self) -> None:
        self.library.setText(str(self._service.settings.library_dir))

    def _show_channels(self) -> None:
        self.channels.clear()
        self.channels.addItems(list(self._service.settings.own_channel_ids))

    def _sim_input_map(self) -> dict[SimField, str | None]:
        result: dict[SimField, str | None] = {}
        for field in SIM_FIELDS:
            if not self.sim_field_checks[field].isChecked():
                result[field] = None
            else:
                renamed = self.sim_field_names[field].text().strip()
                if renamed and renamed != field:
                    result[field] = renamed
        return result

    def _update_fields_preview(self) -> None:
        pairs = mapped_sim_fields(self._sim_input_map())
        names = [target for _, target in pairs if target is not None]
        text = ", ".join(names) if names else tr("(none)")
        self.sim_fields_sent.setText(text)

    def refresh_sim_key(self) -> None:
        self._tasks.run(self._service.sim_key_status, self._show_sim_key_status)

    def _show_sim_key_status(self, info: SecretInfo) -> None:
        labels = {
            SecretStatus.ENVIRONMENT: tr("From environment"),
            SecretStatus.KEYCHAIN: tr("Saved in keychain"),
            SecretStatus.NOT_SET: tr("Not set"),
        }
        self.sim_key_status.setText(labels[info.source])
        set_tone(self.sim_key_status, "" if info.source is SecretStatus.NOT_SET else "success")
        self.sim_key_input.setEnabled(info.keychain_available)
        self.save_sim_key_button.setEnabled(info.keychain_available)
        self.clear_sim_key_button.setEnabled(info.keychain_available and info.keychain_has_key)
        tip = info.keychain_detail or ""
        self.sim_key_input.setToolTip(tip)
        self.save_sim_key_button.setToolTip(tip)
        self.sim_keychain_note.setText(tip)
        self.sim_keychain_note.setVisible(not info.keychain_available)

    def save_sim_key(self) -> None:
        key = self.sim_key_input.text()
        self.sim_key_input.clear()
        if not key.strip():
            self._tasks.error.emit(tr("Enter a non-empty Sim API key."))
            return
        self._tasks.run(lambda: self._service.set_sim_key(key), self._show_sim_key_status)

    def clear_sim_key(self) -> None:
        self._tasks.run(self._service.clear_sim_key, self._show_sim_key_status)

    def test_sim_connection(self) -> None:
        self.test_sim_button.setEnabled(False)
        self.sim_test_result.setText(tr("Testing..."))
        set_tone(self.sim_test_result, "")

        def done(result: ConnectionResult) -> None:
            self.test_sim_button.setEnabled(True)
            self.sim_test_result.setText(result.message)
            set_tone(self.sim_test_result, "success" if result.ok else "danger")

        def failed(exc: Exception) -> None:
            self.test_sim_button.setEnabled(True)
            self.sim_test_result.setText(str(exc))
            set_tone(self.sim_test_result, "danger")

        self._tasks.run(self._service.test_sim_connection, done, failed)

    def refresh_outbox(self) -> None:
        self._tasks.run(self._service.list_outbox, self._show_outbox)

    def _show_outbox(self, entries: list[OutboxEntry]) -> None:
        selected = self.sim_outbox.currentItem()
        selected_id = selected.data(Qt.ItemDataRole.UserRole) if selected else None
        self.sim_outbox.clear()
        for entry in entries:
            inputs = entry.payload.get("input")
            label = entry.run_id
            if isinstance(inputs, dict):
                title = inputs.get("title")
                if isinstance(title, str) and title.strip():
                    label = title
            parts = [label, entry.state.value, tr("attempts: {}").format(entry.attempts)]
            if entry.http_status is not None:
                parts.append(f"HTTP {entry.http_status}")
            if entry.last_error:
                parts.append(entry.last_error)
            item = QListWidgetItem("  |  ".join(parts))
            item.setData(Qt.ItemDataRole.UserRole, entry.id)
            item.setData(Qt.ItemDataRole.UserRole + 1, entry.state.value)
            self.sim_outbox.addItem(item)
            if entry.id == selected_id:
                self.sim_outbox.setCurrentItem(item)
        self._update_resend_button()

    def _update_resend_button(self) -> None:
        item = self.sim_outbox.currentItem()
        state = item.data(Qt.ItemDataRole.UserRole + 1) if item is not None else None
        self.resend_sim_button.setEnabled(state == OutboxState.UNCERTAIN.value)

    def resend_selected(self) -> None:
        item = self.sim_outbox.currentItem()
        if item is None:
            return
        entry_id = str(item.data(Qt.ItemDataRole.UserRole))
        question = tr(
            "This delivery is uncertain and may already have started in Sim. "
            "Send it again anyway? It may run twice."
        )
        if not self.confirm(self, tr("Send again"), question):
            return
        self._tasks.run(
            lambda: self._service.resend_outbox(entry_id, confirmed=True),
            lambda _: self.refresh_outbox(),
        )

    def show_health(self) -> None:
        if update := self.rows["yt-dlp"].update_button:
            update.setEnabled(not self._health.updating)
        if self._health.health is not None:
            for name, row in self.rows.items():
                row.show_health(self._health.health.program(name))

    def _change(self, show: Callable[[], None], **changes: object) -> None:
        """The engine checks and saves, on top of what is on disk now. show() then refreshes
        only what was changed, so that fields the user has not saved yet keep what they hold."""

        def done(_: object) -> None:
            show()
            self.saved.emit()

        self._tasks.run(lambda: self._service.change_settings(**changes), done)

    def save(self) -> None:
        self._change(
            self.load,
            default_format=self.format.currentData(),
            default_container=self.container.currentData(),
            loudness_preset=self.loudness.currentData(),
            max_concurrent=self.concurrent.value(),
            disk_reserve_gb=self.reserve.value(),
            sim={
                "enabled": self.sim_enabled.isChecked(),
                "workflow_id": self.sim_workflow_id.text().strip(),
                "input_map": self._sim_input_map(),
            },
        )

    def choose_library(self) -> None:
        start = str(self._service.settings.library_dir)
        if chosen := QFileDialog.getExistingDirectory(self, tr("Library folder"), start):
            self._change(self._show_library, library_dir=Path(chosen))

    def choose_program(self, name: BinaryName) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, tr("Choose {}").format(name))
        if chosen:
            paths = {**self._service.settings.binary_paths, name: Path(chosen)}
            self._change(self.show_health, binary_paths=paths)

    def how_to(self, name: str) -> None:
        QMessageBox.information(self, tr("How to install"), present.install_help(name))

    def update_ytdlp(self) -> None:
        self._health.update_ytdlp()

    def add_channel(self) -> None:
        text, ok = QInputDialog.getText(self, tr("Add channel"), tr("Channel ID (starts with UC)"))
        channel = text.strip()
        question = tr("Do you control the channel {}?").format(channel)
        if ok and channel and self.confirm(self, tr("Add channel"), question):
            def done(_: object) -> None:
                self._show_channels()

            self._tasks.run(lambda: self._service.add_own_channel(channel), done)

    def remove_channel(self) -> None:
        item = self.channels.currentItem()
        if item is not None:
            kept = [c for c in self._service.settings.own_channel_ids if c != item.text()]
            self._change(self._show_channels, own_channel_ids=tuple(kept))
