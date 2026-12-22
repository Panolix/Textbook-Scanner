"""One shared, verified asset collection for all PyInstaller distributions."""

import hashlib
import importlib.metadata
import importlib.util
import json
import shutil
import sys
import tomllib
from pathlib import Path

from PyInstaller.config import CONF
from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

_NOTICE_FIELDS = (
    "Name",
    "Version",
    "Summary",
    "Home-page",
    "Project-URL",
    "Author",
    "Author-email",
    "License",
    "License-Expression",
    "License-File",
    "Classifier",
)


def _safe_name(value: str) -> str:
    return "".join(c if (c.isalnum() or c in "._-") else "_" for c in value) or "unknown"


def _looks_like_license(parts: tuple[str, ...]) -> bool:
    if not parts:
        return False
    lower = tuple(part.lower() for part in parts)
    name = lower[-1]
    if any(part in ("licenses", "license", "licences", "licences") for part in lower[:-1]):
        return True
    return name.startswith(("license", "copying", "notice", "authors", "copyright", "patents"))


def collect_python_license_notices(out_dir: Path) -> tuple[int, int]:
    """Write per-distribution license metadata and files from the build venv.

    The collected tree is added to the PyInstaller datas as docs/licenses/python
    so every frozen release carries the third-party notices for its Python stack.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[str] = []
    copied = 0
    distributions = sorted(
        importlib.metadata.distributions(),
        key=lambda dist: (dist.metadata.get("Name") or "").lower(),
    )
    for dist in distributions:
        md = dist.metadata
        name = md.get("Name") or "unknown"
        version = md.get("Version") or "0"
        rows.append(f"{name}=={version}")
        target = out_dir / f"{_safe_name(name)}-{_safe_name(version)}"
        target.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        for field in _NOTICE_FIELDS:
            for value in md.get_all(field) or []:
                lines.append(f"{field}: {value}")
        (target / "METADATA.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        for rel in dist.files or []:
            parts = tuple(rel.parts)
            if not _looks_like_license(parts):
                continue
            try:
                source = Path(dist.locate_file(rel))
            except Exception:
                continue
            if not source.is_file():
                continue
            destination = target / "files" / Path(*parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copyfile(source, destination)
                copied += 1
            except OSError:
                continue
    (out_dir / "python-stack-lock.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return len(distributions), copied


def collect_qt_license_files(out_dir: Path) -> int:
    """Copy Qt/PySide6 licence files (if the wheel ships any) for Linux bundles."""
    spec = importlib.util.find_spec("PySide6")
    if spec is None or not spec.submodule_search_locations:
        return 0
    copied = 0
    out_dir.mkdir(parents=True, exist_ok=True)
    for package_dir in [Path(location) for location in spec.submodule_search_locations]:
        for path in package_dir.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(package_dir)
            if not _looks_like_license(tuple(relative.parts)):
                continue
            destination = out_dir / "files" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copyfile(path, destination)
                copied += 1
            except OSError:
                continue
    return copied


def bundle_inputs(root: Path):
    src = root / "src/textbook_scanner"
    models = json.loads((src / "models.json").read_text(encoding="utf-8"))
    datas = [
        (str(src / "templates"), "textbook_scanner/templates"),
        (str(src / "static"), "textbook_scanner/static"),
        (str(src / "models.json"), "textbook_scanner"),
    ]
    for icon_name in (
        "TextbookScanner.ico",
        "TextbookScanner.icns",
        "TextbookScanner.png",
    ):
        icon_path = root / "assets" / icon_name
        if icon_path.is_file():
            datas.append((str(icon_path), "assets"))
    for name in (
        "LICENSE",
        "NOTICE",
        "COMMERCIAL.md",
        "CLA.md",
        "THIRD_PARTY_LICENSES.md",
    ):
        datas.append((str(root / name), "docs"))
    datas.append((str(root / "packaging/THIRD-PARTY-NOTICES.txt"), "docs"))
    datas.append((str(root / "packaging/licenses"), "docs/licenses"))
    datas.append((str(root / "packaging/qt-linux-notice.txt"), "docs"))
    datas.append((str(src / "static/fonts/LICENSE.txt"), "docs/fonts"))
    missing_models = [
        f"{model['folder']}/{model['name']}"
        for model in models["files"]
        if not (root / "data" / model["folder"] / model["name"]).is_file()
    ]
    if missing_models:
        raise RuntimeError(
            "Refusing to build without pinned models: "
            + ", ".join(missing_models)
            + ". Run: uv run --locked python scripts/models.py --download"
        )
    for model in models["files"]:
        path = root / "data" / model["folder"] / model["name"]
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != model["sha256"]:
            raise RuntimeError(
                f"Refusing to bundle a damaged/unpinned model: {model['name']}"
            )
        dest = (
            "models" if model["folder"] == "fuji_tether" else "data/" + model["folder"]
        )
        datas.append((str(path), dest))
    for name in ("configs", "tessconfigs", "pdf.ttf"):
        path = root / "data/tessdata" / name
        if not path.exists():
            # Release CI checkouts only download the traineddata files into
            # data/tessdata; the shared Tesseract configs/pdf.ttf are tracked
            # under packaging/tessdata so every frozen build has them.
            path = root / "packaging/tessdata" / name
        if not path.exists():
            raise RuntimeError(f"Missing pinned Tesseract asset: {name}")
        datas.append(
            (str(path), "data/tessdata" + ("/" + name if path.is_dir() else ""))
        )
    metadata = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    release = {
        "version": metadata["project"]["version"],
        "python": sys.version.split()[0],
        "dependencies": {
            package.metadata["Name"]: package.version
            for package in importlib.metadata.distributions()
        },
        "models": models,
    }
    release_path = Path(CONF["workpath"]) / "release.json"
    release_path.parent.mkdir(parents=True, exist_ok=True)
    release_path.write_text(json.dumps(release, indent=2), encoding="utf-8")
    datas.append((str(release_path), "textbook_scanner"))
    datas += copy_metadata("textbook-scanner")
    binaries, hidden = [], collect_submodules("textbook_scanner")
    packages = [
        "ocrmypdf",
        "rapidocr",
        "onnxruntime",
        "pypdfium2",
        "pikepdf",
        "webview",
        "uvicorn",
        # Runtime dependencies that PyInstaller may miss because Starlette /
        # OCRmyPDF / plugin loaders import them lazily or dynamically.
        "python_multipart",
        "multipart",
        "pdfminer",
        "fpdf",
        "fontTools",
        "pydantic",
        "pydantic_core",
        "fastapi",
        "starlette",
        "jinja2",
        "markupsafe",
        "anyio",
        "cv2_enumerate_cameras",
    ]
    # pythonnet/clr_loader only exist on Windows (pywebview's EdgeChromium/WinForms backend).
    if sys.platform == "win32":
        packages += ["pythonnet", "clr_loader"]
    for package in packages:
        package_data, package_bins, package_hidden = collect_all(package)
        datas += package_data
        binaries += package_bins
        hidden += package_hidden
    hidden += [
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan.on",
    ]
    if sys.platform == "win32":
        hidden += [
            "webview.platforms.edgechromium",
            "webview.platforms.winforms",
            "clr",
            "clr_loader",
            "pythonnet",
        ]
    elif sys.platform == "darwin":
        hidden += ["webview.platforms.cocoa"]
    else:
        hidden += ["webview.platforms.gtk", "webview.platforms.qt"]
        # Linux native window: bundle Qt WebEngine (PySide6, LGPLv3) when the
        # linux-native extra is installed. PyInstaller's PySide6 hooks collect
        # QtWebEngineProcess, resources, locales and translations.
        if importlib.util.find_spec("PySide6") is not None and (
            importlib.util.find_spec("qtpy") is not None
        ):
            hidden += [
                "qtpy",
                "PySide6.QtCore",
                "PySide6.QtGui",
                "PySide6.QtWidgets",
                "PySide6.QtNetwork",
                "PySide6.QtWebChannel",
                "PySide6.QtWebEngineCore",
                "PySide6.QtWebEngineWidgets",
            ]
            qt_license_dir = Path(CONF["workpath"]) / "qt-licenses"
            if collect_qt_license_files(qt_license_dir) > 0:
                datas.append((str(qt_license_dir), "docs/licenses/qt"))
    if importlib.util.find_spec("fuji_tether") is not None:
        # Collect the whole runtime package: submodules, package metadata and
        # data assets (e.g. dashboard.html) so the frozen bundle matches the
        # bundled wheel.
        fuji_datas, fuji_bins, fuji_hidden = collect_all("fuji_tether")
        datas += fuji_datas
        binaries += fuji_bins
        hidden += fuji_hidden
        if importlib.util.find_spec("cv2_enumerate_cameras") is not None:
            cam_datas, cam_bins, cam_hidden = collect_all("cv2_enumerate_cameras")
            datas += cam_datas
            binaries += cam_bins
            hidden += cam_hidden
    py_license_dir = Path(CONF["workpath"]) / "python-licenses"
    collect_python_license_notices(py_license_dir)
    datas.append((str(py_license_dir), "docs/licenses/python"))
    return datas, binaries, hidden
