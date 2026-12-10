"""Copy, rename, split and thumbnail source images."""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .. import db, settings
from ..jobs import JobContext
from ..maintenance import cleanup_intermediates
from ..provenance import (
    checkpoint,
    file_hash,
    import_config,
    project_for_job,
    save_manifest_safe,
)
from .calibration import save_geometry
from .orientation import apply_rotation, detect_rotation
from .page_geometry import find_page_quad, measure_page_quality, single_page_aspect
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
        if img.width * img.height > 80_000_000:
            raise ValueError(
                "Images above 80 megapixels exceed the safe processing budget"
            )
        return ImageOps.exif_transpose(img).convert("RGB")


def make_thumb_from_image(
    img: Image.Image, destination: Path, max_size: tuple[int, int] = (420, 560)
) -> None:
    thumb = img.copy()
    thumb.thumbnail(max_size, Image.Resampling.LANCZOS)
    destination.parent.mkdir(parents=True, exist_ok=True)
    thumb.save(destination, "JPEG", quality=85, optimize=True)


def make_thumb(
    source: Path, destination: Path, max_size: tuple[int, int] = (420, 560)
) -> None:
    make_thumb_from_image(load_rgb(source), destination, max_size)


def import_images(project_id: int, ctx: JobContext) -> None:
    project = project_for_job(project_id, ctx)
    if project is None:
        raise RuntimeError("Project not found")
    book = Path(project["root_dir"]).resolve()
    source = Path(project["source_dir"]).resolve()
    if source == book or book in source.parents:
        raise RuntimeError(
            "Choose the camera folder, not a folder inside this book project"
        )
    available = (
        bool(project["source_dir"].strip())
        and source.is_dir()
        and not getattr(ctx, "use_archived", False)
    )
    verified_originals = {}
    if available:
        required = (
            sum(p.stat().st_size for p in source.iterdir() if p.is_file()) * 3
            + 128 * 1024**2
        )
        if shutil.disk_usage(book).free < required:
            raise RuntimeError("Not enough free disk space to safely stage this import")
    if available:
        candidates = [
            p
            for p in source.iterdir()
            if p.is_file()
            and p.suffix.lower() in settings.IMAGE_EXTS | settings.RAW_EXTS
        ]
        names = {str(p): p.name for p in candidates}
    else:
        catalog = json.loads(project["original_catalog"])
        candidates = [book / item["path"] for item in catalog]
        names = {str(book / item["path"]): item["name"] for item in catalog}
        if not candidates:
            raise RuntimeError(f"Source folder does not exist: {source}")
        ctx.log("Camera folder unavailable; rebuilding from archived originals")
        for item in catalog:
            path = book / item["path"]
            digest = file_hash(path)
            if digest != item["sha256"]:
                raise RuntimeError(
                    "An archived camera original has changed; restore it from backup"
                )
            verified_originals[path] = digest
    catalog, archives, archive_names = [], [], {}
    archive_hashes = {}
    for path in candidates:
        checkpoint(ctx)
        sha = verified_originals.get(path) or file_hash(path)
        if sha == project["flatfield_hash"]:
            ctx.log(f"{path.name}: white-sheet reference, not imported as a book page")
            continue
        archived = book / "originals" / sha / Path(names[str(path)]).name
        archived.parent.mkdir(parents=True, exist_ok=True)
        if archived.exists():
            if (verified_originals.get(archived) or file_hash(archived)) != sha:
                raise RuntimeError(f"Archived original is damaged: {names[str(path)]}")
        else:
            temporary = archived.with_suffix(".tmp")
            try:
                shutil.copy2(path, temporary)
                if file_hash(temporary) != sha:
                    raise RuntimeError("Camera file changed while it was being copied")
                temporary.replace(archived)
            finally:
                temporary.unlink(missing_ok=True)
        archives.append(archived)
        archive_names[str(archived)] = names[str(path)]
        archive_hashes[archived] = sha
        catalog.append(
            dict(
                name=names[str(path)],
                path=archived.relative_to(book).as_posix(),
                sha256=sha,
            )
        )
    generation = book / "generations" / uuid.uuid4().hex
    for name in ("source/raw", "thumbs"):
        (generation / name).mkdir(parents=True, exist_ok=True)
    records = []
    try:
        _generate_images(
            project_id,
            ctx,
            generation,
            records,
            archives,
            archive_names,
            archive_hashes,
        )
        previous = {
            (p["original_hash"], p["source_name"], p["side"]): p
            for p in db.list_pages(project_id)
        }
        for record in records:
            old = previous.get(
                (
                    record["original_hash"],
                    record["source_name"],
                    record.get("side", "single"),
                )
            )
            if old is not None:
                for key in (
                    "rotation_override",
                    "crop_override",
                    "excluded",
                    "sort_order",
                    "expected_phrases",
                    "curl_override",
                ):
                    record[key] = old[key]
                if (
                    old["page_no"] == record["page_no"]
                    and Path(old["source_path"]).is_file()
                    and file_hash(Path(old["source_path"]))
                    == file_hash(Path(record["source_path"]))
                ):
                    for key in (
                        "work_path",
                        "work_hash",
                        "prep_revision",
                        "status",
                        "approved",
                        "flags",
                    ):
                        record[key] = old[key]
                    if old["status"] == "preprocessed" and old["work_path"]:
                        record.update(width=old["width"], height=old["height"])
        checkpoint(ctx)
        db.replace_pages(
            project_id,
            records,
            original_catalog=json.dumps(catalog),
            import_config=import_config(project),
            import_source_dir=project["source_dir"],
        )
    except BaseException:
        # This directory was created by this invocation and is not the active book.
        shutil.rmtree(generation)
        raise
    if save_manifest_safe(project_id, ctx.log):
        try:
            cleanup_intermediates(project_id, ctx=ctx)
        except Exception as exc:  # noqa: BLE001 - cleanup must not fail a good import
            ctx.log(f"Intermediate cleanup failed: {exc}")
    ctx.progress(100, f"Imported {len(records)} page(s); previous output preserved")


