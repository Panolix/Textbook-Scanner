"""Copy, rename, split and thumbnail source images."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .. import db, settings
from ..jobs import JobContext
from .orientation import apply_rotation, detect_rotation
from .spread import (
    bright_page_box,
    crop_box,
    page_aspect,
    spread_aspect,
    spread_page_quads,
    warp_spread_page,
)


def natural_key(path: Path) -> list[object]:
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", path.name)
    ]


def load_rgb(path: Path) -> Image.Image:
    with Image.open(path) as img:
        return ImageOps.exif_transpose(img).convert("RGB")


def make_thumb(
    source: Path, destination: Path, max_size: tuple[int, int] = (420, 560)
) -> None:
    img = load_rgb(source)
    img.thumbnail(max_size, Image.Resampling.LANCZOS)
    destination.parent.mkdir(parents=True, exist_ok=True)
    img.save(destination, "JPEG", quality=85, optimize=True)


def reset_project_media(project_root: Path) -> None:
    for name in ("source", "work", "thumbs", "out"):
        path = project_root / name
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True, exist_ok=True)
    (project_root / "source" / "raw").mkdir(parents=True, exist_ok=True)


def import_images(project_id: int, ctx: JobContext) -> None:
    project = db.get_project(project_id)
    if project is None:
        raise RuntimeError("Project not found")
    source_dir = Path(project["source_dir"])
    if not source_dir.exists() or not source_dir.is_dir():
        raise RuntimeError(f"Source folder does not exist: {source_dir}")

    all_files = [p for p in source_dir.iterdir() if p.is_file()]
    images = sorted(
        [p for p in all_files if p.suffix.lower() in settings.IMAGE_EXTS],
        key=natural_key,
    )
    raws = [p for p in all_files if p.suffix.lower() in settings.RAW_EXTS]
    if not images:
        if raws:
            raise RuntimeError(
                "Found RAW files but no JPEG/PNG files. Shoot RAW+JPEG and "
                "import the JPEGs, or convert the RAWs first."
            )
        raise RuntimeError(f"No supported images found in {source_dir}")

    root = Path(project["root_dir"])
    reset_project_media(root)
    db.clear_pages(project_id)
    db.update_project(project_id, status="importing")

    source_out = root / "source"
    raw_out = source_out / "raw"
    thumbs = root / "thumbs"

    # Copy RAW originals untouched. They are archived, not processed.
    for raw in raws:
        shutil.copy2(raw, raw_out / raw.name)
    if raws:
        ctx.log(f"Archived {len(raws)} RAW file(s) in source/raw")

    page_no = 1
    total = len(images)
    for index, path in enumerate(images, start=1):
        ctx.progress(5 + int(70 * index / total), f"Importing {path.name}")
        if project["split_spreads"]:
            img = load_rgb(path)
            flags = ["split_spread"]
            bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
            # Rotate the whole spread before splitting so the physical left
            # page stays first in reading order.
            if project["auto_rotate"]:
                angle = detect_rotation(bgr)
                if angle:
                    bgr = apply_rotation(bgr, angle)
                    img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                    flags.append(f"rotated:{angle}")
                    ctx.log(f"{path.name}: spread rotated {angle}°")
            pages: list[Image.Image] | None = None
            quads = spread_page_quads(bgr) if project["smart_crop"] else None
            if quads is not None:
                aspect = page_aspect(
                    project["page_size"],
                    project["page_width_mm"],
                    project["page_height_mm"],
                )
                if aspect is None:
                    aspect = spread_aspect(quads)
                    ctx.log(
                        f"{path.name}: page shape {aspect:.3f} measured from the photo"
                    )
                pages = [
                    Image.fromarray(
                        cv2.cvtColor(
                            warp_spread_page(bgr, quad, aspect),
                            cv2.COLOR_BGR2RGB,
                        )
                    )
                    for quad in quads
                ]
                flags.extend(["spread_crop", "page_rectified"])
                ctx.log(
                    f"{path.name}: page edges and fold detected; both pages rectified"
                )
            elif project["smart_crop"]:
                box = bright_page_box(bgr)
                if box is not None:
                    bgr = crop_box(bgr, box)
                    flags.append("spread_crop")
            if pages is None:
                img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                width, height = img.size
                half = width // 2
                # Keep a small gutter overlap so the split cannot cut off the
                # first or last letters of either page.
                overlap = max(8, int(width * 0.012))
                pages = [
                    img.crop((0, 0, min(width, half + overlap), height)),
                    img.crop((max(0, half - overlap), 0, width, height)),
                ]
            for part in pages:
                filename = f"page_{page_no:04d}.jpg"
                destination = source_out / filename
                part.save(
                    destination, "JPEG", quality=95, subsampling=0, dpi=(300, 300)
                )
                thumb = thumbs / f"page_{page_no:04d}.jpg"
                make_thumb(destination, thumb)
                db.add_page(
                    project_id,
                    page_no,
                    path.name,
                    str(destination),
                    part.width,
                    part.height,
                    str(thumb),
                    flags=",".join(flags),
                )
                page_no += 1
        else:
            extension = path.suffix.lower()
            if extension in (".jpg", ".jpeg"):
                filename = f"page_{page_no:04d}.jpg"
                destination = source_out / filename
                shutil.copy2(path, destination)
            else:
                filename = f"page_{page_no:04d}.jpg"
                destination = source_out / filename
                img = load_rgb(path)
                img.save(destination, "JPEG", quality=95, subsampling=0, dpi=(300, 300))
            thumb = thumbs / f"page_{page_no:04d}.jpg"
            make_thumb(destination, thumb)
            width, height = Image.open(destination).size
            db.add_page(
                project_id,
                page_no,
                path.name,
                str(destination),
                width,
                height,
                str(thumb),
            )
            page_no += 1

    db.update_project(project_id, status="imported")
    ctx.progress(100, f"Imported {page_no - 1} page(s)")
