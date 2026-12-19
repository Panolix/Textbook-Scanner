"""Pinned model provenance and verified atomic downloads."""

import hashlib
import json
import sys
import threading
import uuid
from functools import lru_cache
from pathlib import Path

import requests
from . import settings

_verified: set[tuple[str, int, int, str]] = set()
_verified_lock = threading.Lock()


@lru_cache(maxsize=1)
def manifest() -> dict:
    return json.loads(
        (Path(__file__).parent / "models.json").read_text(encoding="utf-8")
    )


def model_path(folder: str, name: str) -> Path:
    roots = {
        "rapidocr": settings.RAPIDOCR_DIR,
        "uvdoc": settings.UVDOC_DIR,
        "syntheticdoc": settings.SYNTHETICDOC_DIR,
        "layout": settings.LAYOUT_DIR,
        "fuji_tether": settings.FUJI_TETHER_DIR,
        "tessdata": settings.TESSDATA_DIR,
    }
    return roots[folder] / name


def verify(path: Path, expected: str) -> bool:
    if not path.is_file():
        return False
    info = path.stat()
    key = (str(path), info.st_size, info.st_mtime_ns, expected)
    with _verified_lock:
        if key in _verified:
            return True
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            return False
    with _verified_lock:
        _verified.add(key)
    return True


def bundled_rapidocr_rec_type(directory: Path | None = None) -> str | None:
    """Return available bundled PP-OCRv6 rec tier ('medium' preferred, else 'small')."""
    root = directory or settings.RAPIDOCR_DIR
    if not (root / "PP-OCRv6_det_small.onnx").is_file():
        return None
    if (root / "PP-OCRv6_rec_medium.onnx").is_file():
        return "medium"
    if (root / "PP-OCRv6_rec_small.onnx").is_file():
        return "small"
    return None


def status() -> list[dict]:
    return [
        {
            "name": entry["name"],
            "ok": verify(model_path(entry["folder"], entry["name"]), entry["sha256"]),
        }
        for entry in manifest()["files"]
    ]


def ensure_file(folder: str, name: str, cancel_check=None) -> Path:
    entry = next(
        (
            entry
            for entry in manifest()["files"]
            if entry["folder"] == folder and entry["name"] == name
        ),
        None,
    )
    if entry is None:
        raise ValueError("Unknown model; downloads require a pinned checksum and URL")
    target = model_path(folder, name)
    if verify(target, entry["sha256"]):
        return target
    if getattr(sys, "frozen", False):
        raise RuntimeError(
            f"Bundled model is missing or damaged: {name}. Restore the app executable"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{name}-{uuid.uuid4().hex}.part")
    digest = hashlib.sha256()
    try:
        with requests.get(entry["url"], stream=True, timeout=(15, 45)) as response:
            response.raise_for_status()
            with temporary.open("wb") as stream:
                for chunk in response.iter_content(1024 * 1024):
                    if cancel_check:
                        cancel_check()
                    stream.write(chunk)
                    digest.update(chunk)
        if digest.hexdigest() != entry["sha256"]:
            raise RuntimeError(
                f"Model checksum mismatch: {name}; previous file was kept"
            )
        temporary.replace(target)
        info = target.stat()
        key = (str(target), info.st_size, info.st_mtime_ns, entry["sha256"])
        with _verified_lock:
            _verified.add(key)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    return target
