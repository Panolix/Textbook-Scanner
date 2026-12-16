"""Shared import/rebuild decision for processing and OCR comparison."""

from pathlib import Path
from .. import db
from ..jobs import StageContext
from ..provenance import import_config, parse_json, project_for_job
from .import_images import import_images


def ensure_import(project_id: int, ctx) -> None:
    project = project_for_job(project_id, ctx)
    if project is None:
        raise RuntimeError("Project not found")
    pages = db.list_pages(project_id)
    missing = any(
        not Path(page["source_path"]).is_file()
        for page in pages
        if not page["excluded"]
    )
    changed = project["import_config"] and project["import_config"] != import_config(
        project
    )
    if not pages or missing or changed or project["status"] == "needs_import":
        if (
            project["import_source_dir"]
            and project["source_dir"] != project["import_source_dir"]
            and project["source_dir"]
            and not Path(project["source_dir"]).is_dir()
        ):
            raise RuntimeError(
                "The new source folder does not exist. Choose a valid folder before importing"
            )
        catalog = parse_json(project["original_catalog"], None)
        if not isinstance(catalog, list):
            raise RuntimeError("Original camera catalog is unreadable")
        stage = StageContext(ctx, 0, 15)
        stage.use_archived = bool(catalog) and (
            not project["source_dir"]
            or project["source_dir"] == project["import_source_dir"]
        )
        ctx.log("Rebuilding page geometry from the selected camera originals")
        import_images(project_id, stage)
