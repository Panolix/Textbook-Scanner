"""Add an invisible German text layer with OCRmyPDF."""

from __future__ import annotations

import json
import os
import re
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

from .. import db, gpu, ocr_layout, settings  # noqa: F401 - Register layout plugin for direct OCR calls.
from ..jobs import JobContext, StageContext
from ..models import bundled_rapidocr_rec_type, ensure_file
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
from ..qa import (
    dehyphenate_text,
    ocr_page_warnings,
    phrase_check,
    split_sidecar_pages,
)
from ..versions import model_identity, runtime_versions
from .build_pdf import write_image_pdf


def _ensure_tessdata() -> None:
    """Keep a known-good local tessdata folder independent of Tesseract updates."""
    settings.ensure_tessdata()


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
# macOS RapidOCR runs on CoreML. Threaded OCRmyPDF workers share one engine
# behind the process-wide GPU execution lock, so their OCR calls are serialized
# (measured 10.2 s/page for 2 threads on an M1 Pro, 16 GB). Worker processes
# each own a CoreML engine and run concurrently: 6.98 s/page with 2 processes,
# 5.53 s/page with 4 + CPUAndGPU, with byte-identical OCR text/structured
# output and ~2.5-3 GB RAM per worker. Three workers is the safe default for
# 16 GB Apple Silicon.
MACOS_RAPIDOCR_WORKERS = 3
# Windows RapidOCR runs on DirectML. Threaded OCRmyPDF workers share one engine
# behind the process-wide GPU execution lock, so their OCR calls serialize;
# worker processes each own an engine and run concurrently. A real 19-page book
# on an RTX 4090 / Ryzen 7 7800X3D went from 2.40 s/page (2 threads) to
# 1.82 s/page (3 processes), 1.49 s/page (4 processes) and 1.30 s/page
# (6 processes), with byte-identical sidecar/structured JSON and identical PDF
# text and rendered pixels. Each extra worker costs roughly 2.3 GB of peak
# dedicated VRAM on top of the existing ~5 GB engine footprint, so the default
# scales with detected dedicated GPU memory and falls back to threaded workers
# when fewer than two workers fit (or VRAM cannot be determined).
WINDOWS_RAPIDOCR_WORKERS = 6
WINDOWS_RAPIDOCR_VRAM_RESERVE_MB = 3500
WINDOWS_RAPIDOCR_VRAM_PER_WORKER_MB = 2300


def _windows_rapidocr_process_cap(vram_mb: int | None) -> int:
    """How many concurrent Windows RapidOCR process engines fit in GPU memory."""
    if vram_mb is None:
        return 0
    budget = int(vram_mb) - WINDOWS_RAPIDOCR_VRAM_RESERVE_MB
    if budget < 2 * WINDOWS_RAPIDOCR_VRAM_PER_WORKER_MB:
        return 0
    return min(
        WINDOWS_RAPIDOCR_WORKERS,
        budget // WINDOWS_RAPIDOCR_VRAM_PER_WORKER_MB,
    )


def ocr_worker_count(
    engine: str,
    cpu_count: int | None = None,
    *,
    platform: str | None = None,
    gpu_active: bool = False,
    vram_mb: int | None = None,
) -> int:
    cpus = max(1, cpu_count if cpu_count is not None else (os.cpu_count() or 1))
    platform = platform or sys.platform
    if platform == "win32" and engine == "rapidocr" and gpu_active:
        cap = _windows_rapidocr_process_cap(vram_mb)
        if cap >= 2:
            return max(1, min(cap, cpus))
    cap = (
        MACOS_RAPIDOCR_WORKERS
        if platform == "darwin" and engine == "rapidocr"
        else OCR_WORKER_CAPS.get(engine, 1)
    )
    return max(1, min(cap, cpus))


_UNSET = object()


