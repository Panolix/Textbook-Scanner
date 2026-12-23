"""Compare OCR on selected real pages without replacing the book's text layer."""

import json
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from .. import db
from ..jobs import StageContext, JobCancelled
from ..provenance import (
    checkpoint,
    ocr_comparison_key,
    output_pages,
    read_json,
    write_json,
    project_for_job,
)
from ..qa import dehyphenate_text, phrase_check
from .preprocess import preprocess_project
from .build_pdf import build_pdf
from .ocr import choose_engine, ocr_document
from .prepare import ensure_import


def compare_ocr(project_id: int, ctx, selected: list[int] | None = None) -> None:
    project = project_for_job(project_id, ctx)
    if project is None:
        raise RuntimeError("Project not found")
    if selected:
        if (
            len(selected) > 10
            or any(type(page_no) is not int or page_no < 1 for page_no in selected)
            or len(set(selected)) != len(selected)
        ):
            raise ValueError(
                "Choose 1-10 distinct included page numbers for the comparison"
            )
        existing = output_pages(project, db.list_pages(project_id))
        if existing:
            valid_pages = {int(page["page_no"]) for page in existing}
            if any(page_no not in valid_pages for page_no in selected):
                raise ValueError("Choose 1-10 included page numbers for the comparison")
    old_status = project["status"]
    old_raw_hash = project["raw_hash"]
    ensure_import(project_id, ctx)
    preprocess_project(project_id, StageContext(ctx, 15, 35))
    build_pdf(project_id, StageContext(ctx, 35, 40))
    project = project_for_job(project_id, ctx)
    pages = output_pages(project)
    if not selected:
        if not pages:
            raise ValueError("No included pages to compare")
        if len(pages) >= 6:
            picks = [
                pages[max(1, len(pages) // 10)]["page_no"],
                pages[len(pages) // 2]["page_no"],
                pages[min(len(pages) - 2, int(len(pages) * 0.85))]["page_no"],
            ]
        else:
            picks = [
                pages[0]["page_no"],
                pages[len(pages) // 2]["page_no"],
                pages[-1]["page_no"],
            ]
        selected = list(dict.fromkeys(picks))
    samples = [
        (index, page) for index, page in enumerate(pages) if page["page_no"] in selected
    ]
    if not samples or len(samples) > 10 or len(samples) != len(set(selected)):
        raise ValueError("Choose 1–10 included page numbers for the comparison")
    root = Path(project["root_dir"])
    report = {
        "sample_pages": [p["page_no"] for _, p in samples],
        "comparison_key": ocr_comparison_key(project, pages),
        "engines": {},
        "note": "Text length is not accuracy. Expected-phrase checks cover only supplied ground truth.",
    }
    with tempfile.TemporaryDirectory(prefix=".compare-", dir=root / "out") as directory:
        temporary = Path(directory)
        writer = PdfWriter()
        raw = PdfReader(root / "out/book_raw.pdf")
        for index, _ in samples:
            writer.add_page(raw.pages[index])
        source = temporary / "sample.pdf"
        with source.open("wb") as stream:
            writer.write(stream)
        for engine, start, end in (("rapidocr", 40, 70), ("tesseract", 70, 99)):
            checkpoint(ctx)
            folder = temporary / engine
            folder.mkdir()
            candidate, sidecar = folder / "sample.pdf", folder / "sample.txt"
            t0 = time.perf_counter()
            try:
                ocr_document(
                    source,
                    candidate,
                    sidecar,
                    engine,
                    project["ocr_language"].split("+"),
                    StageContext(ctx, start, end),
                )
                elapsed = time.perf_counter() - t0
                reader = PdfReader(candidate)
                if len(reader.pages) != len(samples):
                    raise RuntimeError("Comparison engine returned an incomplete PDF")
                raw_texts = [page.extract_text() or "" for page in reader.pages]
                texts = [dehyphenate_text(text) for text in raw_texts]
                checks = [
                    dict(
                        page_no=page["page_no"],
                        characters=len(text),
                        words=len(text.split()),
                        text=text,
                        **phrase_check(raw_text, json.loads(page["expected_phrases"])),
                    )
                    for (_, page), raw_text, text in zip(
                        samples, raw_texts, texts, strict=True
                    )
                ]
                expected = sum(p["expected_phrases"] for p in checks)
                missing = sum(len(p["missing_phrases"]) for p in checks)
                report["engines"][engine] = {
                    "status": "done",
                    "pages": checks,
                    "characters": sum(p["characters"] for p in checks),
                    "words": sum(p["words"] for p in checks),
                    "duration_s": round(elapsed, 2),
                    "phrase_recall": (expected - missing) / expected
                    if expected
                    else None,
                }
                pdf_dest = root / "out" / f"compare-{engine}.pdf"
                txt_dest = root / "out" / f"compare-{engine}.txt"
                pdf_temp = pdf_dest.with_name(
                    f".{pdf_dest.name}-{uuid.uuid4().hex}.tmp"
                )
                txt_temp = txt_dest.with_name(
                    f".{txt_dest.name}-{uuid.uuid4().hex}.tmp"
                )
                try:
                    shutil.copy2(candidate, pdf_temp)
                    txt_temp.write_text("\n\f\n".join(texts), encoding="utf-8")
                    pdf_temp.replace(pdf_dest)
                    txt_temp.replace(txt_dest)
                finally:
                    pdf_temp.unlink(missing_ok=True)
                    txt_temp.unlink(missing_ok=True)
            except JobCancelled:
                raise
            except Exception as exc:
                report["engines"][engine] = {"status": "unavailable", "error": str(exc)}
    measured = {
        name: result["phrase_recall"]
        for name, result in report["engines"].items()
        if result["status"] == "done" and result["phrase_recall"] is not None
    }
    report["recommended_engine"] = (
        max(measured, key=measured.get)
        if len(measured) == 2 and len(set(measured.values())) > 1
        else None
    )
    checkpoint(ctx)
    write_json(root / "out/ocr-comparison.json", report)
    published = read_json(root / "out/report.json", {})
    engine_unchanged = project["ocr_engine"] != "auto" or (
        isinstance(published, dict)
        and published.get("engine") == choose_engine(project, pages)
    )
    db.update_project(
        project_id,
        status="done"
        if old_status == "done"
        and old_raw_hash == db.get_project(project_id)["raw_hash"]
        and engine_unchanged
        else "needs_ocr",
    )
    ctx.progress(100, "OCR comparison saved; the published book PDF was not replaced")
