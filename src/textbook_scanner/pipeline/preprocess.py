"""Page flattening, edge detection, perspective correction, crop and deskew."""

from __future__ import annotations

import traceback
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .. import db, settings
from ..jobs import JobContext
from .dewarp import dewarp_page
from .import_images import make_thumb
from .orientation import apply_rotation, detect_rotation
from .spread import bright_page_box, crop_box


def read_bgr(path: Path) -> np.ndarray:
    with Image.open(path) as img:
        rgb = ImageOps.exif_transpose(img).convert("RGB")
        arr = np.array(rgb)
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def apply_flatfield(
    page: np.ndarray, reference: np.ndarray, strength: float = 0.85
) -> np.ndarray:
    """Divide out uneven light using a blank white reference frame."""
    h, w = page.shape[:2]
    ref = cv2.resize(reference, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32)
    # A large blur keeps page content from influencing the illumination map.
    sigma = max(30.0, min(h, w) / 18.0)
    ref_blur = cv2.GaussianBlur(ref, (0, 0), sigmaX=sigma, sigmaY=sigma)
    ref_mean = ref_blur.mean(axis=(0, 1), keepdims=True)
    ratio = ref_mean / np.maximum(ref_blur, 1.0)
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


def order_points(points: np.ndarray) -> np.ndarray:
    rect = np.zeros((4, 2), dtype="float32")
    s = points.sum(axis=1)
    d = np.diff(points, axis=1)
    rect[0] = points[np.argmin(s)]
    rect[2] = points[np.argmax(s)]
    rect[1] = points[np.argmin(d)]
    rect[3] = points[np.argmax(d)]
    return rect


def find_page_quad(image: np.ndarray) -> np.ndarray | None:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (7, 7), 0)
    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    kernel = np.ones((11, 11), np.uint8)
    thresh = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel, iterations=2)
    thresh = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, kernel, iterations=1)
    contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    image_area = image.shape[0] * image.shape[1]
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:12]:
        area = cv2.contourArea(contour)
        if area < image_area * 0.30:
            continue
        perimeter = cv2.arcLength(contour, True)
        approx = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
        if len(approx) == 4 and cv2.isContourConvex(approx):
            return approx.reshape(4, 2).astype("float32")
    return None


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


