"""Copy, rename, split and thumbnail source images."""

from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .. import db, settings
from ..jobs import JobContext
from .calibration import save_geometry
from .orientation import apply_rotation, detect_rotation
from .page_geometry import find_page_quad, single_page_aspect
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
    if project["flatfield_path"] and project["flatfield_hash"]:
        book_images = []
        for path in images:
            with path.open("rb") as image_file:
                is_reference = (
                    hashlib.file_digest(image_file, "sha256").hexdigest()
                    == project["flatfield_hash"]
                )
            if is_reference:
                ctx.log(
                    f"{path.name}: white-sheet reference, not imported as a book page"
                )
            else:
                book_images.append(path)
        images = book_images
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
            frame_size = list(img.size)
            rotation = 0
            flags = ["split_spread"]
            bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
            # Rotate the whole spread before splitting so the physical left
            # page stays first in reading order.
            if project["auto_rotate"]:
                angle = detect_rotation(bgr)
                if angle:
                    rotation = angle
                    bgr = apply_rotation(bgr, angle)
                    img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                    flags.append(f"rotated:{angle}")
                    ctx.log(f"{path.name}: spread rotated {angle}°")
            pages: list[Image.Image] | None = None
            geometries: list[dict] = []
            crop_origin = (0, 0)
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
                geometries = [
                    {
                        "frame_size": frame_size,
                        "rotation": rotation,
                        "quad": quad.tolist(),
                        "aspect": aspect,
                    }
                    for quad in quads
                ]
                flags.extend(["spread_crop", "page_rectified"])
                ctx.log(
                    f"{path.name}: page edges and fold detected; both pages rectified"
                )
            elif project["smart_crop"]:
                box = bright_page_box(bgr)
                if box is not None:
                    x, y, w, h = box
                    crop_origin = (max(0, x - int(w * 0.01)), max(0, y - int(h * 0.01)))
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
                x, y = crop_origin
                geometries = [
                    {
                        "frame_size": frame_size,
                        "rotation": rotation,
                        "crop": [x + left, y, x + right, y + height],
                    }
                    for left, right in (
                        (0, min(width, half + overlap)),
                        (max(0, half - overlap), width),
                    )
                ]
            for part, geometry in zip(pages, geometries, strict=True):
                filename = f"page_{page_no:04d}.jpg"
                destination = source_out / filename
                part.save(
                    destination, "JPEG", quality=95, subsampling=0, dpi=(300, 300)
                )
                save_geometry(destination, geometry)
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
            img = load_rgb(path)
            frame_size = list(img.size)
            bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
            rotation = 0
            flags = ["single_page"]
            if project["auto_rotate"]:
                rotation = detect_rotation(bgr)
                bgr = apply_rotation(bgr, rotation)
                flags.append("orientation_checked")
                if rotation:
                    flags.append(f"rotated:{rotation}")
                    ctx.log(f"{path.name}: page rotated {rotation}°")
            geometry = {"frame_size": frame_size, "rotation": rotation}
            quad = find_page_quad(bgr) if project["smart_crop"] else None
            if quad is not None:
                aspect = single_page_aspect(
                    quad,
                    project["page_size"],
                    project["page_width_mm"],
                    project["page_height_mm"],
                )
                bgr = warp_spread_page(bgr, quad, aspect)
                geometry.update(quad=quad.tolist(), aspect=aspect)
                flags.append("page_rectified")
                ctx.log(
                    f"{path.name}: single page rectified, height/width {aspect:.3f}"
                )
            else:
                height, width = bgr.shape[:2]
                geometry["crop"] = [0, 0, width, height]
                if project["smart_crop"]:
                    flags.append("low_edge_confidence")
                    ctx.log(
                        f"{path.name}: paper edge not found; keeping full frame for review"
                    )
            filename = f"page_{page_no:04d}.jpg"
            destination = source_out / filename
            if (
                path.suffix.lower() in (".jpg", ".jpeg")
                and quad is None
                and rotation == 0
            ):
                shutil.copy2(path, destination)
            else:
                img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                img.save(destination, "JPEG", quality=95, subsampling=0, dpi=(300, 300))
            save_geometry(destination, geometry)
            thumb = thumbs / f"page_{page_no:04d}.jpg"
            make_thumb(destination, thumb)
            with Image.open(destination) as imported:
                width, height = imported.size
            db.add_page(
                project_id,
                page_no,
                path.name,
                str(destination),
                width,
                height,
                str(thumb),
                flags=",".join(flags),
            )
            page_no += 1

    db.update_project(project_id, status="imported")
    ctx.progress(100, f"Imported {page_no - 1} page(s)")
