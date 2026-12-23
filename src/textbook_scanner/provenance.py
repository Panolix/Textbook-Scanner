"""Portable, content-addressed provenance and stage identities."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
import uuid
from pathlib import Path

from . import db, settings
from .versions import model_identity, runtime_versions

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
    "level_lighting",
    "lighting_strength",
    "glare_reduction",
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
    "output_md",
)

_MANIFEST_CACHE_NAME = ".manifest-cache.json"
TEXT_EXPORT_REVISION = 2  # Corrected wrapped compounds and verified companions.
_manifest_lock = threading.RLock()


def read_json(path: Path, default=None):
    """Read a JSON sidecar without turning corruption into a server error."""
    try:
        with Path(path).open("r", encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def parse_json(value, default=None):
    """Parse JSON stored in a database text column."""
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def export_file_stamp(path: Path) -> list[int]:
    """Cheap change detector for the external PDF notice only."""
    info = path.stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def fingerprint(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def import_config(project) -> str:
    config = {key: project[key] for key in IMPORT_FIELDS}
    if project["auto_rotate"] and project["ocr_language"] != "deu":
        config["orientation_language"] = project["ocr_language"]
    return json.dumps(config, sort_keys=True)


def project_for_job(project_id: int, ctx):
    current = db.get_project(project_id)
    snapshot = getattr(ctx, "project", None)
    if snapshot is None or snapshot["id"] != project_id or current is None:
        return current
    result = dict(snapshot)
    for key in (
        "import_config",
        "import_source_dir",
        "original_catalog",
        "pdf_revision",
        "ocr_revision",
        "status",
        "raw_hash",
        "output_hash",
        "output_pdf",
        "output_txt",
        "output_md",
    ):
        if key in current.keys():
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


def has_new_source_files(project, catalog=None) -> bool:
    """True when source_dir contains importable files not yet in the archived catalog."""
    raw_source = (project["source_dir"] or "").strip()
    if not raw_source:
        return False
    source = Path(raw_source)
    try:
        if not source.is_dir():
            return False
        if catalog is None:
            catalog = parse_json(project["original_catalog"], [])
        known = {
            str(item.get("name"))
            for item in (catalog if isinstance(catalog, list) else [])
            if isinstance(item, dict) and item.get("name")
        }
        supported = settings.IMAGE_EXTS | settings.RAW_EXTS
        flatfield_hash = (
            str(project["flatfield_hash"] or "")
            if hasattr(project, "keys") and "flatfield_hash" in project.keys()
            else ""
        )
        for child in source.iterdir():
            if (
                child.is_file()
                and child.suffix.lower() in supported
                and child.name not in known
            ):
                if flatfield_hash:
                    try:
                        if file_hash(child) == flatfield_hash:
                            continue
                    except OSError:
                        continue
                return True
    except OSError:
        return False
    return False


def require_current_import(project) -> None:
    if project["status"] == "needs_import":
        raise RuntimeError(
            "Photos or import settings have changed; re-import before running this "
            "stage, or use Process book to rebuild automatically"
        )
    committed_source = project["import_source_dir"] or ""
    current_source = project["source_dir"] or ""
    if committed_source != current_source:
        raise RuntimeError(
            "The source folder has changed since the last import; re-import before "
            "running this stage, or use Process book to rebuild automatically"
        )
    if has_new_source_files(project):
        raise RuntimeError(
            "New camera files are waiting in the source folder; re-import before "
            "running this stage, or use Process book to rebuild automatically"
        )
    if project["import_config"] and project["import_config"] != import_config(project):
        raise RuntimeError(
            "Re-import photos after changing geometry settings, or use Process book to rebuild automatically"
        )


def curl_enabled(project, page) -> bool:
    override = page["curl_override"]
    if override == "inherit":
        return bool(project["smart_dewarp"]) or bool(project["dewarp"])
    return override in ("on", "neural")


def reference_path(project, pages) -> Path | None:
    if project["flatfield_path"]:
        return Path(project["flatfield_path"])
    return next(
        (
            Path(page["source_path"])
            for page in pages
            if page["page_no"] == project["flatfield_page"]
        ),
        None,
    )


def reference_hash(reference: Path | None) -> str | None:
    return (
        file_hash(reference) if reference is not None and reference.is_file() else None
    )


def prep_key(project, page, *, calibration_hash=...) -> str:
    source = Path(page["source_path"])
    geometry = source.with_suffix(".geometry.json")
    if calibration_hash is ...:
        pages = (
            db.list_pages(project["id"])
            if project["flatfield_page"] and not project["flatfield_path"]
            else []
        )
        calibration_hash = reference_hash(reference_path(project, pages))
    use_curl = curl_enabled(project, page)
    keys = set(project.keys()) if hasattr(project, "keys") else set(project)
    processing = {
        key: (
            project[key] if key in keys else (75 if key == "lighting_strength" else 0)
        )
        for key in PREP_FIELDS
    }
    processing["smart_dewarp"] = int(use_curl)
    if use_curl:
        # Accepted pages now need a verified copy of the pre-curl raster for OCR.
        processing["curl_revision"] = 1
        processing["syntheticdoc_renderer"] = 2
    if project["dewarp"]:
        # Earlier versions could apply raw UVDoc despite an explicit opt-out.
        processing["uvdoc_renderer"] = 2 if page["curl_override"] == "off" else 1
    return fingerprint(
        {
            "pipeline": 2,
            "runtime": runtime_versions(),
            "models": model_identity(),
            "source": file_hash(source),
            "geometry": file_hash(geometry) if geometry.is_file() else "legacy",
            "import": import_config(project),
            "settings": processing,
            "guard_language": project["ocr_language"] if use_curl else None,
            "reference": calibration_hash,
            "rotation": page["rotation_override"],
            "crop": page["crop_override"],
            "quad": page["quad_override"] if "quad_override" in page.keys() else "",
            "curl_override": page["curl_override"]
            if "curl_override" in page.keys()
            else "inherit",
        }
    )


def is_reference_page(project, page) -> bool:
    """True when a page is the active calibration reference, not book content."""
    if project["flatfield_path"]:
        reference = (
            project["flatfield_hash"] if "flatfield_hash" in project.keys() else ""
        )
        return bool(reference) and (page["original_hash"] or "") == reference
    return (
        bool(project["flatfield_page"]) and project["flatfield_page"] == page["page_no"]
    )


def output_pages(project, pages=None):
    if pages is None:
        pages = db.list_pages(project["id"])
    return [
        page
        for page in pages
        if not page["excluded"] and not is_reference_page(project, page)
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


def ocr_comparison_key(project, pages) -> str:
    return fingerprint(
        {
            "qa": 2,
            "pdf": project["pdf_revision"],
            "models": model_identity(),
            "runtime": runtime_versions(),
            "language": project["ocr_language"],
            "expectations": [
                (page["page_no"], page["expected_phrases"]) for page in pages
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


def _load_manifest_cache(root: Path) -> dict:
    value = read_json(root / _MANIFEST_CACHE_NAME, {})
    if (
        not isinstance(value, dict)
        or value.get("schema") != 1
        or not isinstance(value.get("files"), dict)
    ):
        return {}
    return value["files"]


def _cache_matches(entry, info) -> bool:
    return (
        isinstance(entry, dict)
        and entry.get("size") == info.st_size
        and entry.get("mtime_ns") == info.st_mtime_ns
        and isinstance(entry.get("sha256"), str)
        and len(entry["sha256"]) == 64
    )


def _save_manifest_cache(root: Path, files: dict) -> None:
    try:
        write_json(
            root / _MANIFEST_CACHE_NAME,
            {"schema": 1, "files": files},
        )
    except (OSError, ValueError):
        # The cache is an optimization; project.json is the source of truth.
        pass


def _absolute_project_path(root: Path, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def save_manifest(project_id: int) -> Path:
    # This lock covers the DB snapshot, hashing, cache update and manifest
    # write. It prevents a late job-thread save from overwriting a newer edit.
    with _manifest_lock:
        project_row = db.get_project(project_id)
        if project_row is None:
            raise ValueError("Project not found")
        project = dict(project_row)
        root = Path(project.pop("root_dir")).resolve()
        project.pop("id")
        project.pop("slug")
        pages = [dict(page) for page in db.list_pages(project_id)]

        # Collect sidecars before PATH_FIELDS are rewritten to relative paths.
        sidecars = set()
        for page in pages:
            source = _absolute_project_path(root, page["source_path"])
            sidecars.add(source.with_suffix(".geometry.json"))
            if page["work_path"]:
                work = _absolute_project_path(root, page["work_path"])
                sidecars.add(work.with_name(work.stem + "_before_dewarp.jpg"))
                sidecars.add(work.with_suffix(".dewarp.json"))

        files = set()
        for row in [project, *pages]:
            for key in ("id", "project_id"):
                row.pop(key, None)
            for key in PATH_FIELDS:
                value = row.get(key)
                if value:
                    path = _absolute_project_path(root, value)
                    if root not in path.parents:
                        raise ValueError(
                            f"Project file is outside the book folder: {path.name}"
                        )
                    row[key] = path.relative_to(root).as_posix()
                    if path.is_file():
                        files.add(row[key])
        catalog = parse_json(project["original_catalog"], [])
        if not isinstance(catalog, list):
            raise ValueError(  # noqa: TRY004 - manifest callers handle ValueError
                "Original camera catalog is invalid"
            )
        for item in catalog:
            if not isinstance(item, dict) or not item.get("path"):
                raise ValueError("Original camera catalog is invalid")
            path = _absolute_project_path(root, item["path"])
            if root not in path.parents:
                raise ValueError(
                    f"Original camera file is outside the book folder: {path.name}"
                )
            files.add(path.relative_to(root).as_posix())
        for folder in ("calibration", "out"):
            for path in (root / folder).glob("*"):
                if path.is_file() and not path.name.startswith("."):
                    files.add(path.relative_to(root).as_posix())
        for path in sidecars:
            if root in path.parents and path.is_file():
                files.add(path.relative_to(root).as_posix())

        cache = _load_manifest_cache(root)
        hashes = {}
        next_cache = {}
        unhashed = []
        for name in sorted(files):
            path = root / name
            if not path.is_file():
                continue
            try:
                before = path.stat()
            except OSError:
                continue
            entry = cache.get(name)
            if _cache_matches(entry, before):
                hashes[name] = entry["sha256"]
                next_cache[name] = entry
                continue

            digest = None
            for _ in range(2):
                try:
                    before = path.stat()
                    digest = file_hash(path)
                    after = path.stat()
                except OSError:
                    digest = None
                    break
                if (before.st_size, before.st_mtime_ns) == (
                    after.st_size,
                    after.st_mtime_ns,
                ):
                    next_cache[name] = {
                        "size": after.st_size,
                        "mtime_ns": after.st_mtime_ns,
                        "sha256": digest,
                    }
                    break
                digest = None
            if digest is not None:
                hashes[name] = digest
            else:
                unhashed.append(name)

        if unhashed:
            # Never publish a manifest that silently omits a project file.
            raise ValueError(
                "Project file(s) could not be hashed because they kept changing: "
                + ", ".join(sorted(unhashed))
            )
        _save_manifest_cache(root, next_cache)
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


def save_manifest_safe(project_id: int, logger=None) -> bool:
    """Keep successful work successful when only provenance cannot be written."""
    try:
        save_manifest(project_id)
        return True
    except Exception as exc:  # noqa: BLE001 - provenance must not hide real work
        if logger:
            try:
                logger(f"Manifest update failed: {exc}")
            except Exception:  # noqa: BLE001, S110 - logging is best-effort
                pass
        return False