def _generate_one_image(
    path: Path,
    source_name: str,
    original_hash: str,
    start_page_no: int,
    project,
    split_overrides: dict,
    source_out: Path,
    thumbs: Path,
    ctx: JobContext,
) -> tuple[list[dict], list[str]]:
    checkpoint(ctx)
    logs: list[str] = []
    out_records: list[dict] = []
    page_no = start_page_no
    if project["split_spreads"]:
        img = load_rgb(path)
        frame_size = list(img.size)
        rotation = 0
        flags = ["split_spread"]
        bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
        # Rotate the whole spread before splitting so the physical left
        # page stays first in reading order.
        if project["auto_rotate"]:
            decision = detect_rotation(
                bgr, detailed=True, language=project["ocr_language"]
            )
            angle = decision["angle"] if isinstance(decision, dict) else decision
            status = decision["status"] if isinstance(decision, dict) else "checked"
            flags.extend(["orientation_attempted", f"orientation_{status}"])
            if angle:
                rotation = angle
                bgr = apply_rotation(bgr, angle)
                img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                flags.append(f"rotated:{angle}")
                logs.append(f"{path.name}: spread rotated {angle}°")
        pages: list[Image.Image] | None = None
        geometries: list[dict] = []
        crop_origin = (0, 0)
        split = split_overrides.get(original_hash)
        if split is not None:
            flags.append("manual_split")
        quads = (
            spread_page_quads(bgr)
            if project["smart_crop"] and split is None
            else None
        )
        if quads is not None:
            aspect = page_aspect(
                project["page_size"],
                project["page_width_mm"],
                project["page_height_mm"],
            )
            if aspect is None:
                aspect = spread_aspect(quads)
                logs.append(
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
            logs.append(
                f"{path.name}: page edges and fold detected; both pages rectified"
            )
        elif project["smart_crop"] and split is None:
            box = bright_page_box(bgr)
            if box is not None:
                x, y, w, h = box
                crop_origin = (max(0, x - int(w * 0.01)), max(0, y - int(h * 0.01)))
                bgr = crop_box(bgr, box)
                flags.append("spread_crop")
        if pages is None:
            img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            width, height = img.size
            half = round(width * split) if split is not None else width // 2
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
        for side, (part, geometry) in enumerate(zip(pages, geometries, strict=True)):
            part_bgr = cv2.cvtColor(np.asarray(part), cv2.COLOR_RGB2BGR)
            quad_arg = quads[side] if quads is not None else None
            quality = measure_page_quality(
                part_bgr,
                project["page_size"],
                project["page_width_mm"],
                project["page_height_mm"],
                quad=quad_arg,
            )
            geometry.update(
                effective_dpi=quality["effective_dpi"],
                sharpness=quality["sharpness"],
            )
            page_flags = list(flags)
            if quality["low_dpi"]:
                page_flags.append("low_dpi")
                logs.append(
                    f"{path.name} ({'left' if side == 0 else 'right'}): low effective DPI ({quality['effective_dpi']:.0f} DPI)"
                )
            if quality["blurry"]:
                page_flags.append("blurry")
                logs.append(
                    f"{path.name} ({'left' if side == 0 else 'right'}): image looks blurry (sharpness {quality['sharpness']:.0f})"
                )
            filename = f"page_{page_no:04d}.jpg"
            destination = source_out / filename
            part.save(
                destination, "JPEG", quality=95, subsampling=0, dpi=(300, 300)
            )
            save_geometry(destination, geometry)
            thumb = thumbs / f"page_{page_no:04d}.jpg"
            make_thumb_from_image(part, thumb)
            out_records.append(
                dict(
                    page_no=page_no,
                    source_name=source_name,
                    source_path=str(destination),
                    width=part.width,
                    height=part.height,
                    thumb_path=str(thumb),
                    flags=",".join(page_flags),
                    original_path=str(path),
                    original_hash=original_hash,
                    side="left" if side == 0 else "right",
                    sort_order=page_no,
                )
            )
            page_no += 1
    else:
        img = load_rgb(path)
        frame_size = list(img.size)
        bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
        rotation = 0
        flags = ["single_page"]
        if project["auto_rotate"]:
            decision = detect_rotation(
                bgr, detailed=True, language=project["ocr_language"]
            )
            rotation = decision["angle"] if isinstance(decision, dict) else decision
            status = decision["status"] if isinstance(decision, dict) else "checked"
            bgr = apply_rotation(bgr, rotation)
            flags.extend(["orientation_attempted", f"orientation_{status}"])
            if rotation:
                flags.append(f"rotated:{rotation}")
                logs.append(f"{path.name}: page rotated {rotation}°")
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
            logs.append(
                f"{path.name}: single page rectified, height/width {aspect:.3f}"
            )
        else:
            height, width = bgr.shape[:2]
            geometry["crop"] = [0, 0, width, height]
            if project["smart_crop"]:
                flags.append("low_edge_confidence")
                logs.append(
                    f"{path.name}: paper edge not found; keeping full frame for review"
                )
        quality = measure_page_quality(
            bgr,
            project["page_size"],
            project["page_width_mm"],
            project["page_height_mm"],
            quad=quad,
        )
        geometry.update(
            effective_dpi=quality["effective_dpi"],
            sharpness=quality["sharpness"],
        )
        if quality["low_dpi"]:
            flags.append("low_dpi")
            logs.append(f"{path.name}: low effective DPI ({quality['effective_dpi']:.0f} DPI)")
        if quality["blurry"]:
            flags.append("blurry")
            logs.append(f"{path.name}: image looks blurry (sharpness {quality['sharpness']:.0f})")
        filename = f"page_{page_no:04d}.jpg"
        destination = source_out / filename
        if (
            path.suffix.lower() in (".jpg", ".jpeg")
            and quad is None
            and rotation == 0
        ):
            shutil.copy2(path, destination)
            thumb_img = img
        else:
            thumb_img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            thumb_img.save(
                destination, "JPEG", quality=95, subsampling=0, dpi=(300, 300)
            )
        save_geometry(destination, geometry)
        thumb = thumbs / f"page_{page_no:04d}.jpg"
        make_thumb_from_image(thumb_img, thumb)
        height, width = bgr.shape[:2]
        out_records.append(
            dict(
                page_no=page_no,
                source_name=source_name,
                source_path=str(destination),
                width=width,
                height=height,
                thumb_path=str(thumb),
                flags=",".join(flags),
                original_path=str(path),
                original_hash=original_hash,
                sort_order=page_no,
            )
        )
    return out_records, logs


def _generate_images(
    project_id: int,
    ctx: JobContext,
    root: Path,
    records: list,
    all_files: list[Path],
    names: dict[str, str],
    hashes: dict[Path, str],
) -> None:
    project = project_for_job(project_id, ctx)
    if project is None:
        raise RuntimeError("Project not found")
    images = sorted(
        [p for p in all_files if p.suffix.lower() in settings.IMAGE_EXTS],
        key=lambda p: natural_key(Path(names[str(p)])),
    )
    raws = [p for p in all_files if p.suffix.lower() in settings.RAW_EXTS]
    if not images:
        if raws:
            raise RuntimeError(
                "Found RAW files but no JPEG/PNG files. Shoot RAW+JPEG and "
                "import the JPEGs, or convert the RAWs first."
            )
        raise RuntimeError("No supported book images found")

    source_out = root / "source"
    raw_out = source_out / "raw"
    thumbs = root / "thumbs"

    # Copy RAW originals untouched. They are archived, not processed.
    for raw in raws:
        shutil.copy2(raw, raw_out / raw.name)
    if raws:
        ctx.log(f"Archived {len(raws)} RAW file(s) in source/raw")

    split_overrides = json.loads(project["split_overrides"])
    stride = 2 if project["split_spreads"] else 1
    total = len(images)
    workers = max(1, min(4, os.cpu_count() or 1, total))
    ordered: list[list[dict] | None] = [None] * total
    if workers == 1:
        for index, path in enumerate(images):
            source_name = names[str(path)]
            ctx.progress(
                5 + int(70 * (index + 1) / total), f"Importing {source_name}"
            )
            item_records, logs = _generate_one_image(
                path,
                source_name,
                hashes[path],
                1 + index * stride,
                project,
                split_overrides,
                source_out,
                thumbs,
                ctx,
            )
            for msg in logs:
                ctx.log(msg)
            ordered[index] = item_records
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="import") as pool:
            futures = {
                pool.submit(
                    _generate_one_image,
                    path,
                    names[str(path)],
                    hashes[path],
                    1 + index * stride,
                    project,
                    split_overrides,
                    source_out,
                    thumbs,
                    ctx,
                ): (index, names[str(path)])
                for index, path in enumerate(images)
            }
            done = 0
            try:
                for future in as_completed(futures):
                    checkpoint(ctx)
                    index, source_name = futures[future]
                    item_records, logs = future.result()
                    done += 1
                    ctx.progress(
                        5 + int(70 * done / total), f"Imported {source_name}"
                    )
                    for msg in logs:
                        ctx.log(msg)
                    ordered[index] = item_records
            except BaseException:
                for future in futures:
                    future.cancel()
                raise
    for item_records in ordered:
        if item_records:
            records.extend(item_records)
