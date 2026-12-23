"""Validated portable backups; restores always create a new project."""

import hashlib
import json
import math
import re
import shutil
import stat
import tempfile
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from . import db, settings
from .pipeline.page_boundary import BoundaryCurves
from .pipeline.page_geometry import normalize_quad_fraction
from .provenance import PATH_FIELDS, file_hash, save_manifest

MAX_BACKUP_BYTES = 64 * 1024**3
MAX_MANIFEST_BYTES = 8 * 1024**2
MAX_BACKUP_PAGES = 20000
_KNOWN_OUT_FILES = frozenset(
    {
        "book.pdf",
        "book_raw.pdf",
        "book.txt",
        "book.md",
        "report.json",
        "export.json",
        "ocr-comparison.json",
    }
)
_COMPARE_OUT_RE = re.compile(r"compare-(?:rapidocr|tesseract)\.(?:pdf|txt)")


def _allowed_restored_file(name: str, referenced: set[str]) -> bool:
    """Only extract files the app itself writes or references in project state."""
    if name in referenced:
        return True
    base = PurePosixPath(name).name
    if name.startswith("out/"):
        return "/" not in name[4:] and (
            base in _KNOWN_OUT_FILES or bool(_COMPARE_OUT_RE.fullmatch(base))
        )
    if name.startswith("calibration/"):
        return "/" not in name[len("calibration/") :] and not base.startswith(".")
    if name.endswith(".geometry.json") or name.endswith(".dewarp.json"):
        return True
    return base.endswith("_before_dewarp.jpg")


def safe_name(name: str) -> str:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        not normalized
        or path.is_absolute()
        or ":" in normalized
        or "\x00" in normalized
        or ".." in path.parts
    ):
        raise ValueError("Backup contains an unsafe file path")
    return path.as_posix()


def _project_relative(root: Path, value: str, label: str) -> str:
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    path = path.resolve()
    if root not in path.parents:
        raise ValueError(f"Cannot export: {label} is outside the book folder")
    return path.relative_to(root).as_posix()


def _required_project_files(project, pages) -> tuple[Path, set[str], dict[str, str]]:
    root = Path(project["root_dir"]).resolve()
    names: set[str] = set()
    original_hashes: dict[str, str] = {}
    for row in [project, *pages]:
        for key in PATH_FIELDS:
            value = row.get(key)
            if value:
                names.add(_project_relative(root, value, key))
    try:
        catalog = json.loads(project["original_catalog"])
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Cannot export: original camera catalog is unreadable"
        ) from exc
    if not isinstance(catalog, list):
        raise ValueError(  # noqa: TRY004 - route handles ValueError cleanly
            "Cannot export: original camera catalog is invalid"
        )
    for item in catalog:
        if not isinstance(item, dict) or not item.get("path"):
            raise ValueError("Cannot export: original camera catalog is invalid")
        expected = item.get("sha256")
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("Cannot export: original camera catalog is invalid")
        name = _project_relative(root, item["path"], "an original camera image")
        names.add(name)
        original_hashes[name] = expected
    return root, names, original_hashes


def _referenced_paths(project, pages, catalog) -> set[str]:
    referenced: set[str] = set()
    for row in [project, *pages]:
        for key in PATH_FIELDS:
            value = row.get(key)
            if isinstance(value, str) and value:
                referenced.add(safe_name(value))
    for item in catalog:
        referenced.add(safe_name(item["path"]))
    return referenced


