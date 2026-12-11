"""Add an invisible German text layer with OCRmyPDF."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.constants import PageLabelStyle

from .. import db, ocr_layout, settings  # noqa: F401 - Register layout plugin for direct OCR calls.
from ..jobs import JobContext, StageContext
from ..models import ensure_file
from ..provenance import (
    checkpoint,
    dewarp_paths,
    file_hash,
    fingerprint,
    ocr_comparison_key,
    output_pages,
    pdf_key,
    prep_key,
    project_for_job,
    read_json,
    reference_hash,
    reference_path,
    require_current_import,
    save_manifest_safe,
    write_json,
)
from ..qa import dehyphenate_text, ocr_page_warnings, phrase_check
from ..versions import model_identity, runtime_versions
from .build_pdf import write_image_pdf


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


def choose_engine(project, pages) -> str:
    requested = (project["ocr_engine"] or "auto").lower()
    if requested in ("tesseract", "rapidocr"):
        return requested
    comparison = read_json(Path(project["root_dir"]) / "out/ocr-comparison.json")
    if isinstance(comparison, dict) and comparison.get(
        "comparison_key"
    ) == ocr_comparison_key(project, pages):
        if (
            comparison.get("recommended_engine") == "tesseract"
            and settings.find_tesseract()
            and set(project["ocr_language"].split("+"))
            <= set(settings.tesseract_languages())
        ):
            return "tesseract"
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


_DIRECT_ENV_LOCK = threading.Lock()
_MAX_PDF_HISTORY = 5


def _prune_pdf_history(history_dir: Path, keep: int = _MAX_PDF_HISTORY) -> None:
    if keep < 1 or not history_dir.is_dir():
        return
    pdfs = sorted(
        (p for p in history_dir.glob("*.pdf") if p.is_file() and not p.is_symlink()),
        key=lambda p: p.stat().st_mtime_ns,
        reverse=True,
    )
    for stale in pdfs[keep:]:
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass


def ocr_document(
    source: Path, output: Path, sidecar: Path, engine: str, languages: list[str], ctx
) -> None:
    """Run OCR in an owned child process so cancellation cannot damage published output."""
    env = settings.tesseract_env()
    if engine == "rapidocr":
        for name in ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_medium.onnx"):
            ensure_file("rapidocr", name, getattr(ctx, "check_cancelled", None))
    if not (settings.LAYOUT_DIR / "PP-DocLayoutV4.onnx").is_file():
        try:
            ensure_file("layout", "PP-DocLayoutV4.onnx", getattr(ctx, "check_cancelled", None))
        except Exception as exc:  # noqa: BLE001 - fall back to geometric XY-cut offline
            ctx.log(f"Layout model unavailable ({exc}); using geometric layout fallback")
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
        # Serialize process-global env mutation for thread safety (single-threaded fallback).
        import ocrmypdf

        with _DIRECT_ENV_LOCK:
            previous = {key: os.environ.get(key) for key in ("PATH", "TESSDATA_PREFIX")}
            try:
                for key in previous:
                    os.environ[key] = env[key]
                code = ocrmypdf.ocr(
                    str(source),
                    str(output),
                    plugins=["textbook_scanner.ocr_layout"],
                    **kwargs,
                )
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
                    try:
                        os.killpg(child.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    if sys.platform == "win32":
                        child.kill()
                    else:
                        try:
                            os.killpg(child.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    child.wait()


def _read_ocr_pdf(path: Path, count: int):
    try:
        reader = PdfReader(path)
        if len(reader.pages) != count:
            raise RuntimeError("OCR output lost book pages")
        return reader, [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:
        raise RuntimeError(f"OCR output could not be validated: {exc}") from exc


def _retry_before_curl(project, pages, failed, directory, engine, languages, ctx):
    root = Path(project["root_dir"])
    selected = {}
    for index in failed:
        page = pages[index]
        if "smart_dewarped" not in page["flags"].split(","):
            continue
        before, report_path = dewarp_paths(root, page)
        report = read_json(report_path)
        if (
            isinstance(report, dict)
            and report.get("status") == "accepted"
            and report.get("before_hash")
            and before.is_file()
            and file_hash(before) == report["before_hash"]
        ):
            selected[index] = before
    if not selected:
        return {}
    ctx.progress(90, "Retrying OCR on pages before curl correction")
    retry = directory / "retry"
    retry.mkdir()
    source, candidate = retry / "images.pdf", retry / "searchable.pdf"
    write_image_pdf(source, project, selected.values())
    retry_ctx = StageContext(ctx, 90, 98) if isinstance(ctx, JobContext) else ctx
    ocr_document(source, candidate, retry / "text.txt", engine, languages, retry_ctx)
    reader, texts = _read_ocr_pdf(candidate, len(selected))
    return {
        index: replacement
        for index, replacement, text in zip(selected, reader.pages, texts, strict=True)
        if text.strip()
        and not phrase_check(text, json.loads(pages[index]["expected_phrases"]))[
            "missing_phrases"
        ]
    }


def _set_printed_labels(writer, first: int, pages) -> None:
    start = 0
    number = first + pages[0]["page_no"] - 1
    for index, page in enumerate(pages[1:], 1):
        printed = first + page["page_no"] - 1
        if printed != number + index - start:
            writer.set_page_label(
                start, index - 1, PageLabelStyle.DECIMAL, start=number
            )
            start, number = index, printed
    writer.set_page_label(start, len(pages) - 1, PageLabelStyle.DECIMAL, start=number)


def _export_finished_pdf(
    project, output_pdf: Path, ctx: JobContext | StageContext
) -> Path | None:
    """Copy finished searchable PDF to the configured output folder using the book title."""
    export_dir = db.get_setting("default_output_dir", "").strip()
    if not export_dir or not output_pdf.is_file():
        return None
    target_dir = Path(export_dir)
    dest = target_dir / db.pdf_filename_for(project["title"])
    tmp: Path | None = None
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}-{uuid.uuid4().hex[:8]}.tmp")
        shutil.copy2(output_pdf, tmp)
        tmp.replace(dest)
        ctx.log(f"Saved finished PDF to {dest}")
        return dest
    except OSError as exc:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        ctx.log(f"Could not save finished PDF to {target_dir}: {exc}")
        return None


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
    imported = db.list_pages(project_id)
    pages = output_pages(project, imported)
    calibration_hash = reference_hash(reference_path(project, imported))
    for page in pages:
        if (
            page["status"] != "preprocessed"
            or not page["work_path"]
            or not Path(page["work_path"]).is_file()
            or not Path(page["source_path"]).is_file()
            or page["prep_revision"]
            != prep_key(project, page, calibration_hash=calibration_hash)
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

    engine = choose_engine(project, pages)
    language_value = (project["ocr_language"] or "deu").strip()
    languages = [part for part in language_value.split("+") if part] or ["deu"]
    revision = fingerprint(
        {
            "pipeline": 4,
            "runtime": runtime_versions(),
            "models": model_identity(),
            "raw": project["raw_hash"],
            "engine": engine,
            "languages": languages,
            "expectations": [p["expected_phrases"] for p in pages],
            "first_printed_page": project["first_printed_page"],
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
        _export_finished_pdf(project, output_pdf, ctx)
        ctx.progress(100, "Reused validated searchable PDF")
        return
    ctx.progress(10, f"OCR engine: {engine}, languages: {'+'.join(languages)}")
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ocr-", dir=root / "out") as directory:
        temporary = Path(directory)
        candidate = temporary / "book.pdf"
        sidecar = temporary / "book.txt"
        ocr_document(raw_pdf, candidate, sidecar, engine, languages, ctx)
        reader, texts = _read_ocr_pdf(candidate, len(pages))
        expectations = [json.loads(page["expected_phrases"]) for page in pages]
        failed_indexes = [
            index
            for index, (text, phrases) in enumerate(
                zip(texts, expectations, strict=True)
            )
            if not text.strip() or phrase_check(text, phrases)["missing_phrases"]
        ]
        replacements = _retry_before_curl(
            project, pages, failed_indexes, temporary, engine, languages, ctx
        )
        if replacements or project["first_printed_page"] is not None:
            checkpoint(ctx)
            writer = PdfWriter(clone_from=reader)
            for index, alternate in replacements.items():
                if tuple(alternate.mediabox) != tuple(reader.pages[index].mediabox):
                    raise RuntimeError(
                        "OCR retry changed page dimensions. Previous PDF kept"
                    )
                writer.remove_page(index, clean=True)
                writer.insert_page(alternate, index)
            if replacements:
                writer.compress_identical_objects(remove_duplicates=False)
            if project["first_printed_page"] is not None:
                _set_printed_labels(writer, project["first_printed_page"], pages)
            candidate = temporary / "validated.pdf"
            with candidate.open("wb") as stream:
                writer.write(stream)
            _, texts = _read_ocr_pdf(candidate, len(pages))
        if not any(text.strip() for text in texts):
            raise RuntimeError("OCR produced an empty text layer. Previous PDF kept")
        checks = [
            dict(
                page_no=p["page_no"],
                characters=len(text),
                warning=warning,
                used_before_curl=index in replacements,
                **phrase_check(text, phrases),
            )
            for index, (p, text, phrases, warning) in enumerate(
                zip(pages, texts, expectations, ocr_page_warnings(texts), strict=True)
            )
        ]
        failed = [str(check["page_no"]) for check in checks if check["missing_phrases"]]
        if failed:
            raise RuntimeError(
                "Expected phrases are missing on page(s) "
                + ", ".join(failed)
                + ". Compare OCR engines; previous PDF kept"
            )
        checkpoint(ctx)
        if replacements or not sidecar.is_file():
            sidecar.write_text(
                dehyphenate_text("\n\f\n".join(texts)), encoding="utf-8"
            )
        else:
            raw_sidecar = sidecar.read_text(encoding="utf-8", errors="replace")
            sidecar.write_text(dehyphenate_text(raw_sidecar), encoding="utf-8")
        # Keep a bounded history of prior published PDFs before replacing.
        if output_pdf.is_file():
            history = root / "history/pdf"
            history.mkdir(parents=True, exist_ok=True)
            previous = history / f"{file_hash(output_pdf)}.pdf"
            if not previous.exists():
                shutil.copy2(output_pdf, previous)
            _prune_pdf_history(history, _MAX_PDF_HISTORY)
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
    _export_finished_pdf(project, output_pdf, ctx)
    ctx.progress(100, f"Searchable PDF written: {output_pdf}")
