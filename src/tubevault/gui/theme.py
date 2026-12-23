"""Colour tokens (section 6.6). The style sheet is generated from them and nowhere else."""

from __future__ import annotations

from typing import Final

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

_QSS: Final = """
QWidget {{ background: {bg}; color: {text}; }}
QFrame#sidebar, QStatusBar, QDockWidget {{ background: {surface}; }}
JobCard, QFrame#banner, QFrame#toast {{
    background: {surface}; border: 1px solid {surface_raised}; border-radius: 8px; }}
JobCard QLabel, QFrame#banner QLabel, QFrame#toast QLabel {{ background: transparent; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextBrowser, QListWidget,
QTableView {{
    background: {surface_raised}; border: 2px solid {surface_raised}; border-radius: 6px;
    padding: 3px; selection-background-color: {accent}; selection-color: {on_accent}; }}
QHeaderView::section {{ background: {surface}; border: none; padding: 6px; }}
QPushButton, QToolButton {{
    background: {surface_raised}; border: 2px solid {surface_raised}; border-radius: 6px;
    padding: 5px 10px; }}
QPushButton#addButton {{ background: {accent}; color: {on_accent}; border-color: {accent}; }}
QPushButton:disabled, QToolButton:disabled {{
    color: {text_muted}; background: {surface}; border-color: {surface_raised}; }}
QPushButton:checked {{ border-color: {accent}; }}
QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus, QCheckBox:focus,
QTableView:focus, QListWidget:focus, JobCard:focus, QSlider:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QTextBrowser:focus, QPlainTextEdit:focus {{ border: 2px solid {accent}; }}
QProgressBar {{ background: {surface_raised}; border: none; border-radius: 4px; max-height: 8px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 4px; }}
QLabel[muted="true"], QLabel#channel, QLabel#duration {{ color: {text_muted}; }}
QLabel[tone="success"], QToolButton[tone="success"] {{ color: {success}; }}
QLabel[tone="warning"], QToolButton[tone="warning"] {{ color: {warning}; }}
QLabel[tone="danger"], QToolButton[tone="danger"] {{ color: {danger}; }}
"""


def qss() -> str:
    return _QSS.format(**TOKENS)
