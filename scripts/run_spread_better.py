"""Run one SD-card spread through the full pipeline for comparison."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from pypdf import PdfReader

from textbook_scanner import db, settings
from textbook_scanner.jobs import JobContext
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.ocr import run_ocr
from textbook_scanner.pipeline.preprocess import preprocess_project

ROOT = Path(r"C:\Users\panag\Documents\GitHub\textbook-scanner")
SOURCE = Path(os.environ.get("SOURCE_DIR", str(ROOT / "testdata" / "spread")))

dewarp = int(sys.argv[1]) if len(sys.argv) > 1 else 1
dpi = int(sys.argv[2]) if len(sys.argv) > 2 else 300
label = sys.argv[3] if len(sys.argv) > 3 else ("dewarp" if dewarp else "flat")

settings.ensure_dirs()
db.init_db()
project_id = db.create_project(
    f"DSCF3529 - {label}",
    "SD card test",
    str(SOURCE),
    page_size="a4",
)
db.update_project(
    project_id,
    split_spreads=1,
    smart_crop=1,
    auto_rotate=1,
    auto_wb=1,
    dewarp=dewarp,
    dpi=dpi,
    ocr_engine="rapidocr",
    ocr_language="deu",
)
project = db.get_project(project_id)
log_path = Path(project["root_dir"]) / "logs" / "run.log"
job_id = db.create_job(project_id, "run", str(log_path))
ctx = JobContext(job_id, log_path)
import_images(project_id, ctx)
preprocess_project(project_id, ctx)
for page in db.list_pages(project_id):
    print(
        "page",
        page["page_no"],
        page["status"],
        page["flags"],
        page["width"],
        page["height"],
    )
build_pdf(project_id, ctx)
run_ocr(project_id, ctx)
project = db.get_project(project_id)
pdf = Path(project["root_dir"]) / "out" / "book.pdf"
txt = Path(project["root_dir"]) / "out" / "book.txt"
print("PROJECT", project_id, project["root_dir"])
print("PDF", pdf, pdf.exists(), pdf.stat().st_size if pdf.exists() else 0)
if txt.exists():
    print("TEXT_CHARS", len(txt.read_text(encoding="utf-8")))
print("PDF_PAGES", len(PdfReader(str(pdf)).pages))
