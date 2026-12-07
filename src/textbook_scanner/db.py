"""SQLite state. The project folders remain the source of truth."""

from __future__ import annotations

import re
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
    settings.ensure_dirs()
    conn = sqlite3.connect(settings.DB_PATH, timeout=30, factory=_Connection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(projects)")}
        if "dewarp" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN dewarp INTEGER NOT NULL DEFAULT 0"
            )
        if "ocr_language" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN ocr_language TEXT NOT NULL DEFAULT 'deu'"
            )
        if "auto_wb" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN auto_wb INTEGER NOT NULL DEFAULT 0"
            )
        if "auto_rotate" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN auto_rotate INTEGER NOT NULL DEFAULT 1"
            )
        if "smart_crop" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN smart_crop INTEGER NOT NULL DEFAULT 1"
            )
        if "page_width_mm" not in columns:
            conn.execute("ALTER TABLE projects ADD COLUMN page_width_mm REAL")
        if "page_height_mm" not in columns:
            conn.execute("ALTER TABLE projects ADD COLUMN page_height_mm REAL")
        if "flatfield_path" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN flatfield_path TEXT NOT NULL DEFAULT ''"
            )
        if "flatfield_name" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN flatfield_name TEXT NOT NULL DEFAULT ''"
            )
        if "flatfield_hash" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN flatfield_hash TEXT NOT NULL DEFAULT ''"
            )
        if "smart_dewarp" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN smart_dewarp INTEGER NOT NULL DEFAULT 1"
            )
        if "level_lighting" not in columns:
            conn.execute(
                "ALTER TABLE projects ADD COLUMN level_lighting INTEGER NOT NULL DEFAULT 1"
            )
        for name, declaration in {
            "original_catalog": "TEXT NOT NULL DEFAULT '[]'",
            "import_source_dir": "TEXT NOT NULL DEFAULT ''",
            "import_config": "TEXT NOT NULL DEFAULT ''",
            "pdf_revision": "TEXT NOT NULL DEFAULT ''",
            "ocr_revision": "TEXT NOT NULL DEFAULT ''",
            "split_overrides": "TEXT NOT NULL DEFAULT '{}'",
            "raw_hash": "TEXT NOT NULL DEFAULT ''",
            "output_hash": "TEXT NOT NULL DEFAULT ''",
            "first_printed_page": "INTEGER",
        }.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE projects ADD COLUMN {name} {declaration}")
        page_columns = {row[1] for row in conn.execute("PRAGMA table_info(pages)")}
        for name, declaration in {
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
        }.items():
            if name not in page_columns:
                conn.execute(f"ALTER TABLE pages ADD COLUMN {name} {declaration}")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS jobs_project_status ON jobs(project_id, status)"
        )
        job_columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
        for name, declaration in {
            "cancel_requested": "INTEGER NOT NULL DEFAULT 0",
            "config_snapshot": "TEXT NOT NULL DEFAULT '{}'",
        }.items():
            if name not in job_columns:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")


def slugify(text: str) -> str:
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or "book"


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


def list_projects() -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM projects ORDER BY updated_at DESC, id DESC"
        ).fetchall()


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
        "auto_rotate",
        "smart_crop",
        "dewarp",
        "smart_dewarp",
        "output_pdf",
        "output_txt",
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


def update_page(page_id: int, **fields: Any) -> None:
    allowed = {
        "work_path",
        "thumb_path",
        "width",
        "height",
        "status",
        "flags",
        "source_path",
        "source_name",
        "page_no",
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
    }
    values = {k: v for k, v in fields.items() if k in allowed}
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
        conn.execute(
            "UPDATE jobs SET status = 'error', message = 'Interrupted by app restart' "
            "WHERE status IN ('queued', 'running')"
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
