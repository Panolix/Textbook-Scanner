# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH)
SRC = ROOT / "src"

datas = [
    (str(SRC / "textbook_scanner" / "templates"), "textbook_scanner/templates"),
    (str(SRC / "textbook_scanner" / "static"), "textbook_scanner/static"),
    (str(ROOT / "assets" / "TextbookScanner.ico"), "assets"),
    # OCR/dewarp models embedded in the single exe.
    (str(ROOT / "data" / "tessdata"), "data/tessdata"),
    (str(ROOT / "data" / "rapidocr"), "data/rapidocr"),
    (str(ROOT / "data" / "uvdoc"), "data/uvdoc"),
]
binaries = []
hiddenimports = []

for package in (
    "ocrmypdf",
    "rapidocr",
    "onnxruntime",
    "pypdfium2",
    "pikepdf",
    "webview",
    "pythonnet",
    "clr_loader",
    "uvicorn",
):
    try:
        package_datas, package_binaries, package_hidden = collect_all(package)
        datas += package_datas
        binaries += package_binaries
        hiddenimports += package_hidden
    except Exception:
        pass

hiddenimports += collect_submodules("ocrmypdf")
hiddenimports += [
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr",
    "clr_loader",
    "pythonnet",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "ocrmypdf.builtin_plugins.rapidocr_ocr",
    "ocrmypdf.builtin_plugins.ghostscript",
    "ocrmypdf.builtin_plugins.tesseract_ocr",
]

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "pandas", "scipy", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Textbook Scanner",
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
    icon=str(ROOT / "assets" / "TextbookScanner.ico"),
)
