# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

project_root = Path.cwd()
python_home = Path(__import__("sys").executable).resolve().parent
conda_bin = python_home / "Library" / "bin"

datas = [
    (str(project_root / "config.yaml"), "."),
    (str(project_root / "README.md"), "."),
    (str(project_root / "USER_GUIDE.md"), "."),
]

binaries = []
for dll_name in [
    "ffi.dll",
    "libbz2.dll",
    "libcrypto-3-x64.dll",
    "libexpat.dll",
    "liblzma.dll",
    "libssl-3-x64.dll",
    "sqlite3.dll",
    "tcl86t.dll",
    "tk86t.dll",
]:
    dll_path = conda_bin / dll_name
    if dll_path.exists():
        binaries.append((str(dll_path), "."))

a = Analysis(
    ["launch.py"],
    pathex=[str(project_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=["openpyxl", "tkinter", "PySide6", "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="classflow_agent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="classflow_agent",
)
