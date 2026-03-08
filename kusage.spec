# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for KUsage — single-file executable."""

from pathlib import Path

SRC = Path("src/kusage")

a = Analysis(
    [str(SRC / "__main__.py")],
    pathex=["src"],
    datas=[
        (str(SRC / "resources"), "kusage/resources"),
    ],
    hiddenimports=[
        "kusage",
        "kusage.app",
        "kusage.config",
        "kusage.dashboard",
        "kusage.history",
        "kusage.models",
        "kusage.parser",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "unittest",
        "test",
        "xmlrpc",
        "pydoc",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="kusage",
    debug=False,
    strip=True,
    upx=True,
    console=False,
    icon=str(SRC / "resources" / "icon.png"),
)
