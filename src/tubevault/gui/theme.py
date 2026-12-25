"""Colour tokens (section 6.6). The style sheet is generated from them and nowhere else."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication

_ICONS: Final = Path(__file__).parent / "icons"

TOKENS: Final = {
    "bg": "#0F1318",
    "surface": "#161B22",
    "surface_raised": "#1E252E",
    "text": "#E6EAF0",
    "text_muted": "#9AA6B5",
    "accent": "#4C9AFF",
    "success": "#3FB97F",
    "warning": "#E0A63A",
    "danger": "#F0716A",
    "on_accent": "#0F1318",
}


def _mix(top: str, base: str, share: float) -> str:
    """`share` of one token laid over another. Derived colours are never a new hue."""
    first, second = QColor(TOKENS[top]), QColor(TOKENS[base])
    parts = (
        round(a * share + b * (1 - share))
        for a, b in zip(first.getRgb()[:3], second.getRgb()[:3], strict=True)
    )
    return "#{:02X}{:02X}{:02X}".format(*parts)


DERIVED: Final = {
    # Fills that carry text. Each is listed in TEXT_ON with the text colours used on it.
    "hover": _mix("text", "surface_raised", 0.05),
    "pressed": _mix("bg", "surface_raised", 0.6),
    "selected": _mix("accent", "surface", 0.22),
    "accent_hover": _mix("text", "accent", 0.22),
    "accent_pressed": _mix("bg", "accent", 0.15),
    "success_soft": _mix("success", "surface", 0.14),
    "warning_soft": _mix("warning", "surface", 0.14),
    "danger_soft": _mix("danger", "surface", 0.14),
    # Lines only, never text: a quiet divider and the outline of a control.
    "line": _mix("text", "surface_raised", 0.08),
    "control": _mix("text_muted", "surface_raised", 0.5),
}

TEXT_ON: Final = {
    "bg": ("text", "text_muted", "accent", "success", "warning", "danger"),
    "surface": ("text", "text_muted", "accent", "success", "warning", "danger"),
    "surface_raised": ("text", "text_muted", "accent", "success", "warning", "danger"),
    "hover": ("text", "text_muted", "accent", "success", "warning", "danger"),
    "pressed": ("text", "text_muted", "accent", "success", "warning", "danger"),
    "selected": ("text", "text_muted"),
    "accent": ("on_accent",),
    "accent_hover": ("on_accent",),
    "accent_pressed": ("on_accent",),
    "success_soft": ("text", "success"),
    "warning_soft": ("text", "warning"),
    "danger_soft": ("text", "danger"),
}
"""Every text colour the style sheet puts on every fill. Each pair must reach 4.5:1."""


def colour(name: str) -> str:
    return TOKENS.get(name) or DERIVED[name]


def contrast(first: str, second: str) -> float:
    """The WCAG contrast ratio of two tokens, from 1 to 21."""

    def luminance(name: str) -> float:
        channels = (
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in QColor(colour(name)).getRgbF()[:3]
        )
        red, green, blue = channels
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


# Sizes are in points and device-independent pixels, so the sheet scales with the display.
# Spacing uses one scale: 4, 8, 12, 16. Radii: 6 for controls, 8 for panels.
# A control's border is 1px and its focus ring 2px; the padding gives the pixel back,
# so nothing moves when focus arrives.
_QSS: Final = """
QWidget {{ color: {text}; font-size: 10pt; }}
QMainWindow, QDialog {{ background: {bg}; }}
QLabel {{ background: transparent; }}
QLabel:disabled, QCheckBox:disabled {{ color: {text_muted}; }}
QToolTip {{
    background: {surface_raised}; color: {text}; border: 1px solid {control};
    padding: 4px 8px; font-size: 9pt; }}

/* Panels */
QFrame#sidebar {{ background: {surface}; border-radius: 8px; padding: 0; min-width: 172px; }}
JobCard, EngineRow {{
    background: {surface}; border: 1px solid {line}; border-radius: 8px; padding: 1px; }}
