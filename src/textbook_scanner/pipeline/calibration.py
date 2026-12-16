"""A separate white-sheet photo, mapped into each imported page's coordinates."""

from __future__ import annotations

import hashlib
import io
import uuid
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from ..provenance import read_json, write_json
from .orientation import apply_rotation
from .page_boundary import BoundaryCurves, warp_boundary_image
from .spread import warp_spread_page

MAX_UPLOAD_BYTES = 64 * 1024 * 1024


def store_reference(root: Path, contents: bytes) -> Path:
    """Validate before replacing the previous reference; never trust a filename."""
    if not contents or len(contents) > MAX_UPLOAD_BYTES:
        raise ValueError("Choose a white-sheet JPEG, PNG or TIFF smaller than 64 MB")
    try:
        with Image.open(io.BytesIO(contents)) as photo:
            if photo.format not in ("JPEG", "MPO", "PNG", "TIFF", "WEBP"):
                raise ValueError("Choose a JPEG, PNG, TIFF or WebP white-sheet photo")
            if min(photo.size) < 100 or photo.width * photo.height > 80_000_000:
                raise ValueError(
                    "Reference must be at least 100 × 100 pixels and at most 80 megapixels"
                )
            # Phone HDR JPEGs may be reported as MPO, with extra gain-map
            # frames. Calibration uses the visible primary photograph only.
            photo.seek(0)
            image = ImageOps.exif_transpose(photo).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError(
            "That file is not a readable image. Choose a white-sheet photo"
        ) from exc
    directory = root / "calibration"
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / "white-sheet.jpg"
    temporary = directory / f".white-sheet-{uuid.uuid4().hex}.tmp"
    try:
        image.save(temporary, "JPEG", quality=95, subsampling=0)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    original = directory / f"{hashlib.sha256(contents).hexdigest()}.original"
    if not original.exists():
        original.write_bytes(contents)
    return destination


def geometry_path(source: Path) -> Path:
    return source.with_suffix(".geometry.json")


def reference_sample(reference: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Sample the largest bright sheet, not the surrounding table or stand."""
    h, w = reference.shape[:2]
    scale = min(1.0, 1000 / max(h, w))
    sample = cv2.resize(
        reference,
        (max(1, round(w * scale)), max(1, round(h * scale))),
        interpolation=cv2.INTER_AREA,
    )
    gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
    _, mask = cv2.threshold(
        gray, max(40.0, float(np.percentile(gray, 95)) * 0.55), 255, cv2.THRESH_BINARY
    )
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        raise ValueError(
            "White-sheet reference is too dark to measure. Add a brighter reference or remove it"
        )
    largest = max(contours, key=cv2.contourArea)
    filled = np.zeros(mask.shape, np.uint8)
    cv2.drawContours(filled, [largest], -1, 255, thickness=cv2.FILLED)
    return sample, filled


def reference_wb_gains(reference: np.ndarray) -> np.ndarray:
    sample, mask = reference_sample(reference)
    inner = cv2.erode(mask, np.ones((7, 7), np.uint8)) > 0
    if int(inner.sum()) < 100:
        raise ValueError(
            "No usable white-sheet area found. Add a clearer reference or remove it"
        )
    point = np.median(sample[inner], axis=0).astype(np.float32)
    if float(point.min()) < 10:
        raise ValueError("Reference colour is too extreme to measure white balance")
    return np.clip(float(point.mean()) / point, 0.5, 2.0)


def reference_covers_page(reference: np.ndarray) -> bool:
    """Broad spatial correction needs coverage, not exact page registration."""
    _, mask = reference_sample(reference)
    return float((mask > 0).mean()) >= 0.90


def save_geometry(source: Path, geometry: dict) -> None:
    write_json(geometry_path(source), geometry)


def check_reference(
    reference: np.ndarray, source: Path, split: bool
) -> tuple[dict | None, int, int]:
    """Check spatial-map compatibility; global white balance needs no registration."""
    metadata = geometry_path(source)
    if metadata.exists():
        geometry = read_json(metadata)
        if not isinstance(geometry, dict):
            raise RuntimeError("Camera geometry metadata is unreadable")
        try:
            width, height = geometry["frame_size"]
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("Camera geometry metadata is invalid") from exc
    elif split:
        raise ValueError(
            "Camera-to-page geometry is unavailable for spatial light correction"
        )
    else:
        with Image.open(source) as photo:
            width, height = ImageOps.exif_transpose(photo).size
        geometry = None
    ref_h, ref_w = reference.shape[:2]
    if abs((ref_w / ref_h) / (width / height) - 1) > 0.01:
        raise ValueError(
            "Reference framing differs; spatial light correction is not suitable"
        )
    return geometry, width, height


def apply_geometry_warp(mapped: np.ndarray, geometry: dict) -> np.ndarray:
    """Apply stored upright-frame page geometry to a page/reference image."""
    boundary = BoundaryCurves.from_dict(geometry.get("boundary"))
    if boundary is not None:
        return warp_boundary_image(mapped, boundary, geometry.get("aspect"))
    if "quad" in geometry:
        return warp_spread_page(
            mapped, np.asarray(geometry["quad"], np.float32), geometry["aspect"]
        )
    x0, y0, x1, y1 = geometry["crop"]
    return mapped[y0:y1, x0:x1]


def page_reference(
    reference: np.ndarray,
    source: Path,
    split: bool,
    *,
    geometry_override: dict | None = None,
) -> np.ndarray:
    """Apply the import's rotation and warp/crop to the calibration photo too."""
    if geometry_override is not None:
        geometry = geometry_override
        width, height = geometry["frame_size"]
        ref_h, ref_w = reference.shape[:2]
        if abs((ref_w / ref_h) / (width / height) - 1) > 0.01:
            raise ValueError(
                "Reference framing differs; spatial light correction is not suitable"
            )
    else:
        geometry, width, height = check_reference(reference, source, split)
    mapped = cv2.resize(reference, (width, height), interpolation=cv2.INTER_AREA)
    if geometry is None:
        return mapped
    mapped = apply_rotation(mapped, geometry["rotation"])
    return apply_geometry_warp(mapped, geometry)
