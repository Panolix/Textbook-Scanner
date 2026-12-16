"""Single-page boundary detection and paper proportions, shared by both stages."""

from __future__ import annotations

import cv2
import numpy as np

from .. import settings
from .page_boundary import BoundaryCurves, detect_single_boundary
from .spread import (
    _contour_to_quad,
    _quad_angles_ok,
    _scaled_view,
    grabcut_book_mask,
    page_aspect,
    quad_aspect,
)


def order_points(points: np.ndarray) -> np.ndarray:
    rect = np.zeros((4, 2), dtype="float32")
    sums = points.sum(axis=1)
    differences = np.diff(points, axis=1)
    rect[0] = points[np.argmin(sums)]
    rect[2] = points[np.argmax(sums)]
    rect[1] = points[np.argmin(differences)]
    rect[3] = points[np.argmax(differences)]
    return rect


def find_page_quad(image: np.ndarray) -> np.ndarray | None:
    """Find a substantial convex paper rectangle, or keep the frame if unsure."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (7, 7), 0)
    _, threshold = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    kernel = np.ones((11, 11), np.uint8)
    threshold = cv2.morphologyEx(threshold, cv2.MORPH_CLOSE, kernel, iterations=2)
    threshold = cv2.morphologyEx(threshold, cv2.MORPH_OPEN, kernel, iterations=1)
    contours, _ = cv2.findContours(
        threshold, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    image_area = image.shape[0] * image.shape[1]
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:12]:
        if cv2.contourArea(contour) < image_area * 0.30:
            continue
        perimeter = cv2.arcLength(contour, True)
        approx = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
        if len(approx) != 4 or not cv2.isContourConvex(approx):
            continue
        quad = order_points(approx.reshape(4, 2).astype("float32"))
        if len(np.unique(quad, axis=0)) != 4 or not cv2.isContourConvex(quad):
            continue
        if min(np.linalg.norm(quad[(i + 1) % 4] - quad[i]) for i in range(4)) < 50:
            continue
        if not _quad_angles_ok(quad, min_deg=76.0, max_deg=104.0):
            continue
        return quad
    # Fallback for dark covers or pages on light-colored wood/table surfaces.
    small, scale = _scaled_view(image, 1200)
    gc = grabcut_book_mask(small, min_area_ratio=0.18)
    if gc is not None:
        quad_s = _contour_to_quad(gc[2], gc[0], gc[1])
        if quad_s is not None:
            quad = (quad_s / scale).astype("float32")
            if min(np.linalg.norm(quad[(i + 1) % 4] - quad[i]) for i in range(4)) >= 50:
                return quad
    return None


def normalize_quad_fraction(value: object) -> list[list[float]]:
    """Validate and order a manual page quad stored as TL,TR,BR,BL fractions."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError("Page corners need four [x, y] points")
    points = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError("Each page corner needs x and y")
        try:
            x, y = float(item[0]), float(item[1])
        except (TypeError, ValueError) as exc:
            raise ValueError("Page corner coordinates must be numbers") from exc
        if not (
            np.isfinite(x) and np.isfinite(y) and 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0
        ):
            raise ValueError("Page corner coordinates must be between 0 and 1")
        points.append([x, y])
    scaled = np.asarray(points, np.float32) * 1000.0
    ordered = order_points(scaled)
    if len(np.unique(ordered, axis=0)) != 4:
        raise ValueError("Page corners must be four distinct corners")
    contour = ordered.reshape(-1, 1, 2)
    if abs(float(cv2.contourArea(contour))) < 20000.0:
        raise ValueError("Page corners must enclose at least 2% of the camera frame")
    if not cv2.isContourConvex(ordered.astype(np.float32)):
        raise ValueError("Page corners must form a convex quadrilateral")
    return [[round(float(x), 6), round(float(y), 6)] for x, y in (ordered / 1000.0)]


