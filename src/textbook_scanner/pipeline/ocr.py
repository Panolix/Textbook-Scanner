"""Add an invisible German text layer with OCRmyPDF."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from pypdf import PdfReader

from .. import db, settings
from ..jobs import JobContext
from ..models import ensure_file
from ..provenance import (
    checkpoint,
    file_hash,
    fingerprint,
    output_pages,
    pdf_key,
    prep_key,
    project_for_job,
    read_json,
    require_current_import,
    save_manifest_safe,
    write_json,
)
from ..qa import phrase_check
from ..versions import model_identity, runtime_versions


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


def ocr_document(
    source: Path, output: Path, sidecar: Path, engine: str, languages: list[str], ctx
) -> None:
    """Run OCR in an owned child process so cancellation cannot damage published output."""
    env = settings.tesseract_env()
    if engine == "rapidocr":
        for name in ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx"):
            ensure_file("rapidocr", name, getattr(ctx, "check_cancelled", None))
    if engine == "tesseract":
        _ensure_tessdata()
        if not settings.find_tesseract():
            raise RuntimeError(
                "Tesseract is not installed. Choose RapidOCR or install Tesseract 5"
            )
        missing = [
            lang
            for lang in languages
            if not (settings.TESSDATA_DIR / f"{lang}.traineddata").exists()
        ]
        if missing:
            raise RuntimeError("Missing Tesseract data: " + ", ".join(missing))
    kwargs = ocr_options(engine, languages, sidecar)
    ctx.log(
        f"OCRmyPDF: engine={engine}, languages={languages}, workers={kwargs['jobs']}"
    )
    checkpoint(ctx)
    if not hasattr(ctx, "check_cancelled"):
        # Direct pipeline callers can supply a minimal context, without a job manager.
        import ocrmypdf

        previous = {key: os.environ.get(key) for key in ("PATH", "TESSDATA_PREFIX")}
        try:
            for key in previous:
                os.environ[key] = env[key]
            code = ocrmypdf.ocr(str(source), str(output), **kwargs)
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        if int(code):
            raise RuntimeError(f"OCR failed with exit code {code}")
        return
    request_file = output.parent / "request.json"
    progress_file = output.parent / "progress.json"
    write_json(
        request_file, {"input": str(source), "output": str(output), "options": kwargs}
    )
    env["TEXTBOOK_SCANNER_OCR_PROGRESS"] = str(progress_file)
    command = (
        [sys.executable, "--ocr-worker"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "textbook_scanner.ocr_worker"]
    ) + [str(request_file)]
    log_path = output.parent / "ocr.log"
    last_progress = None
    with log_path.open("w", encoding="utf-8") as log:
        child = subprocess.Popen(
            command,
            stdout=log,
            stderr=log,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            start_new_session=sys.platform != "win32",
        )
        try:
            while child.poll() is None:
                checkpoint(ctx)
                if progress_file.is_file():
                    data = read_json(progress_file, {})
                    if (
                        isinstance(data, dict)
                        and data != last_progress
                        and isinstance(data.get("total"), (int, float))
                        and data["total"] > 0
                        and isinstance(data.get("current"), (int, float))
                    ):
                        last_progress = data
                        fraction = min(1, data["current"] / data["total"])
                        phase = data.get("phase") or "OCR"
                        percent = 10 + 75 * fraction if phase == "OCR" else 90
                        ctx.progress(
                            percent,
                            f"{phase}: {data['current']:g}/{data['total']:g} {data.get('unit') or 'units'}",
                        )
                time.sleep(0.2)
            if child.returncode:
                raise RuntimeError(
                    "OCR process failed: "
                    + log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
                )
        finally:
            if child.poll() is None:
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/PID", str(child.pid), "/T", "/F"],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        check=False,
                    )
                else:
                    import signal

                    os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def run_ocr(project_id: int, ctx: JobContext) -> None:
    project = project_for_job(project_id, ctx)
    if project is None:
        raise RuntimeError("Project not found")
    require_current_import(project)
    root = Path(project["root_dir"])
    raw_pdf = root / "out" / "book_raw.pdf"
    if not raw_pdf.exists():
        raise RuntimeError("book_raw.pdf is missing. Build the PDF first.")
    output_pdf = root / "out" / "book.pdf"
    pages = output_pages(project)
    for page in pages:
        if (
            page["status"] != "preprocessed"
            or not page["work_path"]
            or not Path(page["work_path"]).is_file()
            or not Path(page["source_path"]).is_file()
            or page["prep_revision"] != prep_key(project, page)
            or page["work_hash"] != file_hash(Path(page["work_path"]))
        ):
            raise RuntimeError(
                "Processed pages are stale or incomplete. Run Process book before OCR"
            )
    if (
        not pages
        or project["pdf_revision"] != pdf_key(project, pages)
        or file_hash(raw_pdf) != project["raw_hash"]
    ):
        raise RuntimeError("Image-only PDF is stale. Run Process book before OCR")

    engine = _choose_engine(project)
    language_value = (project["ocr_language"] or "deu").strip()
    languages = [part for part in language_value.split("+") if part] or ["deu"]
    revision = fingerprint(
        {
            "pipeline": 2,
            "runtime": runtime_versions(),
            "models": model_identity(),
            "raw": project["raw_hash"],
            "engine": engine,
            "languages": languages,
            "expectations": [p["expected_phrases"] for p in pages],
        }
    )
    if (
        getattr(ctx, "cache", False)
        and project["ocr_revision"] == revision
        and output_pdf.is_file()
        and file_hash(output_pdf) == project["output_hash"]
    ):
        checkpoint(ctx)
        db.update_project(project_id, status="done")
        ctx.progress(100, "Reused validated searchable PDF")
        return
    ctx.progress(10, f"OCR engine: {engine}, languages: {'+'.join(languages)}")
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ocr-", dir=root / "out") as directory:
        temporary = Path(directory)
        candidate = temporary / "book.pdf"
        sidecar = temporary / "book.txt"
        ocr_document(raw_pdf, candidate, sidecar, engine, languages, ctx)
        try:
            reader = PdfReader(candidate)
            if len(reader.pages) != len(pages):
                raise RuntimeError("OCR output lost book pages")
            texts = [page.extract_text() or "" for page in reader.pages]
        except Exception as exc:
            raise RuntimeError(f"OCR output could not be validated: {exc}") from exc
        if not any(text.strip() for text in texts):
            raise RuntimeError("OCR produced an empty text layer. Previous PDF kept")
        checks = [
            dict(
                page_no=p["page_no"],
                characters=len(text),
                **phrase_check(text, json.loads(p["expected_phrases"])),
            )
            for p, text in zip(pages, texts)
        ]
        failed = [str(check["page_no"]) for check in checks if check["missing_phrases"]]
        if failed:
            raise RuntimeError(
                "Expected phrases are missing on page(s) "
                + ", ".join(failed)
                + ". Compare OCR engines; previous PDF kept"
            )
        checkpoint(ctx)
        if not sidecar.is_file():
            sidecar.write_text("\n\f\n".join(texts), encoding="utf-8")
        # Keep a versioned copy before publishing a complete replacement.
        if output_pdf.is_file():
            history = root / "history/pdf"
            history.mkdir(parents=True, exist_ok=True)
            previous = history / f"{file_hash(output_pdf)}.pdf"
            if not previous.exists():
                shutil.copy2(output_pdf, previous)
        report_file = temporary / "report.json"
        write_json(
            report_file,
            {
                "engine": engine,
                "language": languages,
                "pages": checks,
                "page_count": len(pages),
                "text_characters": sum(map(len, texts)),
                "ocr_revision": revision,
                "runtime": runtime_versions(),
                "model_identity": model_identity(),
                "note": "Text counts are not OCR accuracy scores",
            },
        )
        # Publish the PDF last. If a viewer locks any sidecar, roll back already
        # promoted files rather than mixing a new PDF with old text/diagnostics.
        promote = [
            (sidecar, root / "out/book.txt"),
            (report_file, root / "out/report.json"),
            (candidate, output_pdf),
        ]
        old_files = {}
        completed = []
        for _, destination in promote:
            if destination.is_file():
                saved = temporary / ("old-" + destination.name)
                shutil.copy2(destination, saved)
                old_files[destination] = saved
        try:
            for source, destination in promote:
                checkpoint(ctx)
                source.replace(destination)
                completed.append(destination)
        except BaseException:
            for destination in reversed(completed):
                if destination in old_files:
                    old_files[destination].replace(destination)
                else:
                    destination.unlink(missing_ok=True)
            raise
    sidecar = root / "out/book.txt"
    db.update_project(
        project_id,
        output_pdf=str(output_pdf),
        output_txt=str(sidecar) if sidecar.exists() else "",
        status="done",
        ocr_revision=revision,
        output_hash=file_hash(output_pdf),
    )
    save_manifest_safe(project_id, ctx.log)
    ctx.progress(100, f"Searchable PDF written: {output_pdf}")
