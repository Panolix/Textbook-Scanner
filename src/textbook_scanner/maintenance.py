"""Reference-safe cleanup of derived intermediates.

Only ``generations/``, ``work/`` and ``thumbs/`` are considered. Originals,
published PDF history, backups and calibration files are never removed.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from . import db
from .provenance import PATH_FIELDS, parse_json


def _absolute(root: Path, value: str | None) -> Path | None:
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    try:
        path = path.resolve()
    except OSError:
        return None
    return path if root in path.parents else None


def referenced_paths(project, pages) -> tuple[Path, set[Path]]:
    root = Path(project["root_dir"]).resolve()
    references: set[Path] = set()

    def add(value: str | None) -> None:
        path = _absolute(root, value)
        if path is not None:
            references.add(path)

    for row in [project, *pages]:
        for key in PATH_FIELDS:
            add(row.get(key))
    for page in pages:
        source = _absolute(root, page.get("source_path"))
        if source is not None:
            references.add(source.with_suffix(".geometry.json"))
        work = _absolute(root, page.get("work_path"))
        if work is not None:
            references.add(work.with_name(work.stem + "_before_dewarp.jpg"))
            references.add(work.with_suffix(".dewarp.json"))
    for item in parse_json(project.get("original_catalog"), []):
        if isinstance(item, dict) and item.get("path"):
            add(item["path"])
    return root, references


def _is_referenced(directory: Path, references: set[Path]) -> bool:
    return any(directory == path or directory in path.parents for path in references)


def _newest_mtime(directory: Path) -> float | None:
    """Newest mtime in a directory tree; directory mtime alone ignores nested edits."""
    try:
        newest = directory.stat().st_mtime
    except OSError:
        return None
    for path in directory.rglob("*"):
        try:
            stamp = path.lstat().st_mtime
        except OSError:
            continue
        if stamp > newest:
            newest = stamp
    return newest


def cleanup_intermediates(
    project_id: int, grace_seconds: float = 3600, ctx=None
) -> list[Path]:
    """Delete unreferenced intermediates, keeping recent files for open reviews."""
    project = db.get_project(project_id)
    if project is None:
        return []
    pages = [dict(page) for page in db.list_pages(project_id)]
    root, references = referenced_paths(dict(project), pages)
    now = time.time()
    removed: list[Path] = []

    def old_enough(path: Path) -> bool:
        try:
            return now - path.stat().st_mtime >= grace_seconds
        except OSError:
            return False

    def old_enough_dir(directory: Path) -> bool:
        newest = _newest_mtime(directory)
        return newest is not None and now - newest >= grace_seconds

    def report(path: Path) -> None:
        if ctx is not None:
            ctx.log(f"Removed unused intermediate: {path.relative_to(root).as_posix()}")

    generations = root / "generations"
    if generations.is_dir():
        for directory in sorted(generations.iterdir()):
            if not directory.is_dir() or directory.is_symlink():
                continue
            if _is_referenced(directory, references) or not old_enough_dir(directory):
                continue
            try:
                shutil.rmtree(directory)
            except OSError as exc:
                if ctx is not None:
                    ctx.log(f"Could not remove {directory.name}: {exc}")
            else:
                removed.append(directory)
                report(directory)

    for folder in ("work", "thumbs"):
        directory = root / folder
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            if path in references or not old_enough(path):
                continue
            try:
                path.unlink()
            except OSError as exc:
                if ctx is not None:
                    ctx.log(f"Could not remove {path.name}: {exc}")
            else:
                removed.append(path)
                report(path)
    return removed
