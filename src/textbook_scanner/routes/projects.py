"""Project, settings, calibration, backup/restore, and output routes."""

from __future__ import annotations

import hashlib
import re
import shutil
import sys
import uuid
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.background import BackgroundTask

from .. import db, settings
from ..backups import export_project, restore_project
from ..doctor import doctor_status
from ..jobs import ProjectBusy, manager
from ..pipeline import calibration as calibration_mod
from ..pipeline.calibration import geometry_path, store_reference
from ..pipeline.import_images import import_images
from ..provenance import (
    TEXT_EXPORT_REVISION,
    curl_enabled,
    export_file_stamp,
    file_hash,
    import_config,
    is_reference_page,
    ocr_comparison_key,
    output_pages,
    read_json,
)
from ..qa import split_sidecar_pages
from ..versions import runtime_versions
from .shared import (
    _save_manifest,
    guarded_edit,
    page_shape,
    published_ocr_checks,
    redirect_project,
    redirect_url,
    templates,
)

router = APIRouter()


@lru_cache(maxsize=32)
def _external_pdf_hash(path: Path, stamp: tuple[int, ...]) -> str:
    """Only for the UI notice; avoid rereading a large legacy copy on every GET."""
    digest = file_hash(path)
    if tuple(export_file_stamp(path)) != stamp:
        raise OSError("Export changed during verification")
    return digest


def _max_upload_bytes() -> int:
    main_mod = sys.modules.get("textbook_scanner.main")
    value = (
        getattr(main_mod, "MAX_UPLOAD_BYTES", None) if main_mod is not None else None
    )
    return int(value) if value is not None else calibration_mod.MAX_UPLOAD_BYTES


def _cleanup_temp_backup(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    projects = db.list_projects()
    raw_covers = db.list_cover_thumbs()
    cover_thumbs = {
        pid: page_no
        for pid, (page_no, thumb_path) in raw_covers.items()
        if Path(thumb_path).is_file()
    }
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "projects": projects,
            "cover_thumbs": cover_thumbs,
            "checks": doctor_status(),
            "page_sizes": settings.PAGE_SIZES,
            "default_output_dir": db.get_setting("default_output_dir", ""),
        },
    )


@router.get("/settings", response_class=HTMLResponse)
def app_settings_page(request: Request):
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "default_output_dir": db.get_setting("default_output_dir", ""),
            "projects_dir": str(settings.PROJECTS_DIR.resolve()),
            "checks": doctor_status(),
        },
    )


@router.post("/settings")
def save_app_settings(default_output_dir: str = Form("")):
    clean = default_output_dir.strip()
    if clean:
        target = Path(clean)
        if not target.is_absolute():
            return redirect_url(
                "/settings",
                "Output folder must be a full folder path (e.g. C:\\Users\\...\\Books)",
                "error",
            )
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return redirect_url(
                "/settings",
                f"Could not create output folder: {exc}",
                "error",
            )
        clean = str(target.resolve())
    db.set_setting("default_output_dir", clean)
    message = (
        f"Finished PDFs will be saved to {clean}"
        if clean
        else "Cleared default output folder; use Save PDF or project folders"
    )
    return redirect_url("/settings", message)


@router.post("/projects")
def create_project_route(
    title: str = Form(""),
    author: str = Form(""),
    source_dir: str = Form(""),
    language: str = Form("de-DE"),
    page_size: str = Form("auto"),
    # Textbook photos are normally double-page spreads; the setup page can
    # still turn this off for single-page captures.
    split_spreads: str = Form("on"),
    start_process: str = Form(""),
):
    clean_dir = source_dir.strip()
    title = title.strip()
    if not title and clean_dir:
        title = Path(clean_dir).name or clean_dir
    if not title:
        return redirect_url(
            "/",
            "Enter a book title or choose a camera photo folder.",
            "error",
        )
    if len(title) > 240:
        return redirect_url(
            "/",
            "Title must be 240 characters or fewer.",
            "error",
        )
    page_size = (
        page_size if page_size in settings.PAGE_SIZES or page_size == "auto" else "a4"
    )
    project_id = db.create_project(
        title=title,
        author=author,
        source_dir=clean_dir,
        language=language,
        page_size=page_size,
    )
    ocr_language = "deu+eng" if language == "de-DE+en-US" else "deu"
    db.update_project(
        project_id,
        split_spreads=1 if split_spreads == "on" else 0,
        ocr_language=ocr_language,
    )
    if start_process == "1" and clean_dir:
        main_mod = sys.modules.get("textbook_scanner.main")
        process_fn = getattr(main_mod, "JOBS", {}).get("process") if main_mod else None
        if process_fn is not None:
            manager.start(project_id, "process", process_fn)
    return redirect_project(project_id, "Project created")


