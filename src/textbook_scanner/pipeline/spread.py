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
from .page_boundary import BoundaryCurves, detect_spread_boundaries


def _scaled_view(
    image: np.ndarray, target_long: int = 1200
) -> tuple[np.ndarray, float]:
    h, w = image.shape[:2]
    scale = min(1.0, float(target_long) / max(1, h, w))
    if scale >= 0.999:
        return image, 1.0
    small = cv2.resize(
        image,
        (max(1, round(w * scale)), max(1, round(h * scale))),
        interpolation=cv2.INTER_AREA,
    )
    return small, scale


class _SpreadPlaneCache:
    """Lazy per-frame cache of HSV and float32 LAB planes for a resized view."""

    __slots__ = ("small", "scale", "_hsv", "_lab")

    def __init__(self, small: np.ndarray, scale: float = 1.0) -> None:
        self.small = small
        self.scale = scale
        self._hsv: np.ndarray | None = None
        self._lab: np.ndarray | None = None

    @property
    def hsv(self) -> np.ndarray:
        if self._hsv is None:
            self._hsv = cv2.cvtColor(self.small, cv2.COLOR_BGR2HSV)
        return self._hsv

    @property
    def lab(self) -> np.ndarray:
        if self._lab is None:
            self._lab = cv2.cvtColor(self.small, cv2.COLOR_BGR2LAB).astype(np.float32)
        return self._lab


