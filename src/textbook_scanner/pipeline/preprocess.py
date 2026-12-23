"""Page flattening, edge detection, perspective correction, crop and deskew."""

from __future__ import annotations

import json
import os
import re
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .. import db, settings
from ..jobs import JobCancelled, JobContext
from ..maintenance import cleanup_intermediates
from ..provenance import (
    checkpoint,
    curl_enabled,
    file_hash,
    is_reference_page,
    prep_key,
    project_for_job,
    read_json,
    reference_hash,
    reference_path,
    require_current_import,
    save_manifest_safe,
    write_json,
)
from .calibration import (
    geometry_path,
    import_provenance_flags,
    page_reference,
    reference_covers_page,
    reference_wb_gains,
)
from .dewarp import dewarp_page
from .import_images import make_thumb_from_image
from .orientation import apply_rotation, detect_rotation
from .page_boundary import warp_boundary_image
from .page_geometry import (
    find_page_boundary,
    find_page_quad as find_page_quad,
    normalize_quad_fraction,
    order_points,
    single_page_aspect,
)
from .smart_dewarp import neural_dewarp_page, smart_dewarp_page
from .syntheticdoc import syntheticdoc_dewarp_page
from .spread import (
    _quad_angles_ok,
    bright_page_box,
    crop_box,
    warp_spread_page,
)


def read_bgr(path: Path) -> np.ndarray:
    with Image.open(path) as img:
        rgb = ImageOps.exif_transpose(img).convert("RGB")
        arr = np.array(rgb)
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def apply_flatfield(
    page: np.ndarray, reference: np.ndarray, strength: float = 0.85
) -> np.ndarray:
    """Correct uneven light and colour cast using a blank white reference frame."""
    h, w = page.shape[:2]
    ref = cv2.resize(reference, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32)
    # Ignore the dark stand around the sheet. A normalized blur prevents that
    # surround from bleeding into the paper's illumination map at its edges.
    gray = cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY)
    paper = gray >= max(5.0, float(np.percentile(gray, 90)) * 0.5)
    if int(paper.sum()) < 100:
        raise ValueError("White-sheet reference is too dark to measure the light")
    weights = paper.astype(np.float32)
    sigma = max(30.0, min(h, w) / 18.0)
    weight_blur = cv2.GaussianBlur(weights, (0, 0), sigmaX=sigma, sigmaY=sigma)
    ref_blur = cv2.GaussianBlur(
        ref * weights[..., None], (0, 0), sigmaX=sigma, sigmaY=sigma
    )
    ref_blur /= np.maximum(weight_blur[..., None], 0.001)
    # A shared neutral target corrects the sheet's colour cast as well as
    # vignetting. Per-channel targets would preserve the original colour cast.
    target = float(ref[paper].mean())
    ratio = np.clip(target / np.maximum(ref_blur, 1.0), 0.5, 2.0)
    ratio[weight_blur < 0.1] = 1.0
    corrected = page.astype(np.float32) * ratio
    blended = page.astype(np.float32) * (1.0 - strength) + corrected * strength
    return np.clip(blended, 0, 255).astype(np.uint8)


def auto_white_balance(image: np.ndarray) -> np.ndarray:
    """Neutralize the paper colour without touching the page layout.

    The bright 15% of the page is assumed to be paper. Its per-channel means
    become the white point. This removes a tungsten/orange cast; it is optional
    because strong colour pages can shift slightly.
    """
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    threshold = float(np.percentile(gray, 85))
    mask = gray >= threshold
    if int(mask.sum()) < 100:
        return image
    means = np.array(
        [float(image[..., channel][mask].mean()) for channel in range(3)],
        dtype=np.float32,
    )
    target = float(means.mean())
    gains = target / np.maximum(means, 1.0)
    corrected = image.astype(np.float32) * gains.reshape(1, 1, 3)
    return np.clip(corrected, 0, 255).astype(np.uint8)


_LEVEL_HIGHLIGHT_KNEE = 232.0
_LEVEL_HIGHLIGHT_CEILING = 248.0


def _soft_highlight_shoulder(
    scaled: np.ndarray,
    threshold: float = _LEVEL_HIGHLIGHT_KNEE,
    ceiling: float = _LEVEL_HIGHLIGHT_CEILING,
) -> np.ndarray:
    """Compress bright values with a C1 soft knee instead of hard clipping.

    Luminance at or below ``threshold`` is unchanged; above it, values roll off
    smoothly toward ``ceiling`` while preserving hue/channel ratios. This keeps
    paper bright (~236-242) but retains highlight detail in bright photos and
    white backgrounds instead of clipping them to 255 after leveling gain.
    """
    if scaled.dtype != np.float32:
        scaled = scaled.astype(np.float32)
    luminance = 0.114 * scaled[..., 0] + 0.587 * scaled[..., 1] + 0.299 * scaled[..., 2]
    over = luminance > threshold
    if np.any(over):
        span = max(float(ceiling) - float(threshold), 1.0)
        values = luminance[over]
        mapped = threshold + span * (1.0 - np.exp(-(values - threshold) / span))
        factor = mapped / np.maximum(values, 1e-3)
        scaled[over] *= factor[:, None]
    return scaled