@router.post("/projects/restore")
def restore_book(backup: UploadFile = File(...)):
    try:
        # Restoring only inserts a new project with a fresh slug; it shares no
        # mutable state with in-flight edits, so do not hold the job manager
        # lock during multi-GB extraction.
        pid = restore_project(backup.file)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        backup.file.close()
    return redirect_project(pid, "Backup verified and restored as a new book")


@router.post("/projects/{project_id}/backup")
def backup_book(project_id: int):
    try:
        with manager.project_exclusive(project_id):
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
                background=BackgroundTask(_cleanup_temp_backup, backup),
            )
    except ProjectBusy as exc:
        return redirect_project(project_id, str(exc), "error")


def _build_comparison_samples(comparison: dict | None, out_dir: Path) -> list[dict]:
    if not isinstance(comparison, dict) or not isinstance(
        comparison.get("engines"), dict
    ):
        return []
    engines = comparison["engines"]

    def _int_value(value, default=0):
        if isinstance(value, bool):
            return default
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return default

    raw_sample_pages = comparison.get("sample_pages")
    sample_pages = [
        pno
        for pno in (
            _int_value(item, -1)
            for item in (raw_sample_pages if isinstance(raw_sample_pages, list) else [])
        )
        if pno > 0
    ]
    per_engine: dict[str, dict[int, dict]] = {}
    for eng in ("rapidocr", "tesseract"):
        res = engines.get(eng) if isinstance(engines.get(eng), dict) else {}
        by_page: dict[int, dict] = {}
        pages_list = res.get("pages") if isinstance(res.get("pages"), list) else []
        txt_file = out_dir / f"compare-{eng}.txt"
        try:
            txt_parts = (
                split_sidecar_pages(
                    txt_file.read_text(encoding="utf-8", errors="replace")
                )
                if txt_file.is_file()
                else []
            )
        except OSError:
            txt_parts = []
        for idx, entry in enumerate(pages_list):
            if not isinstance(entry, dict) or "page_no" not in entry:
                continue
            pno = _int_value(entry.get("page_no"), 0)
            if pno <= 0:
                continue
            text = entry.get("text")
            if text is None and idx < len(txt_parts):
                text = txt_parts[idx]
            text = str(text or "")
            by_page[pno] = {
                "text": text,
                "characters": _int_value(entry.get("characters"), len(text)),
                "words": _int_value(entry.get("words"), len(text.split())),
            }
            if pno not in sample_pages:
                sample_pages.append(pno)
        per_engine[eng] = by_page
    return [
        {
            "page_no": pno,
            "rapidocr": per_engine["rapidocr"].get(pno),
            "tesseract": per_engine["tesseract"].get(pno),
        }
        for pno in sample_pages
    ]


