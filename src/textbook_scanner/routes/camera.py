"""Optional Fujifilm live tether capture routes backed by ``fuji-tether``.

All camera/transport/live-analysis work is delegated to :mod:`fuji_tether`
(raw USB + raw Wi-Fi; no Fujifilm SDK runtime is required).
Captured files are untouched full-frame originals written directly to the
selected book's ``source_dir`` so the canonical Textbook Scanner import and
processing pipeline remains the sole authority for cropping, dewarping,
splitting, OCR, and PDF assembly.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from .. import db, settings
from ..jobs import ProjectBusy, manager
from .shared import templates

router = APIRouter()

_manager_lock = threading.Lock()
_manager: Any = None


def _update_project_guarded(project_id: int, **updates: Any) -> None:
    try:
        with manager.edit(project_id):
            db.update_project(project_id, **updates)
    except ProjectBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _import_tether():
    try:
        # Point fuji-tether at the pinned model folder bundled/downloaded by
        # Textbook Scanner when the user has not configured a custom cache dir.
        if not os.environ.get("FUJI_TETHER_MODELS_DIR"):
            os.environ["FUJI_TETHER_MODELS_DIR"] = str(settings.FUJI_TETHER_DIR)
        from fuji_tether import CameraError, CameraManager

        return CameraManager, CameraError
    except ImportError:
        return None, RuntimeError


def tether_available() -> bool:
    """Return True when the optional ``fuji-tether`` package is installed."""
    cls, _ = _import_tether()
    return cls is not None


def _get_manager():
    global _manager
    CameraManager, CameraError = _import_tether()
    if CameraManager is None:
        raise HTTPException(
            status_code=503,
            detail="Optional tether mode is not installed (install with `pip install fuji-tether`).",
        )
    with _manager_lock:
        if _manager is None:
            _manager = CameraManager()
        return _manager, CameraError


def shutdown_camera() -> None:
    """Stop any active tether preview cleanly on app exit."""
    global _manager
    with _manager_lock:
        mgr = _manager
        _manager = None
    if mgr is not None:
        try:
            mgr.shutdown()
        except Exception:
            pass


def _project(project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


def _source_check(project) -> dict:
    raw = (project["source_dir"] or "").strip()
    if not raw:
        return {
            "ok": False,
            "path": "",
            "error": "No camera photo folder is set for this book yet.",
        }
    source = Path(raw)
    try:
        resolved = source.resolve()
    except OSError:
        resolved = source
    book = Path(project["root_dir"]).resolve()
    if resolved == book or book in resolved.parents:
        return {
            "ok": False,
            "path": raw,
            "error": "Camera photo folder must be outside the book's project folder.",
        }
    if not resolved.is_dir():
        return {
            "ok": False,
            "path": raw,
            "error": f"Camera photo folder does not exist: {raw}",
        }
    return {"ok": True, "path": str(resolved), "error": None}


def _count_pages(source_dir: str) -> int:
    """Count importable page stems (JPG/PNG/etc.; RAW sidecars do not add pages)."""
    try:
        p = Path(source_dir)
        if not p.is_dir():
            return 0
        stems = {
            f.stem.lower()
            for f in p.iterdir()
            if f.is_file() and f.suffix.lower() in settings.IMAGE_EXTS
        }
        return len(stems)
    except OSError:
        return 0


async def _read_json_object(request: Request) -> dict:
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid JSON body") from None
    if not isinstance(body, dict):
        raise HTTPException(
            status_code=400, detail="Request body must be a JSON object"
        )
    return body


def _project_id_value(value: Any) -> int:
    if isinstance(value, bool):
        raise HTTPException(status_code=400, detail="Invalid project id")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid project id") from None


@router.get("/capture", response_class=HTMLResponse)
def capture_page(request: Request, project: int | None = None):
    projects = db.list_projects()
    selected = db.get_project(project) if project is not None else None
    source = _source_check(selected) if selected is not None else None
    folder_pages = _count_pages(source["path"]) if source and source["ok"] else 0
    return templates.TemplateResponse(
        request,
        "capture.html",
        {
            "tether_available": tether_available(),
            "projects": projects,
            "project": selected,
            "source": source,
            "folder_pages": folder_pages,
        },
    )


@router.post("/capture/new-book")
def capture_new_book(
    title: str = Form("Scanned Book"),
    source_dir: str = Form(""),
    split_spreads: str | None = Form(None),
):
    clean_title = (title or "").strip() or "Scanned Book"
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", clean_title).strip("_") or "book"
    raw_src = (source_dir or "").strip()
    if raw_src:
        src_path = Path(raw_src).expanduser()
        if not src_path.is_absolute():
            raise HTTPException(
                status_code=400,
                detail="Camera photo folder must be a full folder path",
            )
        try:
            resolved = src_path.resolve()
            projects_root = settings.PROJECTS_DIR.resolve()
        except OSError as exc:
            raise HTTPException(
                status_code=400, detail=f"Invalid camera photo folder: {exc}"
            ) from exc
        if resolved == projects_root or resolved.is_relative_to(projects_root):
            raise HTTPException(
                status_code=400,
                detail="Camera photo folder must be outside the projects folder",
            )
        try:
            src_path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HTTPException(
                status_code=400, detail=f"Could not create camera photo folder: {exc}"
            ) from exc
    else:
        capture_root = settings.DATA_DIR / "captures"
        capture_root.mkdir(parents=True, exist_ok=True)
        src_path = capture_root / slug
        idx = 2
        while src_path.exists():
            src_path = capture_root / f"{slug}_{idx}"
            idx += 1
        src_path.mkdir(parents=True, exist_ok=True)
    project_id = db.create_project(
        title=clean_title,
        author="",
        source_dir=str(src_path),
        page_size="auto",
    )
    spreads_raw = (split_spreads or "").strip().lower()
    db.update_project(
        project_id,
        split_spreads=0 if spreads_raw in ("", "0", "false", "off") else 1,
    )
    return RedirectResponse(url=f"/capture?project={project_id}", status_code=303)


@router.get("/api/capture/status")
def capture_status(project_id: int | None = None):
    if not tether_available():
        return JSONResponse({"tether_available": False, "streaming": False})
    mgr, _ = _get_manager()
    data = mgr.status()
    data["tether_available"] = True
    data["analysis"] = mgr.get_analysis()
    overlay_fn = getattr(mgr, "get_overlay", None)
    data["overlay"] = overlay_fn() if callable(overlay_fn) else None
    if project_id is not None:
        proj = db.get_project(project_id)
        if proj is not None:
            src = _source_check(proj)
            data["project_id"] = int(proj["id"])
            data["source_dir"] = proj["source_dir"]
            data["source_ok"] = src["ok"]
            pending = data.get("capture_uncertain")
            data["recovery_matches_book"] = bool(
                pending and src["ok"] and pending.get("source_dir") == src["path"]
                and pending.get("destination_id") == str(project_id)
            )
            data["can_recover"] = bool(
                data["recovery_matches_book"] and (pending.get("retained_transfer") or data.get("replay"))
            )
            data["source_error"] = src["error"]
            data["split_spreads"] = bool(proj["split_spreads"])
            data["folder_pages"] = _count_pages(src["path"]) if src["ok"] else 0
    return JSONResponse(data)


@router.post("/api/capture/start")
async def capture_start(request: Request):
    mgr, CameraError = _get_manager()
    body = (
        await _read_json_object(request)
        if request.headers.get("content-type", "").startswith("application/json")
        else {}
    )
    source = str(body.get("source") or "auto").strip().lower()
    sdk_transport = body.get("sdk_transport")
    wifi_ip = body.get("wifi_ip")
    capture_format = str(body.get("capture_format") or "jpg").strip().lower()
    auto_refocus = bool(body.get("auto_refocus", True))
    auto_capture = bool(body.get("auto_capture", False))
    manual_focus = bool(body.get("manual_focus", False))
    enabled = bool(body.get("enabled", True))
    project_id = body.get("project_id")
    proj = None
    auto_dir = None
    if project_id is not None:
        proj = _project(_project_id_value(project_id))
        src = _source_check(proj)
        if not src["ok"]:
            raise HTTPException(status_code=400, detail=src["error"])
        auto_dir = src["path"]
    split_value = body.get("split_spreads")
    if proj is not None:
        if split_value is None:
            split_spreads = bool(proj["split_spreads"])
        else:
            split_spreads = bool(split_value)
            _update_project_guarded(
                int(proj["id"]), split_spreads=1 if split_spreads else 0
            )
    else:
        split_spreads = True if split_value is None else bool(split_value)

    def _start() -> dict:
        # Stop any active/stalled session before changing transport/config;
        # manager.start_streaming() is otherwise a no-op on a live owner thread.
        if mgr.status().get("active"):
            mgr.stop_streaming()
        if sdk_transport is not None or wifi_ip is not None:
            mgr.configure_sdk_transport(
                transport=(
                    str(sdk_transport).strip().lower()
                    if sdk_transport is not None
                    else None
                ),
                wifi_ip=str(wifi_ip).strip() if wifi_ip is not None else None,
            )
        mgr.set_capture_format(capture_format)
        mgr.configure_analysis(
            split_spreads=split_spreads,
            auto_refocus=auto_refocus,
            auto_capture=auto_capture,
            destination_id=str(proj["id"]) if proj is not None else None,
            capture_dir=auto_dir if auto_dir is not None else "",
            enabled=enabled,
            manual_focus=manual_focus,
        )
        return mgr.start_streaming(
            split_spreads=split_spreads,
            liveview_source=source,
        )

    try:
        return JSONResponse(await run_in_threadpool(_start))
    except CameraError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/capture/stop")
def capture_stop():
    if not tether_available():
        return JSONResponse({"streaming": False})
    mgr, _ = _get_manager()
    return JSONResponse(mgr.stop_streaming())


@router.post("/api/capture/config")
async def capture_config(request: Request):
    mgr, CameraError = _get_manager()
    body = await _read_json_object(request)
    auto_dir = None
    proj = None
    if body.get("project_id") is not None:
        proj = _project(_project_id_value(body["project_id"]))
        src = _source_check(proj)
        if not src["ok"]:
            raise HTTPException(status_code=400, detail=src["error"])
        auto_dir = src["path"]
    split_raw = body.get("split_spreads")
    split_spreads = None if split_raw is None else bool(split_raw)
    if proj is not None and split_spreads is not None:
        _update_project_guarded(
            int(proj["id"]), split_spreads=1 if split_spreads else 0
        )

    def _apply() -> dict:
        if "capture_format" in body:
            mgr.set_capture_format(str(body["capture_format"]))
        mgr.configure_analysis(
            split_spreads=split_spreads,
            auto_refocus=body.get("auto_refocus"),
            auto_capture=body.get("auto_capture"),
            destination_id=str(proj["id"]) if proj is not None else None,
            capture_dir=auto_dir if auto_dir is not None else "",
            enabled=body.get("enabled"),
            manual_focus=body.get("manual_focus"),
        )
        return mgr.status()

    try:
        return JSONResponse(await run_in_threadpool(_apply))
    except CameraError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/capture/focus")
def capture_focus():
    mgr, CameraError = _get_manager()
    try:
        return JSONResponse(mgr.request_focus())
    except CameraError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/capture/acknowledge")
async def acknowledge_capture(request: Request):
    mgr, CameraError = _get_manager()
    body = await _read_json_object(request)
    cid = body.get("capture_id")
    if not isinstance(cid, str) or not cid or body.get("acknowledge") is not True:
        raise HTTPException(400, "Check the camera and photo folder before acknowledging.")

    def _acknowledge():
        pending = mgr.status().get("capture_uncertain")
        if not pending or pending["capture_id"] != cid:
            raise HTTPException(409, "Pending exposure changed. Refresh camera status.")
        # Clearing the hold must never re-arm auto-capture behind the user's back.
        mgr.configure_analysis(auto_capture=False)
        if not mgr.clear_uncertain_capture(acknowledge=True, expected_capture_id=cid):
            raise HTTPException(409, "Exposure changed or recovery is in progress.")
        return {"acknowledged": True}

    try:
        return await run_in_threadpool(_acknowledge)
    except CameraError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/api/capture/recover")
async def recover_capture(request: Request):
    body = await _read_json_object(request)
    cid = body.get("capture_id")
    if not isinstance(cid, str) or not cid:
        raise HTTPException(400, "A pending capture ID is required.")
    return await _capture_page(body, recovery_id=cid)


@router.post("/api/capture/snap")
async def capture_snap(request: Request):
    return await _capture_page(await _read_json_object(request))


async def _capture_page(body: dict, *, recovery_id: str | None = None):
    mgr, CameraError = _get_manager()
    project_id = body.get("project_id")
    if project_id is None:
        raise HTTPException(status_code=400, detail="Select a book first.")
    pid = _project_id_value(project_id)

    def _capture_and_mark() -> dict:
        # Serialize with job edits: a job cannot start between the active-job
        # check and publishing the captured page, and the book status update
        # commits atomically under the same edit lock.
        with manager.edit(pid):
            src = _source_check(_project(pid))
            if not src["ok"]:
                raise HTTPException(400, src["error"])
            source_path = src["path"]
            pending = mgr.status().get("capture_uncertain")
            if recovery_id is not None:
                if not pending or pending["capture_id"] != recovery_id:
                    raise HTTPException(409, "Pending exposure changed. Refresh camera status.")
                if pending["source_dir"] != source_path or pending.get("destination_id") != str(pid):
                    raise HTTPException(409, "Switch to the original book to recover this exposure.")
                mgr.configure_analysis(auto_capture=False)
                result = mgr.capture_to(source_path, recovery_id=recovery_id, destination_id=str(pid))
            else:
                if pending:
                    raise HTTPException(409, "Resolve the previous exposure before capturing again.")
                result = mgr.capture_to(source_path, allow_implicit_recovery=False, destination_id=str(pid))
            if result.get("source_dir", source_path) != source_path:
                raise HTTPException(409, "Capture saved in another folder. Check the original book.")
            db.update_project(pid, status="needs_import")
            result["folder_pages"] = _count_pages(source_path)
            return result

    try:
        result = await run_in_threadpool(_capture_and_mark)
    except ProjectBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CameraError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(result)


@router.get("/api/capture/frame.jpg")
def capture_frame(after_seq: int = 0):
    if not tether_available():
        raise HTTPException(status_code=503, detail="Tether mode not installed")
    mgr, _ = _get_manager()
    frame, seq = mgr.get_frame()
    if after_seq > 0 and (not frame or seq == after_seq):
        frame, seq = mgr.wait_for_frame(after_seq, timeout=0.25)
    if not frame or (after_seq > 0 and seq == after_seq):
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Frame-Seq": str(seq)},
    )
