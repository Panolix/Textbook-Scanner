"""FastAPI app: local textbook image -> searchable PDF pipeline."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import db, settings
from .app_lock import AppLock
from .jobs import JobContext, StageContext, manager
from .pipeline.build_pdf import build_pdf
from .pipeline.calibration import MAX_UPLOAD_BYTES  # noqa: F401 - re-exported for tests
from .pipeline.compare import compare_ocr
from .pipeline.import_images import import_images
from .pipeline.ocr import run_ocr, seal_report
from .pipeline.prepare import ensure_import
from .pipeline.preprocess import preprocess_project
from .provenance import checkpoint, read_json, save_manifest, write_json  # noqa: F401
from .routes import camera as camera_routes
from .routes import jobs as job_routes
from .routes import pages as page_routes
from .routes import projects as project_routes
from .routes.shared import page_shape, published_ocr_checks  # noqa: F401
from .versions import model_identity, runtime_versions


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    # The desktop entry point acquires the data-folder lock before importing
    # the app so duplicate launches can focus the running window instead of
    # racing through startup; direct server/test runs still lock here.
    lock = (
        nullcontext()
        if getattr(app.state, "lock_preacquired", False)
        else AppLock(settings.DATA_DIR)
    )
    with lock:
        db.init_db()
        db.fail_running_jobs()
        try:
            yield
        finally:
            camera_routes.shutdown_camera()
            manager.cancel_all()
            # Keep AppLock held until worker threads observe cancellation and
            # exit so another instance cannot start mid-write (a job row stays
            # queued/running until its manifest write has also finished).
            while not manager.wait_workers(timeout=1.0):
                pass


app = FastAPI(title="Textbook Scanner", lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.middleware("http")
async def same_origin_edits(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        # Defense in depth when a browser omits Origin on a cross-site request.
        # Only state-changing methods are checked so normal top-level GET
        # navigation to the app still works.
        fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
        if fetch_site == "cross-site":
            return JSONResponse(
                {"detail": "Cross-origin changes to the local scanner are not allowed"},
                status_code=403,
            )
        origin = request.headers.get("origin")
        if origin:
            parsed = urlsplit(origin)
            if (parsed.scheme, parsed.netloc) != (
                request.url.scheme,
                request.url.netloc,
            ):
                return JSONResponse(
                    {
                        "detail": "Cross-origin changes to the local scanner are not allowed"
                    },
                    status_code=403,
                )
    return await call_next(request)


app.mount("/static", StaticFiles(directory=settings.STATIC_DIR), name="static")
app.include_router(project_routes.router)
app.include_router(job_routes.router)
app.include_router(page_routes.router)
app.include_router(camera_routes.router)


def run_full_pipeline(project_id: int, ctx: JobContext) -> None:
    """Preprocess, assemble and OCR in one job, with one progress bar."""
    project = db.get_project(project_id)
    if project is None:
        raise RuntimeError("Project not found")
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
    seal_report(data)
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
