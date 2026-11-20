"""Assemble processed page images into a PDF without re-encoding them."""

from __future__ import annotations

from pathlib import Path

import img2pdf

from .. import db
from ..jobs import JobContext


def build_pdf(project_id: int, ctx: JobContext) -> None:
    project = db.get_project(project_id)
    if project is None:
        raise RuntimeError("Project not found")
    pages = [
        page
        for page in db.list_pages(project_id)
        if page["work_path"] and Path(page["work_path"]).exists()
    ]
    if not pages:
        raise RuntimeError("No preprocessed pages yet. Run preprocessing first.")

    root = Path(project["root_dir"])
    output = root / "out" / "book_raw.pdf"
    output.parent.mkdir(parents=True, exist_ok=True)
    ctx.progress(10, f"Assembling {len(pages)} page(s)")
    with output.open("wb") as fh:
        img2pdf.convert(
            [str(path["work_path"]) for path in pages],
            outputstream=fh,
            title=project["title"],
            author=project["author"],
            subject="Digitized textbook",
            keywords="textbook, scan, OCR",
            creator="Textbook Scanner",
            producer="Textbook Scanner",
        )
    db.update_project(project_id, output_pdf=str(output), status="pdf_built")
    ctx.progress(100, f"PDF written: {output}")
