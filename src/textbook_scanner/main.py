"""FastAPI app: local textbook image -> searchable PDF pipeline."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, settings
from .doctor import doctor_status
from .jobs import JobContext, manager, StageContext
from .pipeline.build_pdf import build_pdf
from .pipeline.calibration import MAX_UPLOAD_BYTES, geometry_path, store_reference
from .pipeline.import_images import import_images
from .pipeline.ocr import run_ocr
from .pipeline.preprocess import preprocess_project


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    db.init_db()
    db.fail_running_jobs()
    yield


app = FastAPI(title="Textbook Scanner", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=settings.STATIC_DIR), name="static")
templates = Jinja2Templates(directory=settings.TEMPLATES_DIR)
# Flags that deserve the user's attention get an amber chip; routine
# provenance flags stay neutral.
templates.env.tests["attention"] = lambda value: bool(
    re.search(r"low_|error|failed|mismatch|review", str(value))
)


def run_full_pipeline(project_id: int, ctx: JobContext) -> None:
    """Preprocess, assemble and OCR in one job, with one progress bar."""
    stages = (
        ("Preprocess", 2, 55, preprocess_project),
        ("Build PDF", 55, 68, build_pdf),
        ("OCR", 68, 100, run_ocr),
    )
    for name, start, end, func in stages:
        ctx.log(f"--- {name} ---")
        func(project_id, StageContext(ctx, start, end))
        ctx.progress(end, f"{name} done")


JOBS = {
    "process": run_full_pipeline,
    "import": import_images,
    "preprocess": preprocess_project,
    "pdf": build_pdf,
    "ocr": run_ocr,
}


def redirect_project(
    project_id: int, message: str = "", level: str = "ok"
) -> RedirectResponse:
    url = f"/projects/{project_id}"
    if message:
        url += f"?msg={quote(message)}&level={quote(level)}"
    return RedirectResponse(url, status_code=303)


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    projects = db.list_projects()
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "projects": projects,
            "checks": doctor_status(),
            "page_sizes": settings.PAGE_SIZES,
        },
    )


def page_shape(
    page_size: str, width: str, height: str
) -> tuple[str, float | None, float | None]:
    """Normalise the page-shape form fields.

    auto   -> keep the proportions measured from the photos
    a4/a5  -> known paper size
    custom -> the width/height the user measured, in mm
    """
    if page_size == "auto":
        return "auto", None, None
    if page_size == "custom":
        try:
            width_mm = float(width)
            height_mm = float(height)
        except (TypeError, ValueError):
            return "custom", None, None
        if not (100 <= width_mm <= 500 and 100 <= height_mm <= 500):
            return "custom", None, None
        return "custom", width_mm, height_mm
    if page_size in settings.PAGE_SIZES:
        return page_size, None, None
    return "a4", None, None


@app.post("/projects")
def create_project_route(
    title: str = Form(...),
    author: str = Form(""),
    source_dir: str = Form(""),
    language: str = Form("de-DE"),
    page_size: str = Form("auto"),
):
    title = title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title is required")
    page_size = (
        page_size if page_size in settings.PAGE_SIZES or page_size == "auto" else "a4"
    )
    project_id = db.create_project(
        title=title,
        author=author,
        source_dir=source_dir,
        language=language,
        page_size=page_size,
    )
    return redirect_project(project_id, "Project created")


@app.get("/projects/{project_id}", response_class=HTMLResponse)
def project_detail(request: Request, project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    pages = db.list_pages(project_id)
    job = db.latest_job(project_id)
    out_dir = Path(project["root_dir"]) / "out"
    return templates.TemplateResponse(
        request,
        "project.html",
        {
            "project": project,
            "pages": pages,
            "job": job,
            "checks": doctor_status(),
            "max_page": max((p["page_no"] for p in pages), default=0),
            "page_sizes": settings.PAGE_SIZES,
            "pdf_exists": (out_dir / "book.pdf").exists(),
            "raw_exists": (out_dir / "book_raw.pdf").exists(),
            "txt_exists": (out_dir / "book.txt").exists(),
            "reference_wb_only_count": sum(
                "reference_wb_only" in page["flags"] for page in pages
            ),
            "calibration_needs_reimport": bool(project["flatfield_path"])
            and any(
                ("split_spread" in page["flags"] or "single_page" in page["flags"])
                and not geometry_path(Path(page["source_path"])).exists()
                for page in pages
            ),
        },
    )


@app.post("/projects/{project_id}/settings")
def save_settings(
    project_id: int,
    source_dir: str = Form(""),
    flatfield_page: str | None = Form(None),
    split_spreads: str = Form(""),
    page_size: str = Form("auto"),
    page_width_mm: str = Form(""),
    page_height_mm: str = Form(""),
    dpi: int = Form(300),
    ocr_engine: str = Form("auto"),
    ocr_language: str = Form("deu"),
    auto_wb: str = Form(""),
    auto_rotate: str = Form(""),
    smart_crop: str = Form(""),
    dewarp: str = Form(""),
    smart_dewarp: str = Form(""),
    start_import: str = Form(""),
):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    page_size, width_mm, height_mm = page_shape(
        page_size, page_width_mm, page_height_mm
    )
    if page_size == "custom" and (width_mm is None or height_mm is None):
        return redirect_project(
            project_id,
            "Custom size needs a width and height between 100 and 500 mm",
            "error",
        )
    db.update_project(
        project_id,
        source_dir=source_dir.strip(),
        flatfield_page=(
            project["flatfield_page"]
            if flatfield_page is None
            else int(flatfield_page)
            if flatfield_page.strip()
            else None
        ),
        split_spreads=1 if split_spreads == "on" else 0,
        page_size=page_size,
        page_width_mm=width_mm,
        page_height_mm=height_mm,
        dpi=max(150, min(600, dpi)),
        ocr_engine=ocr_engine
        if ocr_engine in ("auto", "tesseract", "rapidocr")
        else "auto",
        ocr_language=ocr_language
        if ocr_language in ("deu", "deu+eng", "eng")
        else "deu",
        auto_wb=1 if auto_wb == "on" else 0,
        auto_rotate=1 if auto_rotate == "on" else 0,
        smart_crop=1 if smart_crop == "on" else 0,
        dewarp=1 if dewarp == "on" else 0,
        smart_dewarp=1 if smart_dewarp == "on" else 0,
    )
    if start_import == "1":
        if not source_dir.strip():
            return redirect_project(project_id, "Set a source folder first", "error")
        manager.start(project_id, "import", import_images)
        return redirect_project(project_id, "Import started")
    return redirect_project(project_id, "Settings saved")


@app.post("/projects/{project_id}/calibration")
def upload_calibration(
    project_id: int,
    white_sheet: UploadFile | None = File(default=None),
):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if db.has_active_job(project_id):
        return redirect_project(
            project_id,
            "Wait for the current job to finish before changing the reference",
            "error",
        )
    if white_sheet is None or not white_sheet.filename:
        return redirect_project(project_id, "Choose a white-sheet photo first", "error")
    try:
        contents = white_sheet.file.read(MAX_UPLOAD_BYTES + 1)
        if len(contents) > MAX_UPLOAD_BYTES:
            raise ValueError("Choose a white-sheet photo smaller than 64 MB")
        path = store_reference(Path(project["root_dir"]), contents)
    except ValueError as exc:
        return redirect_project(project_id, str(exc), "error")
    finally:
        white_sheet.file.close()
    filename = Path(white_sheet.filename.replace("\\", "/")).name
    db.update_project(
        project_id,
        flatfield_path=str(path),
        flatfield_name=filename,
        flatfield_hash=hashlib.sha256(contents).hexdigest(),
        flatfield_page=None,
        status="calibration_changed",
    )
    return redirect_project(
        project_id,
        "White-sheet reference saved separately. Process the book to apply it",
    )


@app.post("/projects/{project_id}/calibration/remove")
def remove_calibration(project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if db.has_active_job(project_id):
        return redirect_project(
            project_id,
            "Wait for the current job to finish before changing the reference",
            "error",
        )
    db.update_project(
        project_id,
        flatfield_path="",
        flatfield_name="",
        flatfield_hash="",
        flatfield_page=None,
        status="calibration_changed",
    )
    # Only the app-owned calibration file is removed, never an external photo.
    (Path(project["root_dir"]) / "calibration" / "white-sheet.jpg").unlink(
        missing_ok=True
    )
    return redirect_project(
        project_id, "Reference removed. Process the book to update the PDF"
    )


@app.get("/projects/{project_id}/calibration/preview")
def calibration_preview(project_id: int):
    project = db.get_project(project_id)
    if project is None or not project["flatfield_path"]:
        raise HTTPException(status_code=404, detail="No white-sheet reference")
    path = Path(project["root_dir"]) / "calibration" / "white-sheet.jpg"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Reference image not found")
    return FileResponse(path)


@app.post("/projects/{project_id}/jobs/{kind}")
def start_job(project_id: int, kind: str):
    if kind not in JOBS:
        raise HTTPException(status_code=404, detail="Unknown job")
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if kind == "import" and not project["source_dir"]:
        raise HTTPException(status_code=400, detail="Set a source folder first")
    job_id = manager.start(project_id, kind, JOBS[kind])
    return JSONResponse({"job_id": job_id})


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    log_tail = ""
    log_path = Path(job["log_path"]) if job["log_path"] else None
    if log_path and log_path.exists():
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            log_tail = "\n".join(lines[-120:])
        except Exception:
            log_tail = ""
    return {
        "id": job["id"],
        "status": job["status"],
        "progress": job["progress"],
        "message": job["message"],
        "log": log_tail,
        "kind": job["kind"],
    }


@app.get("/projects/{project_id}/pages", response_class=HTMLResponse)
def pages_partial(request: Request, project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return templates.TemplateResponse(
        request,
        "partials/pages.html",
        {"project": project, "pages": db.list_pages(project_id)},
    )


@app.get("/projects/{project_id}/page/{page_no}/{kind}")
def page_image(project_id: int, page_no: int, kind: str):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    page = db.get_page(project_id, page_no)
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found")
    if kind == "source":
        path = Path(page["source_path"])
    elif kind == "work":
        path = (
            Path(page["work_path"]) if page["work_path"] else Path(page["source_path"])
        )
    elif kind == "thumb":
        path = (
            Path(page["thumb_path"])
            if page["thumb_path"]
            else Path(page["source_path"])
        )
    elif kind == "before_dewarp":
        path = (
            Path(project["root_dir"]) / "work" / f"page_{page_no:04d}_before_dewarp.jpg"
        )
    else:
        raise HTTPException(status_code=404, detail="Unknown image kind")
    if not path.exists():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(path)


@app.get("/api/projects/{project_id}/pages/{page_no}/dewarp")
def dewarp_report(project_id: int, page_no: int):
    project = db.get_project(project_id)
    if project is None or db.get_page(project_id, page_no) is None:
        raise HTTPException(status_code=404, detail="Page not found")
    path = Path(project["root_dir"]) / "work" / f"page_{page_no:04d}.dewarp.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No curl correction report")
    return JSONResponse(json.loads(path.read_text(encoding="utf-8")))


@app.get("/projects/{project_id}/output/{filename}")
def output_file(project_id: int, filename: str):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["root_dir"]).resolve()
    path = (root / "out" / filename).resolve()
    if root not in path.parents or not path.exists() or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path)


@app.get("/projects/{project_id}/logs/{job_id}")
def job_log(project_id: int, job_id: str):
    job = db.get_job(job_id)
    if job is None or job["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Log not found")
    path = Path(job["log_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Log not found")
    return FileResponse(path, media_type="text/plain")