def save_jpeg(image: np.ndarray, path: Path, dpi: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    Image.fromarray(rgb).save(
        path, "JPEG", quality=92, subsampling=0, dpi=(dpi, dpi), optimize=True
    )


def preprocess_project(project_id: int, ctx: JobContext) -> None:
    project = db.get_project(project_id)
    if project is None:
        raise RuntimeError("Project not found")
    pages = db.list_pages(project_id)
    if not pages:
        raise RuntimeError("No pages imported yet")

    reference: np.ndarray | None = None
    reference_page = project["flatfield_page"]
    if reference_page:
        ref_row = db.get_page(project_id, int(reference_page))
        if ref_row is not None:
            ctx.log(f"Using page {reference_page} as flat-field reference")
            reference = read_bgr(Path(ref_row["source_path"]))
        else:
            ctx.log(f"Flat-field page {reference_page} not found; skipping correction")

    root = Path(project["root_dir"])
    work_dir = root / "work"
    thumb_dir = root / "thumbs"
    work_dir.mkdir(parents=True, exist_ok=True)
    db.update_project(project_id, status="preprocessing")

    errors = 0
    total = len(pages)
    last_quad_rel: np.ndarray | None = None
    for index, page in enumerate(pages, start=1):
        page_no = int(page["page_no"])
        ctx.progress(5 + int(90 * index / total), f"Page {page_no}/{total}")
        if reference_page and page_no == int(reference_page):
            db.update_page(
                page["id"],
                status="reference",
                flags="flatfield_reference",
                work_path="",
            )
            ctx.log(f"Page {page_no}: reference page, excluded from output")
            continue
        try:
            source = Path(page["source_path"])
            image = read_bgr(source)
            # Keep import-stage provenance, but drop stale processing flags.
            flags = [
                flag
                for flag in (page["flags"] or "").split(",")
                if flag.startswith(
                    ("split_spread", "spread_crop", "rotated:", "page_rectified")
                )
            ]

            already_rotated = any(
                flag.startswith("rotated:") for flag in (page["flags"] or "").split(",")
            )
            if project["auto_rotate"] and not already_rotated:
                angle = detect_rotation(image)
                if angle:
                    image = apply_rotation(image, angle)
                    flags.append(f"rotated:{angle}")
                    ctx.log(f"Page {page_no}: rotated {angle}°")
            elif already_rotated:
                ctx.log(f"Page {page_no}: using rotation applied at import")

            if project["dewarp"] and "page_rectified" not in flags:
                try:
                    image = dewarp_page(image)
                    flags.append("dewarped")
                except Exception as exc:  # noqa: BLE001
                    ctx.log(f"Page {page_no}: UVDoc dewarp failed: {exc}")
                    flags.append("dewarp_failed")
            elif project["dewarp"]:
                # UVDoc zooms and shifts the page. Once the four-point warp
                # has squared it, that only eats the margins.
                ctx.log(
                    f"Page {page_no}: page already flattened by the four-point "
                    "warp; skipping UVDoc"
                )

            if project["auto_wb"]:
                image = auto_white_balance(image)
                flags.append("auto_wb")

            if reference is not None:
                image = apply_flatfield(image, reference)
                flags.append("flatfield")

            if "page_rectified" in flags:
                # The page was already warped to a straight paper rectangle at
                # import; re-detecting edges here would only crop it again.
                ctx.log(f"Page {page_no}: using cradle-rectified page")
            else:
                quad = find_page_quad(image)
                h, w = image.shape[:2]
                if quad is None and project["smart_crop"]:
                    box = bright_page_box(image)
                    if box is not None:
                        image = crop_box(image, box, margin_ratio=0.012)
                        flags.append("smart_crop")
                        ctx.log(f"Page {page_no}: smart-cropped to page area")
                        quad = find_page_quad(image)
                        h, w = image.shape[:2]
                if quad is None and last_quad_rel is not None:
                    # On a fixed rig the page outline is reusable when a
                    # full-bleed map or a dark edge confuses the contour
                    # detector.
                    quad = last_quad_rel * np.array([w, h], dtype="float32")
                    flags.append("fixed_template")
                    ctx.log(f"Page {page_no}: edge not found; using fixed template")
                if quad is None:
                    # Do not crop blindly: keeping the frame is safer than
                    # cutting a map or a poster. The flag tells the user to
                    # review the page.
                    flags.append("low_edge_confidence")
                    ctx.log(f"Page {page_no}: page edge not found; keeping full frame")
                else:
                    last_quad_rel = quad / np.array([w, h], dtype="float32")
                    image = warp_page(image, quad)

            if "page_rectified" in flags:
                # The four-point warp already squared the page, and Hough
                # deskew on an illustration-heavy page tends to over-rotate.
                ctx.log(f"Page {page_no}: page already squared by the four-point warp")
            else:
                image, angle = deskew(image)
                if abs(angle) >= 0.25:
                    flags.append(f"deskewed:{angle:.2f}")

            # On a split spread the outer edge often keeps a strip of the
            # book cover. Trim it, but never the gutter side. A cradle-warped
            # rectified page already ends exactly at its own edge.
            if "split_spread" in flags and "page_rectified" not in flags:
                h, w = image.shape[:2]
                trim_x = int(w * 0.05)
                trim_y = int(h * 0.008)
                left = trim_x if page_no % 2 == 1 else 0
                right = trim_x if page_no % 2 == 0 else 0
                image = image[trim_y : h - trim_y, left : w - right]
                flags.append("outer_trim")

            image, dpi_meta = fit_to_page(
                image,
                project["page_size"],
                int(project["dpi"]),
                project["page_width_mm"],
                project["page_height_mm"],
            )
            if max(image.shape[:2]) < 1500:
                flags.append("low_resolution")
            if image.shape[1] > image.shape[0]:
                flags.append("landscape")

            work_path = work_dir / f"page_{page_no:04d}.jpg"
            save_jpeg(image, work_path, dpi_meta)
            thumb_path = thumb_dir / f"page_{page_no:04d}.jpg"
            make_thumb(work_path, thumb_path)
            db.update_page(
                page["id"],
                work_path=str(work_path),
                thumb_path=str(thumb_path),
                width=int(image.shape[1]),
                height=int(image.shape[0]),
                status="preprocessed",
                flags=",".join(flags),
            )
        except Exception as exc:  # noqa: BLE001 - one bad page must not stop the book
            errors += 1
            ctx.log(f"Page {page_no}: ERROR {exc}")
            ctx.log(traceback.format_exc())
            db.update_page(page["id"], status="error", flags="error")

    status = "preprocessed_with_errors" if errors else "preprocessed"
    db.update_project(project_id, status=status)
    ctx.progress(
        100,
        f"Preprocessed {total - (1 if reference_page else 0)} page(s), {errors} error(s)",
    )
