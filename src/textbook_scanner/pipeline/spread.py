"""Find the bright page area in a photo of a book/spread.

On a book cradle the two pages form a shallow V: each page is a tilted plane.
That makes the page a trapezoid in the photo (the outer edge is closer to the
camera than the gutter). A per-page four-point warp removes that keystone
exactly; what is left is only paper curl, which UVDoc handles.
"""

from __future__ import annotations

import cv2
import numpy as np

from .. import settings


def _bright_mask(
    image: np.ndarray,
    min_area_ratio: float = 0.06,
) -> tuple[np.ndarray, tuple[int, int, int, int]] | None:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (9, 9), 0)
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    kernel = np.ones((15, 15), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    best = max(contours, key=cv2.contourArea)
    if cv2.contourArea(best) < image.shape[0] * image.shape[1] * min_area_ratio:
        return None
    x, y, w, h = cv2.boundingRect(best)
    if w < 100 or h < 100:
        return None
    filled = np.zeros(mask.shape, np.uint8)
    cv2.drawContours(filled, [best], -1, 255, thickness=cv2.FILLED)
    return filled, (x, y, w, h)


def bright_page_box(
    image: np.ndarray,
    min_area_ratio: float = 0.06,
) -> tuple[int, int, int, int] | None:
    """Return (x, y, w, h) for the largest bright page region."""
    found = _bright_mask(image, min_area_ratio)
    return found[1] if found else None


def crop_box(
    image: np.ndarray,
    box: tuple[int, int, int, int],
    margin_ratio: float = 0.01,
) -> np.ndarray:
    x, y, w, h = box
    margin_x = int(w * margin_ratio)
    margin_y = int(h * margin_ratio)
    x0 = max(0, x - margin_x)
    y0 = max(0, y - margin_y)
    x1 = min(image.shape[1], x + w + margin_x)
    y1 = min(image.shape[0], y + h + margin_y)
    return image[y0:y1, x0:x1]


def _profiles(mask: np.ndarray, box: tuple[int, int, int, int]) -> dict:
    """Page outline sampled per column/row, relative to the box origin."""
    x, y, w, h = box
    sub = mask[y : y + h, x : x + w] > 0
    return {
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "cols": np.flatnonzero(sub.any(axis=0)),
        "rows": np.flatnonzero(sub.any(axis=1)),
        "valid_cols": sub.any(axis=0),
        "valid_rows": sub.any(axis=1),
        "top": np.argmax(sub, axis=0).astype(np.float32),
        "bottom": (h - 1 - np.argmax(sub[::-1], axis=0)).astype(np.float32),
        "left": np.argmax(sub, axis=1).astype(np.float32),
        "right": (w - 1 - np.argmax(sub[:, ::-1], axis=1)).astype(np.float32),
    }


def _smooth(values: np.ndarray, width: int) -> np.ndarray:
    sigma = max(1.0, width / 3.0)
    return cv2.GaussianBlur(values.reshape(1, -1), (0, 0), sigmaX=sigma).ravel()


def _fit_line(points: np.ndarray) -> np.ndarray:
    """Robust line fit; returns (a, b, c) with ax + by + c = 0."""
    pts = np.asarray(points, np.float32).reshape(-1, 1, 2)
    vx, vy, x0, y0 = cv2.fitLine(pts, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
    return np.array([vy, -vx, vx * y0 - vy * x0], np.float64)


def _intersect(line1: np.ndarray, line2: np.ndarray) -> np.ndarray:
    a1, b1, c1 = line1
    a2, b2, c2 = line2
    det = a1 * b2 - a2 * b1
    if abs(det) < 1e-9:
        raise ValueError("parallel edges")
    return np.array([(b1 * c2 - b2 * c1) / det, (c1 * a2 - c2 * a1) / det])


def _fold(profiles: dict) -> tuple[float, float, float] | None:
    """Gutter position from the V shape of the top and bottom page edges.

    The fold is where the top boundary dips deepest and the bottom boundary
    rises highest. A real book cradle leaves a clear dip; on a book lying flat
    the edges are straight and this returns None, so the caller keeps the
    simpler centre split.
    """
    w, h = profiles["w"], profiles["h"]
    top = _smooth(profiles["top"], int(w * 0.02))
    bottom = _smooth(profiles["bottom"], int(w * 0.02))
    band = np.arange(int(w * 0.32), int(w * 0.68))
    top_fold = float(band[np.argmax(top[band])])
    bottom_fold = float(band[np.argmin(bottom[band])])

    dip_top = float(top[int(top_fold)] - np.median(top[band]))
    dip_bottom = float(np.median(bottom[band]) - bottom[int(bottom_fold)])
    if min(dip_top, dip_bottom) < h * 0.004:
        return None
    if abs(top_fold - bottom_fold) > w * 0.04:
        return None
    return (top_fold + bottom_fold) / 2.0, top_fold, bottom_fold


def _gutter(image: np.ndarray, profiles: dict):
    """Gutter position: V-cradle shape if present, else the paper midpoint.

    Without a cradle the page edges are straight, so the fold is taken as the
    midpoint between the two paper outer edges. That follows the book even if
    it sits off-centre in the frame.
    """
    fold = _fold(profiles)
    if fold is not None:
        return fold

    centre = profiles["w"] / 2.0
    rows = profiles["rows"]
    rows = rows[(rows >= profiles["h"] * 0.12) & (rows <= profiles["h"] * 0.88)]
    if len(rows) >= 50:
        middle_fold = (centre, centre, centre)
        left_offset = _white_offset(image, profiles, "left", middle_fold)
        right_offset = _white_offset(image, profiles, "right", middle_fold)
        if left_offset is not None and right_offset is not None:
            left_x = float(np.median(profiles["left"][rows])) + left_offset
            right_x = float(np.median(profiles["right"][rows])) - right_offset
            middle = (left_x + right_x) / 2.0
            if profiles["w"] * 0.35 < middle < profiles["w"] * 0.65:
                return middle, middle, middle
    return centre, centre, centre


def _white_offset(
    image: np.ndarray,
    profiles: dict,
    side: str,
    fold: tuple[float, float, float],
    limit_ratio: float = 0.08,
) -> float | None:
    """How far inside the bright edge the actual paper starts.

    The bright mask also swallows whatever bright thing touches the page: a
    cover, another book, the book block. The paper margin is the brightest,
    most uniform part of the page, so scan inward from the outer side for it.
    Only the *distance* is returned; the edge direction comes from the mask,
    which is reliable and cannot introduce shear.
    """
    x0, y0, w, h = profiles["x"], profiles["y"], profiles["w"], profiles["h"]
    value = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)[..., 2]
    gutter = int(fold[0])
    if side == "left":
        xa, xb = x0, x0 + gutter
        base = profiles["left"]
    else:
        xa, xb = x0 + gutter, x0 + w
        base = profiles["right"]
    inner = value[
        y0 + int(h * 0.15) : y0 + int(h * 0.85),
        xa + int((xb - xa) * 0.30) : xa + int((xb - xa) * 0.90),
    ]
    if inner.size == 0:
        return None
    white = float(np.percentile(inner, 92))
    threshold = white * 0.94
    limit = max(8, int((xb - xa) * limit_ratio))
    kernel = np.ones(5, np.uint8)

    offsets: list[float] = []
    for y in range(y0 + int(h * 0.12), y0 + int(h * 0.88), 3):
        line = value[y]
        base_x = x0 + float(base[y - y0])
        if side == "left":
            segment = line[xa : xa + limit]
            hits = np.flatnonzero(
                np.convolve(segment >= threshold, kernel, "valid") == 5
            )
            if hits.size:
                offsets.append(float(xa + hits[0] - base_x))
        else:
            segment = line[xb - limit : xb][::-1]
            hits = np.flatnonzero(
                np.convolve(segment >= threshold, kernel, "valid") == 5
            )
            if hits.size:
                offsets.append(float(base_x - (xb - 1 - hits[0])))
    if len(offsets) < 50:
        return None
    return float(np.median(offsets))


def _half_quad(
    profiles: dict,
    image: np.ndarray,
    side: str,
    fold: tuple[float, float, float],
):
    w, h = profiles["w"], profiles["h"]
    cols, rows = profiles["cols"], profiles["rows"]
    gutter, top_fold, bottom_fold = fold
    xa, xb = (0.0, gutter) if side == "left" else (gutter, float(w))
    inset = 0.12
    span = xb - xa
    cx = cols[(cols >= xa + span * inset) & (cols <= xb - span * inset)]
    ry = rows[(rows >= h * inset) & (rows <= h * (1 - inset))]
    if len(cx) < 50 or len(ry) < 50:
        raise ValueError("page edge too short to fit")

    top_line = _fit_line(np.stack([cx, profiles["top"][cx]], axis=1))
    bottom_line = _fit_line(np.stack([cx, profiles["bottom"][cx]], axis=1))

    bright_outer = profiles["left"] if side == "left" else profiles["right"]
    outer_line = _fit_line(np.stack([bright_outer[ry], ry], axis=1))
    offset = _white_offset(image, profiles, side, fold)
    if offset is not None and 0 < offset <= span * 0.08:
        a, b, c = outer_line
        c = c - a * offset if side == "left" else c + a * offset
        outer_line = np.array([a, b, c])

    top_y = float(
        np.median(profiles["top"][max(0, int(top_fold) - 6) : int(top_fold) + 7])
    )
    bottom_y = float(
        np.median(
            profiles["bottom"][max(0, int(bottom_fold) - 6) : int(bottom_fold) + 7]
        )
    )
    gutter_line = _fit_line(
        np.array([[top_fold, top_y], [bottom_fold, bottom_y]], np.float32)
    )

    quad = np.array(
        [
            _intersect(outer_line, top_line),
            _intersect(gutter_line, top_line),
            _intersect(gutter_line, bottom_line),
            _intersect(outer_line, bottom_line),
        ],
        np.float32,
    )
    if side == "right":
        # The outer edge is on the right here; keep the corner order
        # left-to-right so the warp cannot mirror the page.
        quad = quad[[1, 0, 3, 2]]
    quad[:, 0] += profiles["x"]
    quad[:, 1] += profiles["y"]
    return quad


def _quad_ok(quad: np.ndarray, image: np.ndarray, min_area_ratio: float) -> bool:
    h, w = image.shape[:2]
    if not np.isfinite(quad).all():
        return False
    if quad[:, 0].min() < -0.01 * w or quad[:, 0].max() > 1.01 * w:
        return False
    if quad[:, 1].min() < -0.01 * h or quad[:, 1].max() > 1.01 * h:
        return False
    if not cv2.isContourConvex(quad.astype(np.float32)):
        return False
    if cv2.contourArea(quad.astype(np.float32)) < h * w * min_area_ratio:
        return False
    width = (np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3])) / 2
    height = (np.linalg.norm(quad[3] - quad[0]) + np.linalg.norm(quad[2] - quad[1])) / 2
    return width > 50 and 0.9 <= height / width <= 2.2


