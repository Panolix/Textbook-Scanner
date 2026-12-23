"""Assemble processed page images into a PDF without re-encoding them."""

from __future__ import annotations

import uuid
from pathlib import Path

import img2pdf
from pypdf import PdfReader

from .. import db, settings
from ..jobs import JobContext
from ..provenance import (
    checkpoint,
    file_hash,
    output_pages,
    pdf_key,
    prep_key,
    project_for_job,
    reference_hash,
    reference_path,
    require_current_import,
    save_manifest_safe,
)


def write_image_pdf(destination: Path, project, images, *, page_boxes=None) -> None:
    long_mm = settings.page_long_edge_mm(
        project["page_size"], project["page_width_mm"], project["page_height_mm"]
    )
    image_paths = [str(image) for image in images]
    boxes = list(page_boxes) if page_boxes is not None else None
    if boxes is not None and len(boxes) != len(image_paths):
        raise ValueError("Page box count must match the image count")

    def page_layout(width_px, height_px, dpi):
        # JPEG JFIF rounds DPI to integers; preserve the physical long edge.
        scale = img2pdf.mm_to_pt(long_mm) / max(width_px, height_px)
        width, height = width_px * scale, height_px * scale
        return width, height, width, height

    if boxes is not None:
        box_iter = iter(boxes)

        def retry_layout(width_px, height_px, dpi):
            box_width, box_height = next(box_iter)
            box_width, box_height = float(box_width), float(box_height)
            if box_width <= 0 or box_height <= 0:
                raise ValueError("Page box dimensions must be positive")
            image_ratio = float(width_px) / float(height_px)
            box_ratio = box_width / box_height
            if image_ratio > box_ratio:
                image_width = box_width
                image_height = box_width / image_ratio
            else:
                image_width = box_height * image_ratio
                image_height = box_height
            return box_width, box_height, image_width, image_height

        layout = retry_layout
    else:
        layout = page_layout

    with destination.open("wb") as stream:
        img2pdf.convert(
            image_paths,
            outputstream=stream,
            title=project["title"],
            author=project["author"],
            subject="Digitized textbook",
            keywords="textbook, scan, OCR",
            creator="Textbook Scanner",
            producer="Textbook Scanner",
            layout_fun=layout,
        )


def build_pdf(project_id: int, ctx: JobContext) -> None:
    project = project_for_job(project_id, ctx)
    if project is None:
        raise RuntimeError("Project not found")
    require_current_import(project)
    checkpoint(ctx)
    imported = db.list_pages(project_id)
    pages = output_pages(project, imported)
    if not pages:
        raise RuntimeError("No preprocessed pages yet. Run preprocessing first.")
    calibration_hash = reference_hash(reference_path(project, imported))
    failed = [
        str(page["page_no"])
        for page in pages
        if page["status"] != "preprocessed"
        or not page["work_path"]
        or not Path(page["work_path"]).is_file()
        or not Path(page["source_path"]).is_file()
        or page["prep_revision"]
        != prep_key(project, page, calibration_hash=calibration_hash)
        or page["work_hash"] != file_hash(Path(page["work_path"]))
    ]
    if failed:
        raise RuntimeError(
            "Cannot build an incomplete book. Reprocess page(s): " + ", ".join(failed)
        )

    root = Path(project["root_dir"])
    output = root / "out" / "book_raw.pdf"
    output.parent.mkdir(parents=True, exist_ok=True)
    revision = pdf_key(project, pages)
    if (
        getattr(ctx, "cache", False)
        and project["pdf_revision"] == revision
        and output.is_file()
        and file_hash(output) == project["raw_hash"]
    ):
        if len(PdfReader(output).pages) == len(pages):
            ctx.progress(100, "Reused validated image-only PDF")
            return
    ctx.progress(10, f"Assembling {len(pages)} page(s)")
    temporary = output.with_name(f".book_raw-{uuid.uuid4().hex}.pdf")
    try:
        write_image_pdf(temporary, project, (page["work_path"] for page in pages))
        if len(PdfReader(temporary).pages) != len(pages):
            raise RuntimeError("PDF page count does not match the complete book")
        checkpoint(ctx)
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    db.update_project(
        project_id,
        pdf_revision=revision,
        raw_hash=file_hash(output),
        status="pdf_built",
    )
    save_manifest_safe(project_id, ctx.log)
    ctx.progress(100, f"PDF written: {output}")
