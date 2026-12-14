"""One shared, verified asset collection for both PyInstaller distributions."""

import hashlib
import importlib.metadata
import json
import sys
import tomllib
from pathlib import Path

from PyInstaller.config import CONF
from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata


def bundle_inputs(root: Path):
    src = root / "src/textbook_scanner"
    models = json.loads((src / "models.json").read_text(encoding="utf-8"))
    datas = [
        (str(src / "templates"), "textbook_scanner/templates"),
        (str(src / "static"), "textbook_scanner/static"),
        (str(src / "models.json"), "textbook_scanner"),
        (str(root / "assets/TextbookScanner.ico"), "assets"),
    ]
    for name in (
        "LICENSE",
        "NOTICE",
        "COMMERCIAL.md",
        "CLA.md",
        "THIRD_PARTY_LICENSES.md",
    ):
        datas.append((str(root / name), "docs"))
    datas.append((str(root / "packaging/THIRD-PARTY-NOTICES.txt"), "docs"))
    datas.append((str(src / "static/fonts/LICENSE.txt"), "docs/fonts"))
    for model in models["files"]:
        path = root / "data" / model["folder"] / model["name"]
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != model["sha256"]:
            raise RuntimeError(
                f"Refusing to bundle a damaged/unpinned model: {model['name']}"
            )
        datas.append((str(path), "data/" + model["folder"]))
    for name in ("configs", "tessconfigs", "pdf.ttf"):
        path = root / "data/tessdata" / name
        if path.exists():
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
        package_data, package_bins, package_hidden = collect_all(package)
        datas += package_data
        binaries += package_bins
        hidden += package_hidden
    hidden += [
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
    ]
    return datas, binaries, hidden