JobCard:focus {{ border: 2px solid {accent}; padding: 0; }}
QFrame#toast {{
    background: {surface_raised}; border: 1px solid {control}; border-radius: 8px;
    padding: 0 4px; }}
QLabel#queueBanner {{
    background: {warning_soft}; border: 1px solid {warning}; border-radius: 6px;
    padding: 8px 12px; }}

/* Buttons */
QPushButton, QToolButton {{
    background: {surface_raised}; border: 1px solid {line}; border-radius: 6px;
    padding: 5px 10px; min-height: 20px; }}
QPushButton:hover, QToolButton:hover {{ background: {hover}; border-color: {control}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {pressed}; }}
QPushButton:default {{ border-color: {text_muted}; }}
QPushButton:focus, QToolButton:focus {{ border: 2px solid {accent}; padding: 4px 9px; }}
QPushButton:disabled, QToolButton:disabled {{
    background: transparent; color: {text_muted}; border-color: {line}; }}

QPushButton#addButton, QPushButton#termsContinue, QPushButton#batchAdd,
QPushButton#saveSettings {{
    background: {accent}; color: {on_accent}; border-color: {accent}; font-weight: 600; }}
QPushButton#addButton:hover, QPushButton#termsContinue:hover, QPushButton#batchAdd:hover,
QPushButton#saveSettings:hover {{ background: {accent_hover}; border-color: {accent_hover}; }}
QPushButton#addButton:pressed, QPushButton#termsContinue:pressed, QPushButton#batchAdd:pressed,
QPushButton#saveSettings:pressed {{
    background: {accent_pressed}; border-color: {accent_pressed}; }}
QPushButton#addButton:focus, QPushButton#termsContinue:focus, QPushButton#batchAdd:focus,
QPushButton#saveSettings:focus {{ border-color: {text}; }}
QPushButton#addButton:disabled, QPushButton#termsContinue:disabled,
QPushButton#batchAdd:disabled, QPushButton#saveSettings:disabled {{
    background: {surface}; color: {text_muted}; border-color: {line}; font-weight: 400; }}

QPushButton#removeItem, QPushButton#removeChannel, QPushButton#clearSimKey {{
    color: {danger}; }}
QPushButton#removeItem:hover, QPushButton#removeChannel:hover, QPushButton#clearSimKey:hover {{
    background: {danger_soft}; border-color: {danger}; }}
QPushButton#removeItem:disabled, QPushButton#removeChannel:disabled,
QPushButton#clearSimKey:disabled {{ color: {text_muted}; }}

/* Sidebar: selected is a filled row with a bar at its left edge; hover is a faint fill;
   focus is the ring. No weight change, so the column never changes width. */
QFrame#sidebar QPushButton {{
    background: transparent; border: 1px solid transparent; border-left: 3px solid transparent;
    text-align: left; padding: 7px 12px 7px 10px; }}
QFrame#sidebar QPushButton:hover {{ background: {hover}; }}
QFrame#sidebar QPushButton:checked {{ background: {selected}; border-left-color: {accent}; }}
QFrame#sidebar QPushButton:focus {{ border: 2px solid {accent}; padding: 6px 11px; }}

/* Queue card */
JobCard QLabel#thumb {{
    background: {bg}; border-radius: 2px; color: {text_muted}; font-size: 9pt; }}
JobCard QLabel#title {{ font-size: 11pt; font-weight: 600; }}
JobCard QLabel#channel, JobCard QLabel#duration, JobCard QLabel#speed, JobCard QLabel#eta {{
    color: {text_muted}; font-size: 9pt; }}