def _foreground_mask_scaled(
    image: np.ndarray,
    min_area_ratio: float = 0.06,
    *,
    hsv: np.ndarray | None = None,
    lab: np.ndarray | None = None,
) -> tuple[np.ndarray, tuple[int, int, int, int], np.ndarray] | None:
    """Segment white/tinted paper from dark cradles and colored/wood desks."""
    h, w = image.shape[:2]
    b, g, r = cv2.split(image)
    min_ch = np.minimum(np.minimum(b, g), r).astype(np.float32)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    score = np.clip(0.70 * min_ch + 0.30 * gray, 0, 255).astype(np.float32)

    # Check all four outer border strips so lamp-lit top/bottom wooden desk edges
    # are detected alongside left/right table borders without affecting dark cradles.
    if hsv is None:
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    if lab is None:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    sx = max(4, int(w * 0.03))
    sy = max(4, int(h * 0.02))
    strips = [
        ("top", hsv[:sy, :], lab[:sy, :]),
        ("bot", hsv[h - sy :, :], lab[h - sy :, :]),
        ("left", hsv[:, :sx], lab[:, :sx]),
        ("right", hsv[:, w - sx :], lab[:, w - sx :]),
    ]
    chromatic_strips = []
    for _, shsv, slab in strips:
        med_s = float(np.median(shsv[..., 1]))
        med_v = float(np.median(shsv[..., 2]))
        if med_s >= 42.0 and med_v >= 75.0:
            chromatic_strips.append(np.median(slab.reshape(-1, 3), axis=0))

    all_border_vals = np.concatenate([shsv[..., 2].ravel() for _, shsv, _ in strips])
    overall_border_val = float(np.median(all_border_vals))
    if len(chromatic_strips) >= 2 and overall_border_val >= 78.0:
        # Match against each lit chromatic border strip individually so bright lamp
        # hotspots on top/right wood are suppressed without affecting neutral white shadows.
        min_edge_sat = min(
            float(np.median(shsv[..., 1]))
            for _, shsv, _ in strips
            if float(np.median(shsv[..., 1])) >= 42.0
            and float(np.median(shsv[..., 2])) >= 75.0
        )
        sat_floor = max(36.0, min_edge_sat * 0.52)
        sat_mask = hsv[..., 1] >= sat_floor
        is_desk = np.zeros((h, w), dtype=bool)
        for edge_lab in chromatic_strips:
            d_chroma = np.linalg.norm(lab[..., 1:3] - edge_lab[1:3], axis=2)
            d_light = lab[..., 0] - edge_lab[0]
            is_desk |= sat_mask & (d_chroma < 16.0) & (d_light < 22.0)
        score[is_desk] = np.minimum(score[is_desk], 90.0)

    blur = cv2.GaussianBlur(np.clip(score, 0, 255).astype(np.uint8), (9, 9), 0)
    otsu_t, _ = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    threshold_val = float(otsu_t)
    if len(chromatic_strips) >= 2 and overall_border_val >= 78.0:
        center = blur[int(h * 0.15) : int(h * 0.85), int(w * 0.15) : int(w * 0.85)]
        paper_peak = float(np.percentile(center, 85)) if center.size else float(otsu_t)
        threshold_val = max(threshold_val, min(paper_peak * 0.68, 175.0))
    _, mask = cv2.threshold(blur, threshold_val, 255, cv2.THRESH_BINARY)

    ksize = max(9, int(round(min(h, w) * 0.014)) | 1)
    kernel = np.ones((ksize, ksize), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    best = max(contours, key=cv2.contourArea)
    if cv2.contourArea(best) < h * w * min_area_ratio:
        return None
    x, y, bw, bh = cv2.boundingRect(best)
    if bw < max(40, int(w * 0.08)) or bh < max(40, int(h * 0.08)):
        return None
    filled = np.zeros(mask.shape, np.uint8)
    cv2.drawContours(filled, [best], -1, 255, thickness=cv2.FILLED)
    return filled, (x, y, bw, bh), best


def grabcut_book_mask(
    image: np.ndarray,
    min_area_ratio: float = 0.10,
) -> tuple[np.ndarray, tuple[int, int, int, int], np.ndarray] | None:
    """Segment a book or dark cover from a consistent outer desk/table background."""
    h, w = image.shape[:2]
    if min(h, w) < 60:
        return None
    scale = min(1.0, 360.0 / max(h, w))
    small = (
        cv2.resize(
            image,
            (max(32, round(w * scale)), max(32, round(h * scale))),
            interpolation=cv2.INTER_AREA,
        )
        if scale < 1.0
        else image
    )
    sh, sw = small.shape[:2]
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    strip = max(4, int(sw * 0.05))
    left_edge = lab[:, :strip].reshape(-1, 3)
    right_edge = lab[:, sw - strip :].reshape(-1, 3)
    left_med = np.median(left_edge, axis=0)
    right_med = np.median(right_edge, axis=0)
    if (
        float(np.linalg.norm(left_med[1:] - right_med[1:])) > 20.0
        and float(abs(left_med[0] - right_med[0])) > 35.0
    ):
        return None

    t = np.linspace(0.0, 1.0, sw, dtype=np.float32)[None, :, None]
    local_bg = left_med.reshape(1, 1, 3) * (1.0 - t) + right_med.reshape(1, 1, 3) * t
    diff_vec = lab - local_bg
    dist = np.sqrt(
        (diff_vec[..., 0] * 0.45) ** 2 + diff_vec[..., 1] ** 2 + diff_vec[..., 2] ** 2
    )
    gc_mask = np.full((sh, sw), cv2.GC_PR_BGD, dtype=np.uint8)
    margin_x = max(3, int(sw * 0.03))
    margin_y = max(2, int(sh * 0.015))
    top_med = np.median(lab[:margin_y, :].reshape(-1, 3), axis=0)
    bot_med = np.median(lab[sh - margin_y :, :].reshape(-1, 3), axis=0)
    side_chroma = (left_med[1:3] + right_med[1:3]) * 0.5
    yy = np.arange(sh)[:, None]
    xx = np.arange(sw)[None, :]
    in_frame = (yy > sh * 0.03) & (yy < sh * 0.97) & (xx > sw * 0.05) & (xx < sw * 0.95)
    gc_mask[in_frame & (dist >= 10.0)] = cv2.GC_PR_FGD
    gc_mask[:, :margin_x] = cv2.GC_BGD
    gc_mask[:, sw - margin_x :] = cv2.GC_BGD
    if float(np.linalg.norm(top_med[1:3] - side_chroma)) <= 24.0:
        gc_mask[:margin_y, :] = cv2.GC_BGD
    if float(np.linalg.norm(bot_med[1:3] - side_chroma)) <= 24.0:
        gc_mask[sh - margin_y :, :] = cv2.GC_BGD
    gc_mask[
        (dist >= 18.0)
        & (yy > sh * 0.15)
        & (yy < sh * 0.85)
        & (xx > sw * 0.22)
        & (xx < sw * 0.78)
    ] = cv2.GC_FGD
    if not np.any(gc_mask == cv2.GC_FGD):
        return None
    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(small, gc_mask, None, bgd, fgd, 3, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return None
    fg = ((gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD)).astype(np.uint8) * 255
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8), iterations=2)
    contours, _ = cv2.findContours(fg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    best_sm = max(contours, key=cv2.contourArea)
    if cv2.contourArea(best_sm) < sh * sw * min_area_ratio:
        return None
    up = cv2.resize(fg, (w, h), interpolation=cv2.INTER_NEAREST)
    up_contours, _ = cv2.findContours(up, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not up_contours:
        return None
    best = max(up_contours, key=cv2.contourArea)
    x, y, bw, bh = cv2.boundingRect(best)
    if bw < max(40, int(w * 0.08)) or bh < max(40, int(h * 0.08)):
        return None
    filled = np.zeros((h, w), np.uint8)
    cv2.drawContours(filled, [best], -1, 255, thickness=cv2.FILLED)
    return filled, (x, y, bw, bh), best


def _bright_mask(
    image: np.ndarray,
    min_area_ratio: float = 0.06,
) -> tuple[np.ndarray, tuple[int, int, int, int]] | None:
    small, scale = _scaled_view(image, 1200)
    found = _foreground_mask_scaled(small, min_area_ratio=min_area_ratio)
    if found is None:
        return None
    filled_s, (sx, sy, sw, sh), _ = found
    if scale >= 0.999:
        if sw < 100 or sh < 100:
            return None
        return filled_s, (sx, sy, sw, sh)
    h, w = image.shape[:2]
    inv = 1.0 / scale
    box = (
        max(0, int(round(sx * inv))),
        max(0, int(round(sy * inv))),
        min(w, max(1, int(round(sw * inv)))),
        min(h, max(1, int(round(sh * inv)))),
    )
    if box[2] < 100 or box[3] < 100:
        return None
    filled = cv2.resize(filled_s, (w, h), interpolation=cv2.INTER_NEAREST)
    return filled, box


def _trim_desk_box(
    small: np.ndarray,
    *,
    hsv: np.ndarray | None = None,
    lab: np.ndarray | None = None,
) -> tuple[int, int, int, int] | None:
    """Conservatively trim uniform colored/wood desk margins around a full-bleed spread."""
    sh, sw = small.shape[:2]
    if min(sh, sw) < 120:
        return None
    if lab is None:
        lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    if hsv is None:
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    sx, sy = max(3, int(sw * 0.015)), max(3, int(sh * 0.015))
    max_x, max_y = int(sw * 0.14), int(sh * 0.14)
    w_vec = np.array([0.45, 1.0, 1.0], np.float32)
    out = [0, 0, sw, sh]
    trimmed_sides = 0

    def _edge_inward(
        patch: np.ndarray,
        strip_lab: np.ndarray,
        strip_hsv: np.ndarray,
        axis: int,
        reverse: bool,
    ) -> int | None:
        if (
            float(np.median(strip_hsv[..., 1])) < 35.0
            or float(np.median(strip_hsv[..., 2])) < 70.0
        ):
            return None
        if float(np.std(strip_lab[..., 1:3])) > 26.0:
            return None
        med = np.median(strip_lab.reshape(-1, 3), axis=0)
        dist = np.sqrt((((patch - med) * w_vec) ** 2).sum(axis=2))
        frac_fg = (dist > 14.0).mean(axis=axis)
        if reverse:
            frac_fg = frac_fg[::-1]
        hits = np.flatnonzero(frac_fg > 0.65)
        if hits.size == 0 or int(hits[0]) < 2:
            return None
        return max(0, int(hits[0]) - 2)

    top_inset = _edge_inward(
        lab[:max_y, int(sw * 0.15) : int(sw * 0.85)],
        lab[:sy, int(sw * 0.10) : int(sw * 0.90)],
        hsv[:sy, int(sw * 0.10) : int(sw * 0.90)],
        axis=1,
        reverse=False,
    )
    if top_inset is not None and top_inset > 0:
        out[1] = top_inset
        trimmed_sides += 1
    bot_inset = _edge_inward(
        lab[sh - max_y :, int(sw * 0.15) : int(sw * 0.85)],
        lab[sh - sy :, int(sw * 0.10) : int(sw * 0.90)],
        hsv[sh - sy :, int(sw * 0.10) : int(sw * 0.90)],
        axis=1,
        reverse=True,
    )
    if bot_inset is not None and bot_inset > 0:
        out[3] = sh - bot_inset
        trimmed_sides += 1
    left_inset = _edge_inward(
        lab[int(sh * 0.15) : int(sh * 0.85), :max_x],
        lab[int(sh * 0.15) : int(sh * 0.85), :sx],
        hsv[int(sh * 0.15) : int(sh * 0.85), :sx],
        axis=0,
        reverse=False,
    )
    if left_inset is not None and left_inset > 0:
        out[0] = left_inset
        trimmed_sides += 1
    right_inset = _edge_inward(
        lab[int(sh * 0.15) : int(sh * 0.85), sw - max_x :],
        lab[int(sh * 0.15) : int(sh * 0.85), sw - sx :],
        hsv[int(sh * 0.15) : int(sh * 0.85), sw - sx :],
        axis=0,
        reverse=True,
    )
    if right_inset is not None and right_inset > 0:
        out[2] = sw - right_inset
        trimmed_sides += 1

    bw, bh = out[2] - out[0], out[3] - out[1]
    if trimmed_sides >= 2 and bw >= sw * 0.72 and bh >= sh * 0.70:
        return (out[0], out[1], bw, bh)
    return None


def bright_page_box(
    image: np.ndarray,
    min_area_ratio: float = 0.06,
) -> tuple[int, int, int, int] | None:
    """Return (x, y, w, h) for the largest book/page region."""
    small, scale = _scaled_view(image, 1200)
    planes = _SpreadPlaneCache(small, scale)
    sh, sw = small.shape[:2]
    found = _foreground_mask_scaled(
        small, min_area_ratio=min_area_ratio, hsv=planes.hsv, lab=planes.lab
    )
    box_s = found[1] if found else None
    # On dark full-bleed spreads, brightness masks lose dark foreground art or hit the borders;
    # prefer conservative uniform desk trimming over cropping half a picture away.
    if (
        box_s is None
        or (box_s[0] <= 2 and box_s[0] + box_s[2] >= sw - 2)
        or (box_s[2] < sw * 0.78 or box_s[3] < sh * 0.72)
    ):
        trimmed = _trim_desk_box(small, hsv=planes.hsv, lab=planes.lab)
        if trimmed is not None:
            box_s = trimmed
        elif box_s is None or (box_s[0] <= 2 and box_s[0] + box_s[2] >= sw - 2):
            gc = grabcut_book_mask(small, min_area_ratio=max(min_area_ratio, 0.10))
            if gc is not None and gc[1][2] < sw * 0.96:
                box_s = gc[1]
    if box_s is None:
        return None
    h, w = image.shape[:2]
    inv = 1.0 / scale
    bx = max(0, int(round(box_s[0] * inv)))
    by = max(0, int(round(box_s[1] * inv)))
    bw = min(w - bx, max(1, int(round(box_s[2] * inv))))
    bh = min(h - by, max(1, int(round(box_s[3] * inv))))
    if bw < 100 or bh < 100:
        return None
    return (bx, by, bw, bh)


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


def _fit_outer_line(
    coords_axis: np.ndarray, outer_vals: np.ndarray, side: str
) -> np.ndarray:
    """Fit a boundary line biased toward the physical outer paper edge so dark edge art cannot pull it inward."""
    if len(coords_axis) < 20:
        raise ValueError("page edge too short to fit")
    bands = np.array_split(np.argsort(coords_axis), 8)
    pct = 15 if side in ("left", "top") else 85
    tol = max(6.0, float(np.ptp(outer_vals)) * 0.05 + 6.0)
    band_targets = [float(np.percentile(outer_vals[idx], pct)) for idx in bands]
    env = float(np.percentile(band_targets, 25 if side in ("left", "top") else 75))
    notch_tol = max(14.0, float(np.ptp(coords_axis)) * 0.03)
    kept = []
    for idx, target in zip(bands, band_targets):
        # Drop bands where interior dark art nibbled a deep notch into the paper mask.
        if side in ("left", "top"):
            if target > env + notch_tol:
                continue
        elif target < env - notch_tol:
            continue
        vals = outer_vals[idx]
        kept.append(idx[np.abs(vals - target) <= tol])
    if len(kept) >= 3:
        sel = np.concatenate(kept)
    else:
        kept_all = [
            idx[np.abs(outer_vals[idx] - target) <= tol]
            for idx, target in zip(bands, band_targets)
        ]
        sel = np.concatenate(kept_all)
    if len(sel) < 20:
        sel = np.arange(len(coords_axis))
    if side in ("left", "right"):
        points = np.stack([outer_vals[sel], coords_axis[sel]], axis=1)
    else:
        points = np.stack([coords_axis[sel], outer_vals[sel]], axis=1)
    return _fit_line(points)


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
    inset = 0.10
    span = xb - xa
    cx = cols[(cols >= xa + span * inset) & (cols <= xb - span * inset)]
    ry = rows[(rows >= h * inset) & (rows <= h * (1 - inset))]
    if len(cx) < 35 or len(ry) < 35:
        raise ValueError("page edge too short to fit")

    top_line = _fit_outer_line(cx, profiles["top"][cx], "top")
    bottom_line = _fit_outer_line(cx, profiles["bottom"][cx], "bottom")

    bright_outer = profiles["left"] if side == "left" else profiles["right"]
    outer_line = _fit_outer_line(ry, bright_outer[ry], side)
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
    if quad[:, 0].min() < -0.03 * w or quad[:, 0].max() > 1.03 * w:
        return False
    if quad[:, 1].min() < -0.03 * h or quad[:, 1].max() > 1.03 * h:
        return False
    if not _quad_angles_ok(quad, min_deg=78.0, max_deg=102.0):
        return False
    if cv2.contourArea(quad.astype(np.float32)) < h * w * min_area_ratio:
        return False
    top_w = float(np.linalg.norm(quad[1] - quad[0]))
    bot_w = float(np.linalg.norm(quad[2] - quad[3]))
    left_h = float(np.linalg.norm(quad[3] - quad[0]))
    right_h = float(np.linalg.norm(quad[2] - quad[1]))
    if min(top_w, bot_w) / max(1e-6, top_w, bot_w) < 0.86:
        return False
    if min(left_h, right_h) / max(1e-6, left_h, right_h) < 0.84:
        return False
    width = (top_w + bot_w) * 0.5
    height = (left_h + right_h) * 0.5
    return width > 50 and 0.9 <= height / width <= 2.2


def _quads_from_mask(
    image: np.ndarray, mask: np.ndarray, box: tuple[int, int, int, int]
) -> list[np.ndarray] | None:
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
    lq, rq = quads
    lw = (
        float(np.linalg.norm(lq[1] - lq[0])) + float(np.linalg.norm(lq[2] - lq[3]))
    ) * 0.5
    rw = (
        float(np.linalg.norm(rq[1] - rq[0])) + float(np.linalg.norm(rq[2] - rq[3]))
    ) * 0.5
    lh = (
        float(np.linalg.norm(lq[3] - lq[0])) + float(np.linalg.norm(lq[2] - lq[1]))
    ) * 0.5
    rh = (
        float(np.linalg.norm(rq[3] - rq[0])) + float(np.linalg.norm(rq[2] - rq[1]))
    ) * 0.5
    if min(lw, rw) / max(1e-6, lw, rw) < 0.82:
        return None
    if min(lh, rh) / max(1e-6, lh, rh) < 0.88:
        return None
    h = image.shape[0]
    if abs(float(lq[1, 1] - rq[0, 1])) > h * 0.035:
        return None
    if abs(float(lq[2, 1] - rq[3, 1])) > h * 0.035:
        return None
    return quads


def _quad_angles_ok(
    quad: np.ndarray, min_deg: float = 78.0, max_deg: float = 102.0
) -> bool:
    if not np.isfinite(quad).all() or not cv2.isContourConvex(quad.astype(np.float32)):
        return False
    for i in range(4):
        v1 = quad[(i - 1) % 4] - quad[i]
        v2 = quad[(i + 1) % 4] - quad[i]
        n1, n2 = float(np.linalg.norm(v1)), float(np.linalg.norm(v2))
        if n1 < 20.0 or n2 < 20.0:
            return False
        cos_a = float(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0))
        deg = float(np.degrees(np.arccos(cos_a)))
        if deg < min_deg or deg > max_deg:
            return False
    return True


def _contour_to_quad(
    contour: np.ndarray,
    mask: np.ndarray | None = None,
    box: tuple[int, int, int, int] | None = None,
) -> np.ndarray | None:
    rect = cv2.minAreaRect(contour)
    area = cv2.contourArea(contour)
    rect_area = float(rect[1][0] * rect[1][1])
    if rect_area <= 0 or area / rect_area < 0.83:
        return None
    if mask is not None and box is not None:
        prof = _profiles(mask, box)
        cols, rows = prof["cols"], prof["rows"]
        pw, ph = prof["w"], prof["h"]
        cx = cols[(cols >= pw * 0.10) & (cols <= pw * 0.90)]
        ry = rows[(rows >= ph * 0.10) & (rows <= ph * 0.90)]
        if len(cx) >= 25 and len(ry) >= 25:

            def _trimmed(idx: np.ndarray, vals: np.ndarray) -> np.ndarray:
                med = float(np.median(vals))
                mad = max(2.0, float(np.median(np.abs(vals - med))))
                keep = np.abs(vals - med) <= mad * 3.5 + 3.0
                return idx[keep] if int(keep.sum()) >= 20 else idx

            try:
                kx, kb = _trimmed(cx, prof["top"][cx]), _trimmed(cx, prof["bottom"][cx])
                kl, kr = _trimmed(ry, prof["left"][ry]), _trimmed(ry, prof["right"][ry])
                top_l = _fit_line(np.stack([kx, prof["top"][kx]], 1))
                bot_l = _fit_line(np.stack([kb, prof["bottom"][kb]], 1))
                left_l = _fit_line(np.stack([prof["left"][kl], kl], 1))
                right_l = _fit_line(np.stack([prof["right"][kr], kr], 1))
                fitted = np.array(
                    [
                        _intersect(left_l, top_l),
                        _intersect(right_l, top_l),
                        _intersect(right_l, bot_l),
                        _intersect(left_l, bot_l),
                    ],
                    np.float32,
                )
                fitted[:, 0] += prof["x"]
                fitted[:, 1] += prof["y"]
                if _quad_angles_ok(fitted):
                    return fitted
            except (ValueError, cv2.error):
                pass
    pts = cv2.boxPoints(rect).astype(np.float32)
    out = np.zeros((4, 2), np.float32)
    sums = pts.sum(axis=1)
    diffs = np.diff(pts, axis=1)
    out[0] = pts[np.argmin(sums)]
    out[2] = pts[np.argmax(sums)]
    out[1] = pts[np.argmin(diffs)]
    out[3] = pts[np.argmax(diffs)]
    return out if _quad_angles_ok(out) else None


def detect_single_cover_quad(image: np.ndarray) -> tuple[bool, np.ndarray | None]:
    """Return (True, quad_or_None) when a frame shows one centered portrait book/cover rather than an open spread."""
    small, scale = _scaled_view(image, 1200)
    sh, sw = small.shape[:2]
    candidates: list[tuple[np.ndarray, tuple[int, int, int, int], np.ndarray]] = []
    fg = _foreground_mask_scaled(small, min_area_ratio=0.06)
    if fg is not None:
        _, (fx, fy, fw, fh), _ = fg
        ffold = _fold(_profiles(fg[0], fg[1]))
        if (
            ffold is None
            and fx >= sw * 0.14
            and (sw - (fx + fw)) >= sw * 0.14
            and (fw / max(1, fh)) <= 0.94
        ):
            candidates.append(fg)
    # Also test GrabCut when paper detection hits wide/full-frame or a large side margin
    # (common on dark covers or white back covers next to a bright lit desk strip).
    if not candidates and (
        fg is None
        or fg[1][0] >= sw * 0.12
        or (sw - (fg[1][0] + fg[1][2])) >= sw * 0.12
        or fg[1][2] / max(1, fg[1][3]) <= 1.25
        or fg[1][0] <= 2
        or fg[1][0] + fg[1][2] >= sw - 2
    ):
        gc = grabcut_book_mask(small, min_area_ratio=0.10)
        if gc is not None:
            gmask, (gx, gy, gw, gh), gcnt = gc
            gfold = _fold(_profiles(gmask, (gx, gy, gw, gh)))
            left_m = gx / max(1, sw)
            right_m = (sw - (gx + gw)) / max(1, sw)
            if (
                gfold is None
                and (gw / max(1, gh)) <= 0.94
                and (
                    (min(left_m, right_m) >= 0.08 and gw <= sw * 0.78) or sw < sh * 0.95
                )
            ):
                candidates.append(gc)
    if not candidates:
        return False, None
    # Prefer GrabCut contour if both exist so dark artwork on a cover stays included.
    best_mask, best_box, best_cnt = candidates[-1]
    quad_s = _contour_to_quad(best_cnt, best_mask, best_box)
    if quad_s is None:
        return True, None
    return True, (quad_s / scale).astype(np.float32)


def find_spine_x(image: np.ndarray, x0: int = 0, x1: int | None = None) -> float | None:
    """Locate the book spine crease inside the central region of an open spread."""
    small, scale = _scaled_view(image, 900)
    sh, sw = small.shape[:2]
    xa_roi = max(0, int(round(x0 * scale)))
    xb_roi = sw if x1 is None else min(sw, int(round(x1 * scale)))
    if xb_roi - xa_roi < 60 or sh < 60:
        return None
    y0 = int(sh * 0.15)
    y1 = max(y0 + 10, int(sh * 0.85))
    gray = cv2.cvtColor(small[y0:y1, xa_roi:xb_roi], cv2.COLOR_BGR2GRAY).astype(
        np.float32
    )
    col_med = np.median(gray, axis=0)
    win = max(15, int(gray.shape[1] * 0.07) | 1)
    bg = cv2.GaussianBlur(col_med.reshape(1, -1), (win, 1), 0).ravel()
    depth = bg - col_med
    ia, ib = int(gray.shape[1] * 0.43), int(gray.shape[1] * 0.57)
    if ib <= ia + 4:
        return None
    best_rel = ia + int(np.argmax(depth[ia:ib]))
    prom = float(depth[best_rel] - np.median(depth[ia:ib]))
    if prom < 8.0:
        return None
    return float((xa_roi + best_rel) / scale)


def _fit_desk_side_line(
    lab: np.ndarray,
    hsv: np.ndarray,
    side: str,
    max_frac: float = 0.14,
) -> np.ndarray | None:
    """Fit a slight-tilt boundary line (<= 4.5 deg) where uniform chromatic desk meets book."""
    sh, sw = lab.shape[:2]
    is_horiz = side in ("top", "bot")
    strip_px = max(3, int((sh if is_horiz else sw) * 0.012))
    depth_lim = int((sh if is_horiz else sw) * max_frac)
    lo = int((sw if is_horiz else sh) * 0.12)
    hi = int((sw if is_horiz else sh) * 0.88)
    if hi - lo < 40 or depth_lim < 12:
        return None

    # Transpose horizontal/vertical axes so one scan path handles all four edges.
    if side == "top":
        shsv, slab, band = (
            hsv[:strip_px, lo:hi],
            lab[:strip_px, lo:hi],
            lab[:depth_lim, :],
        )
    elif side == "bot":
        shsv, slab, band = (
            hsv[sh - strip_px :, lo:hi],
            lab[sh - strip_px :, lo:hi],
            lab[sh - depth_lim :, :][::-1],
        )
    elif side == "left":
        shsv, slab, band = (
            hsv[lo:hi, :strip_px],
            lab[lo:hi, :strip_px],
            np.swapaxes(lab[:, :depth_lim], 0, 1),
        )
    else:
        shsv, slab, band = (
            hsv[lo:hi, sw - strip_px :],
            lab[lo:hi, sw - strip_px :],
            np.swapaxes(lab[:, sw - depth_lim :][:, ::-1], 0, 1),
        )

    if float(np.median(shsv[..., 1])) < 35.0 or float(np.median(shsv[..., 2])) < 70.0:
        return None
    if float(np.std(slab[..., 1:3])) > 26.0:
        return None

    med = np.median(slab.reshape(-1, 3), axis=0)
    w_vec = np.array([0.45, 1.0, 1.0], np.float32)
    kernel = np.ones(4, np.uint8)
    span_len = sw if is_horiz else sh
    pts = []
    for coord in np.linspace(lo, hi, 16, dtype=int):
        win = slice(max(0, coord - 4), min(span_len, coord + 5))
        d = np.sqrt((((band[:, win] - med) * w_vec) ** 2).sum(axis=2)).mean(axis=1)
        hits = np.flatnonzero(
            np.convolve((d > 14.0).astype(np.uint8), kernel, "valid") == 4
        )
        if hits.size and int(hits[0]) >= 2:
            step = float(hits[0])
            if side == "top":
                pts.append([float(coord), step])
            elif side == "bot":
                pts.append([float(coord), float(sh - 1) - step])
            elif side == "left":
                pts.append([step, float(coord)])
            else:
                pts.append([float(sw - 1) - step, float(coord)])
    if len(pts) < 8:
        return None
    arr = np.array(pts, np.float32)
    axis_vals = arr[:, 1] if is_horiz else arr[:, 0]
    med_v = float(np.median(axis_vals))
    mad_v = max(3.0, float(np.median(np.abs(axis_vals - med_v))))
    arr = arr[np.abs(axis_vals - med_v) <= mad_v * 2.5 + 4.0]
    if len(arr) < 6:
        return None
    line = _fit_line(arr)
    slope = (
        abs(line[0] / max(1e-6, abs(line[1])))
        if is_horiz
        else abs(line[1] / max(1e-6, abs(line[0])))
    )
    return line if slope <= 0.08 else None


def _find_desk_spread_quads(
    small: np.ndarray,
    *,
    hsv: np.ndarray | None = None,
    lab: np.ndarray | None = None,
) -> list[np.ndarray] | None:
    """Detect [left, right] spread quads from surrounding chromatic desk edges + spine crease."""
    sh, sw = small.shape[:2]
    if min(sh, sw) < 160:
        return None
    if lab is None:
        lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    if hsv is None:
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    top_l = _fit_desk_side_line(lab, hsv, "top")
    bot_l = _fit_desk_side_line(lab, hsv, "bot")
    left_l = _fit_desk_side_line(lab, hsv, "left")
    right_l = _fit_desk_side_line(lab, hsv, "right")
    if any(line is None for line in (top_l, bot_l, left_l, right_l)):
        return None
    try:
        outer = np.array(
            [
                _intersect(left_l, top_l),
                _intersect(right_l, top_l),
                _intersect(right_l, bot_l),
                _intersect(left_l, bot_l),
            ],
            np.float32,
        )
    except ValueError:
        return None
    if not _quad_angles_ok(outer, 84.0, 96.0):
        return None
    x_min = max(0, int(round(max(float(outer[0, 0]), float(outer[3, 0])))))
    x_max = min(sw, int(round(min(float(outer[1, 0]), float(outer[2, 0])))))
    if x_max - x_min < sw * 0.65:
        return None
    spine = find_spine_x(small, x_min, x_max)
    gutter_x = spine if spine is not None else (x_min + x_max) * 0.5
    spine_l = np.array([1.0, 0.0, -gutter_x], np.float64)
    try:
        lq = np.array(
            [
                outer[0],
                _intersect(spine_l, top_l),
                _intersect(spine_l, bot_l),
                outer[3],
            ],
            np.float32,
        )
        rq = np.array(
            [
                _intersect(spine_l, top_l),
                outer[1],
                outer[2],
                _intersect(spine_l, bot_l),
            ],
            np.float32,
        )
    except ValueError:
        return None
    quads = [lq, rq]
    return quads if all(_quad_ok(q, small, 0.10) for q in quads) else None


def spread_page_boundaries(image: np.ndarray) -> list[BoundaryCurves] | None:
    """Return curved [left, right] page boundaries, with legacy quad fallback."""
    boundaries = detect_spread_boundaries(image)
    if boundaries is not None:
        return boundaries
    quads = _legacy_spread_page_quads(image)
    if quads is None:
        return None
    return [BoundaryCurves.straight(quad) for quad in quads]


def spread_page_quads(image: np.ndarray) -> list[np.ndarray] | None:
    """Return [left, right] page quadrilaterals, or None if unsure.

    Corners are ordered top-left, top-right, bottom-right, bottom-left.
    """
    boundaries = spread_page_boundaries(image)
    if boundaries is None:
        return None
    return [boundary.quad for boundary in boundaries]


def _legacy_spread_page_quads(image: np.ndarray) -> list[np.ndarray] | None:
    """Return [left, right] page quadrilaterals, or None if unsure.

    Corners are ordered top-left, top-right, bottom-right, bottom-left.
    """
    small, scale = _scaled_view(image, 1200)
    planes = _SpreadPlaneCache(small, scale)
    sh, sw = small.shape[:2]
    found = _foreground_mask_scaled(small, hsv=planes.hsv, lab=planes.lab)
    quads_s: list[np.ndarray] | None = None
    has_cradle_fold = False
    if found is not None:
        has_cradle_fold = _fold(_profiles(found[0], found[1])) is not None
        quads_s = _quads_from_mask(small, found[0], found[1])
    if quads_s is None or not has_cradle_fold:
        desk_quads = _find_desk_spread_quads(small, hsv=planes.hsv, lab=planes.lab)
        if desk_quads is not None:
            if quads_s is None:
                quads_s = desk_quads
            else:
                fg_area = sum(cv2.contourArea(q) for q in quads_s)
                desk_area = sum(cv2.contourArea(q) for q in desk_quads)
                if desk_area > fg_area * 1.04:
                    quads_s = desk_quads
    if quads_s is None:
        gc = grabcut_book_mask(small, min_area_ratio=0.10)
        if gc is not None:
            gmask, gbox, gcnt = gc
            gx, gy, gw, gh = gbox
            left_m = gx / max(1, sw)
            right_m = (sw - (gx + gw)) / max(1, sw)
            if not (
                _fold(_profiles(gmask, gbox)) is None
                and (gw / max(1, gh)) <= 0.94
                and (
                    (min(left_m, right_m) >= 0.08 and gw <= sw * 0.78) or sw < sh * 0.95
                )
            ):
                quads_s = _quads_from_mask(small, gmask, gbox)
    if quads_s is None:
        return None
    return [(quad / scale).astype(np.float32) for quad in quads_s]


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
