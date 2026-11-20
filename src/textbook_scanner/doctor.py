"""Environment checks shown on the home page."""

from __future__ import annotations

import importlib
import sys

from . import settings


def doctor_status() -> list[dict[str, object]]:
    checks: list[dict[str, object]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    add("Python", True, f"{sys.version.split()[0]} ({sys.executable})")
    add(
        "Tesseract",
        settings.find_tesseract() is not None,
        settings.tesseract_version() or "Not found",
    )
    add(
        "German tessdata",
        settings.has_tesseract_german(),
        str(settings.TESSDATA_DIR / "deu.traineddata"),
    )
    try:
        version = settings.ocrmypdf_version()
        add("OCRmyPDF", bool(version), version or "Not importable")
    except Exception as exc:  # noqa: BLE001
        add("OCRmyPDF", False, str(exc))
    try:
        importlib.import_module("rapidocr")
        add("RapidOCR", True, "Installed (CPU fallback)")
    except Exception:
        add("RapidOCR", False, "Not installed")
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
    add("Disk free", True, f"{settings.disk_free_gb()} GB")
    return checks
