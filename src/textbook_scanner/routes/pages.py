"""Page metadata, edits, approvals, image serving, and dewarp reports."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from PIL import Image
from pypdf import PdfReader

from .. import db, settings
from ..jobs import ProjectBusy, manager
from ..pipeline.calibration import geometry_path, import_provenance_flags
from ..pipeline.import_images import load_rgb
from ..pipeline.page_geometry import normalize_quad_fraction
from ..provenance import (
    dewarp_paths,
    is_reference_page,
    output_pages,
    parse_json,
    read_json,
)
from ..qa import split_sidecar_pages
from .shared import PageEdit, _save_manifest, published_ocr_checks, templates

router = APIRouter()


def _auto_quad_fractions(source: Path, side: str) -> list[list[float]]:
    """Suggested page-region corners in upright camera-frame fractions."""
    metadata = geometry_path(source)
    geometry = read_json(metadata, {}) if metadata.is_file() else {}
    if not isinstance(geometry, dict):
        geometry = {}
    frame = geometry.get("frame_size")
    if isinstance(frame, (list, tuple)) and len(frame) == 2:
        width, height = float(frame[0]), float(frame[1])
    else:
        try:
            image = load_rgb(source)
            width, height = float(image.width), float(image.height)
        except Exception:  # noqa: BLE001
            width, height = 1.0, 1.0
    rotation = geometry.get("rotation", 0)
    if rotation in (90, 270):
        width, height = height, width
    width = max(width, 1.0)
    height = max(height, 1.0)
    quad = geometry.get("quad")
    if isinstance(quad, list) and len(quad) == 4:
        try:
            points = [
                [
                    min(1.0, max(0.0, float(point[0]) / width)),
                    min(1.0, max(0.0, float(point[1]) / height)),
                ]
                for point in quad
            ]
            return points
        except (TypeError, ValueError, IndexError):
            pass
    crop = geometry.get("crop")
    if isinstance(crop, list) and len(crop) == 4:
        try:
            x0, y0, x1, y1 = (float(value) for value in crop)
            return [
                [max(0.0, min(1.0, x0 / width)), max(0.0, min(1.0, y0 / height))],
                [max(0.0, min(1.0, x1 / width)), max(0.0, min(1.0, y0 / height))],
                [max(0.0, min(1.0, x1 / width)), max(0.0, min(1.0, y1 / height))],
                [max(0.0, min(1.0, x0 / width)), max(0.0, min(1.0, y1 / height))],
            ]
        except (TypeError, ValueError):
            pass
    if side == "left":
        return [[0.0, 0.0], [0.5, 0.0], [0.5, 1.0], [0.0, 1.0]]
    if side == "right":
        return [[0.5, 0.0], [1.0, 0.0], [1.0, 1.0], [0.5, 1.0]]
    return [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]


@router.get("/projects/{project_id}/pages", response_class=HTMLResponse)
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


@router.get("/api/projects/{project_id}/pages/{page_no}")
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
    quad_override = parse_json(page["quad_override"], None)
    if not (
        isinstance(quad_override, list)
        and len(quad_override) == 4
        and all(
            isinstance(point, list)
            and len(point) == 2
            and all(isinstance(value, (int, float)) for value in point)
            for point in quad_override
        )
    ):
        quad_override = None
    phrases = parse_json(page["expected_phrases"], [])
    if not isinstance(phrases, list):
        phrases = []
    ocr_text = ""
    out_dir = root / "out"
    pdf_path = out_dir / "book.pdf"
    txt_path = out_dir / "book.txt"
    if not page["excluded"] and project["status"] == "done":
        included = output_pages(project, db.list_pages(project_id))
        idx = next(
            (i for i, item in enumerate(included) if item["page_no"] == page_no),
            None,
        )
        if idx is not None:
            text_pages = None
            if txt_path.is_file():
                try:
                    text_pages = split_sidecar_pages(
                        txt_path.read_text(encoding="utf-8", errors="replace")
                    )
                except OSError:
                    text_pages = None
            if text_pages is not None and len(text_pages) == len(included):
                ocr_text = text_pages[idx].strip()[:16000]
            elif pdf_path.is_file():
                try:
                    reader = PdfReader(pdf_path)
                    if idx < len(reader.pages):
                        ocr_text = (reader.pages[idx].extract_text() or "").strip()[
                            :16000
                        ]
                except Exception:  # noqa: BLE001
                    ocr_text = ""
    return {
        "page_no": page_no,
        "name": page["source_name"],
        "status": page["status"],
        "flags": [flag for flag in (page["flags"] or "").split(",") if flag],
        "excluded": bool(page["excluded"]),
        "reference": is_reference_page(project, page),
        "approved": bool(page["approved"]),
        "rotation": page["rotation_override"],
        "crop": crop,
        "quad": quad_override,
        "quad_auto": _auto_quad_fractions(Path(page["source_path"]), page["side"]),
        "expected_phrases": phrases,
        "curl": page["curl_override"],
        "ocr_check": published_ocr_checks(project).get(page_no, {}),
        "ocr_text": ocr_text,
        "side": page["side"],
        "dewarp": report,
        "images": {
            "original": base + "/original",
            "source": base + "/source",
            "work": base + "/work",
            "camera": base + "/camera" if page["original_path"] else None,
            "before": base + "/before_dewarp"
            if before.is_file()
            and (
                "smart_dewarped" in page["flags"] or "neural_dewarped" in page["flags"]
            )
            else None,
        },
    }


@router.post("/api/projects/{project_id}/pages/approve-all")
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
                _save_manifest(project_id)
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


@router.post("/api/projects/{project_id}/pages/{page_no}")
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
            if "quad" in edit.model_fields_set or edit.reset:
                if edit.quad is None or edit.quad == []:
                    updates["quad_override"] = ""
                    if page["quad_override"] or edit.reset:
                        status = "needs_preprocess"
                    old_flags = [
                        flag for flag in (page["flags"] or "").split(",") if flag
                    ]
                    if "manual_quad" in old_flags or edit.reset:
                        cleaned = [
                            flag
                            for flag in old_flags
                            if flag not in ("manual_quad", "page_rectified")
                        ]
                        if "manual_quad" in old_flags:
                            cleaned = [
                                flag
                                for flag in cleaned
                                if flag != "low_edge_confidence"
                            ]
                        rebuilt = import_provenance_flags(page, ",".join(cleaned))
                        updates["flags"] = ",".join(rebuilt)
                else:
                    if not page["original_path"]:
                        raise HTTPException(
                            status_code=400,
                            detail="Re-import the photos to use manual page corners from the camera photo",
                        )
                    try:
                        ordered_quad = normalize_quad_fraction(edit.quad)
                    except ValueError as exc:
                        raise HTTPException(status_code=400, detail=str(exc)) from exc
                    updates["quad_override"] = json.dumps(ordered_quad)
                    updates["crop_override"] = ""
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
                            quad_override="",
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
                base_flags = updates.get("flags", page["flags"])
                flags = [flag for flag in base_flags.split(",") if flag]
                if "manual_pending" not in flags:
                    flags.append("manual_pending")
                updates.update(
                    prep_revision="",
                    approved=0,
                    status="imported",
                    flags=",".join(flags),
                )
            if updates:
                db.update_page(page["id"], **updates)
            if status:
                db.bump_status(project_id, status)
            try:
                _save_manifest(project_id)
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


@router.get("/projects/{project_id}/page/{page_no}/{kind}")
def page_image(project_id: int, page_no: int, kind: str):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    page = db.get_page(project_id, page_no)
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found")
    root = Path(project["root_dir"]).resolve()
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
        source = Path(page["source_path"])
        if not original.resolve().is_relative_to(
            root
        ) or not source.resolve().is_relative_to(root):
            raise HTTPException(status_code=404, detail="Image not found")
        rotation = 0
        metadata = geometry_path(source)
        if page["original_path"] and metadata.is_file():
            geometry = read_json(metadata, {})
            if isinstance(geometry, dict) and geometry.get("rotation") in (
                0,
                90,
                180,
                270,
            ):
                rotation = geometry["rotation"]
        path = root / "thumbs" / f"camera_{page['original_hash']}_{rotation}.jpg"
        if not path.is_file():
            try:
                image = load_rgb(original)
                if rotation:
                    image = image.rotate(-rotation, expand=True)
                image.thumbnail((1800, 1800))
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                raise HTTPException(
                    status_code=404, detail="Camera image could not be decoded"
                ) from exc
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
        path = dewarp_paths(root, page)[0]
    else:
        raise HTTPException(status_code=404, detail="Unknown image kind")
    resolved = path.resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    if kind in ("original", "source", "work", "thumb"):
        allowed = settings.IMAGE_EXTS | settings.RAW_EXTS
        if resolved.suffix.lower() not in allowed:
            raise HTTPException(status_code=404, detail="Image not found")
    elif resolved.suffix.lower() not in (".jpg", ".jpeg", ".png"):
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(resolved)


@router.get("/api/projects/{project_id}/pages/{page_no}/dewarp")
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
