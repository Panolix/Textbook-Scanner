"""Single-page boundary detection and paper proportions, shared by both stages."""

from __future__ import annotations

import cv2
import numpy as np

from .spread import page_aspect, quad_aspect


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
        return quad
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
