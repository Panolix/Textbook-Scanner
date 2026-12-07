"""FastAPI app: local textbook image -> searchable PDF pipeline."""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from contextlib import asynccontextmanager
from functools import wraps
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, StrictBool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import db, settings
from .app_lock import AppLock
from .backups import export_project, restore_project
from .doctor import doctor_status
from .jobs import JobContext, ProjectBusy, StageContext, manager
from .pipeline.build_pdf import build_pdf
from .pipeline.calibration import MAX_UPLOAD_BYTES, geometry_path, store_reference
from .pipeline.compare import compare_ocr
from .pipeline.import_images import import_images, load_rgb
from .pipeline.ocr import run_ocr
from .pipeline.prepare import ensure_import
from .pipeline.preprocess import preprocess_project
from .provenance import (
    checkpoint,
    curl_enabled,
    dewarp_paths,
    import_config,
    ocr_comparison_key,
    output_pages,
    parse_json,
    read_json,
    save_manifest,
    write_json,
)
from .versions import model_identity, runtime_versions


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    with AppLock(settings.DATA_DIR):
        db.init_db()
        db.fail_running_jobs()
        try:
            yield
        finally:
            manager.cancel_all()


app = FastAPI(title="Textbook Scanner", lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
)


@app.middleware("http")
async def same_origin_edits(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and origin:
        parsed = urlsplit(origin)
        if (parsed.scheme, parsed.netloc) != (request.url.scheme, request.url.netloc):
            return JSONResponse(
                {"detail": "Cross-origin changes to the local scanner are not allowed"},
                status_code=403,
            )
    return await call_next(request)


app.mount("/static", StaticFiles(directory=settings.STATIC_DIR), name="static")
templates = Jinja2Templates(directory=settings.TEMPLATES_DIR)
templates.env.globals["app_version"] = runtime_versions()["textbook-scanner"]
# Flags that deserve the user's attention get an amber chip; routine
# provenance flags stay neutral.
templates.env.tests["attention"] = lambda value: bool(
    re.search(r"low_|error|failed|mismatch|review|unavailable|pending", str(value))
)


def run_full_pipeline(project_id: int, ctx: JobContext) -> None:
    """Preprocess, assemble and OCR in one job, with one progress bar."""
    project = db.get_project(project_id)
    ensure_import(project_id, ctx)
    stages = (
        ("Preprocess", 15, 55, preprocess_project),
        ("Build PDF", 55, 68, build_pdf),
        ("OCR", 68, 100, run_ocr),
    )
    for name, start, end, func in stages:
        checkpoint(ctx)
        ctx.log(f"--- {name} ---")
        started = time.monotonic()
        func(project_id, StageContext(ctx, start, end))
        ctx.metrics["timings"][name] = round(time.monotonic() - started, 3)
        ctx.progress(end, f"{name} done")
    report = Path(project["root_dir"]) / "out" / "report.json"
    data = read_json(report, {})
    if not isinstance(data, dict):
        data = {}
    data["pipeline"] = ctx.metrics
    data["runtime"] = runtime_versions()
    data["model_identity"] = model_identity()
    try:
        write_json(report, data)
    except Exception as exc:  # noqa: BLE001 - diagnostics must not hide a good PDF
        ctx.log(f"Report update failed: {exc}")


JOBS = {
    "process": run_full_pipeline,
    "import": import_images,
    "preprocess": preprocess_project,
    "pdf": build_pdf,
    "ocr": run_ocr,
    "compare": compare_ocr,
}


def redirect_project(
    project_id: int, message: str = "", level: str = "ok"
) -> RedirectResponse:
    url = f"/projects/{project_id}"
    if message:
        url += f"?msg={quote(message)}&level={quote(level)}"
    return RedirectResponse(url, status_code=303)


def guarded_edit(func):
    @wraps(func)
    def guarded(*args, **kwargs):
        project_id = kwargs.get("project_id", args[0] if args else None)
        is_ajax = bool(kwargs.get("ajax"))
        try:
            with manager.edit(project_id):
                result = func(*args, **kwargs)
                if db.get_project(project_id) is not None:
                    try:
                        save_manifest(project_id)
                    except Exception as exc:  # noqa: BLE001 - edit already committed
                        warning = (
                            "Saved, but project metadata could not be updated: "
                            + str(exc)[:300]
                        )
                        if is_ajax and isinstance(result, JSONResponse):
                            body = json.loads(result.body.decode("utf-8"))
                            body["warning"] = warning
                            return JSONResponse(body, status_code=result.status_code)
                        return redirect_project(project_id, warning, "error")
                return result
        except ProjectBusy as exc:
            if is_ajax:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return redirect_project(project_id, str(exc), "error")

    return guarded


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
    split_spreads: str = Form(""),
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
    ocr_language = "deu+eng" if language == "de-DE+en-US" else "deu"
    db.update_project(
        project_id,
        split_spreads=1 if split_spreads == "on" else 0,
        ocr_language=ocr_language,
    )
    return redirect_project(project_id, "Project created")


@app.post("/projects/restore")
def restore_book(backup: UploadFile = File(...)):
    try:
        with manager._lock:
            pid = restore_project(backup.file)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        backup.file.close()
    return redirect_project(pid, "Backup verified and restored as a new book")


@app.get("/projects/{project_id}/backup")
@guarded_edit
def backup_book(project_id: int):
    if db.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        backup = export_project(project_id)
    except (OSError, ValueError) as exc:
        return redirect_project(project_id, str(exc), "error")
    return FileResponse(
        backup,
        media_type="application/zip",
        filename="textbook-backup.zip",
    )


@app.get("/projects/{project_id}", response_class=HTMLResponse)
def project_detail(request: Request, project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    pages = db.list_pages(project_id)
    job = db.latest_job(project_id)
    out_dir = Path(project["root_dir"]) / "out"
    report_data = read_json(out_dir / "report.json", {})
    report_runtime = (
        report_data.get("runtime") if isinstance(report_data, dict) else None
    )
    ocr_checks = published_ocr_checks(project, report_data)
    comparison = read_json(out_dir / "ocr-comparison.json")
    comparison_current = (
        isinstance(comparison, dict)
        and project["status"] in ("done", "needs_ocr", "pdf_built")
        and comparison.get("comparison_key")
        == ocr_comparison_key(project, output_pages(project, pages))
    )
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
            "stale_output": project["status"] != "done"
            or not project["ocr_revision"]
            or report_runtime != runtime_versions(),
            "comparison": comparison
            if isinstance(comparison, dict)
            and isinstance(comparison.get("engines"), dict)
            else None,
            "comparison_current": comparison_current,
            "ocr_checks": ocr_checks,
            "included_count": sum(not p["excluded"] for p in pages),
            "flagged_count": sum(
                not p["excluded"]
                and (
                    ocr_checks.get(p["page_no"], {}).get("warning")
                    in ("no_text", "low_text")
                    or (
                        not p["approved"]
                        and (
                            p["status"] == "error"
                            or templates.env.tests["attention"](p["flags"])
                        )
                    )
                )
                for p in pages
            ),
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
@guarded_edit
def save_settings(
    project_id: int,
    ajax: bool = False,
    source_dir: str = Form(""),
    flatfield_page: str | None = Form(None),
    split_spreads: str = Form(""),
    page_size: str = Form("auto"),
    page_width_mm: str = Form(""),
    page_height_mm: str = Form(""),
    dpi: int = Form(300),
    ocr_engine: str = Form("auto"),
    ocr_language: str = Form("deu"),
    first_printed_page: str | None = Form(None),
    auto_wb: str = Form(""),
    level_lighting: str = Form(""),
    auto_rotate: str = Form(""),
    smart_crop: str = Form(""),
    dewarp: str = Form(""),
    smart_dewarp: str = Form(""),
    start_import: str = Form(""),
):
    def fail(message: str, status_code: int = 400):
        if ajax:
            raise HTTPException(status_code=status_code, detail=message)
        return redirect_project(project_id, message, "error")

    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if db.has_active_job(project_id):
        return fail("Wait for the current job before changing settings", 409)
    page_size, width_mm, height_mm = page_shape(
        page_size, page_width_mm, page_height_mm
    )
    if page_size == "custom" and (width_mm is None or height_mm is None):
        return fail("Custom size needs a width and height between 100 and 500 mm")
    pages = db.list_pages(project_id)
    if flatfield_page is None:
        flatfield_value = project["flatfield_page"]
    elif flatfield_page.strip():
        try:
            flatfield_value = int(flatfield_page)
        except ValueError:
            return fail("Flat-field page must be a number")
    else:
        flatfield_value = None
    if flatfield_value is not None:
        if flatfield_value < 1:
            return fail("Flat-field page must be a positive page number")
        if pages and not any(page["page_no"] == flatfield_value for page in pages):
            return fail("That flat-field page does not exist")
    printed = project["first_printed_page"]
    if first_printed_page is not None:
        value = first_printed_page.strip()
        if value and (not re.fullmatch(r"[0-9]{1,6}", value) or int(value) < 1):
            return fail("First printed page must be between 1 and 999999")
        printed = int(value) if value else None
    db.update_project(
        project_id,
        source_dir=source_dir.strip(),
        flatfield_page=flatfield_value,
        split_spreads=1 if split_spreads == "on" else 0,
        page_size=page_size,
        page_width_mm=width_mm,
        page_height_mm=height_mm,
        dpi=max(150, min(600, dpi)),
        first_printed_page=printed,
        ocr_engine=ocr_engine
        if ocr_engine in ("auto", "tesseract", "rapidocr")
        else "auto",
        ocr_language=ocr_language
        if ocr_language in ("deu", "deu+eng", "eng")
        else "deu",
        auto_wb=1 if auto_wb == "on" else 0,
        level_lighting=1 if level_lighting == "on" else 0,
        auto_rotate=1 if auto_rotate == "on" else 0,
        smart_crop=1 if smart_crop == "on" else 0,
        dewarp=1 if dewarp == "on" else 0,
        smart_dewarp=1 if smart_dewarp == "on" else 0,
    )
    updated = db.get_project(project_id)
    if pages:
        if (
            import_config(project) != import_config(updated)
            or project["source_dir"] != updated["source_dir"]
        ):
            db.update_project(
                project_id,
                status="needs_import",
                import_config=project["import_config"] or import_config(project),
            )
        elif any(
            project[key] != updated[key]
            for key in (
                "dpi",
                "auto_wb",
                "level_lighting",
                "dewarp",
                "smart_dewarp",
                "flatfield_page",
            )
        ) or (
            any(curl_enabled(updated, page) for page in pages)
            and project["ocr_language"] != updated["ocr_language"]
        ):
            db.update_project(project_id, status="needs_preprocess")
        elif any(
            project[key] != updated[key]
            for key in ("ocr_engine", "ocr_language", "first_printed_page")
        ):
            db.update_project(project_id, status="needs_ocr")
    if start_import == "1":
        if not source_dir.strip():
            return fail("Set a source folder first")
        job_id = manager.start(project_id, "import", import_images)
        if ajax:
            return JSONResponse({"ok": True, "job_id": job_id})
        return redirect_project(project_id, "Import started")
    if ajax:
        current = db.get_project(project_id)
        return JSONResponse({"ok": True, "status": current["status"] if current else ""})
    return redirect_project(project_id, "Settings saved")


@app.post("/projects/{project_id}/calibration")
@guarded_edit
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
@guarded_edit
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
def start_job(project_id: int, kind: str, force: bool = False):
    if kind not in JOBS:
        raise HTTPException(status_code=404, detail="Unknown job")
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if kind == "import" and not project["source_dir"]:
        raise HTTPException(status_code=400, detail="Set a source folder first")
    try:

        def run(pid, ctx):
            ctx.cache = not force
            JOBS[kind](pid, ctx)

        job_id = manager.start(project_id, kind, run)
    except ProjectBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JSONResponse({"job_id": job_id})


@app.get("/api/projects/{project_id}/status")
def project_status(project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    job = db.latest_job(project_id)
    return {
        "status": project["status"],
        "pages": len(db.list_pages(project_id)),
        "job": {
            key: job[key] for key in ("id", "status", "kind", "progress", "message")
        }
        if job
        else None,
    }


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    log_tail = ""
    log_path = Path(job["log_path"]) if job["log_path"] else None
    if log_path and log_path.exists():
        try:
            with log_path.open("rb") as stream:
                stream.seek(max(0, log_path.stat().st_size - 65536))
                lines = stream.read().decode("utf-8", errors="replace").splitlines()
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
        "cancel_requested": bool(job["cancel_requested"]),
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
    }


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    if db.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found")
    manager.cancel(job_id)
    return {"cancel_requested": True}


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pages: list[int] = []


class EngineSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    engine: Literal["auto", "rapidocr", "tesseract"]


@app.post("/api/projects/{project_id}/engine")
def choose_engine(project_id: int, choice: EngineSelection):
    warning = None
    try:
        with manager.edit(project_id):
            if db.get_project(project_id) is None:
                raise HTTPException(status_code=404, detail="Project not found")
            db.update_project(project_id, ocr_engine=choice.engine, status="needs_ocr")
            try:
                save_manifest(project_id)
            except Exception as exc:  # noqa: BLE001 - engine choice is committed
                warning = (
                    "Engine saved, but project metadata could not be updated: "
                    + str(exc)[:300]
                )
    except ProjectBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    result = {"engine": choice.engine}
    if warning:
        result["warning"] = warning
    return result


@app.post("/api/projects/{project_id}/compare")
def start_comparison(project_id: int, options: ComparisonRequest):
    if db.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if len(options.pages) > 10:
        raise HTTPException(status_code=400, detail="Compare at most 10 pages")
    try:
        job = manager.start(
            project_id, "compare", lambda pid, ctx: compare_ocr(pid, ctx, options.pages)
        )
    except ProjectBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job_id": job}


@app.get("/api/projects/{project_id}/comparison")
def comparison_report(project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    path = Path(project["root_dir"]) / "out/ocr-comparison.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No OCR comparison yet")
    data = read_json(path)
    if data is None:
        raise HTTPException(status_code=422, detail="OCR comparison is unreadable")
    return JSONResponse(data)


@app.get("/projects/{project_id}/pages", response_class=HTMLResponse)
def pages_partial(request: Request, project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return templates.TemplateResponse(
        request,
        "partials/pages.html",
        {
            "project": project,
            "pages": db.list_pages(project_id),
            "ocr_checks": published_ocr_checks(project),
        },
    )


def published_ocr_checks(project, report=None) -> dict:
    if project["status"] != "done" or not project["ocr_revision"]:
        return {}
    if report is None:
        report = read_json(Path(project["root_dir"]) / "out/report.json")
    if (
        not isinstance(report, dict)
        or report.get("ocr_revision") != project["ocr_revision"]
    ):
        return {}
    pages = report.get("pages")
    return (
        {
            page["page_no"]: page
            for page in pages
            if isinstance(page, dict) and type(page.get("page_no")) is int
        }
        if isinstance(pages, list)
        else {}
    )


class PageEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    rotation: Literal[0, 90, 180, 270] | None = None
    crop: list[float] | None = None
    excluded: StrictBool | None = None
    approved: StrictBool | None = None
    move: Literal["up", "down"] | None = None
    split: float | None = None
    expected_phrases: list[str] | None = None
    curl: Literal["inherit", "on", "off"] | None = None
    reset: StrictBool = False


@app.get("/api/projects/{project_id}/pages/{page_no}")
def page_metadata(project_id: int, page_no: int):
    page = db.get_page(project_id, page_no)
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found")
    base = f"/projects/{project_id}/page/{page_no}"
    project = db.get_project(project_id)
    root = Path(project["root_dir"])
    before, report_file = dewarp_paths(root, page)
    report = read_json(report_file) if report_file.is_file() else None
    crop = parse_json(page["crop_override"], [0, 0, 1, 1])
    if not isinstance(crop, list) or len(crop) != 4:
        crop = [0, 0, 1, 1]
    phrases = parse_json(page["expected_phrases"], [])
    if not isinstance(phrases, list):
        phrases = []
    return {
        "page_no": page_no,
        "name": page["source_name"],
        "status": page["status"],
        "flags": page["flags"].split(","),
        "excluded": bool(page["excluded"]),
        "approved": bool(page["approved"]),
        "rotation": page["rotation_override"],
        "crop": crop,
        "expected_phrases": phrases,
        "curl": page["curl_override"],
        "ocr_check": published_ocr_checks(project).get(page_no, {}),
        "side": page["side"],
        "dewarp": report,
        "images": {
            "original": base + "/original",
            "source": base + "/source",
            "work": base + "/work",
            "camera": base + "/camera" if page["original_path"] else None,
            "before": base + "/before_dewarp"
            if before.is_file() and "smart_dewarped" in page["flags"]
            else None,
        },
    }


@app.post("/api/projects/{project_id}/pages/approve-all")
def approve_all_pages(project_id: int):
    warning = None
    try:
        with manager.edit(project_id):
            if db.get_project(project_id) is None:
                raise HTTPException(status_code=404, detail="Project not found")
            updated = 0
            for page in db.list_pages(project_id):
                if (
                    not page["excluded"]
                    and page["status"] == "preprocessed"
                    and not page["approved"]
                ):
                    db.update_page(page["id"], approved=1)
                    updated += 1
            try:
                save_manifest(project_id)
            except Exception as exc:  # noqa: BLE001 - approvals are committed
                warning = (
                    "Approvals saved, but project metadata could not be updated: "
                    + str(exc)[:300]
                )
    except ProjectBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    result = {"approved_count": updated}
    if warning:
        result["warning"] = warning
    return result


@app.post("/api/projects/{project_id}/pages/{page_no}")
def edit_page(project_id: int, page_no: int, edit: PageEdit):
    warning = None
    try:
        with manager.edit(project_id):
            page = db.get_page(project_id, page_no)
            if page is None:
                raise HTTPException(status_code=404, detail="Page not found")
            updates = {}
            status = None
            if edit.rotation is not None or edit.reset:
                updates["rotation_override"] = edit.rotation or 0
                status = "needs_preprocess"
            if edit.curl is not None and edit.curl != page["curl_override"]:
                updates["curl_override"] = edit.curl
                status = "needs_preprocess"
            if "crop" in edit.model_fields_set or edit.reset:
                crop = edit.crop
                if crop is not None and (
                    len(crop) != 4
                    or not 0 <= crop[0] < crop[2] <= 1
                    or not 0 <= crop[1] < crop[3] <= 1
                    or min(crop[2] - crop[0], crop[3] - crop[1]) < 0.02
                ):
                    raise HTTPException(
                        status_code=400,
                        detail="Crop needs left/top/right/bottom fractions between 0 and 1, with at least 2% width and height",
                    )
                updates["crop_override"] = json.dumps(crop) if crop is not None else ""
                status = "needs_preprocess"
            if edit.excluded is not None:
                updates["excluded"] = int(edit.excluded)
                status = status or "needs_pdf"
            if edit.approved is not None:
                if edit.approved and page["status"] != "preprocessed":
                    raise HTTPException(
                        status_code=409,
                        detail="Fix or exclude this failed page instead of approving it",
                    )
                updates["approved"] = int(edit.approved)
            if edit.expected_phrases is not None:
                phrases = [
                    text.strip() for text in edit.expected_phrases if text.strip()
                ]
                if len(phrases) > 32 or any(len(text) > 500 for text in phrases):
                    raise HTTPException(
                        status_code=400,
                        detail="Use up to 32 expected phrases, at most 500 characters each",
                    )
                updates["expected_phrases"] = json.dumps(phrases, ensure_ascii=False)
                status = status or "needs_ocr"
            if edit.split is not None:
                if (
                    not 0.05 <= edit.split <= 0.95
                    or not page["original_hash"]
                    or page["side"] == "single"
                ):
                    raise HTTPException(
                        status_code=400,
                        detail="Split override needs an imported spread and a fold position between 5% and 95%",
                    )
                project = db.get_project(project_id)
                splits = parse_json(project["split_overrides"], {})
                if not isinstance(splits, dict):
                    splits = {}
                splits[page["original_hash"]] = edit.split
                db.update_project(project_id, split_overrides=json.dumps(splits))
                for sibling in db.list_pages(project_id):
                    if sibling["original_hash"] == page["original_hash"]:
                        db.update_page(
                            sibling["id"],
                            crop_override="",
                            approved=0,
                            prep_revision="",
                        )
                status = "needs_import"
            if edit.move:
                pages = db.list_pages(project_id)
                order = [p["id"] for p in pages]
                index = order.index(page["id"])
                other = index + (-1 if edit.move == "up" else 1)
                if 0 <= other < len(order):
                    order[index], order[other] = order[other], order[index]
                    db.reorder_pages(project_id, order)
                status = status or "needs_pdf"
            if status == "needs_preprocess":
                updates.update(
                    prep_revision="",
                    approved=0,
                    status="imported",
                    flags=page["flags"] + ",manual_pending",
                )
            if updates:
                db.update_page(page["id"], **updates)
            if status:
                db.update_project(project_id, status=status)
            try:
                save_manifest(project_id)
            except Exception as exc:  # noqa: BLE001 - page edit is committed
                warning = (
                    "Changes saved, but project metadata could not be updated: "
                    + str(exc)[:300]
                )
    except ProjectBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    payload = page_metadata(project_id, page_no)
    if warning:
        payload["warning"] = warning
    return payload


@app.get("/projects/{project_id}/page/{page_no}/{kind}")
def page_image(project_id: int, page_no: int, kind: str):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    page = db.get_page(project_id, page_no)
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found")
    if kind == "camera":
        if not page["original_path"]:
            raise HTTPException(
                status_code=404,
                detail="Re-import camera photos to archive the original capture",
            )
        original = (
            Path(page["original_path"])
            if page["original_path"]
            else Path(page["source_path"])
        )
        rotation = 0
        metadata = geometry_path(Path(page["source_path"]))
        if page["original_path"] and metadata.is_file():
            geometry = read_json(metadata, {})
            if isinstance(geometry, dict) and geometry.get("rotation") in (
                0,
                90,
                180,
                270,
            ):
                rotation = geometry["rotation"]
        path = (
            Path(project["root_dir"])
            / "thumbs"
            / f"camera_{page['original_hash']}_{rotation}.jpg"
        )
        if not path.is_file():
            image = load_rgb(original)
            if rotation:
                image = image.rotate(-rotation, expand=True)
            image.thumbnail((1800, 1800))
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f".{path.name}-{uuid.uuid4().hex}.tmp")
            try:
                image.save(temporary, "JPEG", quality=90)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    elif kind == "original":
        path = (
            Path(page["original_path"])
            if page["original_path"]
            else Path(page["source_path"])
        )
    elif kind == "source":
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
        path = dewarp_paths(Path(project["root_dir"]), page)[0]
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
    path = dewarp_paths(Path(project["root_dir"]), db.get_page(project_id, page_no))[1]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No curl correction report")
    data = read_json(path)
    if data is None:
        raise HTTPException(
            status_code=422, detail="Curl correction report is unreadable"
        )
    return JSONResponse(data)


@app.get("/projects/{project_id}/output/{filename}")
def output_file(project_id: int, filename: str):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["root_dir"]).resolve()
    out_dir = (root / "out").resolve()
    path = (out_dir / filename).resolve()
    if not path.is_relative_to(out_dir) or not path.is_file():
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
