"""Run the whole pipeline on the synthetic sample pages."""

from __future__ import annotations

from pathlib import Path

from pypdf import PdfReader

from textbook_scanner import db, settings
from textbook_scanner.jobs import JobContext
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.ocr import run_ocr
from textbook_scanner.pipeline.preprocess import preprocess_project

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "sample_pages"


def main() -> None:
    settings.ensure_dirs()
    db.init_db()
    project_id = db.create_project(
        title="Smoke Test – Weimarer Republik",
        author="Test",
        source_dir=str(SAMPLE),
        page_size="a4",
    )
    db.update_project(project_id, flatfield_page=1, ocr_engine="rapidocr")
    project = db.get_project(project_id)
    log_path = Path(project["root_dir"]) / "logs" / "smoke.log"
    job_id = db.create_job(project_id, "smoke", str(log_path))
    ctx = JobContext(job_id, log_path)

    print(f"Project {project_id} at {project['root_dir']}")
    import_images(project_id, ctx)
    pages = db.list_pages(project_id)
    print(f"Imported {len(pages)} pages")
    preprocess_project(project_id, ctx)
    pages = db.list_pages(project_id)
    for page in pages:
        print(
            f"  page {page['page_no']}: {page['status']} {page['flags']} {page['width']}x{page['height']}"
        )
    build_pdf(project_id, ctx)
    raw = Path(project["root_dir"]) / "out" / "book_raw.pdf"
    print(f"Raw PDF: {raw.exists()} {raw.stat().st_size if raw.exists() else 0} bytes")
    run_ocr(project_id, ctx)
    out = Path(project["root_dir"]) / "out" / "book.pdf"
    print(f"OCR PDF: {out.exists()} {out.stat().st_size if out.exists() else 0} bytes")
    reader = PdfReader(str(out))
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    print("Pages:", len(reader.pages))
    print("Text chars:", len(text))
    print("---- text preview ----")
    print(text[:1200])


if __name__ == "__main__":
    main()
