"""SQLite state. The project folders remain the source of truth."""

from __future__ import annotations

import re
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from . import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'de-DE',
    source_dir TEXT NOT NULL DEFAULT '',
    root_dir TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    flatfield_page INTEGER,
    split_spreads INTEGER NOT NULL DEFAULT 0,
    page_size TEXT NOT NULL DEFAULT 'a4',
    dpi INTEGER NOT NULL DEFAULT 300,
    ocr_engine TEXT NOT NULL DEFAULT 'auto',
    ocr_language TEXT NOT NULL DEFAULT 'deu',
    auto_wb INTEGER NOT NULL DEFAULT 0,
    auto_rotate INTEGER NOT NULL DEFAULT 1,
    smart_crop INTEGER NOT NULL DEFAULT 1,
    dewarp INTEGER NOT NULL DEFAULT 0,
    output_pdf TEXT,
    output_txt TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    page_no INTEGER NOT NULL,
    source_name TEXT NOT NULL,
    source_path TEXT NOT NULL,
    work_path TEXT NOT NULL DEFAULT '',
    thumb_path TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'imported',
    flags TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(project_id, page_no),
    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    project_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    progress INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    log_path TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _Connection(sqlite3.Connection):
    """SQLite's default context commits/rolls back but does not close the file."""

    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.DB_PATH, timeout=30, factory=_Connection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -65536")
    conn.execute("PRAGMA mmap_size = 268435456")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


_V1_PROJECT_COLUMNS = {
    "dewarp": "INTEGER NOT NULL DEFAULT 0",
    "ocr_language": "TEXT NOT NULL DEFAULT 'deu'",
    "auto_wb": "INTEGER NOT NULL DEFAULT 0",
    "auto_rotate": "INTEGER NOT NULL DEFAULT 1",
    "smart_crop": "INTEGER NOT NULL DEFAULT 1",
    "page_width_mm": "REAL",
    "page_height_mm": "REAL",
    "flatfield_path": "TEXT NOT NULL DEFAULT ''",
    "flatfield_name": "TEXT NOT NULL DEFAULT ''",
    "flatfield_hash": "TEXT NOT NULL DEFAULT ''",
    "smart_dewarp": "INTEGER NOT NULL DEFAULT 1",
    "level_lighting": "INTEGER NOT NULL DEFAULT 1",
    "original_catalog": "TEXT NOT NULL DEFAULT '[]'",
    "import_source_dir": "TEXT NOT NULL DEFAULT ''",
    "import_config": "TEXT NOT NULL DEFAULT ''",
    "pdf_revision": "TEXT NOT NULL DEFAULT ''",
    "ocr_revision": "TEXT NOT NULL DEFAULT ''",
    "split_overrides": "TEXT NOT NULL DEFAULT '{}'",
    "raw_hash": "TEXT NOT NULL DEFAULT ''",
    "output_hash": "TEXT NOT NULL DEFAULT ''",
    "first_printed_page": "INTEGER",
    "lighting_strength": "INTEGER NOT NULL DEFAULT 75",
    "glare_reduction": "INTEGER NOT NULL DEFAULT 0",
    "export_markdown": "INTEGER NOT NULL DEFAULT 0",
    "output_md": "TEXT NOT NULL DEFAULT ''",
}

_V1_PAGE_COLUMNS = {
    "original_path": "TEXT NOT NULL DEFAULT ''",
    "original_hash": "TEXT NOT NULL DEFAULT ''",
    "side": "TEXT NOT NULL DEFAULT 'single'",
    "sort_order": "REAL NOT NULL DEFAULT 0",
    "excluded": "INTEGER NOT NULL DEFAULT 0",
    "approved": "INTEGER NOT NULL DEFAULT 0",
    "rotation_override": "INTEGER NOT NULL DEFAULT 0",
    "crop_override": "TEXT NOT NULL DEFAULT ''",
    "prep_revision": "TEXT NOT NULL DEFAULT ''",
    "work_hash": "TEXT NOT NULL DEFAULT ''",
    "expected_phrases": "TEXT NOT NULL DEFAULT '[]'",
    "curl_override": "TEXT NOT NULL DEFAULT 'inherit'",
    "quad_override": "TEXT NOT NULL DEFAULT ''",
}

_V1_JOB_COLUMNS = {
    "cancel_requested": "INTEGER NOT NULL DEFAULT 0",
    "config_snapshot": "TEXT NOT NULL DEFAULT '{}'",
}

