# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for TubeVault: CLI (tubevault) and windowless GUI (tubevault-gui)."""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent

# Only Windows takes an .ico. macOS wants .icns, and Linux has no icon in the file at all.
ICON = (
    str(ROOT / "src" / "tubevault" / "gui" / "icons" / "app.ico") if sys.platform == "win32" else None
)

datas = [
    *collect_data_files("tubevault.infra", includes=["migrations/*.sql"]),
    *collect_data_files("tubevault.gui", includes=["icons/*.png", "icons/*.ico"]),
    *copy_metadata("keyring"),
]

hiddenimports = [
    *collect_submodules("keyring.backends"),
    "tubevault.gui.app",
]

excludes = [
    "PySide6.Qt3DCore",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
]

a = Analysis(
    [str(ROOT / "packaging" / "entrypoint.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

gui_a = Analysis(
    [str(ROOT / "packaging" / "gui_entrypoint.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

MERGE((a, "tubevault", "tubevault"), (gui_a, "tubevault-gui", "tubevault-gui"))

pyz = PYZ(a.pure)
gui_pyz = PYZ(gui_a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="tubevault",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=ICON,
)

gui_exe = EXE(
    gui_pyz,
    gui_a.scripts,
    [],
    exclude_binaries=True,
    name="tubevault-gui",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=ICON,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    gui_exe,
    gui_a.binaries,
    gui_a.datas,
    strip=False,
    upx=False,
    name="tubevault",
)