JobCard QLabel#stage {{ font-size: 9pt; }}
JobCard QToolButton {{ padding: 3px 12px; }}
JobCard QToolButton:focus {{ padding: 2px 11px; }}
JobCard QToolButton#reviewButton, JobCard QToolButton#retryButton,
JobCard QToolButton#retry_nowButton {{ border-color: {accent}; }}
JobCard QToolButton#reviewButton:hover, JobCard QToolButton#retryButton:hover,
JobCard QToolButton#retry_nowButton:hover {{ background: {selected}; }}
QProgressBar {{
    background: {surface_raised}; border: none; border-radius: 3px;
    min-height: 6px; max-height: 6px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}

/* Tags: the words carry the meaning, the colour repeats it */
QLabel#license, QLabel#engineStatus {{
    background: {surface_raised}; color: {text_muted}; border: 1px solid {control};
    border-radius: 10px; padding: 1px 9px; min-height: 16px; max-height: 16px;
    font-size: 9pt; font-weight: 600; }}
QLabel#license[tone="success"], QLabel#engineStatus[tone="success"] {{
    background: {success_soft}; color: {success}; border-color: {success}; }}
QLabel#license[tone="warning"], QLabel#engineStatus[tone="warning"] {{
    background: {warning_soft}; color: {warning}; border-color: {warning}; }}
QLabel#license[tone="danger"], QLabel#engineStatus[tone="danger"] {{
    background: {danger_soft}; color: {danger}; border-color: {danger}; }}

/* Text and choice inputs */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {surface_raised}; border: 1px solid {control}; border-radius: 6px;
    padding: 5px 9px; min-height: 20px;
    selection-background-color: {accent}; selection-color: {on_accent}; }}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: {text_muted}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 2px solid {accent}; padding: 4px 8px; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background: {surface}; color: {text_muted}; border-color: {line}; }}
/* Fusion already reserves room for its own arrow, so the drop-down sits in that room. */
/* Wide enough to stay usable when the log drawer is open at the smallest window size. */
QLineEdit#urlInput {{ min-width: 80px; }}
QComboBox {{ padding-right: 8px; combobox-popup: 0; }}
QComboBox:focus {{ padding-right: 7px; }}
QComboBox::drop-down {{
    subcontrol-origin: border; subcontrol-position: center right; border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url("{icons}/down.png"); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{
    background: {surface_raised}; border: 1px solid {control}; border-radius: 0; padding: 4px;
    selection-background-color: {selected}; selection-color: {text}; }}
QComboBox QAbstractItemView::item {{ min-height: 26px; padding: 0 8px; border-radius: 4px; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 28px; max-height: 20px; }}
QSpinBox:focus, QDoubleSpinBox:focus {{ padding-right: 27px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border; subcontrol-position: top right; border: none;
    width: 28px; height: 15px; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; subcontrol-position: bottom right; border: none;
    width: 28px; height: 15px; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{icons}/up.png"); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{icons}/down.png"); width: 10px; height: 10px; }}

QCheckBox {{ border: 2px solid transparent; border-radius: 6px; padding: 3px 4px; spacing: 6px; }}
QCheckBox:focus {{ border-color: {accent}; }}
QCheckBox::indicator, QAbstractItemView::indicator {{
    width: 16px; height: 16px; border: 1px solid {text_muted}; border-radius: 4px;
    background: {surface_raised}; }}
QCheckBox::indicator:hover, QAbstractItemView::indicator:hover {{ border-color: {text}; }}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {{
    background: {accent}; border-color: {accent}; image: url("{icons}/check.png"); }}
QCheckBox::indicator:disabled {{ border-color: {control}; background: {surface}; }}
QCheckBox::indicator:checked:disabled {{ background: {control}; }}

QSlider {{ border: 2px solid transparent; border-radius: 6px; min-height: 20px; }}
QSlider:focus {{ border-color: {accent}; }}
QSlider::groove:horizontal {{ height: 4px; background: {control}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: {text}; }}
QSlider::handle:horizontal:disabled {{ background: {text_muted}; }}

/* Lists, the table and long text */
QPlainTextEdit, QTextBrowser, QListWidget, QTableView {{
    background: {surface}; border: 1px solid {line}; border-radius: 8px; padding: 4px;
    selection-background-color: {selected}; selection-color: {text}; outline: 0; }}