def find_page_boundary(image: np.ndarray) -> BoundaryCurves | None:
    """Find curved page boundary; fall back to the legacy straight quad.

    For a straight-edged page whose curved-fit corners agree closely with the
    proven perspective quad detector, keep the legacy corners so measured
    single-page proportions stay identical to earlier releases.
    """
    boundary = detect_single_boundary(image)
    legacy = find_page_quad(image)
    if boundary is not None and legacy is not None:
        legacy_ordered = order_points(np.asarray(legacy, np.float32))
        h, w = image.shape[:2]

        def deviation(curve: np.ndarray) -> float:
            chord = curve[-1] - curve[0]
            length = float(np.linalg.norm(chord))
            if length < 1e-3:
                return 0.0
            t = ((curve - curve[0]) @ chord) / (length * length)
            projected = curve[0] + t[:, None] * chord
            return float(np.linalg.norm(curve - projected, axis=1).max())

        curve_dev = max(
            deviation(curve)
            for curve in (boundary.top, boundary.right, boundary.bottom, boundary.left)
        )
        corner_dev = float(np.linalg.norm(boundary.quad - legacy_ordered, axis=1).max())
        if curve_dev <= max(2.0, 0.002 * min(h, w)) and corner_dev <= max(
            4.0, 0.01 * max(h, w)
        ):
            return BoundaryCurves.straight(legacy_ordered)
        return boundary
    if boundary is not None:
        return boundary
    if legacy is not None:
        return BoundaryCurves.straight(np.asarray(legacy, np.float32))
    return None


def single_page_aspect(
    quad: np.ndarray,
    page_size: str,
    width_mm: float | None = None,
    height_mm: float | None = None,
) -> float:
    """Custom dimensions are explicit; named sizes follow the upright page's orientation."""
    measured = quad_aspect(quad)
    aspect = page_aspect(page_size, width_mm, height_mm)
    if aspect is None:
        # One view cannot recover true proportions of a tilted plane. This is
        # the same geometric estimate as spreads, without two-page averaging.
        return measured
    if page_size != "custom" and measured < 1:
        return 1.0 / aspect
    return aspect


def measure_page_quality(
    bgr: np.ndarray,
    page_size: str,
    width_mm: float | None = None,
    height_mm: float | None = None,
    quad: np.ndarray | None = None,
) -> dict[str, float | bool]:
    """Estimate effective capture DPI and focus sharpness for review flagging."""
    if quad is not None:
        w_px = (
            float(np.linalg.norm(quad[1] - quad[0]))
            + float(np.linalg.norm(quad[2] - quad[3]))
        ) * 0.5
        h_px = max(
            float(np.linalg.norm(quad[3] - quad[0])),
            float(np.linalg.norm(quad[2] - quad[1])),
        )
        long_px = max(w_px, h_px)
    else:
        long_px = float(max(bgr.shape[:2]))
    long_mm = settings.page_long_edge_mm(page_size, width_mm, height_mm)
    effective_dpi = long_px / max(1e-6, long_mm / 25.4)

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    y0, y1 = int(h * 0.1), max(int(h * 0.9), int(h * 0.1) + 1)
    x0, x1 = int(w * 0.1), max(int(w * 0.9), int(w * 0.1) + 1)
    roi = gray[y0:y1, x0:x1]
    scale = min(1.0, 1600.0 / max(1, max(roi.shape[:2])))
    if scale < 0.99:
        roi = cv2.resize(
            roi,
            (max(1, round(roi.shape[1] * scale)), max(1, round(roi.shape[0] * scale))),
            interpolation=cv2.INTER_AREA,
        )
    dyn_range = (
        float(np.percentile(roi, 99) - np.percentile(roi, 1)) if roi.size else 0.0
    )
    lap_var = float(cv2.Laplacian(roi, cv2.CV_64F).var()) if roi.size else 0.0
    blurry = bool(dyn_range >= 25.0 and lap_var < 80.0)
    return {
        "effective_dpi": round(effective_dpi, 1),
        "sharpness": round(lap_var, 1),
        "low_dpi": bool(dyn_range >= 25.0 and effective_dpi < 180.0),
        "blurry": blurry,
    }
