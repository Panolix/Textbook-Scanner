"""Application paths and tool discovery."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

def _is_writable_dir(path: Path) -> bool:
    probe_dir = path / "data" if (path / "data").is_dir() else path
    try:
        probe_dir.mkdir(parents=True, exist_ok=True)
        probe = probe_dir / f".write-check-{os.getpid()}"
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _frozen_app_root() -> Path:
    exe_dir = Path(sys.executable).resolve().parent
    if _is_writable_dir(exe_dir):
        return exe_dir
    local_app_data = Path(
        os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
    )
    return local_app_data / "Textbook Scanner"


if getattr(sys, "frozen", False):
    # PyInstaller: keep user data/projects next to the .exe when writable,
    # falling back to %LOCALAPPDATA%\Textbook Scanner if installed in Program Files.
    APP_ROOT = Path(
        os.environ.get("TEXTBOOK_SCANNER_HOME") or _frozen_app_root()
    )
else:
    APP_ROOT = Path(
        os.environ.get("TEXTBOOK_SCANNER_HOME", Path(__file__).resolve().parents[2])
    )

DATA_DIR = APP_ROOT / "data"
PROJECTS_DIR = APP_ROOT / "projects"
DB_PATH = DATA_DIR / "app.db"
LOG_DIR = DATA_DIR / "logs"

# One-file builds embed the OCR models under _MEIPASS/data. A one-folder build
# keeps them next to the exe instead.
_MEIPASS = Path(getattr(sys, "_MEIPASS", "")) if getattr(sys, "frozen", False) else None
BUNDLED_DATA_DIR = (
    _MEIPASS / "data" if _MEIPASS is not None and (_MEIPASS / "data").is_dir() else None
)
_SOURCE_DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def _default_model_root() -> Path:
    if (DATA_DIR / "uvdoc" / "UVDoc_grid.onnx").is_file():
        return DATA_DIR
    if not getattr(sys, "frozen", False) and (
        _SOURCE_DATA_DIR / "uvdoc" / "UVDoc_grid.onnx"
    ).is_file():
        return _SOURCE_DATA_DIR
    return DATA_DIR


MODEL_ROOT = Path(os.environ.get("TEXTBOOK_SCANNER_MODELS") or _default_model_root())
TESSDATA_DIR = (
    BUNDLED_DATA_DIR / "tessdata"
    if BUNDLED_DATA_DIR is not None and (BUNDLED_DATA_DIR / "tessdata").is_dir()
    else MODEL_ROOT / "tessdata"
)
RAPIDOCR_DIR = (
    BUNDLED_DATA_DIR / "rapidocr"
    if BUNDLED_DATA_DIR is not None and (BUNDLED_DATA_DIR / "rapidocr").is_dir()
    else MODEL_ROOT / "rapidocr"
)
UVDOC_DIR = (
    BUNDLED_DATA_DIR / "uvdoc"
    if BUNDLED_DATA_DIR is not None and (BUNDLED_DATA_DIR / "uvdoc").is_dir()
    else MODEL_ROOT / "uvdoc"
)
LAYOUT_DIR = (
    BUNDLED_DATA_DIR / "layout"
    if BUNDLED_DATA_DIR is not None and (BUNDLED_DATA_DIR / "layout").is_dir()
    else MODEL_ROOT / "layout"
)

PACKAGE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = PACKAGE_DIR / "templates"
STATIC_DIR = PACKAGE_DIR / "static"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}
RAW_EXTS = {".raf", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf", ".rw2"}

# Long-edge page sizes in millimetres. A4 portrait: 210 x 297; landscape uses
# the same long edge (297 mm). A3: 297 x 420.
PAGE_SIZES = {
    "a5": (148.0, 210.0),
    "a4": (210.0, 297.0),
    "a3": (297.0, 420.0),
}

TESSERACT_CANDIDATES = [
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
]


def ensure_dirs() -> None:
    for path in (DATA_DIR, PROJECTS_DIR, TESSDATA_DIR, RAPIDOCR_DIR, LOG_DIR):
        path.mkdir(parents=True, exist_ok=True)


def find_tesseract() -> Path | None:
    found = shutil.which("tesseract")
    if found:
        return Path(found)
    for candidate in TESSERACT_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def tesseract_version() -> str | None:
    tesseract = find_tesseract()
    if not tesseract:
        return None
    try:
        out = subprocess.run(
            [str(tesseract), "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return (out.stdout or out.stderr).splitlines()[0].strip() or None
    except Exception:
        return None


def tesseract_languages() -> list[str]:
    tesseract = find_tesseract()
    if not tesseract:
        return []
    env = tesseract_env()
    try:
        out = subprocess.run(
            [str(tesseract), "--list-langs"],
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        text = (out.stdout or "") + (out.stderr or "")
        return [
            line.strip()
            for line in text.splitlines()
            if line.strip() and "List of available" not in line
        ]
    except Exception:
        return []


def tesseract_env() -> dict[str, str]:
    env = os.environ.copy()
    tesseract = find_tesseract()
    if tesseract:
        env["PATH"] = str(tesseract.parent) + os.pathsep + env.get("PATH", "")
    env["TESSDATA_PREFIX"] = str(TESSDATA_DIR)
    return env


def has_tesseract_german() -> bool:
    if (TESSDATA_DIR / "deu.traineddata").exists():
        return True
    tesseract = find_tesseract()
    if tesseract:
        default = tesseract.parent / "tessdata" / "deu.traineddata"
        return default.exists()
    return False


def ocrmypdf_version() -> str | None:
    try:
        import ocrmypdf

        return getattr(ocrmypdf, "__version__", None)
    except Exception:
        return None


def disk_free_gb(path: Path = APP_ROOT) -> float:
    try:
        return round(shutil.disk_usage(path).free / (1024**3), 1)
    except Exception:
        return 0.0


def page_long_edge_mm(
    page_size: str,
    width_mm: float | None = None,
    height_mm: float | None = None,
) -> float:
    """Long edge used to set the output resolution.

    "auto" has no fixed size: 297 mm is only the scale reference, the page
    keeps the proportions measured from the photos. "custom" uses the values
    the user measured on the book.
    """
    if page_size == "custom" and width_mm and height_mm:
        return max(float(width_mm), float(height_mm))
    if page_size == "auto":
        return 297.0
    return max(PAGE_SIZES.get(page_size, PAGE_SIZES["a4"]))
