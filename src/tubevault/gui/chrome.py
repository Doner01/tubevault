"""The sidebar and the status bar."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QStatusBar, QToolButton, QVBoxLayout

from tubevault.engine.service import BinaryHealth, DiskLevel, HealthStatus

from . import present
from .common import button, set_tone
from .i18n import tr
from .viewmodels import HealthVM, QueueVM

PAGES = (
    ("navQueue", "Active Queue"),
    ("navArchive", "Completed Archive"),
    ("navVault", "Study Vault"),
    ("navPlayer", "Media Player"),
    ("navSettings", "Settings & Engines"),
)


class Sidebar(QFrame):
    selected = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("sidebar")
        layout = QVBoxLayout(self)
        group = QButtonGroup(self)
        self.buttons = []
        for index, (name, text) in enumerate(PAGES):
            nav = button(tr(text).replace("&", "&&"), name, lambda i=index: self.select(i))
            nav.setAccessibleName(tr(text))
            nav.setCheckable(True)
            group.addButton(nav)
            layout.addWidget(nav)
            self.buttons.append(nav)
        layout.addStretch()
        self.buttons[0].setChecked(True)

    def select(self, index: int) -> None:
        self.buttons[index].setChecked(True)
        self.selected.emit(index)

    def set_badge(self, index: int, count: int = 0, problem: bool = False) -> None:
        text = tr(PAGES[index][1])
        if count:
            text += f" ({count})"
        nav = self.buttons[index]
        # Text as well as a mark, so that colour is not needed to see it.
        shown = text + (" (!)" if problem else "")
        nav.setText(shown.replace("&", "&&"))  # a single & would become a keyboard shortcut
        nav.setAccessibleName(text + (", " + tr("needs attention") if problem else ""))


class StatusBar(QStatusBar):
    engine_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.ytdlp = self._item("statusYtdlp")
        self.ffmpeg = self._item("statusFfmpeg")
        self.disk = self._item("statusDisk")
        self.queue = self._item("statusQueue")
        self.ytdlp.clicked.connect(lambda _=False: self.engine_clicked.emit())
        self.ffmpeg.clicked.connect(lambda _=False: self.engine_clicked.emit())
        for shown in (self.disk, self.queue):
            # Section 6.5 gives only the engine items something to do. These two only tell,
            # so neither Tab nor the mouse treats them as a button.
            shown.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            shown.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def _item(self, name: str) -> QToolButton:
        item = QToolButton()
        item.setObjectName(name)
        self.addPermanentWidget(item)
        return item

    def update_health(self, vm: HealthVM) -> None:
        if vm.health is None:
            self._set(self.ytdlp, tr("yt-dlp: checking"), "")
            self._set(self.ffmpeg, tr("ffmpeg: checking"), "")
        else:
            ytdlp = vm.health.ytdlp
            self._set(self.ytdlp, f"yt-dlp: {self._describe(ytdlp)}", self._tone(ytdlp))
            both = (vm.health.ffmpeg, vm.health.ffprobe)
            worst = next((p for p in both if not p.usable), vm.health.ffmpeg)
            word = tr("ok") if worst.usable else tr(worst.status.value)
            self._set(self.ffmpeg, f"ffmpeg: {word}", self._tone(worst))
        disk = vm.disk
        if disk is None:
            self._set(self.disk, tr("Disk: checking"), "")
        elif disk.free_bytes is None:
            self._set(self.disk, tr("Disk: library folder unreadable"), "danger")
        else:
            text = tr("{} free").format(present.size(disk.free_bytes))
            if disk.level is DiskLevel.BELOW_RESERVE:
                self._set(self.disk, tr("{}, below the reserve").format(text), "danger")
            elif disk.level is DiskLevel.LOW:
                self._set(self.disk, tr("{}, getting low").format(text), "warning")
            else:
                self._set(self.disk, text, "")

    def update_queue(self, vm: QueueVM) -> None:
        running, waiting = vm.counts()
        self._set(self.queue, tr("{} running, {} waiting").format(running, waiting), "")

    @staticmethod
    def _describe(program: BinaryHealth) -> str:
        if program.status is HealthStatus.OK:
            return program.version or tr("ok")
        return f"{program.version or ''} {tr(program.status.value)}".strip()

    @staticmethod
    def _tone(program: BinaryHealth) -> str:
        if program.status is HealthStatus.OK:
            return "success"
        return "warning" if program.usable else "danger"

    @staticmethod
    def _set(item: QToolButton, text: str, tone: str) -> None:
        item.setText(text)
        item.setAccessibleName(text)
        set_tone(item, tone)
