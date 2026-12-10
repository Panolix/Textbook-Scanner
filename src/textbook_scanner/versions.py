"""Cheap, stable software/model identities for cache invalidation and reports."""

import importlib.metadata
import sys
from functools import lru_cache
from pathlib import Path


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
        try:
            result[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            if name == "onnxruntime":
                try:
                    result[name] = "directml-" + importlib.metadata.version(
                        "onnxruntime-directml"
                    )
                except importlib.metadata.PackageNotFoundError:
                    result[name] = "unavailable"
            else:
                result[name] = "unavailable"
    return result


def model_identity() -> str:
    import hashlib

    return hashlib.sha256(
        (Path(__file__).parent / "models.json").read_bytes()
    ).hexdigest()
