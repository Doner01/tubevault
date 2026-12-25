"""Small widgets shared by the pages."""

from __future__ import annotations

from collections.abc import Callable
from html import escape

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .i18n import tr

Ask = Callable[[QWidget, str, str], bool]


def ask(parent: QWidget, title: str, text: str) -> bool:
    """A yes or no question whose safe answer, no, is the default."""
    buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
    box = QMessageBox(QMessageBox.Icon.Question, title, text, buttons, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setDefaultButton(QMessageBox.StandardButton.No)
    answer = box.exec()
    box.deleteLater()
    return answer == QMessageBox.StandardButton.Yes


def plain_label(text: str = "", name: str = "", *, wrap: bool = False) -> QLabel:
    """Never renders HTML, whatever the text holds."""
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(wrap)
    if name:
        label.setObjectName(name)
    return label


def button(text: str, name: str, on_click: Callable[[], object] | None = None) -> QPushButton:
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setAccessibleName(text)
    widget.setAutoDefault(False)
    if on_click is not None:
        widget.clicked.connect(lambda _=False: on_click())
    return widget


def set_tone(widget: QWidget, tone: str) -> None:
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class ElidedLabel(QLabel):
    def __init__(self, name: str) -> None:
        super().__init__()
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._full = ""

    def set_full_text(self, text: str) -> None:
        self._full = " ".join(text.split())
        # A tooltip would treat markup as markup, so it is escaped.
        self.setToolTip(f"<qt>{escape(self._full)}</qt>")
        self.setAccessibleName(self._full)
        self._elide()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        metrics = self.fontMetrics()
        self.setText(metrics.elidedText(self._full, Qt.TextElideMode.ElideRight, self.width()))


class StateStack(QStackedWidget):
    """A page's content, or what stands in for it while empty, loading or broken."""

    def __init__(self, content: QWidget, empty: str, retry: Callable[[], object]) -> None:
        super().__init__()
        self._content = content
        self._message = plain_label(wrap=True, name="stateMessage")
        self._message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._retry = button(tr("Try again"), "retryLoad", retry)
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.addStretch()
        layout.addWidget(self._message)
        layout.addWidget(self._retry, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addStretch()
        self._holder, self._empty = holder, empty
        self.addWidget(content)
        self.addWidget(holder)

    def show_state(self, *, loading: bool = False, error: str = "", empty: bool = False) -> None:
        if not (loading or error or empty):
            self.setCurrentWidget(self._content)
            return
        self._message.setText(error or (tr("Loading...") if loading else self._empty))
        self._retry.setVisible(bool(error))
        self.setCurrentWidget(self._holder)


class Toast(QFrame):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("toast")
        layout = QHBoxLayout(self)
        self.message = plain_label(name="toastMessage")
        self.open_button = button(tr("Open"), "toastOpen", self._open)
        layout.addWidget(self.message, 1)
        layout.addWidget(self.open_button)
        self._action: Callable[[], object] | None = None
        self._timer = QTimer(self, singleShot=True, interval=6000, timeout=self.hide)
        self.hide()

    def show_message(self, text: str, action: Callable[[], object] | None = None) -> None:
        self.message.setText(text)
        self.message.setAccessibleName(text)
        self._action = action
        self.open_button.setVisible(action is not None)
        self.show()
        self._timer.start()

    def _open(self) -> None:
        if self._action:
            self._action()