@router.get("/projects/{project_id}", response_class=HTMLResponse)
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
    default_output_dir = db.get_setting("default_output_dir", "").strip()
    pdf_filename = db.pdf_filename_for(project["title"])
    export_pdf_name, export_collision = db.export_filename_for(project, ".pdf")
    raw_filename = db.safe_filename(project["title"], "_raw.pdf")
    txt_filename = db.safe_filename(project["title"], ".txt")
    md_filename = db.safe_filename(project["title"], ".md")
    exported_pdf_path = ""
    export_warning = ""
    export_record = read_json(out_dir / "export.json", {})
    if default_output_dir:
        configured_dir = Path(default_output_dir)
        try:
            configured_resolved = str(configured_dir.resolve())
        except OSError:
            configured_resolved = str(configured_dir)
        if (
            isinstance(export_record, dict)
            and export_record.get("default_output_dir") == configured_resolved
        ):
            if export_record.get("error"):
                export_warning = (
                    "Auto-export warning: " + str(export_record["error"])[:300]
                )
            else:
                pdf_value = export_record.get("pdf")
                if isinstance(pdf_value, str) and pdf_value:
                    book_pdf = out_dir / "book.pdf"
                    try:
                        saved = Path(pdf_value)
                        if saved.resolve().parent != configured_dir.resolve() or not saved.is_file():
                            raise OSError("Auto-export copy is unavailable")
                        current_hash = project["output_hash"] or file_hash(book_pdf)
                        recorded_hash = export_record.get("pdf_sha256")
                        stamp = export_file_stamp(saved)
                        if not recorded_hash or stamp != export_record.get("pdf_stamp"):
                            recorded_hash = _external_pdf_hash(saved, tuple(stamp))
                        if recorded_hash == current_hash:
                            exported_pdf_path = pdf_value
                        else:
                            export_warning = (
                                "Auto-export warning: the saved copy has changed or is from "
                                "an earlier PDF revision; export the current book again."
                            )
                    except (OSError, ValueError):
                        export_warning = (
                            "Auto-export warning: the saved copy is missing or could not be verified."
                        )
    comparison_valid = (
        comparison
        if isinstance(comparison, dict) and isinstance(comparison.get("engines"), dict)
        else None
    )
    comparison_samples = _build_comparison_samples(comparison_valid, out_dir)
    included_pages = output_pages(project, pages)
    flagged_page_nos = [
        p["page_no"]
        for p in pages
        if not p["excluded"]
        and not is_reference_page(project, p)
        and not p["approved"]
        and (
            ocr_checks.get(p["page_no"], {}).get("warning") in ("no_text", "low_text")
            or p["status"] == "error"
            or templates.env.tests["attention"](p["flags"])
        )
    ]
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
            "out_dir": str(out_dir.resolve()),
            "default_output_dir": default_output_dir,
            "exported_pdf_path": exported_pdf_path,
            "export_warning": export_warning,
            "legacy_text_export": not isinstance(report_data, dict)
            or report_data.get("text_export_revision") != TEXT_EXPORT_REVISION,
            "export_pdf_name": export_pdf_name,
            "export_collision": export_collision,
            "pdf_filename": pdf_filename,
            "raw_filename": raw_filename,
            "txt_filename": txt_filename,
            "md_filename": md_filename,
            "pdf_exists": (out_dir / "book.pdf").exists(),
            "raw_exists": (out_dir / "book_raw.pdf").exists(),
            "txt_exists": (out_dir / "book.txt").exists(),
            "md_exists": (out_dir / "book.md").exists(),
            "stale_output": project["status"] != "done"
            or not project["ocr_revision"]
            or report_runtime != runtime_versions(),
            "comparison": comparison_valid,
            "comparison_samples": comparison_samples,
            "comparison_current": comparison_current,
            "ocr_checks": ocr_checks,
            "included_count": len(included_pages),
            "flagged_count": len(flagged_page_nos),
            "flagged_sample_str": ", ".join(str(n) for n in flagged_page_nos[:10]),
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