def level_page_lighting(
    image: np.ndarray,
    *,
    side: str = "single",
    strength: float = 0.75,
    target_white: float = 242.0,
    neutralize_cast: float = 0.70,
) -> np.ndarray:
    """Soft flatbed lighting leveling + 1D inner-spine shadow recovery without artwork halos.

    Bright values use a luminance soft-knee shoulder so leveled paper stays
    bright while bright photos/white backgrounds retain highlight detail
    instead of clipping after the illumination gain.
    """
    h, w = image.shape[:2]
    if min(h, w) < 32:
        return image
    scale = min(1.0, 900.0 / max(h, w))
    sw, sh = max(32, round(w * scale)), max(32, round(h * scale))
    small_bgr = cv2.resize(image, (sw, sh), interpolation=cv2.INTER_AREA)
    small = small_bgr.astype(np.float32)

    hsv = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2HSV)
    sat = hsv[..., 1].astype(np.float32)
    val = hsv[..., 2].astype(np.float32)

    local_max = cv2.dilate(val, np.ones((21, 21), np.uint8))
    sat_thresh = max(38.0, float(np.percentile(sat, 55)) * 1.4)
    paper = (val >= np.maximum(85.0, local_max * 0.80)) & (sat <= sat_thresh)
    if int(paper.sum()) < sw * sh * 0.05:
        paper = val >= np.percentile(val, 75)

    gw, gh = 24, 32
    cell_x = np.linspace(0, sw, gw + 1, dtype=int)
    cell_y = np.linspace(0, sh, gh + 1, dtype=int)
    grid_rgb = np.zeros((gh, gw, 3), dtype=np.float32)
    grid_w = np.zeros((gh, gw), dtype=np.float32)
    for iy in range(gh):
        y0, y1 = cell_y[iy], cell_y[iy + 1]
        for ix in range(gw):
            x0, x1 = cell_x[ix], cell_x[ix + 1]
            mask = paper[y0:y1, x0:x1]
            if int(mask.sum()) >= 12:
                pts = small[y0:y1, x0:x1][mask]
                grid_rgb[iy, ix] = np.percentile(pts, 75, axis=0)
                grid_w[iy, ix] = 1.0

    if int(grid_w.sum()) == 0:
        return image

    sigma_g = 2.5
    w_blur = cv2.GaussianBlur(grid_w, (0, 0), sigmaX=sigma_g, sigmaY=sigma_g)
    rgb_blur = cv2.GaussianBlur(
        grid_rgb * grid_w[..., None], (0, 0), sigmaX=sigma_g, sigmaY=sigma_g
    )
    bg_grid = rgb_blur / np.maximum(w_blur[..., None], 1e-4)
    bg_grid = cv2.GaussianBlur(bg_grid, (0, 0), sigmaX=1.2, sigmaY=1.2)
    bg_small = cv2.resize(bg_grid, (sw, sh), interpolation=cv2.INTER_CUBIC)

    # 1D horizontal illumination recovery strictly near the narrow inner spine edge
    # so binding shadows brighten smoothly without altering center paper or creating photo halos.
    gutter_cols = max(8, int(round(sw * 0.12)))
    col_indices: list[int] = []
    if side in ("left", "single"):
        col_indices.extend(range(max(0, sw - gutter_cols), sw))
    if side in ("right", "single"):
        col_indices.extend(range(0, min(sw, gutter_cols)))
    if col_indices:
        col_rgb = np.full((sw, 3), np.nan, dtype=np.float32)
        for cx in col_indices:
            col_paper = paper[:, cx]
            if int(col_paper.sum()) >= max(16, int(sh * 0.08)):
                col_rgb[cx] = np.percentile(small[col_paper, cx], 80, axis=0)
        valid = np.flatnonzero(np.isfinite(col_rgb[:, 0]))
        if len(valid) >= 4:
            smooth_1d = np.zeros((sw, 3), dtype=np.float32)
            for ch in range(3):
                interp_vals = np.interp(
                    np.arange(sw, dtype=np.float32),
                    valid.astype(np.float32),
                    col_rgb[valid, ch],
                )
                smooth_1d[:, ch] = cv2.GaussianBlur(
                    interp_vals.reshape(1, -1), (0, 0), sigmaX=max(2.0, sw * 0.008)
                ).ravel()
            for cx in col_indices:
                dist = (sw - 1 - cx) if (side == "left" or cx >= sw // 2) else cx
                blend_1d = max(0.0, 1.0 - dist / max(1.0, float(gutter_cols)))
                target_col = np.minimum(bg_small[:, cx, :], smooth_1d[None, cx, :])
                bg_small[:, cx, :] = (
                    bg_small[:, cx, :] * (1.0 - blend_1d) + target_col * blend_1d
                )

    bg = cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_CUBIC)
    bg = np.maximum(bg, 40.0)

    bg_luma = bg.mean(axis=2, keepdims=True)
    target_rgb = target_white * (
        neutralize_cast + (1.0 - neutralize_cast) * (bg / np.maximum(bg_luma, 1.0))
    )
    gain_cap = 1.48 + max(0.0, float(strength) - 0.75) * 1.4
    gain = np.clip(target_rgb / bg, 0.88, gain_cap)
    blended_gain = (1.0 - strength) + gain * strength
    scaled = _soft_highlight_shoulder(image.astype(np.float32) * blended_gain)
    return np.clip(scaled, 0, 255).astype(np.uint8)