QPlainTextEdit:focus, QTextBrowser:focus, QListWidget:focus, QTableView:focus {{
    border: 2px solid {accent}; padding: 3px; }}
QPlainTextEdit, QTextBrowser {{
    selection-background-color: {accent}; selection-color: {on_accent}; }}
QTextBrowser {{ padding: 8px 12px; }}
QTextBrowser:focus {{ padding: 7px 11px; }}
QPlainTextEdit#logText {{
    background: {bg}; font-family: "Cascadia Mono", "Consolas", monospace; font-size: 9pt; }}
QListWidget::item {{ padding: 5px 8px; border-radius: 4px; }}
QListWidget::item:hover {{ background: {hover}; }}
QListWidget::item:selected, QTableView::item:selected {{
    background: {selected}; color: {text}; }}
QTableView {{ gridline-color: transparent; }}
QTableView::item {{ padding: 0 6px; border: none; border-bottom: 1px solid {line}; }}
QHeaderView {{ background: {surface}; }}
QHeaderView::section {{
    background: {surface}; color: {text_muted}; font-size: 9pt; font-weight: 600;
    padding: 0 8px; height: 32px; border: none; border-bottom: 1px solid {control}; }}
QTableCornerButton::section {{ background: {surface}; border: none; }}

QTabWidget::pane {{ border: none; border-top: 1px solid {line}; top: -1px; }}
QTabBar::tab {{
    background: transparent; color: {text_muted}; padding: 7px 14px;
    border: 2px solid transparent; border-bottom: 2px solid transparent; }}
QTabBar::tab:hover {{ color: {text}; }}
QTabBar::tab:selected {{ color: {text}; border-bottom-color: {accent}; }}
QTabBar::tab:selected:focus {{ border-color: {accent}; border-radius: 6px; }}

QScrollArea {{ background: transparent; border: 2px solid transparent; border-radius: 8px; }}
QScrollArea:focus {{ border-color: {accent}; }}
/* The player page holds the keys while a video is open; the ring says so */
QWidget#playerPage {{ border: 2px solid transparent; border-radius: 8px; }}
QWidget#playerPage:focus {{ border-color: {accent}; }}
QScrollBar {{ background: transparent; border: none; }}
QScrollBar:vertical {{ width: 12px; }}
QScrollBar:horizontal {{ height: 12px; }}
QScrollBar::handle {{ background: {control}; border-radius: 3px; margin: 3px; }}
QScrollBar::handle:vertical {{ min-height: 32px; }}
QScrollBar::handle:horizontal {{ min-width: 32px; }}
QScrollBar::handle:hover, QScrollBar::handle:pressed {{ background: {text_muted}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QAbstractScrollArea::corner {{ background: transparent; }}
QSplitter::handle {{ background: transparent; image: none; }}
QSplitter::handle:horizontal {{ width: 8px; }}
QSplitter::handle:vertical {{ height: 8px; }}
QSplitter::handle:hover {{ background: {line}; }}

/* Window furniture */
QStatusBar {{ background: {surface}; border-top: 1px solid {line}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QToolButton {{
    background: transparent; border: 1px solid transparent; color: {text_muted};
    font-size: 9pt; padding: 2px 10px; min-height: 18px; }}
QStatusBar QToolButton#statusYtdlp:hover, QStatusBar QToolButton#statusFfmpeg:hover {{
    background: {hover}; }}
QStatusBar QToolButton:focus {{ border: 2px solid {accent}; padding: 1px 9px; }}
QSizeGrip {{ background: transparent; width: 12px; height: 12px; }}
QDockWidget::title {{ background: {surface}; padding: 8px 12px; }}
QDockWidget > QWidget {{ background: {surface}; }}
QDockWidget QPushButton {{ padding: 5px 6px; }}
QDockWidget QPushButton:focus {{ padding: 4px 5px; }}
QMainWindow::separator {{ background: {line}; width: 1px; height: 1px; }}
QMenu {{ background: {surface_raised}; border: 1px solid {control}; padding: 4px; }}
QMenu::item {{ padding: 5px 24px 5px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {selected}; }}
QMenu::item:disabled {{ color: {text_muted}; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 4px 8px; }}
QDialogButtonBox QPushButton {{ min-width: 64px; }}
QDialog#termsDialog > QLabel, QDialog#rightsDialog > QLabel#rightsTitle {{ min-width: 400px; }}

/* Text roles */
QLabel[heading="true"], QLabel#playerTitle, QLabel#rightsTitle {{
    font-size: 12pt; font-weight: 600; }}