def _validate_backup_contract(project, pages, files, referenced) -> None:
    """Shared manifest/project contract enforced by both export and restore."""
    if (
        not isinstance(project, dict)
        or not isinstance(files, dict)
        or not isinstance(pages, list)
        or any(not isinstance(page, dict) for page in pages)
    ):
        raise ValueError("Backup manifest is invalid")
    if len(pages) > MAX_BACKUP_PAGES:
        raise ValueError("Backup has too many pages")
    page_numbers = [p.get("page_no") for p in pages]
    if any(type(n) is not int or n < 1 for n in page_numbers) or len(
        set(page_numbers)
    ) != len(page_numbers):
        raise ValueError("Backup page numbering is invalid")
    title = project.get("title")
    if not isinstance(title, str) or not 1 <= len(title) <= 240:
        raise ValueError("Backup title is invalid")
    if (
        project.get("page_size") not in (*settings.PAGE_SIZES, "auto", "custom")
        or type(project.get("dpi")) is not int
        or not 150 <= project["dpi"] <= 600
    ):
        raise ValueError("Backup page settings are invalid")
    if project.get("ocr_engine") not in (
        "auto",
        "rapidocr",
        "tesseract",
    ) or project.get("ocr_language") not in ("deu", "eng", "deu+eng"):
        raise ValueError("Backup OCR settings are invalid")
    if project.get("page_size") == "custom" and not all(
        type(project.get(key)) in (int, float) and 100 <= project[key] <= 500
        for key in ("page_width_mm", "page_height_mm")
    ):
        raise ValueError("Backup custom page dimensions are invalid")
    first_printed = project.get("first_printed_page")
    if first_printed is not None and (
        type(first_printed) is not int or not 1 <= first_printed <= 999999
    ):
        raise ValueError("Backup first printed page number is invalid")
    for page in pages:
        sha = page.get("original_hash", "")
        if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise ValueError("Backup original hash is invalid")
        if page.get("original_path") and sha != files[safe_name(page["original_path"])]:
            raise ValueError("Backup original identity does not match the camera file")
        if page.get("rotation_override", 0) not in (0, 90, 180, 270) or page.get(
            "side", "single"
        ) not in ("single", "left", "right"):
            raise ValueError("Backup page orientation is invalid")
        if page.get("curl_override", "inherit") not in (
            "inherit",
            "on",
            "off",
            "neural",
        ):
            raise ValueError("Backup page curl setting is invalid")
        if page.get("crop_override"):
            crop = json.loads(page["crop_override"])
            if (
                not isinstance(crop, list)
                or len(crop) != 4
                or not all(
                    type(value) in (int, float) and math.isfinite(value)
                    for value in crop
                )
                or not 0 <= crop[0] < crop[2] <= 1
                or not 0 <= crop[1] < crop[3] <= 1
            ):
                raise ValueError("Backup page crop is invalid")
        if page.get("quad_override"):
            try:
                normalize_quad_fraction(json.loads(page["quad_override"]))
            except (TypeError, ValueError) as exc:
                raise ValueError("Backup page corners are invalid") from exc
        phrases = json.loads(page.get("expected_phrases", "[]"))
        if (
            not isinstance(phrases, list)
            or len(phrases) > 32
            or any(not isinstance(value, str) or len(value) > 500 for value in phrases)
        ):
            raise ValueError("Backup OCR expectations are invalid")
    for name in files:
        if not isinstance(name, str) or not isinstance(files[name], str):
            raise ValueError("Backup manifest file list is invalid")
        safe_name(name)