def spread_page_quads(image: np.ndarray) -> list[np.ndarray] | None:
    """Return [left, right] page quadrilaterals, or None if unsure.

    Corners are ordered top-left, top-right, bottom-right, bottom-left.
    """
    found = _bright_mask(image)
    if found is None:
        return None
    mask, box = found
    profiles = _profiles(mask, box)
    try:
        fold = _gutter(image, profiles)
        if fold is None:
            return None
        quads = [_half_quad(profiles, image, side, fold) for side in ("left", "right")]
    except (ValueError, cv2.error):
        return None
    if not all(_quad_ok(quad, image, 0.10) for quad in quads):
        return None
    return quads


def page_aspect(
    page_size: str,
    width_mm: float | None = None,
    height_mm: float | None = None,
) -> float | None:
    """Height/width of the page, or None when the photo should decide."""
    if page_size == "auto":
        return None
    if page_size == "custom":
        if width_mm and height_mm:
            return float(height_mm) / float(width_mm)
        return None
    size = settings.PAGE_SIZES.get(page_size)
    if size is None:
        return None
    short, long = size
    return long / short


def quad_aspect(quad: np.ndarray) -> float:
    """Natural aspect of a page quad (mean width over the least-foreshortened
    height). On a cradle the outer edge is nearest the camera and keeps the
    most detail, so it is the better height reference."""
    width = (np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3])) / 2
    height = max(np.linalg.norm(quad[3] - quad[0]), np.linalg.norm(quad[2] - quad[1]))
    return float(height / width)