ALLOWED_PAGE_COLUMNS = {
    "project_id",
    "page_no",
    "source_name",
    "source_path",
    "work_path",
    "thumb_path",
    "width",
    "height",
    "status",
    "flags",
    "created_at",
    "original_path",
    "original_hash",
    "side",
    "sort_order",
    "excluded",
    "approved",
    "rotation_override",
    "crop_override",
    "prep_revision",
    "work_hash",
    "expected_phrases",
    "curl_override",
    "quad_override",
}

UPDATABLE_PAGE_COLUMNS = ALLOWED_PAGE_COLUMNS - {"project_id", "created_at"}


def _ensure_columns(
    conn: sqlite3.Connection, table: str, specs: dict[str, str]
) -> None:
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, declaration in specs.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def _migrate_v1(conn: sqlite3.Connection) -> None:
    _ensure_columns(conn, "projects", _V1_PROJECT_COLUMNS)
    _ensure_columns(conn, "pages", _V1_PAGE_COLUMNS)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS jobs_project_status ON jobs(project_id, status)"
    )
    _ensure_columns(conn, "jobs", _V1_JOB_COLUMNS)


def _migrate_v2(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL DEFAULT ''
        )"""
    )


def _migrate_v3(conn: sqlite3.Connection) -> None:
    _ensure_columns(
        conn,
        "projects",
        {
            "lighting_strength": "INTEGER NOT NULL DEFAULT 75",
            "glare_reduction": "INTEGER NOT NULL DEFAULT 0",
            "export_markdown": "INTEGER NOT NULL DEFAULT 0",
            "output_md": "TEXT NOT NULL DEFAULT ''",
        },
    )


def _migrate_v4(conn: sqlite3.Connection) -> None:
    _ensure_columns(
        conn,
        "pages",
        {"quad_override": "TEXT NOT NULL DEFAULT ''"},
    )


MIGRATIONS = {
    1: _migrate_v1,
    2: _migrate_v2,
    3: _migrate_v3,
    4: _migrate_v4,
}


def init_db() -> None:
    settings.ensure_dirs()
    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        for target_version in sorted(MIGRATIONS):
            if version < target_version:
                MIGRATIONS[target_version](conn)
                conn.execute(f"PRAGMA user_version = {target_version}")
                version = target_version


def slugify(text: str) -> str:
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or "book"


_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{idx}" for idx in range(1, 10)),
        *(f"LPT{idx}" for idx in range(1, 10)),
    }
)


def safe_filename(text: str, extension: str = ".pdf", fallback: str = "book") -> str:
    """Turn a book title into a readable, Windows-safe filename."""
    cleaned = re.sub(r'[\\/:*?"<>|#%\x00-\x1f]+', " ", (text or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if (
        not cleaned
        or cleaned.upper() in _WINDOWS_RESERVED_NAMES
        or cleaned.split(".", 1)[0].rstrip(" .").upper() in _WINDOWS_RESERVED_NAMES
    ):
        cleaned = fallback
    cleaned = cleaned[:120].rstrip(" .") or fallback
    ext = extension if extension.startswith(".") else f".{extension}"
    return f"{cleaned}{ext}"


def pdf_filename_for(title: str) -> str:
    return safe_filename(title, ".pdf")


def export_filename_for(project, extension: str = ".pdf") -> tuple[str, bool]:
    """Return a Windows-safe export filename, adding the slug suffix if another project collides."""
    base_name = safe_filename(project["title"], extension)
    ext = extension if extension.startswith(".") else f".{extension}"
    stem = base_name[: -len(ext)] if ext and base_name.endswith(ext) else base_name
    pid = project["id"]
    with connect() as conn:
        rows = conn.execute("SELECT id, title FROM projects").fetchall()
    collides = any(
        other["id"] != pid
        and safe_filename(other["title"], extension).lower() == base_name.lower()
        for other in rows
    )
    if not collides:
        return base_name, False
    slug_val = str(project["slug"] or "")
    suffix = slug_val.rsplit("-", 1)[-1] if "-" in slug_val else str(pid)
    return f"{stem[:105]} ({suffix}){ext}", True


def create_project(
    title: str,
    author: str,
    source_dir: str,
    language: str = "de-DE",
    page_size: str = "a4",
) -> int:
    slug_base = slugify(title)
    slug = f"{slug_base}-{uuid.uuid4().hex[:6]}"
    root = settings.PROJECTS_DIR / slug
    root.mkdir(parents=True, exist_ok=False)
    try:
        for sub in ("source", "source/raw", "work", "thumbs", "out", "logs"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        with connect() as conn:
            cur = conn.execute(
                """INSERT INTO projects
                   (slug, title, author, language, source_dir, root_dir, status,
                    page_size, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'new', ?, ?, ?)""",
                (
                    slug,
                    title.strip(),
                    author.strip(),
                    language,
                    source_dir.strip(),
                    str(root),
                    page_size,
                    now(),
                    now(),
                ),
            )
            return int(cur.lastrowid)
    except BaseException:
        # root was created with exist_ok=False by this call; never leave an
        # unregistered empty book folder behind when the insert fails.
        shutil.rmtree(root, ignore_errors=True)
        raise


def list_projects() -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM projects ORDER BY updated_at DESC, id DESC"
        ).fetchall()


def list_cover_thumbs() -> dict[int, tuple[int, str]]:
    """Return {project_id: (page_no, thumb_path)} for the first included page of each book."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT project_id, page_no, thumb_path
               FROM pages
               WHERE excluded = 0 AND thumb_path != ''
               ORDER BY project_id, sort_order, page_no"""
        ).fetchall()
    covers: dict[int, tuple[int, str]] = {}
    for row in rows:
        pid = int(row["project_id"])
        if pid not in covers:
            covers[pid] = (int(row["page_no"]), str(row["thumb_path"]))
    return covers


def get_project(project_id: int) -> sqlite3.Row | None:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()


def update_project(project_id: int, **fields: Any) -> None:
    allowed = {
        "title",
        "author",
        "language",
        "source_dir",
        "status",
        "flatfield_page",
        "flatfield_path",
        "flatfield_name",
        "flatfield_hash",
        "split_spreads",
        "page_size",
        "page_width_mm",
        "page_height_mm",
        "dpi",
        "ocr_engine",
        "ocr_language",
        "auto_wb",
        "level_lighting",
        "lighting_strength",
        "glare_reduction",
        "export_markdown",
        "auto_rotate",
        "smart_crop",
        "dewarp",
        "smart_dewarp",
        "output_pdf",
        "output_txt",
        "output_md",
        "original_catalog",
        "import_source_dir",
        "import_config",
        "pdf_revision",
        "ocr_revision",
        "split_overrides",
        "raw_hash",
        "output_hash",
        "first_printed_page",
    }
    values = {k: v for k, v in fields.items() if k in allowed}
    if not values:
        return
    values["updated_at"] = now()
    assignments = ", ".join(f"{key} = ?" for key in values)
    with connect() as conn:
        conn.execute(
            f"UPDATE projects SET {assignments} WHERE id = ?",
            (*values.values(), project_id),
        )


STATUS_PRIORITY = {
    "needs_import": 60,
    "needs_preprocess": 50,
    "calibration_changed": 45,
    "needs_ocr": 40,
    "needs_pdf": 30,
}


def bump_status(project_id: int, status: str, **fields: Any) -> None:
    """Advance a project to ``status`` without downgrading a more urgent pending state."""
    project = get_project(project_id)
    if project is None:
        return
    current = str(project["status"] or "")
    if STATUS_PRIORITY.get(status, 0) >= STATUS_PRIORITY.get(current, 0):
        fields["status"] = status
    if fields:
        update_project(project_id, **fields)


def list_pages(project_id: int) -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM pages WHERE project_id = ? ORDER BY sort_order, page_no",
            (project_id,),
        ).fetchall()


def get_page(project_id: int, page_no: int) -> sqlite3.Row | None:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM pages WHERE project_id = ? AND page_no = ?",
            (project_id, page_no),
        ).fetchone()


def get_page_by_id(page_id: int) -> sqlite3.Row | None:
    with connect() as conn:
        return conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()


def clear_pages(project_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM pages WHERE project_id = ?", (project_id,))


def replace_pages(project_id: int, pages: list[dict], **project_fields) -> None:
    """Commit a validated import in one transaction; readers never see half a book."""
    with connect() as conn:
        conn.execute("DELETE FROM pages WHERE project_id = ?", (project_id,))
        for page in pages:
            invalid = set(page) - ALLOWED_PAGE_COLUMNS
            if invalid:
                raise ValueError(f"Unsupported page columns: {sorted(invalid)}")
            values = {"project_id": project_id, "created_at": now(), **page}
            columns = ", ".join(values)
            placeholders = ", ".join("?" for _ in values)
            conn.execute(
                f"INSERT INTO pages ({columns}) VALUES ({placeholders})",
                tuple(values.values()),
            )
        conn.execute(
            "UPDATE projects SET status = 'imported', updated_at = ? WHERE id = ?",
            (now(), project_id),
        )
        for name in ("original_catalog", "import_config", "import_source_dir"):
            if name in project_fields:
                conn.execute(
                    f"UPDATE projects SET {name} = ? WHERE id = ?",
                    (project_fields[name], project_id),
                )


def add_page(
    project_id: int,
    page_no: int,
    source_name: str,
    source_path: str,
    width: int,
    height: int,
    thumb_path: str,
    status: str = "imported",
    flags: str = "",
) -> int:
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO pages
               (project_id, page_no, source_name, source_path, work_path,
                thumb_path, width, height, status, flags, created_at)
               VALUES (?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?)""",
            (
                project_id,
                page_no,
                source_name,
                source_path,
                thumb_path,
                width,
                height,
                status,
                flags,
                now(),
            ),
        )
        return int(cur.lastrowid)