def reduce_glare(image: np.ndarray) -> np.ndarray:
    """Recover local ink contrast inside washed-out overhead glare patches on glossy pages."""
    h, w = image.shape[:2]
    if min(h, w) < 32:
        return image
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    luma = lab[..., 0]
    chroma = np.sqrt((lab[..., 1] - 128.0) ** 2 + (lab[..., 2] - 128.0) ** 2)

    scale = min(1.0, 640.0 / max(h, w))
    sw, sh = max(32, round(w * scale)), max(32, round(h * scale))
    small_l = cv2.resize(luma, (sw, sh), interpolation=cv2.INTER_AREA)
    small_c = cv2.resize(chroma, (sw, sh), interpolation=cv2.INTER_AREA)

    # Local bright paper ceiling and raised dark-ink floor indicate specular reflection.
    k_bg = max(15, (min(sh, sw) // 16) | 1)
    bright_local = cv2.GaussianBlur(
        cv2.dilate(small_l, np.ones((9, 9), np.uint8)),
        (0, 0),
        sigmaX=max(8.0, k_bg * 0.45),
        sigmaY=max(8.0, k_bg * 0.45),
    )
    ink_floor = cv2.GaussianBlur(
        cv2.erode(small_l, np.ones((7, 7), np.uint8)),
        (0, 0),
        sigmaX=max(6.0, k_bg * 0.35),
        sigmaY=max(6.0, k_bg * 0.35),
    )
    # Specular veil lifts both paper (>222) and printed strokes (>72) while flattening chroma.
    veil_small = (
        np.clip((bright_local - 218.0) / 30.0, 0.0, 1.0)
        * np.clip((ink_floor - 52.0) / 85.0, 0.0, 1.0)
        * np.clip((26.0 - small_c) / 18.0, 0.15, 1.0)
    )
    if float(np.percentile(veil_small, 95)) < 0.08:
        return image

    veil = cv2.resize(veil_small, (w, h), interpolation=cv2.INTER_LINEAR)
    local_paper = cv2.resize(bright_local, (w, h), interpolation=cv2.INTER_LINEAR)
    local_floor = cv2.resize(ink_floor, (w, h), interpolation=cv2.INTER_LINEAR)
    # Stretch only pixels sitting below the bright paper surface back toward true dark ink.
    below = np.maximum(0.0, local_paper - luma)
    span = np.maximum(
        24.0, local_paper - np.minimum(local_paper - 24.0, local_floor * 0.85)
    )
    normalized = np.clip(1.0 - (below / span), 0.0, 1.0)
    gamma_l = np.clip((normalized**1.45) * 246.0, 0.0, 255.0)
    # Only darken ink/midtones inside glare; keep white paper background bright.
    mask = veil * np.clip((local_paper - luma - 6.0) / 28.0, 0.0, 1.0) * 0.80
    lab[..., 0] = np.clip(
        luma * (1.0 - mask) + np.minimum(luma, gamma_l) * mask, 0.0, 255.0
    )
    return cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2BGR)


def warp_page(image: np.ndarray, points: np.ndarray, margin: int = 12) -> np.ndarray:
    rect = order_points(points)
    tl, tr, br, bl = rect
    width_a = np.linalg.norm(br - bl)
    width_b = np.linalg.norm(tr - tl)
    height_a = np.linalg.norm(tr - br)
    height_b = np.linalg.norm(tl - bl)
    max_width = max(int(width_a), int(width_b))
    max_height = max(int(height_a), int(height_b))
    if max_width < 50 or max_height < 50:
        raise ValueError("Detected page is too small")
    destination = np.array(
        [
            [margin, margin],
            [max_width + margin, margin],
            [max_width + margin, max_height + margin],
            [margin, max_height + margin],
        ],
        dtype="float32",
    )
    matrix = cv2.getPerspectiveTransform(rect, destination)
    return cv2.warpPerspective(
        image,
        matrix,
        (max_width + margin * 2, max_height + margin * 2),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )


def deskew(image: np.ndarray) -> tuple[np.ndarray, float]:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    lines = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 180,
        threshold=100,
        minLineLength=max(80, image.shape[1] // 5),
        maxLineGap=20,
    )
    if lines is None:
        return image, 0.0
    angles: list[float] = []
    for line in np.asarray(lines).reshape(-1, 4):
        x1, y1, x2, y2 = line
        angle = float(np.degrees(np.arctan2(y2 - y1, x2 - x1)))
        if abs(angle) < 5.0:
            angles.append(angle)
    if len(angles) < 6:
        return image, 0.0
    median = float(np.median(angles))
    if abs(median) < 0.25:
        return image, 0.0
    h, w = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), median, 1.0)
    rotated = cv2.warpAffine(
        image,
        matrix,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )
    return rotated, median


_ATTENTION_FLAG_RE = re.compile(
    r"low_|error|failed|mismatch|review|unavailable|pending|blur"
)


def fit_to_page(
    image: np.ndarray,
    page_size: str,
    dpi: int,
    width_mm: float | None = None,
    height_mm: float | None = None,
) -> tuple[np.ndarray, float]:
    """Downscale to the target page resolution; keep a truthful DPI for img2pdf."""
    long_mm = settings.page_long_edge_mm(page_size, width_mm, height_mm)
    target_px = int(round(long_mm / 25.4 * dpi))
    h, w = image.shape[:2]
    long_px = max(h, w)
    if long_px > target_px:
        scale = target_px / long_px
        image = cv2.resize(
            image,
            (max(1, int(w * scale)), max(1, int(h * scale))),
            interpolation=cv2.INTER_AREA,
        )
        long_px = max(image.shape[:2])
    dpi_meta = long_px / (long_mm / 25.4)
    return image, dpi_meta


# Optional extra clarity toward the camera-facing outer page edge. Disabled by
# default: lens rim softness depends on the lens, aperture and framing (a
# centered single page in a wide frame sits in the sharp centre), so an
# unconditional boost is not lens-agnostic. Per-page center-vs-rim acutance
# gating was evaluated and is too content-confounded (sidebars, captions and
# multi-column layouts) to steer this reliably. The rim term remains available
# as an explicit opt-in parameter / constant for testing.
RIM_CLARITY_GAIN = 0.0
RIM_CLARITY_SIGMA = 0.9
RIM_CLARITY_SPAN = 0.22
# Noise-cored Y-channel clarity for resampled pages. A slightly stronger value
# than the old 0.22 recovers the edge acutance lost when warp-time sharpening
# was consolidated here (about 2-3% on previously dewarped pages) without
# raising paper noise, since the soft mask skips smooth low-contrast areas.
CLARITY_AMOUNT = 0.36