@router.post("/projects/{project_id}/settings")
def save_settings(
    project_id: int,
    ajax: bool = False,
    title: str | None = Form(None),
    author: str | None = Form(None),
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
    lighting_strength: int = Form(75),
    glare_reduction: str = Form(""),
    export_markdown: str = Form(""),
    auto_rotate: str = Form(""),
    smart_crop: str = Form(""),
    dewarp: str = Form(""),
    smart_dewarp: str = Form(""),
    start_import: str = Form(""),
    replace_source: str = Form(""),
):
    def fail(message: str, status_code: int = 400):
        if ajax:
            raise HTTPException(status_code=status_code, detail=message)
        return redirect_project(project_id, message, "error")

    try:
        with manager.edit(project_id):
            project = db.get_project(project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="Project not found")
            if start_import == "1" and not source_dir.strip():
                return fail("Set a source folder first")
            new_title = project["title"]
            if title is not None:
                cleaned_title = title.strip()
                if not cleaned_title:
                    return fail("Book title cannot be empty")
                if len(cleaned_title) > 240:
                    return fail("Book title must be 240 characters or fewer")
                new_title = cleaned_title
            new_author = project["author"] if author is None else author.strip()
            page_size, width_mm, height_mm = page_shape(
                page_size, page_width_mm, page_height_mm
            )
            if page_size == "custom" and (width_mm is None or height_mm is None):
                return fail(
                    "Custom size needs a width and height between 100 and 500 mm"
                )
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
                if pages and not any(
                    page["page_no"] == flatfield_value for page in pages
                ):
                    return fail("That flat-field page does not exist")
            printed = project["first_printed_page"]
            if first_printed_page is not None:
                value = first_printed_page.strip()
                if value and (not re.fullmatch(r"[0-9]{1,6}", value) or int(value) < 1):
                    return fail("First printed page must be between 1 and 999999")
                printed = int(value) if value else None
            db.update_project(
                project_id,
                title=new_title,
                author=new_author,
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
                lighting_strength=max(25, min(100, int(lighting_strength))),
                glare_reduction=1 if glare_reduction == "on" else 0,
                export_markdown=1 if export_markdown == "on" else 0,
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
                    db.bump_status(
                        project_id,
                        "needs_import",
                        import_config=project["import_config"]
                        or import_config(project),
                    )
                elif any(
                    project[key] != updated[key]
                    for key in (
                        "dpi",
                        "auto_wb",
                        "level_lighting",
                        "lighting_strength",
                        "glare_reduction",
                        "dewarp",
                        "smart_dewarp",
                        "flatfield_page",
                    )
                ) or (
                    any(curl_enabled(updated, page) for page in pages)
                    and project["ocr_language"] != updated["ocr_language"]
                ):
                    db.bump_status(project_id, "needs_preprocess")
                elif any(
                    project[key] != updated[key]
                    for key in (
                        "ocr_engine",
                        "ocr_language",
                        "first_printed_page",
                        "export_markdown",
                    )
                ):
                    db.bump_status(project_id, "needs_ocr")
                elif any(
                    project[key] != updated[key] for key in ("title", "author")
                ) and project["status"] in ("done", "pdf_built", "needs_pdf"):
                    # PDF metadata (pdf_key) includes title/author; keep more
                    # urgent pending states (needs_import/preprocess/ocr).
                    db.bump_status(project_id, "needs_pdf")
            pending_import = start_import == "1"
            # Save the manifest BEFORE launching the import job so the job
            # thread cannot race the post-edit manifest write.
            warning = None
            if db.get_project(project_id) is not None:
                try:
                    _save_manifest(project_id)
                except Exception as exc:  # noqa: BLE001 - edit already committed
                    warning = (
                        "Saved, but project metadata could not be updated: "
                        + str(exc)[:300]
                    )
            job_id = None
            if pending_import:
                replace_active = replace_source == "1"

                def run_import(pid, ctx):
                    if replace_active:
                        ctx.replace_source = True
                    import_images(pid, ctx)

                job_id = manager.start(project_id, "import", run_import)
            if warning:
                if ajax:
                    body = {"ok": True, "warning": warning}
                    if job_id is not None:
                        body["job_id"] = job_id
                    else:
                        current = db.get_project(project_id)
                        body["status"] = current["status"] if current else ""
                    return JSONResponse(body)
                return redirect_project(project_id, warning, "error")
            if pending_import:
                if ajax:
                    return JSONResponse({"ok": True, "job_id": job_id})
                return redirect_project(project_id, "Import started")
            if ajax:
                current = db.get_project(project_id)
                return JSONResponse(
                    {"ok": True, "status": current["status"] if current else ""}
                )
            return redirect_project(project_id, "Settings saved")
    except ProjectBusy as exc:
        if ajax:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return redirect_project(project_id, str(exc), "error")


@router.post("/projects/{project_id}/calibration")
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
    max_bytes = _max_upload_bytes()
    try:
        contents = white_sheet.file.read(max_bytes + 1)
        if len(contents) > max_bytes:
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
    )
    db.bump_status(project_id, "calibration_changed")
    return redirect_project(
        project_id,
        "White-sheet reference saved separately. Process the book to apply it",
    )


