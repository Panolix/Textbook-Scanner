"""Run the full pipeline on real German OER worksheet pages."""

from __future__ import annotations

from pathlib import Path

from pypdf import PdfReader

from textbook_scanner import db, settings
from textbook_scanner.jobs import JobContext
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.ocr import run_ocr
from textbook_scanner.pipeline.preprocess import preprocess_project

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "test_pages"


def main() -> None:
    settings.ensure_dirs()
    db.init_db()
    project_id = db.create_project(
        title="Real German OER pages",
        author="segu Geschichte / CC BY-SA 4.0",
        source_dir=str(SOURCE),
        page_size="a4",
    )
    db.update_project(project_id, flatfield_page=None, ocr_engine="rapidocr")
    project = db.get_project(project_id)
    log_path = Path(project["root_dir"]) / "logs" / "real_test.log"
    job_id = db.create_job(project_id, "real_test", str(log_path))
    ctx = JobContext(job_id, log_path)

    print("project", project_id, project["root_dir"])
    import_images(project_id, ctx)
    pages = db.list_pages(project_id)
    print("imported", len(pages))
    preprocess_project(project_id, ctx)
    pages = db.list_pages(project_id)
    for page in pages:
        print(
            f"  {page['source_name']} -> {page['status']} {page['flags']} "
            f"{page['width']}x{page['height']}"
        )
    build_pdf(project_id, ctx)
    run_ocr(project_id, ctx)
    out = Path(project["root_dir"]) / "out" / "book.pdf"
    txt = Path(project["root_dir"]) / "out" / "book.txt"
    reader = PdfReader(str(out))
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    (ROOT / "data" / "real_text.txt").write_text(text, encoding="utf-8")
    print(
        "PDF",
        out.exists(),
        out.stat().st_size,
        "pages",
        len(reader.pages),
        "chars",
        len(text),
    )
    print("sidecar", txt.exists(), txt.stat().st_size if txt.exists() else 0)
    for i, page in enumerate(text.split("\f")):
        print(f"  text page {i + 1}: {len(page)} chars: {repr(page[:120])}")


if __name__ == "__main__":
    main()