QLabel[heading="true"] {{ margin-top: 12px; margin-bottom: 2px; }}
QLabel#stateMessage {{ color: {text_muted}; font-size: 11pt; }}
QLabel[muted="true"], QLabel#engineDetails, QLabel#rightsChannel, QLabel#playlistNote,
QLabel#simNeverSent {{ color: {text_muted}; font-size: 9pt; }}
QLabel#urlReason {{ font-size: 9pt; }}
EngineRow > QLabel {{ font-weight: 600; min-width: 52px; }}
EngineRow > QLabel#engineDetails {{ font-weight: 400; min-width: 0; }}
EngineRow > QLabel#engineStatus {{ min-width: 0; }}
QLabel#toastMessage {{ padding: 0 4px; }}
QPushButton#toastOpen {{ background: transparent; border-color: {accent}; padding: 3px 12px; }}
QPushButton#toastOpen:hover {{ background: {selected}; }}
QPushButton#toastOpen:focus {{ padding: 2px 11px; }}
QLabel#playerProblem {{ color: {warning}; }}
QLabel[tone="success"], QToolButton[tone="success"] {{ color: {success}; }}
QLabel[tone="warning"], QToolButton[tone="warning"] {{ color: {warning}; }}
QLabel[tone="danger"], QToolButton[tone="danger"] {{ color: {danger}; }}
"""


def qss() -> str:
    return _QSS.format(**TOKENS, **DERIVED, icons=_ICONS.as_posix())


def palette() -> QPalette:
    """What Fusion itself draws with, for the few things the style sheet leaves to it."""
    roles = {
        QPalette.ColorRole.Window: "bg",
        QPalette.ColorRole.WindowText: "text",
        QPalette.ColorRole.Base: "surface_raised",
        QPalette.ColorRole.AlternateBase: "surface",
        QPalette.ColorRole.Text: "text",
        QPalette.ColorRole.BrightText: "text",
        QPalette.ColorRole.Button: "surface_raised",
        QPalette.ColorRole.ButtonText: "text",
        QPalette.ColorRole.ToolTipBase: "surface_raised",
        QPalette.ColorRole.ToolTipText: "text",
        QPalette.ColorRole.PlaceholderText: "text_muted",
        QPalette.ColorRole.Highlight: "accent",
        QPalette.ColorRole.HighlightedText: "on_accent",
        QPalette.ColorRole.Link: "accent",
        QPalette.ColorRole.LinkVisited: "accent",
        QPalette.ColorRole.Light: "control",
        QPalette.ColorRole.Midlight: "line",
        QPalette.ColorRole.Mid: "line",
        QPalette.ColorRole.Dark: "bg",
        QPalette.ColorRole.Shadow: "bg",
    }
    result = QPalette()
    for role, name in roles.items():
        result.setColor(role, QColor(colour(name)))
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        result.setColor(QPalette.ColorGroup.Disabled, role, QColor(TOKENS["text_muted"]))
    return result


def app_icon() -> QIcon:
    """The window and taskbar icon: every size in the ICO, or the PNG if that cannot be read."""
    icon = QIcon(str(_ICONS / "app.ico"))
    if not icon.availableSizes():
        icon = QIcon(str(_ICONS / "app.png"))
    return icon


def apply(app: QApplication) -> None:
    """The same look on every system, whatever its own theme is."""
    app.setStyle("Fusion")
    app.setPalette(palette())
    app.setStyleSheet(qss())
