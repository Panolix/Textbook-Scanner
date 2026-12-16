"""Cheap, stable software/model identities for cache invalidation and reports."""

import importlib.metadata
import sys
from functools import lru_cache
from pathlib import Path


def _source_package_version() -> str | None:
    if getattr(sys, "frozen", False):
        return None
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if not pyproject.is_file():
        return None
    try:
        import tomllib

        return str(
            tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
        )
    except Exception:
        return None


@lru_cache(maxsize=1)
def runtime_versions() -> dict:
    names = (
        "textbook-scanner",
        "numpy",
        "opencv-python-headless",
        "pillow",
        "onnxruntime",
        "ocrmypdf",
        "rapidocr",
        "pypdf",
        "img2pdf",
    )
    result = {"python": sys.version.split()[0]}
    for name in names:
        if name == "textbook-scanner":
            source_ver = _source_package_version()
            if source_ver:
                result[name] = source_ver
                continue
        try:
            result[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            if name == "onnxruntime":
                fallback = None
                for distribution, prefix in (
                    ("onnxruntime-directml", "directml-"),
                    ("onnxruntime-gpu", "gpu-"),
                ):
                    try:
                        fallback = prefix + importlib.metadata.version(distribution)
                        break
                    except importlib.metadata.PackageNotFoundError:
                        continue
                result[name] = fallback or "unavailable"
            else:
                result[name] = "unavailable"
    return result


@lru_cache(maxsize=1)
def model_identity() -> str:
    import hashlib

    return hashlib.sha256(
        (Path(__file__).parent / "models.json").read_bytes()
    ).hexdigest()
