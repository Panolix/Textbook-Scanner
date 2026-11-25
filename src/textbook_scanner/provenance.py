"""Portable, content-addressed provenance and stage identities."""

from __future__ import annotations

import hashlib
import json
import sys
import uuid
from pathlib import Path

from . import db
from .versions import runtime_versions, model_identity

IMPORT_FIELDS = (
    "split_spreads",
    "page_size",
    "page_width_mm",
    "page_height_mm",
    "auto_rotate",
    "smart_crop",
    "split_overrides",
)
PREP_FIELDS = (
    "dpi",
    "auto_wb",
    "dewarp",
    "smart_dewarp",
    "smart_crop",
    "flatfield_page",
)
PATH_FIELDS = (
    "source_path",
    "work_path",
    "thumb_path",
    "original_path",
    "flatfield_path",
    "output_pdf",
    "output_txt",
)


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprint(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def import_config(project) -> str:
    return json.dumps({key: project[key] for key in IMPORT_FIELDS}, sort_keys=True)


def project_for_job(project_id: int, ctx):
    current = db.get_project(project_id)
    snapshot = getattr(ctx, "project", None)
    if snapshot is None or snapshot["id"] != project_id or current is None:
        return current
    result = dict(snapshot)
    for key in (
        "import_config",
        "original_catalog",
        "pdf_revision",
        "ocr_revision",
        "status",
        "raw_hash",
        "output_hash",
    ):
        result[key] = current[key]
    return result


def checkpoint(ctx) -> None:
    check = getattr(ctx, "check_cancelled", None)
    if check:
        check()


def dewarp_paths(root: Path, page) -> tuple[Path, Path]:
    work = (
        Path(page["work_path"])
        if page["work_path"]
        else root / "work" / f"page_{page['page_no']:04d}.jpg"
    )
    return work.with_name(work.stem + "_before_dewarp.jpg"), work.with_suffix(
        ".dewarp.json"
    )


def require_current_import(project) -> None:
    if project["import_config"] and project["import_config"] != import_config(project):
        raise RuntimeError(
            "Re-import photos after changing geometry settings, or use Process book to rebuild automatically"
        )


def prep_key(project, page) -> str:
    source = Path(page["source_path"])
    geometry = source.with_suffix(".geometry.json")
    reference = Path(project["flatfield_path"]) if project["flatfield_path"] else None
    return fingerprint(
        {
            "pipeline": 2,
            "runtime": runtime_versions(),
            "models": model_identity(),
            "source": file_hash(source),
            "geometry": file_hash(geometry) if geometry.is_file() else "legacy",
            "import": import_config(project),
            "settings": {key: project[key] for key in PREP_FIELDS},
            "guard_language": project["ocr_language"]
            if project["smart_dewarp"]
            else None,
            "reference": file_hash(reference)
            if reference is not None and reference.is_file()
            else None,
            "rotation": page["rotation_override"],
            "crop": page["crop_override"],
        }
    )


def output_pages(project):
    return [
        page
        for page in db.list_pages(project["id"])
        if not page["excluded"]
        and not (
            not project["flatfield_path"]
            and project["flatfield_page"] == page["page_no"]
        )
    ]


def pdf_key(project, pages) -> str:
    return fingerprint(
        {
            "pipeline": 2,
            "size": {key: project[key] for key in IMPORT_FIELDS},
            "title": project["title"],
            "author": project["author"],
            "pages": [
                (p["page_no"], p["prep_revision"], p["work_hash"]) for p in pages
            ],
        }
    )


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}-{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def save_manifest(project_id: int) -> Path:
    project = dict(db.get_project(project_id))
    root = Path(project.pop("root_dir")).resolve()
    project.pop("id")
    project.pop("slug")
    pages = [dict(page) for page in db.list_pages(project_id)]
    files = set()
    for row in [project, *pages]:
        for key in ("id", "project_id"):
            row.pop(key, None)
        for key in PATH_FIELDS:
            value = row.get(key)
            if value:
                path = Path(value).resolve()
                if root not in path.parents:
                    raise ValueError(
                        f"Project file is outside the book folder: {path.name}"
                    )
                row[key] = path.relative_to(root).as_posix()
                if path.is_file():
                    files.add(row[key])
    for item in json.loads(project["original_catalog"]):
        files.add(item["path"])
    for folder in ("calibration", "out"):
        for path in (root / folder).glob("*"):
            if path.is_file() and not path.name.startswith("."):
                files.add(path.relative_to(root).as_posix())
    for page in pages:
        source = root / page["source_path"]
        sidecar = source.with_suffix(".geometry.json")
        if sidecar.is_file():
            files.add(sidecar.relative_to(root).as_posix())
        for path in dewarp_paths(root, page):
            if path.is_file():
                files.add(path.relative_to(root).as_posix())
    hashes = {
        name: file_hash(root / name)
        for name in sorted(files)
        if (root / name).is_file()
    }
    path = root / "project.json"
    write_json(
        path,
        {
            "schema_version": 1,
            "python": sys.version.split()[0],
            "project": project,
            "pages": pages,
            "files": hashes,
            "runtime": runtime_versions(),
            "model_identity": model_identity(),
        },
    )
    return path