def restore_text_crispness(
    image: np.ndarray,
    *,
    amount: float = 0.22,
    sigma: float = 0.55,
    side: str = "single",
    rim_gain: float = 0.0,
    rim_sigma: float = RIM_CLARITY_SIGMA,
    rim_span: float = RIM_CLARITY_SPAN,
) -> np.ndarray:
    """Recover subtle post-warp/downscale typography clarity on luminance edges only.

    Uses soft-cored Y-channel unsharp masking so smooth paper backgrounds,
    subtle gradients, and color chroma stay free of amplification noise.
    ``rim_gain > 0`` adds a gentle second unsharp term that ramps smoothly
    toward the outer page edge (left side of a left page, right side of a
    right page, both sides of a single page) to offset lens softness toward
    the frame rim. The inner gutter side is never boosted.
    """
    if min(image.shape[:2]) < 1000 or amount <= 0.0:
        return image
    ycrcb = cv2.cvtColor(image, cv2.COLOR_BGR2YCrCb)
    y = ycrcb[..., 0].astype(np.float32)
    blurred = cv2.GaussianBlur(y, (0, 0), sigmaX=sigma, sigmaY=sigma)
    detail = y - blurred
    mask = np.clip((np.abs(detail) - 2.5) / 8.0, 0.0, 1.0)
    sharpened = y + detail * (amount * mask)
    if rim_gain > 0.0 and side in ("left", "right", "single"):
        rim_blurred = (
            cv2.GaussianBlur(y, (0, 0), sigmaX=rim_sigma, sigmaY=rim_sigma)
            if rim_sigma != sigma
            else blurred
        )
        rim_detail = y - rim_blurred
        rim_mask = np.clip((np.abs(rim_detail) - 3.0) / 10.0, 0.0, 1.0)
        width = image.shape[1]
        span = max(1.0, width * float(rim_span))
        positions = np.arange(width, dtype=np.float32)

        def _rim_ramp(distance: np.ndarray) -> np.ndarray:
            u = np.clip(1.0 - distance / span, 0.0, 1.0)
            return u * u * (3.0 - 2.0 * u)

        if side == "left":
            ramp = _rim_ramp(positions)
        elif side == "right":
            ramp = _rim_ramp((width - 1) - positions)
        else:
            ramp = np.maximum(_rim_ramp(positions), _rim_ramp((width - 1) - positions))
        sharpened = sharpened + rim_detail * (
            rim_mask * (float(rim_gain) * ramp[None, :])
        )
    ycrcb[..., 0] = np.clip(sharpened, 0, 255).astype(np.uint8)
    return cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR)


