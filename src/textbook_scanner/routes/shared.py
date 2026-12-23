"""Shared FastAPI dependencies, templates, validators, and route helpers."""

from __future__ import annotations

import json
import re
from functools import wraps
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, StrictBool

from .. import db, provenance, settings
from ..jobs import ProjectBusy, manager
from ..provenance import read_json
from ..versions import runtime_versions

templates = Jinja2Templates(directory=settings.TEMPLATES_DIR)
templates.env.globals["app_version"] = runtime_versions()["textbook-scanner"]
# Flags that deserve the user's attention get an amber chip; routine
# provenance flags stay neutral.
templates.env.tests["attention"] = lambda value: bool(
    re.search(r"low_|error|failed|mismatch|review|unavailable|pending|blur", str(value))
)
templates.env.globals["is_reference_page"] = provenance.is_reference_page


def _save_manifest(project_id: int) -> Path:
    import sys

    main_mod = sys.modules.get("textbook_scanner.main")
    fn = getattr(main_mod, "save_manifest", None) if main_mod is not None else None
    return (fn or provenance.save_manifest)(project_id)


def redirect_url(path: str, message: str = "", level: str = "ok") -> RedirectResponse:
    url = path
    if message:
        url += f"?msg={quote(message)}&level={quote(level)}"
    return RedirectResponse(url, status_code=303)


def redirect_project(
    project_id: int, message: str = "", level: str = "ok"
) -> RedirectResponse:
    return redirect_url(f"/projects/{project_id}", message, level)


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
                        _save_manifest(project_id)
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


def page_shape(
    page_size: str, width: str, height: str
) -> tuple[str, float | None, float | None]:
    """Normalise the page-shape form fields."""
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


class ComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    pages: list[int] = []


class EngineSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    engine: Literal["auto", "rapidocr", "tesseract"]


class PageEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    rotation: Literal[0, 90, 180, 270] | None = None
    crop: list[float] | None = None
    excluded: StrictBool | None = None
    approved: StrictBool | None = None
    move: Literal["up", "down"] | None = None
    split: float | None = None
    expected_phrases: list[str] | None = None
    curl: Literal["inherit", "on", "off", "neural"] | None = None
    quad: list[list[float]] | None = None
    reset: StrictBool = False