def export_project(project_id: int) -> Path:
    manifest = save_manifest(project_id)
    root = manifest.parent
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("Cannot export: project manifest is unreadable") from exc
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Cannot export: project manifest version is not supported")
    if manifest.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError(
            "Cannot export: project manifest is too large for a supported backup"
        )
    project_row = db.get_project(project_id)
    if project_row is None:
        raise ValueError("Cannot export: project not found")
    project = dict(project_row)
    pages = [dict(page) for page in db.list_pages(project_id)]
    project_root, required, original_hashes = _required_project_files(project, pages)
    if project_root != root:
        raise ValueError("Cannot export: project folder does not match the manifest")

    missing = sorted(name for name in required if not (root / name).is_file())
    if missing:
        raise ValueError(
            "Cannot export: missing project file(s): "
            + ", ".join(missing)
            + ". Re-import or restore them first."
        )
    files = data.get("files")
    if not isinstance(files, dict):
        raise ValueError(  # noqa: TRY004 - route handles ValueError cleanly
            "Cannot export: project manifest has no file list"
        )
    if any(
        not isinstance(name, str) or not isinstance(value, str)
        for name, value in files.items()
    ):
        raise ValueError("Cannot export: project manifest file list is invalid")
    unhashed = sorted(name for name in required if name not in files)
    if unhashed:
        raise ValueError(
            "Cannot export: project file(s) could not be hashed: "
            + ", ".join(unhashed)
            + ". Close any open files and try again."
        )

    manifest_project = data.get("project")
    manifest_pages = data.get("pages")
    manifest_files = files
    if (
        not isinstance(manifest_project, dict)
        or not isinstance(manifest_pages, list)
        or not isinstance(manifest_files, dict)
    ):
        raise ValueError("Cannot export: project manifest is invalid")
    try:
        manifest_catalog = json.loads(manifest_project["original_catalog"])
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError(
            "Cannot export: original camera catalog is unreadable"
        ) from exc
    if not isinstance(manifest_catalog, list) or any(
        not isinstance(item, dict) or not item.get("path") for item in manifest_catalog
    ):
        raise ValueError("Cannot export: original camera catalog is invalid")
    referenced = _referenced_paths(
        manifest_project, manifest_pages or [], manifest_catalog
    )
    _validate_backup_contract(
        manifest_project, manifest_pages, manifest_files, referenced
    )
    supported_files = []
    unsupported = []
    total_size = manifest.stat().st_size
    for name, expected in manifest_files.items():
        if not isinstance(name, str) or not isinstance(expected, str):
            raise ValueError("Cannot export: project manifest file list is invalid")
        safe = safe_name(name)
        if not _allowed_restored_file(safe, referenced):
            unsupported.append(safe)
            continue
        path = root / safe
        if not path.is_file():
            raise ValueError(f"Cannot export: missing project file: {safe}")
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise ValueError(f"Cannot export: could not read {safe}") from exc
        total_size += size
        supported_files.append((safe, path, expected, size))
    if unsupported:
        raise ValueError(
            "Cannot export: unsupported file(s) in project folders: "
            + ", ".join(sorted(unsupported))
            + ". Move or remove them before creating a backup."
        )
    if total_size > MAX_BACKUP_BYTES:
        raise ValueError("Cannot export: project is too large for a supported backup")

    folder = root / "backups"
    folder.mkdir(exist_ok=True)
    destination = folder / f"book-{uuid.uuid4().hex}.zip"
    temporary = destination.with_suffix(".tmp")
    try:
        with zipfile.ZipFile(
            temporary, "w", compression=zipfile.ZIP_STORED, allowZip64=True
        ) as archive:
            archive.write(manifest, "project.json")
            for name, path, expected, size in supported_files:
                info = zipfile.ZipInfo.from_file(path, name)
                info.compress_type = zipfile.ZIP_STORED
                digest = hashlib.sha256()
                try:
                    before = path.stat()
                    with (
                        path.open("rb") as source,
                        archive.open(
                            info, "w", force_zip64=size >= zipfile.ZIP64_LIMIT
                        ) as target,
                    ):
                        while chunk := source.read(1024 * 1024):
                            digest.update(chunk)
                            target.write(chunk)
                    after = path.stat()
                except OSError as exc:
                    raise ValueError(
                        f"Cannot export: could not read {name}; close it and try again"
                    ) from exc
                actual = digest.hexdigest()
                if actual != expected or (
                    before.st_size,
                    before.st_mtime_ns,
                ) != (after.st_size, after.st_mtime_ns):
                    raise ValueError("A project file changed while creating the backup")
                if name in original_hashes and actual != original_hashes[name]:
                    raise ValueError(
                        "An original camera image failed checksum validation"
                    )
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def restore_project(stream) -> int:
    settings.ensure_dirs()
    try:
        archive = zipfile.ZipFile(stream)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("Choose a readable Textbook Scanner ZIP backup") from exc
    with (
        archive,
        tempfile.TemporaryDirectory(
            prefix=".restore-", dir=settings.PROJECTS_DIR
        ) as directory,
    ):
        staging = Path(directory) / "book"
        staging.mkdir()
        entries = archive.infolist()
        names = {}
        total = 0
        for entry in entries:
            name = safe_name(entry.filename)
            if name in names or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError("Backup contains duplicate paths or symbolic links")
            names[name] = entry
            total += entry.file_size
            if entry.file_size > max(1, entry.compress_size) * 500:
                raise ValueError("Backup compression ratio is unsafe")
        if (
            total > MAX_BACKUP_BYTES
            or total * 1.1 > shutil.disk_usage(settings.PROJECTS_DIR).free
        ):
            raise ValueError("Backup is too large or there is insufficient disk space")
        if (
            "project.json" not in names
            or names["project.json"].file_size > MAX_MANIFEST_BYTES
        ):
            raise ValueError("Backup has no supported project manifest")
        try:
            manifest = json.loads(archive.read(names["project.json"]))
            if manifest["schema_version"] != 1:
                raise ValueError("Backup manifest version is not supported")
            project, pages, files = (
                manifest["project"],
                manifest["pages"],
                manifest["files"],
            )
            if (
                not isinstance(project, dict)
                or not isinstance(files, dict)
                or not isinstance(pages, list)
                or len(pages) > MAX_BACKUP_PAGES
                or any(not isinstance(page, dict) for page in pages)
            ):
                raise ValueError("Backup manifest is invalid")
            try:
                early_catalog = json.loads(project["original_catalog"])
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "Backup original camera catalog is unreadable"
                ) from exc
            if not isinstance(early_catalog, list) or any(
                not isinstance(item, dict) or not item.get("path")
                for item in early_catalog
            ):
                raise ValueError("Backup original camera catalog is invalid")
            referenced = _referenced_paths(project, pages, early_catalog)
            extracted = 0
            for name, expected in files.items():
                name = safe_name(name)
                if name == "project.json" or name not in names:
                    raise ValueError("Backup is missing a declared project file")
                if not _allowed_restored_file(name, referenced):
                    raise ValueError(f"Backup contains an unsupported file: {name}")
                destination = staging / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                entry = names[name]
                size = 0
                with archive.open(entry) as source, destination.open("wb") as target:
                    while chunk := source.read(1024 * 1024):
                        size += len(chunk)
                        extracted += len(chunk)
                        if size > entry.file_size or extracted > MAX_BACKUP_BYTES:
                            raise ValueError("Backup exceeds its extraction size limit")
                        target.write(chunk)
                if size != entry.file_size:
                    raise ValueError("Backup file size does not match its ZIP entry")
                if file_hash(destination) != expected:
                    raise ValueError(f"Backup checksum failed: {name}")
            for row in [project, *pages]:
                for key in PATH_FIELDS:
                    if row.get(key):
                        name = safe_name(row[key])
                        if name not in files:
                            raise ValueError(
                                f"Backup is missing {key}; rebuild the damaged project first"
                            )
            try:
                catalog = json.loads(project["original_catalog"])
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "Backup original camera catalog is unreadable"
                ) from exc
            if not isinstance(catalog, list):
                raise ValueError(  # noqa: TRY004 - restore route handles ValueError
                    "Backup original camera catalog is invalid"
                )
            for original in catalog:
                if not isinstance(original, dict) or not original.get("path"):
                    raise ValueError("Backup original camera catalog is invalid")
                name = safe_name(original["path"])
                if name not in files or name not in names:
                    raise ValueError(f"Backup is missing original camera file: {name}")
                try:
                    digest = file_hash(staging / name)
                except OSError as exc:
                    raise ValueError(
                        f"Backup original camera file is unreadable: {name}"
                    ) from exc
                if digest != original["sha256"]:
                    raise ValueError(
                        "An original camera image failed checksum validation"
                    )
            _validate_backup_contract(project, pages, files, referenced)
            for page in pages:
                geometry = (staging / safe_name(page["source_path"])).with_suffix(
                    ".geometry.json"
                )
                if geometry.is_file():
                    data = json.loads(geometry.read_text(encoding="utf-8"))
                    width, height = data["frame_size"]
                    if (
                        not all(
                            type(value) is int and value > 0
                            for value in (width, height)
                        )
                        or width * height > 80_000_000
                        or data["rotation"] not in (0, 90, 180, 270)
                    ):
                        raise ValueError(
                            "Backup camera geometry exceeds the safe image budget"
                        )
                    if "aspect" in data and (
                        type(data["aspect"]) not in (int, float)
                        or not math.isfinite(data["aspect"])
                        or not 0 < data["aspect"] <= 6
                    ):
                        raise ValueError("Backup page geometry is invalid")
                    if data["rotation"] in (90, 270):
                        width, height = height, width
                    if "boundary" in data:
                        boundary = BoundaryCurves.from_dict(data["boundary"])
                        if boundary is None:
                            raise ValueError("Backup page boundary is invalid")
                        for points in (
                            boundary.quad,
                            boundary.top,
                            boundary.right,
                            boundary.bottom,
                            boundary.left,
                        ):
                            if (
                                (points[:, 0] < -0.1 * width).any()
                                or (points[:, 0] > 1.1 * width).any()
                                or (points[:, 1] < -0.1 * height).any()
                                or (points[:, 1] > 1.1 * height).any()
                            ):
                                raise ValueError(
                                    "Backup page boundary is outside the camera frame"
                                )
                    if "quad" in data:
                        quad = data["quad"]
                        if len(quad) != 4 or any(
                            not isinstance(point, (list, tuple))
                            or len(point) != 2
                            or not all(
                                type(value) in (int, float) and math.isfinite(value)
                                for value in point
                            )
                            or not -0.1 * width <= point[0] <= 1.1 * width
                            or not -0.1 * height <= point[1] <= 1.1 * height
                            for point in quad
                        ):
                            raise ValueError(
                                "Backup page corners are outside the camera frame"
                            )
                    elif "crop" in data:
                        crop = data["crop"]
                        if (
                            len(crop) != 4
                            or not 0 <= crop[0] < crop[2] <= width
                            or not 0 <= crop[1] < crop[3] <= height
                        ):
                            raise ValueError("Backup camera crop is invalid")
            split_overrides = json.loads(project.get("split_overrides", "{}"))
            if not isinstance(split_overrides, dict):
                raise ValueError("Backup split overrides are invalid")
            for key, fraction in split_overrides.items():
                if (
                    not isinstance(key, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", key)
                    or type(fraction) not in (int, float)
                    or not math.isfinite(fraction)
                    or not 0.05 <= fraction <= 0.95
                ):
                    raise ValueError("Backup split overrides are invalid")
        except (
            AttributeError,
            KeyError,
            TypeError,
            json.JSONDecodeError,
            zipfile.BadZipFile,
        ) as exc:
            raise ValueError("Backup manifest or contents are invalid") from exc
        slug = f"{db.slugify(str(project['title']))}-{uuid.uuid4().hex[:8]}"
        root = settings.PROJECTS_DIR / slug
        staging.replace(root)
        try:
            with db.connect() as conn:
                columns = {r[1] for r in conn.execute("PRAGMA table_info(projects)")}
                values = {
                    key: value
                    for key, value in project.items()
                    if key in columns and key not in ("id", "root_dir", "slug")
                }
                values.update(
                    slug=slug,
                    root_dir=str(root),
                    source_dir="",
                    import_source_dir="",
                    created_at=db.now(),
                    updated_at=db.now(),
                )
                for key in PATH_FIELDS:
                    if values.get(key):
                        values[key] = str(root / safe_name(values[key]))
                cur = conn.execute(
                    f"INSERT INTO projects ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
                    tuple(values.values()),
                )
                pid = int(cur.lastrowid)
                page_columns = {r[1] for r in conn.execute("PRAGMA table_info(pages)")}
                for page in pages:
                    row = {
                        key: value
                        for key, value in page.items()
                        if key in page_columns and key not in ("id", "project_id")
                    }
                    row.update(project_id=pid, created_at=db.now())
                    for key in PATH_FIELDS:
                        if row.get(key):
                            row[key] = str(root / safe_name(row[key]))
                    conn.execute(
                        f"INSERT INTO pages ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
                        tuple(row.values()),
                    )
        except BaseException:
            shutil.rmtree(
                root, ignore_errors=True
            )  # Only the new, unregistered restore generation.
            raise
        save_manifest(pid)
        return pid