def save_jpeg(image: np.ndarray, path: Path, dpi: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    temporary = path.with_name(f".{path.name}-{uuid.uuid4().hex}.tmp")
    try:
        Image.fromarray(rgb).save(
            temporary, "JPEG", quality=92, subsampling=0, dpi=(dpi, dpi), optimize=True
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _preprocess_one_page(
    page,
    project,
    calibration_hash: str | None,
    reference: np.ndarray | None,
    external_reference: bool,
    wb_gains: np.ndarray | None,
    work_dir: Path,
    thumb_dir: Path,
    use_cache: bool,
    ctx: JobContext,
) -> tuple[str, int, dict | None, list[str]]:
    page_no = int(page["page_no"])
    logs: list[str] = []
    checkpoint(ctx)
    try:
        source = Path(page["source_path"])
        revision = prep_key(project, page, calibration_hash=calibration_hash)
        work_path = (
            work_dir / f"page_{page_no:04d}_{revision[:12]}_{uuid.uuid4().hex[:8]}.jpg"
        )
        if (
            use_cache
            and page["status"] == "preprocessed"
            and page["prep_revision"] == revision
            and page["work_path"]
            and Path(page["work_path"]).is_file()
            and file_hash(Path(page["work_path"])) == page["work_hash"]
        ):
            logs.append(f"Page {page_no}: reused validated preprocessing")
            return "cached", page["id"], None, logs
        # Keep import-stage provenance, but drop stale processing flags.
        flags = import_provenance_flags(page)
        if (
            not page["quad_override"]
            and "single_page" in flags
            and "low_edge_confidence" in (page["flags"] or "")
        ):
            flags.append("low_edge_confidence")
        override_quad = None
        if page["quad_override"]:
            try:
                override_quad = normalize_quad_fraction(
                    json.loads(page["quad_override"])
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Manual page corners are invalid: {exc}") from exc
        override_geometry = None
        if override_quad is not None:
            original = Path(page["original_path"]) if page["original_path"] else None
            if original is None or not original.is_file():
                raise ValueError(
                    "Camera photo is unavailable for this legacy import; re-import "
                    "the photos before using manual page corners"
                )
            source_geometry = read_json(geometry_path(source), {})
            if not isinstance(source_geometry, dict):
                source_geometry = {}
            rotation = source_geometry.get("rotation", 0)
            if rotation not in (0, 90, 180, 270):
                rotation = 0
            camera_upright = read_bgr(original)
            if rotation:
                camera_upright = apply_rotation(camera_upright, rotation)
            cam_h, cam_w = camera_upright.shape[:2]
            quad_pixels = np.asarray(override_quad, np.float32) * np.array(
                [float(cam_w - 1), float(cam_h - 1)], np.float32
            )
            aspect = single_page_aspect(
                quad_pixels,
                project["page_size"],
                project["page_width_mm"],
                project["page_height_mm"],
            )
            frame_size = source_geometry.get("frame_size")
            if not (isinstance(frame_size, (list, tuple)) and len(frame_size) == 2):
                frame_size = [cam_w, cam_h]
            override_geometry = {
                "frame_size": list(frame_size),
                "rotation": rotation,
                "quad": quad_pixels.tolist(),
                "aspect": aspect,
            }
            image = warp_spread_page(camera_upright, quad_pixels, aspect)
            flags = [
                flag
                for flag in flags
                if flag not in ("manual_quad", "page_rectified", "low_edge_confidence")
            ]
            flags.extend(["manual_quad", "page_rectified"])
            logs.append(
                f"Page {page_no}: rebuilt from the camera photo with manual page corners"
            )
        else:
            image = read_bgr(source)

        # Correct lighting in the page coordinate system before further processing.
        if reference is not None:
            if external_reference:
                try:
                    mapped_reference = page_reference(
                        reference,
                        source,
                        "split_spread" in flags or "single_page" in flags,
                        geometry_override=override_geometry,
                    )
                    if not reference_covers_page(mapped_reference):
                        raise ValueError("Sheet does not cover this page's image area")
                except ValueError as exc:
                    # Handheld/casual reference shots still supply a useful
                    # global white point. Do not stretch or extrapolate a
                    # shading map, and do not block the book pipeline.
                    image = np.clip(
                        np.rint(image.astype(np.float32) * wb_gains.reshape(1, 1, 3)),
                        0,
                        255,
                    ).astype(np.uint8)
                    flags.extend(["reference_wb", "reference_wb_only"])
                    logs.append(f"Page {page_no}: reference white balance only ({exc})")
                else:
                    image = apply_flatfield(image, mapped_reference)
                    flags.extend(["flatfield", "reference_wb"])
            elif override_geometry is None:
                image = apply_flatfield(image, reference)
                flags.extend(["flatfield", "reference_wb"])
            else:
                logs.append(
                    f"Page {page_no}: legacy page reference skipped for manual camera crop"
                )

        already_rotated = (
            "orientation_attempted" in flags
            or "orientation_checked" in flags
            or any(flag.startswith("rotated:") for flag in flags)
        )
        if project["auto_rotate"] and not already_rotated and override_quad is None:
            angle = detect_rotation(image, language=project["ocr_language"])
            if angle:
                image = apply_rotation(image, angle)
                flags.append(f"rotated:{angle}")
                logs.append(f"Page {page_no}: rotated {angle}°")
        elif already_rotated or override_quad is not None:
            logs.append(f"Page {page_no}: using orientation checked at import")

        # Bring existing raw single-page imports through the same known-
        # aspect warp before UVDoc can zoom or crop their margins. This is
        # a processing flag, not import provenance: every rerun starts raw.
        if (
            project["smart_crop"]
            and "split_spread" not in flags
            and "single_page" not in flags
            and "page_rectified" not in flags
            and "page_warped" not in flags
        ):
            boundary = find_page_boundary(image)
            if boundary is not None:
                aspect = single_page_aspect(
                    boundary.quad,
                    project["page_size"],
                    project["page_width_mm"],
                    project["page_height_mm"],
                )
                image = warp_boundary_image(image, boundary, aspect)
                flags.append("page_warped")
            else:
                flags.append("low_edge_confidence")
                logs.append(
                    f"Page {page_no}: paper edge not found; keeping full frame for review"
                )

        use_curl = curl_enabled(project, page)
        curl_override = (
            page["curl_override"] if "curl_override" in page.keys() else "inherit"
        )
        neural_requested = curl_override != "off" and (
            bool(project["dewarp"]) or curl_override == "neural"
        )

        if (
            project["dewarp"]
            and use_curl
            and "page_rectified" not in flags
            and "page_warped" not in flags
        ):
            try:
                image = dewarp_page(
                    image, cancel_check=getattr(ctx, "check_cancelled", None)
                )
                flags.append("dewarped")
            except Exception as exc:  # noqa: BLE001
                logs.append(f"Page {page_no}: UVDoc dewarp failed: {exc}")
                flags.append("dewarp_failed")
        elif project["dewarp"] and use_curl:
            logs.append(
                f"Page {page_no}: geometry rectified page; neural unwarp will run "
                "with edge-preserving normalization and quality guards"
            )

        # Preserve the pre-tone raster for the neural unwarp candidate: UVDoc
        # was trained on natural photos, so lighting leveling before it can
        # change its predicted grid.
        tone_source = image
        if project["auto_wb"] and reference is None:
            image = auto_white_balance(image)
            flags.append("auto_wb")

        if "page_rectified" in flags or "page_warped" in flags:
            # The page was already warped to a straight paper rectangle at
            # import; re-detecting edges here would only crop it again.
            logs.append(f"Page {page_no}: using import-rectified page")
        elif "split_spread" in flags and project["smart_crop"]:
            boundary = find_page_boundary(image)
            if boundary is None and project["smart_crop"]:
                box = bright_page_box(image)
                if box is not None and (
                    box[2] >= image.shape[1] * 0.75 and box[3] >= image.shape[0] * 0.75
                ):
                    pre_crop_shape = image.shape
                    image = crop_box(image, box, margin_ratio=0.012)
                    if tone_source.shape == pre_crop_shape:
                        tone_source = crop_box(tone_source, box, margin_ratio=0.012)
                    flags.append("smart_crop")
                    logs.append(f"Page {page_no}: smart-cropped to page area")
                    boundary = find_page_boundary(image)
            if boundary is not None:
                quad = boundary.quad
                qh, qw = image.shape[:2]
                q_w = (
                    float(np.linalg.norm(quad[1] - quad[0]))
                    + float(np.linalg.norm(quad[2] - quad[3]))
                ) * 0.5
                q_h = (
                    float(np.linalg.norm(quad[3] - quad[0]))
                    + float(np.linalg.norm(quad[2] - quad[1]))
                ) * 0.5
                if (
                    not _quad_angles_ok(quad, 78.0, 102.0)
                    or q_w < qw * 0.77
                    or q_h < qh * 0.77
                ):
                    boundary = None
            if boundary is None:
                # Do not crop blindly: keeping the frame is safer than
                # cutting a map or a poster. The flag tells the user to
                # review the page.
                flags.append("low_edge_confidence")
                logs.append(f"Page {page_no}: page edge not found; keeping full frame")
            else:
                pre_warp_shape = image.shape
                warped_tone = (
                    warp_boundary_image(tone_source, boundary, None)
                    if tone_source.shape == pre_warp_shape
                    else None
                )
                image = warp_boundary_image(image, boundary, None)
                if warped_tone is not None:
                    tone_source = warped_tone

        if "page_rectified" in flags or "page_warped" in flags:
            # The four-point warp already squared the page, and Hough
            # deskew on an illustration-heavy page tends to over-rotate.
            logs.append(f"Page {page_no}: page already squared by the four-point warp")
        elif "split_spread" in flags and project["smart_crop"]:
            pre_deskew_shape = image.shape
            image, angle = deskew(image)
            if abs(angle) >= 0.25:
                flags.append(f"deskewed:{angle:.2f}")
                if tone_source.shape == pre_deskew_shape:
                    # Apply the same Hough angle so the pre-tone raster stays aligned.
                    th, tw = tone_source.shape[:2]
                    matrix = cv2.getRotationMatrix2D((tw / 2, th / 2), angle, 1.0)
                    tone_source = cv2.warpAffine(
                        tone_source,
                        matrix,
                        (tw, th),
                        flags=cv2.INTER_CUBIC,
                        borderMode=cv2.BORDER_CONSTANT,
                        borderValue=(255, 255, 255),
                    )

        # Crop percentages refer to the rectified page before manual rotation.
        if page["crop_override"]:
            x0, y0, x1, y1 = json.loads(page["crop_override"])
            h, w = image.shape[:2]
            pre_crop_shape = image.shape
            crop_slices = (
                slice(round(y0 * h), round(y1 * h)),
                slice(round(x0 * w), round(x1 * w)),
            )
            image = image[crop_slices]
            if min(image.shape[:2]) < 10:
                raise ValueError("Manual crop is too small")
            if tone_source.shape == pre_crop_shape:
                tone_source = tone_source[crop_slices]
            flags.append("manual_crop")
        if page["rotation_override"]:
            pre_rot_shape = image.shape
            image = apply_rotation(image, page["rotation_override"])
            if tone_source.shape == pre_rot_shape:
                tone_source = apply_rotation(tone_source, page["rotation_override"])
            flags.append(f"manual_rotation:{page['rotation_override']}")
        side = page["side"] if "side" in page.keys() and page["side"] else "single"
        proj_keys = set(project.keys()) if hasattr(project, "keys") else set(project)
        raw_strength = (
            project["lighting_strength"] if "lighting_strength" in proj_keys else 75
        )
        light_strength = max(0.25, min(1.0, float(raw_strength) / 100.0))
        if project["level_lighting"] and "flatfield" not in flags:
            image = level_page_lighting(image, side=side, strength=light_strength)
            flags.append("leveled_lighting")
            logs.append(
                f"Page {page_no}: leveled uneven lighting (strength {int(round(light_strength * 100))}%)"
            )
        if (
            proj_keys and project["glare_reduction"]
            if "glare_reduction" in proj_keys
            else False
        ):
            image = reduce_glare(image)
            flags.append("glare_reduced")
            logs.append(f"Page {page_no}: reduced overhead highlight glare")
        before_dewarp = work_path.with_name(work_path.stem + "_before_dewarp.jpg")
        report_path = work_path.with_suffix(".dewarp.json")
        report = {
            "status": "disabled",
            "reason": "disabled_in_settings",
            "metrics": {},
        }
        before_dewarp_image = None
        geometry_flags = "page_rectified" in flags or "page_warped" in flags
        syntheticdoc_done = False
        if use_curl and geometry_flags:
            try:
                # SyntheticDoc is the primary dewarp engine (round-1 and round-2
                # comparison winner). It runs on the pre-tone raster so lighting
                # leveling/clarity match the evaluated pipeline exactly.
                synth = syntheticdoc_dewarp_page(
                    tone_source,
                    project["ocr_language"] or "deu",
                    None,
                    side,
                    cancel_check=getattr(ctx, "check_cancelled", None),
                )
                logs.append(
                    f"Page {page_no}: SyntheticDoc dewarp {synth.status} — {synth.reason.replace('_', ' ')}"
                )
                if synth.status == "accepted":
                    edge_guard = (synth.metrics or {}).get("edge_guard") or {}
                    if edge_guard.get("applied"):
                        retry = edge_guard.get("retry") or {}
                        sides = ", ".join(edge_guard.get("sides") or [])
                        clipped = edge_guard.get("clipped_lines") or {}
                        clipped_count = max(
                            (
                                int(clipped.get(side, 0))
                                for side in edge_guard.get("sides") or []
                            ),
                            default=0,
                        )
                        logs.append(
                            f"Page {page_no}: SyntheticDoc dewarp edge guard applied — "
                            f"{clipped_count} clipped text line(s) on {sides or 'edge'}; "
                            f"paper border {retry.get('border_px', '?')} px"
                        )
                    elif edge_guard.get("triggered"):
                        sides = ", ".join(edge_guard.get("sides") or [])
                        clipped = edge_guard.get("clipped_lines") or {}
                        clipped_count = max(
                            (
                                int(clipped.get(side, 0))
                                for side in edge_guard.get("sides") or []
                            ),
                            default=0,
                        )
                        flags.append("edge_clip_review")
                        logs.append(
                            f"Page {page_no}: SyntheticDoc dewarp edge guard could not "
                            f"remove clipping — estimated {clipped_count} clipped text "
                            f"line(s) on {sides or 'edge'}; compare with the before-correction image"
                        )
                    corrected = synth.image
                    if "auto_wb" in flags:
                        corrected = auto_white_balance(corrected)
                    if "leveled_lighting" in flags:
                        corrected = level_page_lighting(
                            corrected, side=side, strength=light_strength
                        )
                    if "glare_reduced" in flags:
                        corrected = reduce_glare(corrected)
                    before_dewarp_image = image
                    image = corrected
                    flags.append("neural_dewarped")
                    report = {
                        "status": "accepted",
                        "reason": synth.reason,
                        "metrics": synth.metrics,
                    }
                    syntheticdoc_done = True
                elif synth.status == "flat":
                    # Intentionally rotated layout (e.g. sticky notes): keep
                    # the page untouched rather than forcing a rectangle.
                    report = {
                        "status": "flat",
                        "reason": synth.reason,
                        "metrics": synth.metrics,
                    }
                    syntheticdoc_done = True
                else:
                    logs.append(
                        f"Page {page_no}: SyntheticDoc dewarp unavailable ({synth.reason}); using guarded fallback"
                    )
            except Exception as exc:  # noqa: BLE001
                logs.append(
                    f"Page {page_no}: SyntheticDoc dewarp unavailable ({exc}); using guarded fallback"
                )
        if use_curl and geometry_flags and not syntheticdoc_done:
            try:
                # Fallback: run curl correction before downsampling so remapping samples full camera detail.
                correction = smart_dewarp_page(
                    image, project["ocr_language"] or "deu", None, side
                )
                report = {
                    "status": correction.status,
                    "reason": correction.reason,
                    "metrics": correction.metrics,
                }
                if correction.status == "accepted":
                    before_dewarp_image = image
                    image = correction.image
                    flags.append("smart_dewarped")
                elif correction.status == "review":
                    flags.append("dewarp_review")
                logs.append(
                    f"Page {page_no}: automatic curl check {correction.status} — {correction.reason.replace('_', ' ')}"
                )
            except Exception as exc:
                # A failed quality check must never drop a book page or
                # replace it with an unchecked experimental correction.
                report = {
                    "status": "review",
                    "reason": "check_failed",
                    "error": str(exc),
                    "metrics": {},
                }
                flags.append("dewarp_review")
                logs.append(
                    f"Page {page_no}: automatic curl check unavailable; keeping page ({exc})"
                )
        elif use_curl and not geometry_flags:
            report = {
                "status": "skipped",
                "reason": "page_geometry_uncertain",
                "metrics": {},
            }
        if (
            not syntheticdoc_done
            and geometry_flags
            and "dewarped" not in flags
            and use_curl
        ):
            smart_metrics = report.get("metrics") or {}
            strong_curl_evidence = (
                report.get("status") in ("skipped", "review")
                and float(smart_metrics.get("curl_before", 0.0)) >= 1.5
                and int(smart_metrics.get("lines_before", 0)) >= 4
            )
            try_neural = neural_requested or strong_curl_evidence
            if try_neural:
                try:
                    use_tone_source = report.get("status") != "accepted"
                    neural_input = tone_source if use_tone_source else image
                    neural = neural_dewarp_page(
                        neural_input,
                        project["ocr_language"] or "deu",
                        None,
                        side,
                        force=neural_requested,
                    )
                    logs.append(
                        f"Page {page_no}: neural unwarp check {neural.status} — "
                        f"{neural.reason.replace('_', ' ')}"
                    )
                    if neural.status == "accepted":
                        if before_dewarp_image is None:
                            before_dewarp_image = image
                        corrected = neural.image
                        if use_tone_source:
                            # Re-apply the same tone pipeline to the unwarped page.
                            if "auto_wb" in flags:
                                corrected = auto_white_balance(corrected)
                            if "leveled_lighting" in flags:
                                corrected = level_page_lighting(
                                    corrected, side=side, strength=light_strength
                                )
                            if "glare_reduced" in flags:
                                corrected = reduce_glare(corrected)
                        image = corrected
                        if "dewarp_review" in flags:
                            flags = [flag for flag in flags if flag != "dewarp_review"]
                        flags.append("neural_dewarped")
                        report = {
                            "status": "accepted",
                            "reason": neural.reason,
                            "metrics": {
                                **neural.metrics,
                                "smart_trial": report,
                            },
                        }
                    elif not smart_metrics or report.get("status") != "accepted":
                        if neural.status == "review":
                            report = {
                                "status": "review",
                                "reason": neural.reason,
                                "metrics": neural.metrics,
                            }
                            if "dewarp_review" not in flags:
                                flags.append("dewarp_review")
                        else:
                            report.setdefault("metrics", {})["neural"] = {
                                "status": neural.status,
                                "reason": neural.reason,
                            }
                    else:
                        report.setdefault("metrics", {})["neural"] = {
                            "status": neural.status,
                            "reason": neural.reason,
                        }
                except Exception as exc:  # noqa: BLE001
                    logs.append(
                        f"Page {page_no}: neural unwarp check unavailable; keeping page ({exc})"
                    )
                    if report.get("status") != "accepted":
                        if "dewarp_review" not in flags:
                            flags.append("dewarp_review")
        image, dpi_meta = fit_to_page(
            image,
            project["page_size"],
            int(project["dpi"]),
            project["page_width_mm"],
            project["page_height_mm"],
        )
        dewarped = "smart_dewarped" in flags or "neural_dewarped" in flags
        was_resampled = (
            "page_rectified" in flags
            or "page_warped" in flags
            or dewarped
            or "dewarped" in flags
            or any(f.startswith("deskewed:") for f in flags)
        )
        if was_resampled:
            # Dewarp helpers no longer sharpen during remapping, so every
            # resampled page gets the same single Y-channel, noise-cored clarity
            # pass here.
            clarity_amount = CLARITY_AMOUNT
            image = restore_text_crispness(
                image,
                amount=clarity_amount,
                side=side,
                rim_gain=RIM_CLARITY_GAIN,
            )
            flags.append("clarity_restored")
        if before_dewarp_image is not None:
            before_fitted, before_dpi = fit_to_page(
                before_dewarp_image,
                project["page_size"],
                int(project["dpi"]),
                project["page_width_mm"],
                project["page_height_mm"],
            )
            if was_resampled:
                before_fitted = restore_text_crispness(
                    before_fitted, amount=CLARITY_AMOUNT
                )
            save_jpeg(before_fitted, before_dewarp, before_dpi)
            report["before_hash"] = file_hash(before_dewarp)
        if not dewarped:
            before_dewarp.unlink(missing_ok=True)
        write_json(report_path, report)
        if max(image.shape[:2]) < 1500:
            flags.append("low_resolution")
        if image.shape[1] > image.shape[0]:
            flags.append("landscape")

        checkpoint(ctx)
        save_jpeg(image, work_path, dpi_meta)
        thumb_path = thumb_dir / work_path.name
        make_thumb_from_image(
            Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)), thumb_path
        )
        new_work_hash = file_hash(work_path)
        old_flags = {flag for flag in (page["flags"] or "").split(",") if flag}
        new_flags = set(flags)
        new_unresolved_issue = any(
            flag not in old_flags and _ATTENTION_FLAG_RE.search(flag)
            for flag in new_flags
        )
        output_unchanged = bool(
            page["status"] == "preprocessed"
            and page["work_hash"]
            and page["work_hash"] == new_work_hash
        )
        update = {
            "work_path": str(work_path),
            "thumb_path": str(thumb_path),
            "width": int(image.shape[1]),
            "height": int(image.shape[0]),
            "status": "preprocessed",
            "flags": ",".join(flags),
            "prep_revision": revision,
            "work_hash": new_work_hash,
        }
        if not output_unchanged or new_unresolved_issue:
            update["approved"] = 0
        return ("ok", page["id"], update, logs)
    except JobCancelled:
        raise
    except Exception as exc:  # noqa: BLE001 - one bad page must not stop the book
        logs.append(f"Page {page_no}: ERROR {exc}")
        logs.append(traceback.format_exc())
        try:
            error_flags = import_provenance_flags(page)
        except Exception:  # noqa: BLE001 - retain a usable error record
            error_flags = [
                flag
                for flag in (page["flags"] or "").split(",")
                if flag and flag != "error"
            ]
        if "error" not in error_flags:
            error_flags.append("error")
        return (
            "error",
            page["id"],
            {
                "status": "error",
                "flags": ",".join(error_flags),
                "prep_revision": "",
                "approved": 0,
            },
            logs,
        )


def preprocess_project(project_id: int, ctx: JobContext) -> None:
    project = project_for_job(project_id, ctx)
    if project is None:
        raise RuntimeError("Project not found")
    require_current_import(project)
    pages = db.list_pages(project_id)
    if not pages:
        raise RuntimeError("No pages imported yet")

    reference: np.ndarray | None = None
    external_reference = bool(project["flatfield_path"])
    wb_gains: np.ndarray | None = None
    reference_page = None if external_reference else project["flatfield_page"]
    calibration = reference_path(project, pages)
    calibration_hash = reference_hash(calibration)
    if external_reference:
        if calibration_hash is None:
            raise RuntimeError(
                "White-sheet reference is missing. Add it again or remove it"
            )
        reference = read_bgr(calibration)
        try:
            wb_gains = reference_wb_gains(reference)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        ctx.log(
            "Using white-sheet white balance; broad light correction only where reference framing and coverage are suitable"
        )
    elif reference_page:
        if calibration is not None:
            ctx.log(f"Using page {reference_page} as flat-field reference")
            reference = read_bgr(calibration)
        else:
            ctx.log(f"Flat-field page {reference_page} not found; skipping correction")
    if reference is not None and reference_hash(calibration) != calibration_hash:
        raise RuntimeError(
            "White-sheet reference changed while loading. Reprocess the book"
        )

    root = Path(project["root_dir"])
    work_dir = root / "work"
    thumb_dir = root / "thumbs"
    work_dir.mkdir(parents=True, exist_ok=True)
    db.update_project(project_id, status="preprocessing")

    errors = 0
    total = len(pages)
    todo = []
    done = 0
    for page in pages:
        checkpoint(ctx)
        page_no = int(page["page_no"])
        if page["excluded"]:
            ctx.log(f"Page {page_no}: explicitly excluded")
            done += 1
            continue
        if is_reference_page(project, page):
            db.update_page(
                page["id"],
                status="reference",
                flags="flatfield_reference",
                work_path="",
            )
            ctx.log(f"Page {page_no}: reference page, excluded from output")
            done += 1
            continue
        todo.append(page)

    use_cache = bool(getattr(ctx, "cache", False))
    workers = max(1, min(4 if project["dewarp"] else 6, os.cpu_count() or 1, len(todo)))

    def apply_result(outcome: str, page_id: int, update: dict | None, logs: list[str]):
        nonlocal errors, done
        for msg in logs:
            ctx.log(msg)
        if outcome == "cached":
            if hasattr(ctx, "metrics"):
                ctx.metrics["cache_hits"] += 1
        elif outcome == "ok" and update is not None:
            db.update_page(page_id, **update)
        elif outcome == "error" and update is not None:
            errors += 1
            db.update_page(page_id, **update)
        done += 1

    if workers <= 1:
        for page in todo:
            outcome, page_id, update, logs = _preprocess_one_page(
                page,
                project,
                calibration_hash,
                reference,
                external_reference,
                wb_gains,
                work_dir,
                thumb_dir,
                use_cache,
                ctx,
            )
            apply_result(outcome, page_id, update, logs)
            ctx.progress(5 + int(90 * done / total), f"Processed {done}/{total} pages")
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="prep") as pool:
            futures = {
                pool.submit(
                    _preprocess_one_page,
                    page,
                    project,
                    calibration_hash,
                    reference,
                    external_reference,
                    wb_gains,
                    work_dir,
                    thumb_dir,
                    use_cache,
                    ctx,
                ): int(page["page_no"])
                for page in todo
            }
            try:
                for future in as_completed(futures):
                    checkpoint(ctx)
                    outcome, page_id, update, logs = future.result()
                    apply_result(outcome, page_id, update, logs)
                    # Report completed count, not the finishing photo's page
                    # number: parallel workers finish out of order and the
                    # page number in this counter appeared to jump backwards.
                    ctx.progress(
                        5 + int(90 * done / total), f"Processed {done}/{total} pages"
                    )
            except BaseException:
                for future in futures:
                    future.cancel()
                raise

    status = "preprocessed_with_errors" if errors else "preprocessed"
    db.update_project(project_id, status=status)
    manifest_saved = save_manifest_safe(project_id, ctx.log)
    if not errors and manifest_saved:
        try:
            cleanup_intermediates(project_id, ctx=ctx)
        except Exception as exc:  # noqa: BLE001 - cleanup must not fail a good stage
            ctx.log(f"Intermediate cleanup failed: {exc}")
    ctx.progress(
        100,
        f"Preprocessed {total - (1 if reference_page else 0)} page(s), {errors} error(s)",
    )
    if errors:
        raise RuntimeError(
            f"{errors} page(s) failed preprocessing. Fix or explicitly exclude them; "
            "the previous searchable PDF has been kept."
        )