def approve_all_pages(project_id: int) -> int:
    """Approve every eligible page in one transaction; return the updated count."""
    with connect() as conn:
        cursor = conn.execute(
            """UPDATE pages
               SET approved = 1
               WHERE project_id = ?
                 AND excluded = 0
                 AND status = 'preprocessed'
                 AND approved = 0""",
            (project_id,),
        )
        return int(cursor.rowcount)


def update_page(page_id: int, **fields: Any) -> None:
    values = {k: v for k, v in fields.items() if k in UPDATABLE_PAGE_COLUMNS}
    if not values:
        return
    assignments = ", ".join(f"{key} = ?" for key in values)
    with connect() as conn:
        conn.execute(
            f"UPDATE pages SET {assignments} WHERE id = ?",
            (*values.values(), page_id),
        )


def reorder_pages(project_id: int, order: list[int]) -> None:
    with connect() as conn:
        actual = {
            row[0]
            for row in conn.execute(
                "SELECT id FROM pages WHERE project_id = ?", (project_id,)
            )
        }
        if set(order) != actual or len(order) != len(actual):
            raise ValueError("Page order must contain every page exactly once")
        for index, page_id in enumerate(order, 1):
            conn.execute(
                "UPDATE pages SET sort_order = ? WHERE id = ? AND project_id = ?",
                (index, page_id, project_id),
            )


