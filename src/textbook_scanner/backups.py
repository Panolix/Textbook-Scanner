"""Validated portable backups; restores always create a new project."""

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
from .provenance import PATH_FIELDS, file_hash, save_manifest

MAX_BACKUP_BYTES = 64 * 1024**3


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


def export_project(project_id: int) -> Path:
    manifest = save_manifest(project_id)
    root = manifest.parent
    data = json.loads(manifest.read_text(encoding="utf-8"))
    folder = root / "backups"
    folder.mkdir(exist_ok=True)
    destination = folder / f"book-{uuid.uuid4().hex}.zip"
    temporary = destination.with_suffix(".tmp")
    try:
        with zipfile.ZipFile(
            temporary, "w", compression=zipfile.ZIP_STORED, allowZip64=True
        ) as archive:
            archive.write(manifest, "project.json")
            for name, expected in data["files"].items():
                path = root / safe_name(name)
                if file_hash(path) != expected:
                    raise ValueError("A project file changed while creating the backup")
                archive.write(path, name)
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
        names = set()
        total = 0
        for entry in entries:
            name = safe_name(entry.filename)
            if name in names or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError("Backup contains duplicate paths or symbolic links")
            names.add(name)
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
            or archive.getinfo("project.json").file_size > 8 * 1024**2
        ):
            raise ValueError("Backup has no supported project manifest")
        try:
            manifest = json.loads(archive.read("project.json"))
            if manifest["schema_version"] != 1:
                raise ValueError("Backup manifest version is not supported")
            project, pages, files = (
                manifest["project"],
                manifest["pages"],
                manifest["files"],
            )
            if (
                not isinstance(files, dict)
                or not isinstance(pages, list)
                or len(pages) > 20000
            ):
                raise ValueError("Backup manifest is invalid")
            for name, expected in files.items():
                name = safe_name(name)
                if name == "project.json" or name not in names:
                    raise ValueError("Backup is missing a declared project file")
                destination = staging / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as source, destination.open("wb") as target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)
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
            for original in json.loads(project["original_catalog"]):
                if (
                    file_hash(staging / safe_name(original["path"]))
                    != original["sha256"]
                ):
                    raise ValueError(
                        "An original camera image failed checksum validation"
                    )
            page_numbers = [p["page_no"] for p in pages]
            if len(set(page_numbers)) != len(page_numbers) or any(
                not isinstance(n, int) or n < 1 for n in page_numbers
            ):
                raise ValueError("Backup page numbering is invalid")
            if (
                project["page_size"] not in (*settings.PAGE_SIZES, "auto", "custom")
                or not 150 <= project["dpi"] <= 600
            ):
                raise ValueError("Backup page settings are invalid")
            if project["ocr_engine"] not in (
                "auto",
                "rapidocr",
                "tesseract",
            ) or project["ocr_language"] not in ("deu", "eng", "deu+eng"):
                raise ValueError("Backup OCR settings are invalid")
            if (
                not isinstance(project["title"], str)
                or not 1 <= len(project["title"]) <= 240
            ):
                raise ValueError("Backup title is invalid")
            if project["page_size"] == "custom" and not all(
                isinstance(project.get(key), (int, float))
                and 100 <= project[key] <= 500
                for key in ("page_width_mm", "page_height_mm")
            ):
                raise ValueError("Backup custom page dimensions are invalid")
            for page in pages:
                sha = page.get("original_hash", "")
                if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
                    raise ValueError("Backup original hash is invalid")
                if (
                    page.get("original_path")
                    and sha != files[safe_name(page["original_path"])]
                ):
                    raise ValueError(
                        "Backup original identity does not match the camera file"
                    )
                if page.get("rotation_override", 0) not in (
                    0,
                    90,
                    180,
                    270,
                ) or page.get("side", "single") not in ("single", "left", "right"):
                    raise ValueError("Backup page orientation is invalid")
                if page.get("crop_override"):
                    crop = json.loads(page["crop_override"])
                    if (
                        len(crop) != 4
                        or not all(
                            isinstance(value, (int, float)) and math.isfinite(value)
                            for value in crop
                        )
                        or not 0 <= crop[0] < crop[2] <= 1
                        or not 0 <= crop[1] < crop[3] <= 1
                    ):
                        raise ValueError("Backup page crop is invalid")
                phrases = json.loads(page.get("expected_phrases", "[]"))
                if (
                    not isinstance(phrases, list)
                    or len(phrases) > 32
                    or any(
                        not isinstance(value, str) or len(value) > 500
                        for value in phrases
                    )
                ):
                    raise ValueError("Backup OCR expectations are invalid")
                geometry = (staging / safe_name(page["source_path"])).with_suffix(
                    ".geometry.json"
                )
                if geometry.is_file():
                    data = json.loads(geometry.read_text(encoding="utf-8"))
                    width, height = data["frame_size"]
                    if (
                        not all(
                            isinstance(value, int) and value > 0
                            for value in (width, height)
                        )
                        or width * height > 80_000_000
                        or data["rotation"] not in (0, 90, 180, 270)
                    ):
                        raise ValueError(
                            "Backup camera geometry exceeds the safe image budget"
                        )
                    if "aspect" in data and (
                        not isinstance(data["aspect"], (int, float))
                        or not math.isfinite(data["aspect"])
                        or not 0 < data["aspect"] <= 6
                    ):
                        raise ValueError("Backup page geometry is invalid")
                    if data["rotation"] in (90, 270):
                        width, height = height, width
                    if "quad" in data:
                        quad = data["quad"]
                        if len(quad) != 4 or any(
                            len(point) != 2
                            or not all(
                                isinstance(value, (int, float)) and math.isfinite(value)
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
            for key, fraction in json.loads(
                project.get("split_overrides", "{}")
            ).items():
                if (
                    not re.fullmatch(r"[0-9a-f]{64}", key)
                    or not isinstance(fraction, (int, float))
                    or not 0.05 <= fraction <= 0.95
                ):
                    raise ValueError("Backup split overrides are invalid")
        except (KeyError, TypeError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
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
            shutil.rmtree(root)  # Only the new, unregistered restore generation.
            raise
        save_manifest(pid)
        return pid
