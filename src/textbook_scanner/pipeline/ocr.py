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


# OCRmyPDF parallelizes page OCR. Keep the cap conservative: RapidOCR keeps a
# model set per worker (~1.2 GB), and Tesseract gains little beyond a few
# workers on a local book. Parallel page OCR was verified to produce identical
# text and page images; threads avoid reloading RapidOCR models per process.
OCR_WORKER_CAPS = {"tesseract": 4, "rapidocr": 2}


def ocr_worker_count(engine: str, cpu_count: int | None = None) -> int:
    cpus = cpu_count if cpu_count is not None else (os.cpu_count() or 1)
    return max(1, min(OCR_WORKER_CAPS.get(engine, 1), cpus))


def ocr_options(
    engine: str,
    languages: list[str],
    sidecar: Path,
    cpu_count: int | None = None,
) -> dict:
    """Options verified to leave the OCR text and visible page images unchanged.

    `optimize=1` is OCRmyPDF's safe, lossless optimization. The phone-page A/B
    produced identical extracted text and zero rendered-pixel differences with
    `jobs=4`/`jobs=2` and `optimize=1` compared with the serial lossless path.
    """
    options: dict = {
        "language": languages,
        "output_type": "pdf",
        "optimize": 1,
        "jobs": ocr_worker_count(engine, cpu_count),
        "use_threads": True,
        "sidecar": str(sidecar),
        "progress_bar": False,
    }
    if engine == "rapidocr":
        options["ocr_engine"] = "rapidocr"
        options["rapidocr_model_dir"] = str(settings.RAPIDOCR_DIR)
    return options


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

    kwargs = ocr_options(engine, languages, sidecar)
    ctx.progress(10, f"OCR engine: {engine}, languages: {'+'.join(languages)}")
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    ctx.log(
        f"OCRmyPDF: engine={engine}, languages={languages}, "
        f"workers={kwargs['jobs']}, pages from {raw_pdf.name}"
    )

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
