# -*- mode: python ; coding: utf-8 -*-
"""Linux one-folder distribution (build on Linux with PyInstaller)."""

from pathlib import Path
import runpy

ROOT = Path(SPECPATH)
SRC = ROOT / "src"

datas, binaries, hiddenimports = runpy.run_path(
    str(ROOT / "scripts/bundle_inputs.py")
)["bundle_inputs"](ROOT)

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    module_collection_mode={"fpdf": "pyz+py", "img2pdf": "pyz+py"},
    runtime_hooks=[],
    excludes=["matplotlib", "pandas", "scipy", "pytest", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="textbook-scanner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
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
    upx=False,
    upx_exclude=[],
    name="TextbookScanner",
)