def ocr_options(
    engine: str,
    languages: list[str],
    sidecar: Path,
    cpu_count: int | None = None,
    *,
    platform: str | None = None,
    gpu_active: object = _UNSET,
    vram_mb: object = _UNSET,
) -> dict:
    """Options verified to leave the OCR text and visible page images unchanged.

    `optimize=1` is OCRmyPDF's safe, lossless optimization. The phone-page A/B
    produced identical extracted text and zero rendered-pixel differences with
    `jobs=4`/`jobs=2` and `optimize=1` compared with the serial lossless path.
    On macOS and Windows DirectML RapidOCR uses OCRmyPDF worker processes
    instead of threads: the threaded path serializes every RapidOCR call behind
    the shared GPU execution lock, while separate processes each own an engine
    and run in parallel (measured ~1.5-2x faster with byte-identical OCR
    output). Windows scales its process-worker cap with dedicated GPU memory;
    CPU fallback and low-VRAM GPUs keep the threaded worker pool.
    """
    platform = platform or sys.platform
    if platform == "win32" and engine == "rapidocr":
        if gpu_active is _UNSET:
            gpu_active = gpu.is_gpu_onnx_active()
        if vram_mb is _UNSET:
            vram_mb = gpu.dedicated_gpu_memory_mb() if gpu_active else None
    else:
        gpu_active = bool(gpu_active) if gpu_active is not _UNSET else False
        vram_mb = None if vram_mb is _UNSET else vram_mb
    gpu_active_bool = bool(gpu_active)
    vram = int(vram_mb) if isinstance(vram_mb, (int, float)) else None
    jobs = ocr_worker_count(
        engine,
        cpu_count,
        platform=platform,
        gpu_active=gpu_active_bool,
        vram_mb=vram,
    )
    use_processes = platform == "darwin" and engine == "rapidocr"
    if platform == "win32" and engine == "rapidocr":
        use_processes = (
            gpu_active_bool and jobs >= 2 and _windows_rapidocr_process_cap(vram) >= 2
        )
    options: dict = {
        "language": languages,
        "output_type": "pdf",
        "optimize": 1,
        "jobs": jobs,
        "use_threads": not use_processes,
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
    source: Path,
    output: Path,
    sidecar: Path,
    engine: str,
    languages: list[str],
    ctx,
) -> None:
    """Run OCR in an owned child process so cancellation cannot damage published output."""
    env = settings.tesseract_env()
    structured_dir = Path(output).parent / "structured"
    structured_dir.mkdir(parents=True, exist_ok=True)
    env["TEXTBOOK_SCANNER_STRUCTURED_DIR"] = str(structured_dir)
    if engine == "rapidocr":
        names = ["PP-OCRv6_det_small.onnx"]
        # A frozen bundle may intentionally ship only the small rec tier
        # (models.bundled_rapidocr_rec_type prefers medium when present).
        small_bundled = (
            getattr(sys, "frozen", False)
            and bundled_rapidocr_rec_type(settings.RAPIDOCR_DIR) == "small"
            and not (settings.RAPIDOCR_DIR / "PP-OCRv6_rec_medium.onnx").is_file()
        )
        if not small_bundled:
            names.append("PP-OCRv6_rec_medium.onnx")
        for name in names:
            ensure_file("rapidocr", name, getattr(ctx, "check_cancelled", None))
    try:
        ensure_file(
            "layout", "PP-DocLayoutV4.onnx", getattr(ctx, "check_cancelled", None)
        )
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
            previous = {
                key: os.environ.get(key)
                for key in (
                    "PATH",
                    "TESSDATA_PREFIX",
                    "TEXTBOOK_SCANNER_STRUCTURED_DIR",
                )
            }
            try:
                for key in previous:
                    if key in env:
                        os.environ[key] = env[key]
                    else:
                        os.environ.pop(key, None)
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


