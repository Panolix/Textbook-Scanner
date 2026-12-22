# -*- mode: python ; coding: utf-8 -*-
"""macOS Apple Silicon .app bundle (build on macOS 15+ with PyInstaller)."""

from pathlib import Path
import runpy
import tomllib

ROOT = Path(SPECPATH)
SRC = ROOT / "src"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
    "project"
]["version"]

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
    name="Textbook Scanner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch="arm64",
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
    name="Textbook Scanner",
)
app = BUNDLE(
    coll,
    name="Textbook Scanner.app",
    icon=str(ROOT / "assets" / "TextbookScanner.icns"),
    bundle_identifier="com.panolix.textbookscanner",
    version=VERSION,
    info_plist={
        "CFBundleDisplayName": "Textbook Scanner",
        "CFBundleName": "Textbook Scanner",
        "CFBundleDevelopmentRegion": "en",
        "CFBundleVersion": VERSION,
        "CFBundleShortVersionString": VERSION,
        "LSMinimumSystemVersion": "15.0",
        "NSCameraUsageDescription": "Textbook Scanner uses a connected camera for live page framing and tethered capture.",
        "NSLocalNetworkUsageDescription": "Textbook Scanner uses your local network to discover and connect to Fujifilm cameras over Wi-Fi.",
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "NSPrincipalClass": "NSApplication",
        "NSHumanReadableCopyright": "© 2025-2026 Panagiotis Smponias",
    },
)