@router.post("/projects/{project_id}/calibration/remove")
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
    )
    db.bump_status(project_id, "calibration_changed")
    (Path(project["root_dir"]) / "calibration" / "white-sheet.jpg").unlink(
        missing_ok=True
    )
    return redirect_project(
        project_id, "Reference removed. Process the book to update the PDF"
    )


@router.get("/projects/{project_id}/calibration/preview")
def calibration_preview(project_id: int):
    project = db.get_project(project_id)
    if project is None or not project["flatfield_path"]:
        raise HTTPException(status_code=404, detail="No white-sheet reference")
    path = Path(project["root_dir"]) / "calibration" / "white-sheet.jpg"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Reference image not found")
    return FileResponse(path)


@router.get("/api/projects/{project_id}/status")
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


@router.post("/projects/{project_id}/delete")
@guarded_edit
def delete_project_route(project_id: int):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if db.has_active_job(project_id):
        return redirect_project(
            project_id,
            "Wait for the current job to finish before deleting this book",
            "error",
        )
    root = Path(project["root_dir"]).resolve()
    projects_root = settings.PROJECTS_DIR.resolve()
    trashed: Path | None = None
    if root.exists():
        if root == projects_root or not root.is_relative_to(projects_root):
            raise HTTPException(
                status_code=400, detail="Refusing to delete a folder outside projects"
            )
        trashed = projects_root / f".deleting-{root.name}-{uuid.uuid4().hex[:8]}"
        try:
            # Atomic folder rename fails immediately on Windows if any file inside is locked,
            # leaving all originals, pages, and database rows intact rather than half-deleted.
            root.rename(trashed)
        except OSError as exc:
            return redirect_project(
                project_id,
                f"Could not delete project folder (close any open file first): {exc}",
                "error",
            )
    title = project["title"]
    db.delete_project(project_id)
    if trashed is not None and trashed.exists():
        shutil.rmtree(trashed, ignore_errors=True)
    return redirect_url(
        "/", f'Deleted "{title}". Original camera photos were kept untouched.'
    )


@router.get("/projects/{project_id}/output/{filename}")
def output_file(project_id: int, filename: str, download: int = 0):
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    root = Path(project["root_dir"]).resolve()
    out_dir = (root / "out").resolve()
    pdf_filename = db.pdf_filename_for(project["title"])
    raw_filename = db.safe_filename(project["title"], "_raw.pdf")
    txt_filename = db.safe_filename(project["title"], ".txt")
    md_filename = db.safe_filename(project["title"], ".md")
    alias_map = {
        "book.pdf": ("book.pdf", pdf_filename),
        pdf_filename: ("book.pdf", pdf_filename),
        "book_raw.pdf": ("book_raw.pdf", raw_filename),
        raw_filename: ("book_raw.pdf", raw_filename),
        "book.txt": ("book.txt", txt_filename),
        txt_filename: ("book.txt", txt_filename),
        "book.md": ("book.md", md_filename),
        md_filename: ("book.md", md_filename),
    }
    if filename not in alias_map:
        if not re.fullmatch(r"compare-(?:rapidocr|tesseract)\.(?:pdf|txt)", filename):
            raise HTTPException(status_code=404, detail="File not found")
    target_name, download_name = alias_map.get(filename, (filename, filename))
    path = (out_dir / target_name).resolve()
    if not path.is_relative_to(out_dir) or not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    media_suffix = path.suffix.lower()
    if media_suffix not in (".pdf", ".txt", ".md"):
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        filename=download_name,
        media_type={
            ".pdf": "application/pdf",
            ".txt": "text/plain; charset=utf-8",
            ".md": "text/markdown; charset=utf-8",
        }[media_suffix],
        content_disposition_type="attachment" if download else "inline",
    )
