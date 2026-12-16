"""Environment checks shown on the home page."""

from __future__ import annotations

import importlib
import sys
import tempfile
from functools import lru_cache

from . import gpu, settings
from .models import status as model_status


@lru_cache(maxsize=1)
def _tesseract_version() -> str | None:
    return settings.tesseract_version()


@lru_cache(maxsize=1)
def _ocrmypdf_version() -> str | None:
    return settings.ocrmypdf_version()


def doctor_status() -> list[dict[str, object]]:
    checks: list[dict[str, object]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    add("Python", True, f"{sys.version.split()[0]} ({sys.executable})")
    add(
        "Tesseract",
        settings.find_tesseract() is not None,
        _tesseract_version() or "Not found",
    )
    add(
        "German tessdata",
        settings.has_tesseract_german(),
        str(settings.TESSDATA_DIR / "deu.traineddata"),
    )
    try:
        version = _ocrmypdf_version()
        add("OCRmyPDF", bool(version), version or "Not importable")
    except Exception as exc:  # noqa: BLE001
        add("OCRmyPDF", False, str(exc))
    accel = None
    try:
        importlib.import_module("rapidocr")
        accel = gpu.acceleration_summary()
        add(
            "RapidOCR",
            True,
            "Installed (GPU accelerated)"
            if accel["gpu_active"]
            else "Installed (CPU fallback)",
        )
    except Exception:
        add("RapidOCR", False, "Not installed")
    if accel is None:
        accel = gpu.acceleration_summary()
    add("Accelerator", True, str(accel["detail"]))
    try:
        import img2pdf

        add("img2pdf", True, getattr(img2pdf, "__version__", "installed"))
    except Exception:
        add("img2pdf", False, "Not importable")
    try:
        import cv2

        add("OpenCV", True, cv2.__version__)
    except Exception:
        add("OpenCV", False, "Not importable")
    models = model_status()
    failed = [item["name"] for item in models if not item["ok"]]
    add(
        "Model integrity",
        not failed,
        "All pinned models verified"
        if not failed
        else "Missing/damaged: " + ", ".join(failed),
    )
    try:
        with tempfile.TemporaryFile(dir=settings.DATA_DIR) as stream:
            stream.write(b"write-check")
        add("Writable data", True, str(settings.DATA_DIR))
    except OSError as exc:
        add("Writable data", False, str(exc))
    free = settings.disk_free_gb()
    add("Disk free", free >= 1, f"{free} GB")
    return checks