def spread_aspect(quads: list[np.ndarray]) -> float:
    """Average both pages so the left/right perspective bias cancels out."""
    aspects = [quad_aspect(quad) for quad in quads]
    return sum(aspects) / len(aspects)


def warp_spread_page(
    image: np.ndarray, quad: np.ndarray, aspect: float | None = None
) -> np.ndarray:
    """Warp one page quad to a straight rectangle.

    `aspect` is height/width. With None the page keeps the measured shape.
    """
    top = np.linalg.norm(quad[1] - quad[0])
    bottom = np.linalg.norm(quad[2] - quad[3])
    out_w = int(round((top + bottom) / 2))
    out_h = int(
        round(max(np.linalg.norm(quad[3] - quad[0]), np.linalg.norm(quad[2] - quad[1])))
    )

    if aspect is not None:
        if not np.isfinite(aspect) or aspect <= 0:
            raise ValueError("Page aspect must be a positive finite number")
        # One view cannot recover the true aspect of a tilted page. A known
        # paper size is better than the projection; "auto" uses the average
        # for spreads, or the measured quad for a single page. Square and
        # landscape custom formats must not be silently ignored.
        out_h = int(round(out_w * aspect))
    if out_w < 50 or out_h < 50:
        raise ValueError("Detected page is too small")

    destination = np.array(
        [[0, 0], [out_w, 0], [out_w, out_h], [0, out_h]], dtype="float32"
    )
    matrix = cv2.getPerspectiveTransform(quad.astype("float32"), destination)
    return cv2.warpPerspective(
        image,
        matrix,
        (out_w, out_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