def create_job(project_id: int, kind: str, log_path: str) -> str:
    job_id = uuid.uuid4().hex
    with connect() as conn:
        conn.execute(
            """INSERT INTO jobs
               (id, project_id, kind, status, progress, message, log_path,
                created_at)
               VALUES (?, ?, ?, 'queued', 0, 'Queued', ?, ?)""",
            (job_id, project_id, kind, log_path, now()),
        )
    return job_id


def update_job(
    job_id: str,
    *,
    status: str | None = None,
    progress: int | None = None,
    message: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
) -> None:
    fields: dict[str, Any] = {}
    if status is not None:
        fields["status"] = status
    if progress is not None:
        fields["progress"] = max(0, min(100, int(progress)))
    if message is not None:
        fields["message"] = message[:500]
    if started_at is not None:
        fields["started_at"] = started_at
    if finished_at is not None:
        fields["finished_at"] = finished_at
    if not fields:
        return
    assignments = ", ".join(f"{key} = ?" for key in fields)
    with connect() as conn:
        conn.execute(
            f"UPDATE jobs SET {assignments} WHERE id = ?",
            (*fields.values(), job_id),
        )


def get_job(job_id: str) -> sqlite3.Row | None:
    with connect() as conn:
        return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def latest_job(project_id: int) -> sqlite3.Row | None:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM jobs WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (project_id,),
        ).fetchone()


def fail_running_jobs() -> None:
    """On startup, do not pretend a job survived a process restart."""
    with connect() as conn:
        interrupted = [
            int(row[0])
            for row in conn.execute(
                "SELECT DISTINCT project_id FROM jobs WHERE status IN ('queued', 'running')"
            )
        ]
        conn.execute(
            "UPDATE jobs SET status = 'error', message = 'Interrupted by app restart', "
            "finished_at = ? WHERE status IN ('queued', 'running')",
            (now(),),
        )
        for project_id in interrupted:
            conn.execute(
                "UPDATE projects SET status = 'needs_preprocess' "
                "WHERE id = ? AND status = 'preprocessing'",
                (project_id,),
            )


def has_active_job(project_id: int) -> bool:
    with connect() as conn:
        return (
            conn.execute(
                "SELECT 1 FROM jobs WHERE project_id = ? AND status IN ('queued', 'running') LIMIT 1",
                (project_id,),
            ).fetchone()
            is not None
        )


def delete_project(project_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))


def get_setting(key: str, default: str = "") -> str:
    try:
        with connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ?", (key,)
            ).fetchone()
            return str(row[0]) if row is not None else default
    except sqlite3.OperationalError:
        return default


def set_setting(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO app_settings (key, value) VALUES (?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
            (key, value),
        )


def get_all_settings() -> dict[str, str]:
    with connect() as conn:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}
