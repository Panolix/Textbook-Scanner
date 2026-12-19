"""Application paths and tool discovery."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from functools import lru_cache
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


def _platform_user_data_dir(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Per-user application data folder for Windows, macOS and Linux."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    home = home or Path.home()
    if platform == "win32":
        base = Path(env.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        return base / "Textbook Scanner"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Textbook Scanner"
    base = Path(env.get("XDG_DATA_HOME") or (home / ".local" / "share"))
    return base / "textbook-scanner"


def _frozen_app_root() -> Path:
    # A signed macOS .app bundle is read-only; user data never lives inside it.
    if sys.platform == "darwin":
        return _platform_user_data_dir()
    exe_dir = Path(sys.executable).resolve().parent
    if _is_writable_dir(exe_dir):
        return exe_dir
    # Windows: %LOCALAPPDATA%\Textbook Scanner
    # Linux (e.g. read-only AppImage/package): $XDG_DATA_HOME/textbook-scanner
    return _platform_user_data_dir()


def _source_checkout_root() -> Path | None:
    """Repo root for an editable/source checkout, not a site-packages install."""
    candidate = Path(__file__).resolve().parents[2]
    pyproject = candidate / "pyproject.toml"
    try:
        if pyproject.is_file() and 'name = "textbook-scanner"' in pyproject.read_text(
            encoding="utf-8"
        ):
            return candidate
    except OSError:
        pass
    return None


if getattr(sys, "frozen", False):
    # PyInstaller: keep user data/projects next to the executable when writable
    # (portable Windows/Linux builds), otherwise use the platform user-data folder.
    APP_ROOT = Path(os.environ.get("TEXTBOOK_SCANNER_HOME") or _frozen_app_root())
else:
    APP_ROOT = Path(
        os.environ.get("TEXTBOOK_SCANNER_HOME")
        or _source_checkout_root()
        or _platform_user_data_dir()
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
    if (
        not getattr(sys, "frozen", False)
        and (_SOURCE_DATA_DIR / "uvdoc" / "UVDoc_grid.onnx").is_file()
    ):
        return _SOURCE_DATA_DIR
    return DATA_DIR


def _bundled_fuji_tether_dir(meipass: Path | None, model_root: Path) -> Path:
    """Resolve the pinned fuji-tether model folder.

    Frozen builds embed the three fuji-tether models under ``_MEIPASS/models``
    (see ``scripts/bundle_inputs.py`` and fuji-tether's own ``_MEIPASS/models``
    resolver); source checkouts and downloads keep them under
    ``MODEL_ROOT/fuji_tether``.
    """
    if meipass is not None and (meipass / "models").is_dir():
        return meipass / "models"
    return model_root / "fuji_tether"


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
SYNTHETICDOC_DIR = (
    BUNDLED_DATA_DIR / "syntheticdoc"
    if BUNDLED_DATA_DIR is not None and (BUNDLED_DATA_DIR / "syntheticdoc").is_dir()
    else MODEL_ROOT / "syntheticdoc"
)
FUJI_TETHER_DIR = _bundled_fuji_tether_dir(_MEIPASS, MODEL_ROOT)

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

if sys.platform == "win32":
    TESSERACT_CANDIDATES = [
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
    ]
elif sys.platform == "darwin":
    # GUI-launched apps do not inherit the shell PATH; check Homebrew/MacPorts.
    TESSERACT_CANDIDATES = [
        Path("/opt/homebrew/bin/tesseract"),
        Path("/usr/local/bin/tesseract"),
        Path("/opt/local/bin/tesseract"),
    ]
else:
    TESSERACT_CANDIDATES = [
        Path("/usr/bin/tesseract"),
        Path("/usr/local/bin/tesseract"),
        Path("/snap/bin/tesseract"),
    ]


def ensure_dirs() -> None:
    for path in (
        DATA_DIR,
        PROJECTS_DIR,
        TESSDATA_DIR,
        RAPIDOCR_DIR,
        UVDOC_DIR,
        LAYOUT_DIR,
        SYNTHETICDOC_DIR,
        FUJI_TETHER_DIR,
        LOG_DIR,
    ):
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            # Read-only bundled model folders inside _MEIPASS must not abort
            # startup; missing models are reported by doctor/OCR fallback.
            if _MEIPASS is not None and (path == _MEIPASS or _MEIPASS in path.parents):
                continue
            raise


def find_tesseract() -> Path | None:
    found = shutil.which("tesseract")
    if found:
        return Path(found)
    for candidate in TESSERACT_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def tesseract_system_tessdata_dirs() -> list[Path]:
    """Existing tessdata folders shipped with system Tesseract installs."""
    dirs: list[Path] = []
    env_prefix = os.environ.get("TESSDATA_PREFIX")
    if env_prefix:
        dirs.append(Path(env_prefix))
    tesseract = find_tesseract()
    if tesseract is not None:
        dirs.append(tesseract.parent / "tessdata")
        # Homebrew and /usr/local installs keep shared data under share/tessdata.
        dirs.append(tesseract.parent.parent / "share" / "tessdata")
        dirs.append(tesseract.parent.parent / "share" / "tesseract-ocr" / "tessdata")
    if sys.platform == "darwin":
        dirs.extend(
            [
                Path("/opt/homebrew/share/tessdata"),
                Path("/usr/local/share/tessdata"),
                Path("/opt/local/share/tessdata"),
            ]
        )
    elif sys.platform != "win32":
        dirs.extend(
            [
                Path("/usr/share/tesseract-ocr/5/tessdata"),
                Path("/usr/share/tesseract-ocr/4.00/tessdata"),
                Path("/usr/share/tessdata"),
                Path("/usr/local/share/tessdata"),
            ]
        )
    seen: set[Path] = set()
    unique: list[Path] = []
    for directory in dirs:
        if directory not in seen and directory.is_dir():
            seen.add(directory)
            unique.append(directory)
    return unique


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
        lines = (out.stdout or out.stderr).splitlines()
        return lines[0].strip() or None if lines else None
    except Exception:
        return None


@lru_cache(maxsize=8)
def _tesseract_languages_cached(
    tesseract: str, _tessdata_dir: str, _tessdata_stamp: int
) -> tuple[str, ...]:
    # The directory and timestamp arguments are intentional lru_cache key
    # components: changing TESSDATA_DIR or its contents invalidates results.
    env = tesseract_env()
    try:
        out = subprocess.run(
            [tesseract, "--list-langs"],
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        if out.returncode != 0:
            return ()
        text = out.stdout or ""
        if not text.strip():
            text = out.stderr or ""
        return tuple(
            line.strip()
            for line in text.splitlines()
            if line.strip() and "List of available" not in line
        )
    except Exception:
        return ()


def tesseract_languages() -> list[str]:
    tesseract = find_tesseract()
    if not tesseract:
        return []
    try:
        stamp = TESSDATA_DIR.stat().st_mtime_ns
    except OSError:
        stamp = 0
    return list(_tesseract_languages_cached(str(tesseract), str(TESSDATA_DIR), stamp))


def tesseract_env() -> dict[str, str]:
    env = os.environ.copy()
    tesseract = find_tesseract()
    if tesseract:
        env["PATH"] = str(tesseract.parent) + os.pathsep + env.get("PATH", "")
    env["TESSDATA_PREFIX"] = str(TESSDATA_DIR)
    return env


def ensure_tessdata() -> None:
    """Keep a known-good local tessdata folder independent of Tesseract updates.

    Copies missing language data, pdf.ttf, and the configs/tessconfigs folders
    (needed e.g. for Tesseract's hocr output) from discovered system tessdata
    directories into the app-local TESSDATA_DIR without overwriting pinned files.
    """
    if BUNDLED_DATA_DIR is not None and TESSDATA_DIR == BUNDLED_DATA_DIR / "tessdata":
        # Frozen one-file/one-folder builds bundle a complete tessdata folder
        # inside _MEIPASS; copying into it is either lost on exit or fails on
        # read-only bundles (signed macOS .app), so treat it as self-contained.
        return
    TESSDATA_DIR.mkdir(parents=True, exist_ok=True)
    source_dirs = tesseract_system_tessdata_dirs()
    for name in ("deu.traineddata", "eng.traineddata", "osd.traineddata", "pdf.ttf"):
        destination = TESSDATA_DIR / name
        if destination.exists():
            continue
        for source_dir in source_dirs:
            source = source_dir / name
            if source.exists():
                shutil.copy2(source, destination)
                break
    for name in ("configs", "tessconfigs"):
        destination = TESSDATA_DIR / name
        if destination.exists():
            continue
        for source_dir in source_dirs:
            source = source_dir / name
            if source.exists():
                shutil.copytree(source, destination)
                break


def has_tesseract_german() -> bool:
    if (TESSDATA_DIR / "deu.traineddata").exists():
        return True
    return any(
        (directory / "deu.traineddata").exists()
        for directory in tesseract_system_tessdata_dirs()
    )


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
