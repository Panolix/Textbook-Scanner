"""Job execution, status, logs, engine choice, and OCR comparison routes."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from .. import db, settings
from ..jobs import ProjectBusy, manager
from ..pipeline.compare import compare_ocr
from ..provenance import read_json
from .shared import ComparisonRequest, EngineSelection, _save_manifest

router = APIRouter()


def _jobs_registry() -> dict:
    main_mod = sys.modules["textbook_scanner.main"]
    return main_mod.JOBS


def _safe_job_log(job) -> Path | None:
    """Return the job's log path only when it resolves inside PROJECTS_DIR."""
    if not job["log_path"]:
        return None
    try:
        path = Path(job["log_path"]).resolve()
        projects_root = settings.PROJECTS_DIR.resolve()
    except OSError:
        return None
    if not path.is_relative_to(projects_root) or not path.is_file():
        return None
    return path


@router.post("/projects/{project_id}/jobs/{kind}")
def start_job(
    project_id: int, kind: str, force: bool = False, replace_source: bool = False
):
    jobs = _jobs_registry()
    if kind not in jobs:
        raise HTTPException(status_code=404, detail="Unknown job")
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if kind == "import" and not project["source_dir"]:
        raise HTTPException(status_code=400, detail="Set a source folder first")
    try:

        def run(pid, ctx):
            ctx.cache = not force
            if replace_source:
                ctx.replace_source = True
            jobs[kind](pid, ctx)

        job_id = manager.start(project_id, kind, run)
    except ProjectBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JSONResponse({"job_id": job_id})


@router.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = db.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    log_tail = ""
    log_path = _safe_job_log(job)
    if log_path is not None:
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


@router.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    if db.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found")
    manager.cancel(job_id)
    return {"cancel_requested": True}


@router.post("/api/projects/{project_id}/engine")
def choose_engine(project_id: int, choice: EngineSelection):
    warning = None
    try:
        with manager.edit(project_id):
            if db.get_project(project_id) is None:
                raise HTTPException(status_code=404, detail="Project not found")
            db.update_project(project_id, ocr_engine=choice.engine)
            db.bump_status(project_id, "needs_ocr")
            try:
                _save_manifest(project_id)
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


@router.post("/api/projects/{project_id}/compare")
def start_comparison(project_id: int, options: ComparisonRequest):
    if db.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if len(options.pages) > 10:
        raise HTTPException(status_code=400, detail="Compare at most 10 pages")
    if any(page_no < 1 for page_no in options.pages):
        raise HTTPException(
            status_code=400, detail="Sample pages must be positive page numbers"
        )
    if len(set(options.pages)) != len(options.pages):
        raise HTTPException(
            status_code=400, detail="Sample pages must not contain duplicates"
        )
    try:
        job = manager.start(
            project_id, "compare", lambda pid, ctx: compare_ocr(pid, ctx, options.pages)
        )
    except ProjectBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job_id": job}


@router.get("/api/projects/{project_id}/comparison")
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


@router.get("/projects/{project_id}/logs/{job_id}")
def job_log(project_id: int, job_id: str):
    job = db.get_job(job_id)
    if job is None or job["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Log not found")
    path = _safe_job_log(job)
    if path is None:
        raise HTTPException(status_code=404, detail="Log not found")
    return FileResponse(path, media_type="text/plain")