def _retry_before_curl(
    project, pages, failed, directory, engine, languages, ctx, reader
):
    root = Path(project["root_dir"])
    selected = {}
    for index in failed:
        page = pages[index]
        page_flags = set(page["flags"].split(","))
        if not page_flags.intersection(("smart_dewarped", "neural_dewarped")):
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
    selected_indices = list(selected)
    selected_boxes = [
        (
            float(reader.pages[index].mediabox.width),
            float(reader.pages[index].mediabox.height),
        )
        for index in selected_indices
    ]
    write_image_pdf(
        source,
        project,
        [selected[index] for index in selected_indices],
        page_boxes=selected_boxes,
    )
    retry_ctx = StageContext(ctx, 90, 98) if isinstance(ctx, JobContext) else ctx
    ocr_document(source, candidate, retry / "text.txt", engine, languages, retry_ctx)
    retry_reader, texts = _read_ocr_pdf(candidate, len(selected))
    return {
        index: replacement
        for index, replacement, text in zip(
            selected_indices, retry_reader.pages, texts, strict=True
        )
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


def _clean_heading_text(raw: str) -> str:
    text = dehyphenate_text((raw or "").strip())
    text = re.sub(r"\s+", " ", text).strip(" \t-–—·•|:")
    if len(text) < 3 or len(text) > 110:
        return ""
    if not re.search(r"[A-Za-zÄÖÜäöüß]", text):
        return ""
    return text


def _collect_structured_pages(structured_dir: Path, count: int) -> list[list[dict]]:
    pages_data: list[list[dict]] = []
    for idx in range(count):
        path = structured_dir / f"page_{idx:06d}.json"
        raw = read_json(path, [])
        pages_data.append(raw if isinstance(raw, list) else [])
    return pages_data


def _extract_pdf_bookmarks(
    structured_pages: list[list[dict]],
) -> list[tuple[int, int, str]]:
    raw_candidates: list[tuple[int, int, str]] = []
    page_hits: dict[str, set[int]] = {}
    for page_idx, items in enumerate(structured_pages):
        for item in items:
            if not isinstance(item, dict):
                continue
            label = item.get("label")
            if label not in ("doc_title", "paragraph_title"):
                continue
            title = _clean_heading_text(str(item.get("text") or ""))
            if not title:
                continue
            level = 0 if label == "doc_title" else 1
            raw_candidates.append((page_idx, level, title))
            page_hits.setdefault(title.casefold(), set()).add(page_idx)

    # Suppress running headers/footers that repeat identically across 3+ distinct pages.
    bookmarks: list[tuple[int, int, str]] = []
    last_title = ""
    for page_idx, level, title in raw_candidates:
        if len(page_hits.get(title.casefold(), ())) >= 3:
            continue
        if title == last_title:
            continue
        bookmarks.append((page_idx, level, title))
        last_title = title
    return bookmarks


def _set_pdf_bookmarks(writer: PdfWriter, bookmarks: list[tuple[int, int, str]]) -> int:
    current_chapter = None
    count = 0
    for page_idx, level, title in bookmarks:
        if level == 0:
            current_chapter = writer.add_outline_item(title=title, page_number=page_idx)
        else:
            writer.add_outline_item(
                title=title,
                page_number=page_idx,
                parent=current_chapter,
            )
        count += 1
    return count


def _format_table_md(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    cols = max(len(r) for r in rows)
    if cols < 2:
        return ""

    def _esc(cell: str) -> str:
        return re.sub(r"\s+", " ", (cell or "").strip()).replace("|", r"\|")

    norm = [[_esc(r[c] if c < len(r) else "") for c in range(cols)] for r in rows]
    header = "| " + " | ".join(norm[0]) + " |"
    sep = "| " + " | ".join(["---"] * cols) + " |"
    body = ["| " + " | ".join(r) + " |" for r in norm[1:]]
    return "\n".join([header, sep, *body])


def _build_structured_markdown(
    book_title: str,
    structured_pages: list[list[dict]],
    texts: list[str],
    pages: list,
    first_printed: int | None,
) -> str:
    lines: list[str] = [f"# {book_title.strip() or 'Textbook'}", ""]
    skip_labels = {"header", "footer", "number", "header_image", "footer_image"}
    for idx, (page, raw_text) in enumerate(zip(pages, texts, strict=True)):
        display_no = (
            first_printed + int(page["page_no"]) - 1
            if first_printed is not None
            else int(page["page_no"])
        )
        lines.append(f"## Page {display_no}")
        lines.append("")
        items = structured_pages[idx] if idx < len(structured_pages) else []
        rendered_any = False
        for item in items:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or "text")
            if label in skip_labels:
                continue
            if label == "table" and isinstance(item.get("table_rows"), list):
                table_md = _format_table_md(item["table_rows"])
                if table_md:
                    lines.append(table_md)
                    lines.append("")
                    rendered_any = True
                    continue
            body = dehyphenate_text(str(item.get("text") or "").strip())
            if not body:
                continue
            rendered_any = True
            if label == "doc_title":
                heading = _clean_heading_text(body) or re.sub(r"\s+", " ", body)
                lines.append(f"### {heading}")
            elif label == "paragraph_title":
                heading = _clean_heading_text(body) or re.sub(r"\s+", " ", body)
                lines.append(f"#### {heading}")
            elif label == "figure_title":
                lines.append(f"*{re.sub(r'[\s\u00a0]+', ' ', body)}*")
            elif label in ("aside_text", "abstract"):
                lines.extend(f"> {line}" if line else ">" for line in body.splitlines())
            else:
                lines.append(body)
            lines.append("")
        if not rendered_any:
            fallback = dehyphenate_text((raw_text or "").strip())
            if fallback:
                lines.append(fallback)
                lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def seal_report(report: dict) -> dict:
    """Record a self-digest so damaged published reports are detected."""
    report.pop("report_digest", None)
    report["report_digest"] = fingerprint(report)
    return report


def _ocr_companions_valid(project, pages, revision: str, export_md: bool) -> bool:
    out = Path(project["root_dir"]) / "out"
    report = read_json(out / "report.json")
    if not isinstance(report, dict) or report.get("ocr_revision") != revision:
        return False
    report_pages = report.get("pages")
    if (
        report.get("page_count") != len(pages)
        or not isinstance(report_pages, list)
        or [p.get("page_no") for p in report_pages if isinstance(p, dict)]
        != [int(p["page_no"]) for p in pages]
    ):
        return False
    digest = report.get("report_digest")
    if digest is not None:
        if not isinstance(digest, str) or digest != fingerprint(
            {key: value for key, value in report.items() if key != "report_digest"}
        ):
            return False
    sidecar = out / "book.txt"
    try:
        sidecar_text = sidecar.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    if not sidecar_text.strip() or len(split_sidecar_pages(sidecar_text)) != len(pages):
        return False
    md_path = out / "book.md"
    if export_md:
        try:
            md_text = md_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        if not md_text.strip():
            return False
    companions = report.get("companion_files")
    if companions is not None:
        if not isinstance(companions, dict):
            return False
        for key, path in (("txt", sidecar), ("md", md_path)):
            if key == "md" and not export_md:
                continue
            entry = companions.get(key)
            if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
                return False
            try:
                if file_hash(path) != entry["sha256"]:
                    return False
                if (
                    entry.get("size") is not None
                    and path.stat().st_size != entry["size"]
                ):
                    return False
            except OSError:
                return False
    return True


def _same_file_content(first: Path, second: Path) -> bool:
    """Cheaply detect an identical existing export without reading both fully twice."""
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
    except OSError:
        return False
    return file_hash(first) == file_hash(second)


def _atomic_copy_file(source: Path, dest: Path) -> None:
    tmp = dest.with_name(f".{dest.name}-{uuid.uuid4().hex[:8]}.tmp")
    try:
        shutil.copy2(source, tmp)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def _numbered_export_path(
    target_dir: Path, name: str, source: Path
) -> tuple[Path, bool]:
    """Find a free numbered ``Name (2).pdf`` variant or an identical existing one."""
    path = Path(name)
    for index in range(2, 10000):
        candidate = target_dir / f"{path.stem} ({index}){path.suffix}"
        if not candidate.exists():
            return candidate, False
        if _same_file_content(source, candidate):
            return candidate, True
    raise OSError(f"Could not find a free export filename for {name}")


def _export_finished_pdf(
    project, output_pdf: Path, ctx: JobContext | StageContext
) -> Path | None:
    """Copy finished searchable PDF (and Markdown sidecar if enabled) to the configured folder.

    Existing files in the auto-export folder are never overwritten. Identical
    copies are left in place; a changed PDF is saved under a numbered name so
    earlier exports are preserved without asking.
    """
    export_dir = db.get_setting("default_output_dir", "").strip()
    if not export_dir or not output_pdf.is_file():
        return None
    target_dir = Path(export_dir)
    export_pdf_name, collided = db.export_filename_for(project, ".pdf")
    preferred = target_dir / export_pdf_name
    dest = preferred
    kept_existing = False
    md_dest: Path | None = None
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            if _same_file_content(output_pdf, dest):
                ctx.log(f"Auto-export copy already up to date: {dest}")
            else:
                dest, already = _numbered_export_path(
                    target_dir, export_pdf_name, output_pdf
                )
                if already:
                    ctx.log(f"Auto-export copy already up to date: {dest}")
                else:
                    _atomic_copy_file(output_pdf, dest)
                    kept_existing = True
                    ctx.log(
                        f"Kept existing export {preferred}; saved finished PDF as new version {dest}"
                    )
        else:
            _atomic_copy_file(output_pdf, dest)
            if collided:
                ctx.log(
                    f"Another book shares '{db.pdf_filename_for(project['title'])}'; saved finished PDF to {dest}"
                )
            else:
                ctx.log(f"Saved finished PDF to {dest}")
        export_md = (
            bool(project["export_markdown"])
            if "export_markdown" in project.keys()
            else False
        )
        source_md = output_pdf.parent / "book.md"
        if export_md and source_md.is_file():
            md_name, _ = db.export_filename_for(project, ".md")
            md_preferred = target_dir / md_name
            pdf_version_match = (
                re.search(r" \((\d+)\)$", dest.stem) if dest != preferred else None
            )
            pdf_version = int(pdf_version_match.group(1)) if pdf_version_match else None
            if pdf_version is not None:
                md_path = Path(md_name)
                md_dest = target_dir / f"{md_path.stem} ({pdf_version}){md_path.suffix}"
                if md_dest.exists():
                    if _same_file_content(source_md, md_dest):
                        ctx.log(f"Auto-export Markdown already up to date: {md_dest}")
                    else:
                        md_dest, already = _numbered_export_path(
                            target_dir, md_name, source_md
                        )
                        if already:
                            ctx.log(
                                f"Auto-export Markdown already up to date: {md_dest}"
                            )
                        else:
                            _atomic_copy_file(source_md, md_dest)
                            kept_existing = True
                            ctx.log(
                                f"Kept existing Markdown {md_preferred}; saved new version {md_dest}"
                            )
                else:
                    _atomic_copy_file(source_md, md_dest)
                    ctx.log(f"Saved structured Markdown to {md_dest}")
            else:
                md_dest = md_preferred
                if md_dest.exists():
                    if _same_file_content(source_md, md_dest):
                        ctx.log(f"Auto-export Markdown already up to date: {md_dest}")
                    else:
                        md_dest, already = _numbered_export_path(
                            target_dir, md_name, source_md
                        )
                        if already:
                            ctx.log(
                                f"Auto-export Markdown already up to date: {md_dest}"
                            )
                        else:
                            _atomic_copy_file(source_md, md_dest)
                            kept_existing = True
                            ctx.log(
                                f"Kept existing Markdown {md_preferred}; saved new version {md_dest}"
                            )
                else:
                    _atomic_copy_file(source_md, md_dest)
                    ctx.log(f"Saved structured Markdown to {md_dest}")
        write_json(
            Path(project["root_dir"]) / "out" / "export.json",
            {
                "default_output_dir": str(target_dir.resolve()),
                "pdf": str(dest.resolve()),
                "md": str(md_dest.resolve()) if md_dest is not None else "",
                "kept_existing": kept_existing,
            },
        )
        return dest.resolve()
    except OSError as exc:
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
    proj_keys = set(project.keys()) if hasattr(project, "keys") else set(project)
    export_md = (
        bool(project["export_markdown"]) if "export_markdown" in proj_keys else False
    )
    revision = fingerprint(
        {
            "pipeline": 5,
            "runtime": runtime_versions(),
            "models": model_identity(),
            "raw": project["raw_hash"],
            "engine": engine,
            "languages": languages,
            "expectations": [p["expected_phrases"] for p in pages],
            "first_printed_page": project["first_printed_page"],
            "export_markdown": int(export_md),
        }
    )
    pdf_cache_valid = bool(
        getattr(ctx, "cache", False)
        and project["ocr_revision"] == revision
        and output_pdf.is_file()
        and file_hash(output_pdf) == project["output_hash"]
    )
    if pdf_cache_valid and _ocr_companions_valid(project, pages, revision, export_md):
        checkpoint(ctx)
        db.update_project(
            project_id,
            status="done",
            output_pdf=str(output_pdf),
            output_txt=str(root / "out/book.txt"),
            output_md=str(root / "out/book.md") if export_md else "",
        )
        _export_finished_pdf(project, output_pdf, ctx)
        ctx.progress(100, "Reused validated searchable PDF")
        return
    if pdf_cache_valid:
        ctx.log(
            "Published OCR companion files were missing, damaged or stale; rerunning OCR"
        )
    ctx.progress(10, f"OCR engine: {engine}, languages: {'+'.join(languages)}")
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ocr-", dir=root / "out") as directory:
        temporary = Path(directory)
        candidate = temporary / "book.pdf"
        sidecar = temporary / "book.txt"
        structured_dir = temporary / "structured"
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
            project, pages, failed_indexes, temporary, engine, languages, ctx, reader
        )
        structured_pages = _collect_structured_pages(structured_dir, len(pages))
        for replaced_idx in replacements:
            if 0 <= replaced_idx < len(structured_pages):
                structured_pages[replaced_idx] = []
        bookmarks = _extract_pdf_bookmarks(structured_pages)
        if replacements or bookmarks or project["first_printed_page"] is not None:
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
            if bookmarks:
                added_bookmarks = _set_pdf_bookmarks(writer, bookmarks)
                ctx.log(f"Added {added_bookmarks} PDF chapter bookmark(s)")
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
            sidecar.write_text(dehyphenate_text("\n\f\n".join(texts)), encoding="utf-8")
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
        md_temp = None
        if export_md:
            md_temp = temporary / "book.md"
            md_temp.write_text(
                _build_structured_markdown(
                    project["title"],
                    structured_pages,
                    texts,
                    pages,
                    project["first_printed_page"],
                ),
                encoding="utf-8",
            )
        companion_files = {
            "txt": {
                "sha256": file_hash(sidecar),
                "size": sidecar.stat().st_size,
            }
        }
        if md_temp is not None:
            companion_files["md"] = {
                "sha256": file_hash(md_temp),
                "size": md_temp.stat().st_size,
            }
        report_file = temporary / "report.json"
        report_payload = {
            "engine": engine,
            "language": languages,
            "pages": checks,
            "page_count": len(pages),
            "text_characters": sum(map(len, texts)),
            "ocr_revision": revision,
            "runtime": runtime_versions(),
            "model_identity": model_identity(),
            "companion_files": companion_files,
            "note": "Text counts are not OCR accuracy scores",
        }
        seal_report(report_payload)
        write_json(report_file, report_payload)
        # Publish the PDF last. If a viewer locks any sidecar, roll back already
        # promoted files rather than mixing a new PDF with old text/diagnostics.
        promote = [
            (sidecar, root / "out/book.txt"),
            (report_file, root / "out/report.json"),
            (candidate, output_pdf),
        ]
        if md_temp is not None:
            promote.insert(1, (md_temp, root / "out/book.md"))
        else:
            # Defer removing a stale Markdown export until the rest of the
            # publish transaction succeeds; rollback restores the snapshot.
            promote.append((None, root / "out/book.md"))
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
                if source is None:
                    destination.unlink(missing_ok=True)
                else:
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
    md_out = root / "out/book.md"
    db.update_project(
        project_id,
        output_pdf=str(output_pdf),
        output_txt=str(sidecar) if sidecar.exists() else "",
        output_md=str(md_out) if (export_md and md_out.exists()) else "",
        status="done",
        ocr_revision=revision,
        output_hash=file_hash(output_pdf),
    )
    save_manifest_safe(project_id, ctx.log)
    _export_finished_pdf(project, output_pdf, ctx)
    ctx.progress(100, f"Searchable PDF written: {output_pdf}")
