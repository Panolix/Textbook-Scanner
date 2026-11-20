"""Add an invisible German text layer with OCRmyPDF."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from pypdf import PdfReader

from .. import db, settings
from ..jobs import JobContext


def _ensure_tessdata() -> None:
    """Keep a known-good local tessdata folder independent of Tesseract updates."""
    settings.TESSDATA_DIR.mkdir(parents=True, exist_ok=True)
    tesseract = settings.find_tesseract()
    if not tesseract:
        return
    source_dir = tesseract.parent / "tessdata"
    for name in ("deu.traineddata", "eng.traineddata", "osd.traineddata", "pdf.ttf"):
        destination = settings.TESSDATA_DIR / name
        source = source_dir / name
        if not destination.exists() and source.exists():
            shutil.copy2(source, destination)
    for name in ("configs", "tessconfigs"):
        destination = settings.TESSDATA_DIR / name
        source = source_dir / name
        if source.exists() and not destination.exists():
            shutil.copytree(source, destination)


def _choose_engine(project) -> str:
    requested = (project["ocr_engine"] or "auto").lower()
    if requested in ("tesseract", "rapidocr"):
        return requested
    # Prefer the bundled engine for portable OCR, not as a claim that it wins
    # on every layout. Tesseract can recover text that neural detection misses,
    # while RapidOCR can give better sidebar ordering on other pages.
    try:
        import rapidocr  # noqa: F401

        return "rapidocr"
    except Exception:
        return "tesseract"


def run_ocr(project_id: int, ctx: JobContext) -> None:
    project = db.get_project(project_id)
    if project is None:
        raise RuntimeError("Project not found")
    root = Path(project["root_dir"])
    raw_pdf = root / "out" / "book_raw.pdf"
    if not raw_pdf.exists():
        raise RuntimeError("book_raw.pdf is missing. Build the PDF first.")
    output_pdf = root / "out" / "book.pdf"
    sidecar = root / "out" / "book.txt"

    engine = _choose_engine(project)
    language_value = (project["ocr_language"] or "deu").strip()
    languages = [part for part in language_value.split("+") if part] or ["deu"]
    jobs = 1
    if engine == "tesseract":
        _ensure_tessdata()
        if not settings.find_tesseract():
            raise RuntimeError(
                "Tesseract is not installed. Install Tesseract 5 or choose RapidOCR."
            )
        missing = [
            lang
            for lang in languages
            if not (settings.TESSDATA_DIR / f"{lang}.traineddata").exists()
        ]
        if missing:
            raise RuntimeError(
                "Missing Tesseract language data: "
                + ", ".join(f"{lang}.traineddata" for lang in missing)
                + f". Put it in {settings.TESSDATA_DIR}."
            )
        tesseract_env = settings.tesseract_env()
        os.environ["PATH"] = tesseract_env["PATH"]
        os.environ["TESSDATA_PREFIX"] = tesseract_env["TESSDATA_PREFIX"]
        jobs = 1

    ctx.progress(10, f"OCR engine: {engine}, languages: {'+'.join(languages)}")
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    ctx.log(
        f"OCRmyPDF: engine={engine}, languages={languages}, pages from {raw_pdf.name}"
    )

    kwargs: dict = {
        "language": languages,
        "output_type": "pdf",
        "optimize": 0,
        "jobs": jobs,
        "sidecar": str(sidecar),
        "progress_bar": False,
    }
    if engine == "rapidocr":
        kwargs["ocr_engine"] = "rapidocr"
        kwargs["rapidocr_model_dir"] = str(settings.RAPIDOCR_DIR)

    import ocrmypdf

    returncode = ocrmypdf.ocr(str(raw_pdf), str(output_pdf), **kwargs)
    if int(returncode) != 0:
        raise RuntimeError(f"OCR failed with exit code {returncode}")

    if not output_pdf.exists():
        raise RuntimeError("OCRmyPDF finished without producing book.pdf")
    try:
        reader = PdfReader(str(output_pdf))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        if not text.strip():
            raise RuntimeError(
                "OCR produced an empty text layer. Check the language data and page images."
            )
        ctx.log(f"Text layer contains {len(text):,} characters")
    except RuntimeError:
        raise
    except Exception as exc:  # noqa: BLE001
        ctx.log(f"Could not verify the text layer: {exc}")

    db.update_project(
        project_id,
        output_pdf=str(output_pdf),
        output_txt=str(sidecar) if sidecar.exists() else "",
        status="done",
    )
    ctx.progress(100, f"Searchable PDF written: {output_pdf}")
