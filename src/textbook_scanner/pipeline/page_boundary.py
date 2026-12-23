"""Curved page and book-spread boundary detection and mesh rectification.

Four-point perspective warps assume straight paper edges. Real photographed
pages curve into the binding and away from the camera, so a straight edge fit
cuts inner text or includes a strip of the neighbouring page. This module fits
smooth boundary curves to the actual page silhouette and rectifies the page
with a projective + Coons-patch mesh that maps those curves onto a rectangle.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .spine_detect import _spine_detect

CURVE_SAMPLES = 33


@dataclass
class BoundaryCurves:
    """Page boundary sampled in source-image coordinates.

    ``quad`` holds TL, TR, BR, BL corners. Curves run TL->TR (top), TR->BR
    (right), BL->BR (bottom) and TL->BL (left) so their endpoints coincide
    with the corners.
    """

    top: np.ndarray
    right: np.ndarray
    bottom: np.ndarray
    left: np.ndarray
    quad: np.ndarray

    def to_dict(self) -> dict:
        def points(curve: np.ndarray) -> list[list[float]]:
            return [[round(float(x), 2), round(float(y), 2)] for x, y in curve]

        return {
            "quad": points(self.quad),
            "top": points(self.top),
            "right": points(self.right),
            "bottom": points(self.bottom),
            "left": points(self.left),
        }

    @classmethod
    def from_dict(cls, data: object) -> "BoundaryCurves | None":
        if not isinstance(data, dict):
            return None
        try:
            quad = np.asarray(data["quad"], dtype=np.float32)
            curves = [
                np.asarray(data[key], dtype=np.float32)
                for key in ("top", "right", "bottom", "left")
            ]
        except (KeyError, TypeError, ValueError):
            return None
        if (
            quad.shape != (4, 2)
            or any(
                curve.ndim != 2 or curve.shape[1] != 2 or len(curve) < 4
                for curve in curves
            )
            or not np.isfinite(quad).all()
            or any(not np.isfinite(curve).all() for curve in curves)
        ):
            return None
        return cls(
            top=curves[0], right=curves[1], bottom=curves[2], left=curves[3], quad=quad
        )

    def scaled(self, factor: float) -> "BoundaryCurves":
        return BoundaryCurves(
            top=self.top * factor,
            right=self.right * factor,
            bottom=self.bottom * factor,
            left=self.left * factor,
            quad=self.quad * factor,
        )

    @classmethod
    def straight(
        cls, quad: np.ndarray, samples: int = CURVE_SAMPLES
    ) -> "BoundaryCurves":
        """Build straight boundary curves from an ordered TL,TR,BR,BL quad."""
        quad = np.asarray(quad, np.float32).reshape(4, 2)
        tl, tr, br, bl = quad
        u = np.linspace(0.0, 1.0, samples, dtype=np.float32)
        return cls(
            top=(tl[None, :] * (1 - u[:, None]) + tr[None, :] * u[:, None]).astype(
                np.float32
            ),
            right=(tr[None, :] * (1 - u[:, None]) + br[None, :] * u[:, None]).astype(
                np.float32
            ),
            bottom=(bl[None, :] * (1 - u[:, None]) + br[None, :] * u[:, None]).astype(
                np.float32
            ),
            left=(tl[None, :] * (1 - u[:, None]) + bl[None, :] * u[:, None]).astype(
                np.float32
            ),
            quad=quad.astype(np.float32),
        )


def _scaled(image: np.ndarray, target_long: int = 1200) -> tuple[np.ndarray, float]:
    h, w = image.shape[:2]
    scale = min(1.0, float(target_long) / max(1, h, w))
    if scale >= 0.999:
        return image, 1.0
    return (
        cv2.resize(
            image,
            (max(1, round(w * scale)), max(1, round(h * scale))),
            interpolation=cv2.INTER_AREA,
        ),
        scale,
    )


def _largest_filled(mask: np.ndarray, min_area_ratio: float) -> np.ndarray | None:
    h, w = mask.shape[:2]
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    best = max(contours, key=cv2.contourArea)
    if cv2.contourArea(best) < h * w * min_area_ratio:
        return None
    filled = np.zeros((h, w), np.uint8)
    cv2.drawContours(filled, [best], -1, 255, thickness=cv2.FILLED)
    return filled


def _bright_page_mask(
    image: np.ndarray,
    min_area_ratio: float = 0.06,
    *,
    hsv: np.ndarray | None = None,
    lab: np.ndarray | None = None,
) -> np.ndarray | None:
    """Existing brightness-based page segmentation (dark cradles, neutral desks)."""
    h, w = image.shape[:2]
    b, g, r = cv2.split(image)
    min_ch = np.minimum(np.minimum(b, g), r).astype(np.float32)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    score = np.clip(0.70 * min_ch + 0.30 * gray, 0, 255).astype(np.float32)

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
    return _largest_filled(mask, min_area_ratio)


def _colour_desk_mask(
    image: np.ndarray,
    min_area_ratio: float = 0.06,
    *,
    hsv: np.ndarray | None = None,
    lab: np.ndarray | None = None,
) -> np.ndarray | None:
    """Segment the book silhouette from a uniform/wooden desk using LAB chroma.

    Brightness-only masks drop dark artwork and captions along the outer page
    margin, so the fitted page edge nibbles into the page. A chromatic desk has
    a stable hue even when lamp lighting varies; excluding desk-coloured pixels
    keeps the entire physical page, including dark edge photos.
    """
    h, w = image.shape[:2]
    if min(h, w) < 48:
        return None
    if hsv is None:
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    if lab is None:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    sx = max(4, int(w * 0.025))
    sy = max(4, int(h * 0.025))
    strips = [
        (hsv[:sy, :], lab[:sy, :]),
        (hsv[h - sy :, :], lab[h - sy :, :]),
        (hsv[:, :sx], lab[:, :sx]),
        (hsv[:, w - sx :], lab[:, w - sx :]),
    ]
    chromatic = [
        (shsv.reshape(-1, 3), slab.reshape(-1, 3))
        for shsv, slab in strips
        if float(np.median(shsv[..., 1])) >= 38.0
        and float(np.median(shsv[..., 2])) >= 60.0
    ]
    if len(chromatic) < 2:
        return None
    border_hsv = np.concatenate([item[0] for item in chromatic], axis=0)
    border_lab = np.concatenate([item[1] for item in chromatic], axis=0)
    selected = (border_hsv[:, 1] >= 30.0) & (border_hsv[:, 2] >= 45.0)
    if int(selected.sum()) < 80:
        return None
    desk_ab = np.median(border_lab[selected, 1:3], axis=0)
    border_d = np.linalg.norm(border_lab[selected, 1:3] - desk_ab, axis=1)
    chroma_thr = float(np.clip(np.percentile(border_d, 97) * 1.5, 8.0, 15.0))

    smooth = cv2.GaussianBlur(lab, (5, 5), 0)
    chroma_dist = np.linalg.norm(smooth[..., 1:3] - desk_ab, axis=2)
    # Very bright neutral paper is never desk even when warm lighting brings its
    # chroma closer to the wood tone.
    bright_paper = (smooth[..., 0] > 205.0) & (hsv[..., 1] < 32)
    desk = (chroma_dist < chroma_thr) & ~bright_paper
    # Do not classify strongly saturated book pages (colour sidebars/covers) as desk.
    mask = (~desk).astype(np.uint8) * 255
    # Remove isolated desk speckles/holes but preserve page corners.
    kclose = max(9, int(round(min(h, w) * 0.014)) | 1)
    kopen = max(5, int(round(min(h, w) * 0.008)) | 1)
    mask = cv2.morphologyEx(
        mask, cv2.MORPH_CLOSE, np.ones((kclose, kclose), np.uint8), iterations=2
    )
    mask = cv2.morphologyEx(
        mask, cv2.MORPH_OPEN, np.ones((kopen, kopen), np.uint8), iterations=1
    )
    filled = _largest_filled(mask, min_area_ratio)
    if filled is None:
        return None
    inside = filled > 0
    if float(np.median(smooth[..., 0][inside])) < 90.0:
        # The "foreground" is mostly a dark mat/background rather than paper.
        return None
    # Verify the desk model actually explains the outer frame; otherwise let
    # the brightness mask handle unusual backgrounds.
    border_mask = np.zeros_like(filled, dtype=bool)
    border_mask[: max(2, sy // 2), :] = True
    border_mask[-max(2, sy // 2) :, :] = True
    border_mask[:, : max(2, sx // 2)] = True
    border_mask[:, -max(2, sx // 2) :] = True
    if float((filled[border_mask] == 0).mean()) < 0.35:
        return None
    return filled


class _FrameCache:
    """Lazy per-frame cache of resized image and shared colour planes."""

    __slots__ = ("small", "scale", "_hsv", "_lab", "_lab_blur3", "_masks")

    def __init__(self, image: np.ndarray, target_long: int = 1200) -> None:
        self.small, self.scale = _scaled(image, target_long)
        self._hsv: np.ndarray | None = None
        self._lab: np.ndarray | None = None
        self._lab_blur3: np.ndarray | None = None
        self._masks: dict[float, np.ndarray | None] = {}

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

    @property
    def lab_blur3(self) -> np.ndarray:
        if self._lab_blur3 is None:
            self._lab_blur3 = cv2.GaussianBlur(self.lab, (3, 3), 0)
        return self._lab_blur3

    def page_mask(self, min_area_ratio: float = 0.06) -> np.ndarray | None:
        if min_area_ratio not in self._masks:
            self._masks[min_area_ratio] = segment_page_mask(
                self.small,
                min_area_ratio=min_area_ratio,
                hsv=self.hsv,
                lab=self.lab,
            )
        return self._masks[min_area_ratio]


def segment_page_mask(
    image: np.ndarray,
    min_area_ratio: float = 0.06,
    *,
    hsv: np.ndarray | None = None,
    lab: np.ndarray | None = None,
) -> np.ndarray | None:
    """Return a filled mask of the book/page silhouette in a 1200px view."""
    if hsv is None and min(image.shape[:2]) >= 48:
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    if lab is None and min(image.shape[:2]) >= 48:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    mask = _colour_desk_mask(image, min_area_ratio=min_area_ratio, hsv=hsv, lab=lab)
    if mask is not None:
        area_ratio = float((mask > 0).mean())
        if 0.08 <= area_ratio <= 0.97:
            return mask
    return _bright_page_mask(image, min_area_ratio=min_area_ratio, hsv=hsv, lab=lab)


def _profiles(mask: np.ndarray) -> dict:
    binary = mask > 0
    ys, xs = np.nonzero(binary)
    if not len(xs):
        return {}
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    sub = binary[y0:y1, x0:x1]
    w, h = sub.shape[1], sub.shape[0]
    cols = np.flatnonzero(sub.any(axis=0))
    rows = np.flatnonzero(sub.any(axis=1))
    return {
        "x": x0,
        "y": y0,
        "w": w,
        "h": h,
        "cols": cols,
        "rows": rows,
        "top": np.argmax(sub, axis=0).astype(np.float32) + y0,
        "bottom": (h - 1 - np.argmax(sub[::-1], axis=0)).astype(np.float32) + y0,
        "left": np.argmax(sub, axis=1).astype(np.float32) + x0,
        "right": (w - 1 - np.argmax(sub[:, ::-1], axis=1)).astype(np.float32) + x0,
    }


def _fit_curve(
    parameter: np.ndarray,
    values: np.ndarray,
    *,
    outward: str = "min",
    degree: int = 2,
) -> tuple[np.ndarray, float, float, float] | None:
    """Robust smooth polynomial fit to a page boundary profile.

    Contiguous runs of bins can be corrupted by dark artwork notches, a book
    stack, or a desk highlight. Deterministic RANSAC finds the dominant smooth
    edge from the remaining bins; IRLS refines it. Returns coefficients in
    normalized parameter space together with the parameter range and RMS
    residual.
    """
    del (
        outward
    )  # retained for call compatibility; RANSAC treats all regions symmetrically
    parameter = np.asarray(parameter, np.float64)
    values = np.asarray(values, np.float64)
    if len(parameter) < 12:
        return None
    order = np.argsort(parameter)
    parameter, values = parameter[order], values[order]
    lo, hi = float(parameter[0]), float(parameter[-1])
    span = hi - lo
    if span < 8:
        return None
    bins = max(14, min(56, len(parameter) // 3))
    edges = np.linspace(lo, hi, bins + 1)
    bt, bv = [], []
    for a, b in zip(edges[:-1], edges[1:]):
        idx = (parameter >= a) & (parameter < b)
        if int(idx.sum()) < 2:
            continue
        bt.append(float(np.median(parameter[idx])))
        bv.append(float(np.median(values[idx])))
    if len(bt) < 10:
        return None
    bt_arr = np.asarray(bt, np.float64)
    bv_arr = np.asarray(bv, np.float64)
    mid = (lo + hi) * 0.5
    half = max(1.0, (hi - lo) * 0.5)
    tn = (bt_arr - mid) / half
    deg = min(degree, max(1, len(bt_arr) - 3))
    tolerance = max(2.0, 0.0045 * span)
    rng = np.random.default_rng(20261214)
    best_inliers: np.ndarray | None = None
    best_coef: np.ndarray | None = None
    best_score = (-1, -1)
    trials = 220
    for _ in range(trials):
        idx = rng.choice(len(bt_arr), size=min(deg + 1, len(bt_arr)), replace=False)
        # Require sample coverage across the curve to avoid extrapolation-only fits.
        if np.ptp(tn[idx]) < 0.55:
            continue
        try:
            coef = np.polyfit(tn[idx], bv_arr[idx], deg)
        except (ValueError, np.linalg.LinAlgError):
            continue
        if not np.isfinite(coef).all():
            continue
        errors = np.abs(bv_arr - np.polyval(coef, tn))
        inliers = errors <= tolerance
        count = int(inliers.sum())
        if count < deg + 3:
            continue
        rms = float(np.sqrt(np.mean(errors[inliers] ** 2)))
        score = (count, -rms)
        if score > best_score:
            best_score = score
            best_inliers = inliers
            best_coef = coef
    if best_inliers is None or best_coef is None:
        return None
    inliers = best_inliers
    coef = best_coef
    for _ in range(4):
        errors = np.abs(bv_arr - np.polyval(coef, tn))
        mad = float(np.median(errors[inliers])) if int(inliers.sum()) else 0.0
        tol = max(1.8, mad * 3.0 + 1.0)
        new = errors <= tol
        if int(new.sum()) < deg + 3:
            break
        if np.array_equal(new, inliers):
            break
        inliers = new
        coef = np.polyfit(tn[inliers], bv_arr[inliers], deg)
    if int(inliers.sum()) < max(deg + 3, int(len(bt_arr) * 0.35)):
        return None
    # Reject implausible curves that swing far outside the observed boundary.
    predicted = np.polyval(coef, tn)
    residual = float(np.sqrt(np.mean((bv_arr[inliers] - predicted[inliers]) ** 2)))
    return coef, lo, hi, residual


def _eval_curve(
    fit: tuple[np.ndarray, float, float, float], parameter: np.ndarray | float
) -> np.ndarray:
    """Evaluate a fitted curve with linear (not quadratic) extrapolation.

    Quadratic extrapolation beyond the observed edge rows/columns bends page
    corners far outside the paper silhouette (a major source of cut-off or
    distorted pages). Outside the fitted range, continue along the endpoint
    tangent instead.
    """
    coef, lo, hi, _ = fit
    parameter = np.asarray(parameter, np.float64)
    mid = (lo + hi) * 0.5
    half = max(1.0, (hi - lo) * 0.5)
    t = (parameter - mid) / half
    tc = np.clip(t, -1.0, 1.0)
    values = np.polyval(coef, tc)
    if len(coef) > 1:
        derivative = np.polyder(coef)
        slope_low = float(np.polyval(derivative, -1.0))
        slope_high = float(np.polyval(derivative, 1.0))
        values = np.where(t < -1.0, values + slope_low * (t + 1.0), values)
        values = np.where(t > 1.0, values + slope_high * (t - 1.0), values)
    return values


def _boundary_intersection(
    horizontal: tuple[np.ndarray, float, float, float],
    vertical: tuple[np.ndarray, float, float, float],
    x_guess: float,
    y_guess: float,
) -> np.ndarray:
    """Solve y=top/bottom(x), x=left/right(y) with a damped fixed-point iteration."""
    x, y = float(x_guess), float(y_guess)
    for _ in range(20):
        x_new = float(np.clip(_eval_curve(vertical, y), -1e6, 1e6))
        y_new = float(np.clip(_eval_curve(horizontal, x_new), -1e6, 1e6))
        x = 0.5 * x + 0.5 * x_new
        y = 0.5 * y + 0.5 * y_new
    return np.array([x, y], dtype=np.float32)


def _edge_maps(
    image: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Smooth LAB gradient magnitudes for boundary snapping."""
    blur = cv2.GaussianBlur(image, (5, 5), 0)
    lab = cv2.cvtColor(blur, cv2.COLOR_BGR2LAB).astype(np.float32)
    gx = cv2.Sobel(lab, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(lab, cv2.CV_32F, 0, 1, ksize=3)
    ex = np.sqrt((gx**2).sum(axis=2))
    ey = np.sqrt((gy**2).sum(axis=2))
    # Smooth along the edge tangent so text/figures do not outvote the page edge.
    return (
        cv2.GaussianBlur(ex, (0, 0), sigmaX=1.0, sigmaY=1.6),
        cv2.GaussianBlur(ey, (0, 0), sigmaX=1.6, sigmaY=1.0),
    )


def _refine_profiles_outward(
    image: np.ndarray,
    profiles: dict,
    ex: np.ndarray,
    ey: np.ndarray,
) -> dict:
    """Snap mask boundaries outward to the real paper edge when colour masks nibble.

    The desk model can mistake warm/peach sidebar backgrounds for wood and cut
    the page boundary inward. Scanning outward from the current boundary until
    the first clear silhouette edge recovers that edge while ignoring distant
    cradle/desk structure. If no clear edge lies outside, the mask boundary stays.
    """
    h, w = image.shape[:2]
    radius_x = max(8, int(round(w * 0.12)))
    radius_y = max(8, int(round(h * 0.10)))
    threshold = 24.0
    lab = cv2.GaussianBlur(
        cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32), (5, 5), 0
    )
    luma = lab[..., 0]
    out = dict(profiles)
    out["left"] = profiles["left"].copy()
    out["right"] = profiles["right"].copy()
    out["top"] = profiles["top"].copy()
    out["bottom"] = profiles["bottom"].copy()

    def maybe_expand(
        origin: int,
        step: int,
        limit: int,
        edge_values: np.ndarray,
        inside_luma: float,
        outside_luma: float,
    ) -> int | None:
        # Only expand when pixels immediately outside the mask are still bright
        # page background (e.g. warm/peach sidebar paper misread as wood).
        if outside_luma < max(120.0, inside_luma * 0.82):
            return None
        distance = max(5, int(round(limit * 0.03)))
        # Search the full outward radius (indices up to and including limit).
        window = np.asarray(
            edge_values[distance : min(len(edge_values), limit + 1)],
            dtype=np.float64,
        )
        if window.size <= 3:
            return None
        above = np.flatnonzero(window >= threshold)
        if above.size == 0:
            return None
        # Stop at the first clear silhouette peak outward, not the strongest
        # edge anywhere in the radius (which could be a desk/cradle edge
        # farther out than the paper edge).
        best = int(above[0])
        while best + 1 < window.size and window[best + 1] >= window[best]:
            best += 1
        return origin + (distance + best) * step

    rows = profiles["rows"]
    for r in rows:
        y = profiles["y"] + int(r)
        if y < 0 or y >= h:
            continue
        x_left = int(round(float(profiles["left"][r])))
        if 0 < x_left < w:
            a = max(0, x_left - radius_x)
            outside_band = luma[y, max(0, x_left - 12) : max(1, x_left - 3)]
            inside_band = luma[y, x_left + 3 : min(w, x_left + 14)]
            if outside_band.size and inside_band.size:
                # Outward for a left edge is decreasing x.
                vals = ex[y, a : x_left + 1][::-1]
                snapped = maybe_expand(
                    x_left,
                    -1,
                    x_left - a,
                    vals,
                    float(np.median(inside_band)),
                    float(np.median(outside_band)),
                )
                if snapped is not None:
                    out["left"][r] = snapped
        x_right = int(round(float(profiles["right"][r])))
        if 0 <= x_right < w - 1:
            b = min(w, x_right + radius_x + 1)
            outside_band = luma[y, min(w - 1, x_right + 4) : min(w, x_right + 13)]
            inside_band = luma[y, max(0, x_right - 13) : max(1, x_right - 2)]
            if outside_band.size and inside_band.size:
                vals = ex[y, x_right:b]
                snapped = maybe_expand(
                    x_right,
                    1,
                    b - 1 - x_right,
                    vals,
                    float(np.median(inside_band)),
                    float(np.median(outside_band)),
                )
                if snapped is not None:
                    out["right"][r] = snapped
    cols = profiles["cols"]
    for c in cols:
        x = profiles["x"] + int(c)
        if x < 0 or x >= w:
            continue
        y_top = int(round(float(profiles["top"][c])))
        if 0 < y_top < h:
            a = max(0, y_top - radius_y)
            outside_band = luma[max(0, y_top - 12) : max(1, y_top - 3), x]
            inside_band = luma[y_top + 3 : min(h, y_top + 14), x]
            if outside_band.size and inside_band.size:
                vals = ey[a : y_top + 1, x][::-1]
                snapped = maybe_expand(
                    y_top,
                    -1,
                    y_top - a,
                    vals,
                    float(np.median(inside_band)),
                    float(np.median(outside_band)),
                )
                if snapped is not None:
                    out["top"][c] = snapped
        y_bottom = int(round(float(profiles["bottom"][c])))
        if 0 <= y_bottom < h - 1:
            b = min(h, y_bottom + radius_y + 1)
            outside_band = luma[min(h - 1, y_bottom + 4) : min(h, y_bottom + 13), x]
            inside_band = luma[max(0, y_bottom - 13) : max(1, y_bottom - 2), x]
            if outside_band.size and inside_band.size:
                vals = ey[y_bottom:b, x]
                snapped = maybe_expand(
                    y_bottom,
                    1,
                    b - 1 - y_bottom,
                    vals,
                    float(np.median(inside_band)),
                    float(np.median(outside_band)),
                )
                if snapped is not None:
                    out["bottom"][c] = snapped
    return out


def _edge_fold_fit(
    profiles: dict,
    centre_prior: float,
) -> tuple[tuple[np.ndarray, float, float, float], float] | None:
    """Locate the spine from the top/bottom page-edge step/gutter kink.

    On an open book the left and right page edges meet at the binding: the top
    outline steps down and the bottom outline steps up. The gradient maxima of
    those two profiles give the physical page boundary even when the shadow
    valley is faint or printed text near the gutter is darker than the crease.
    """
    cols = profiles["cols"]
    if len(cols) < 40:
        return None
    w = profiles["w"]
    top = np.full(w, np.nan, np.float32)
    bottom = np.full(w, np.nan, np.float32)
    top[cols] = profiles["top"][cols]
    bottom[cols] = profiles["bottom"][cols]
    for arr in (top, bottom):
        good = np.isfinite(arr)
        if int(good.sum()) < 40:
            return None
        arr[:] = np.interp(np.arange(w), np.flatnonzero(good), arr[good])
    sigma = max(1.5, w * 0.0028)
    top_s = cv2.GaussianBlur(top.reshape(1, -1), (0, 0), sigmaX=sigma).ravel()
    bottom_s = cv2.GaussianBlur(bottom.reshape(1, -1), (0, 0), sigmaX=sigma).ravel()
    gt = np.gradient(top_s)
    gb = np.gradient(bottom_s)
    score = cv2.GaussianBlur(
        (gt - gb).reshape(1, -1).astype(np.float32), (0, 0), sigmaX=2.0
    ).ravel()
    a, b = int(w * 0.30), int(w * 0.70)
    if b - a < 10:
        return None
    y_top = float(profiles["y"] + profiles["h"] * 0.08)
    y_bottom = float(profiles["y"] + profiles["h"] * 0.92)
    if y_bottom - y_top < 40:
        return None
    margin = max(4, int((b - a) * 0.06))
    # V-cradle geometry: the top outline dips and the bottom outline rises at
    # the fold. Prefer those extrema when they are interior and clearly formed.
    top_peak = a + margin + int(np.argmax(top_s[a + margin : b - margin]))
    bottom_valley = a + margin + int(np.argmin(bottom_s[a + margin : b - margin]))
    top_dip = float(top_s[top_peak] - 0.5 * (top_s[a + margin] + top_s[b - margin - 1]))
    bottom_dip = float(
        0.5 * (bottom_s[a + margin] + bottom_s[b - margin - 1])
        - bottom_s[bottom_valley]
    )
    top_inner = a + margin + 2 < top_peak < b - margin - 3
    bottom_inner = a + margin + 2 < bottom_valley < b - margin - 3
    if (
        top_inner
        and bottom_inner
        and top_dip > max(6.0, w * 0.008)
        and bottom_dip > max(6.0, w * 0.008)
        and abs(top_peak - bottom_valley) <= w * 0.05
    ):
        top_idx, bottom_idx = top_peak, bottom_valley
        peak = max(top_dip, bottom_dip)
        x_centre = profiles["x"] + (top_idx + bottom_idx) * 0.5
        if abs(x_centre - centre_prior) > profiles["w"] * 0.08:
            return None
    else:
        band = score[a:b]
        idx = a + int(np.argmax(band))
        peak = float(score[idx])
        mad = float(np.median(np.abs(band - np.median(band)))) + 1e-3
        if peak < max(0.16, mad * 5.0):
            return None
        x_peak = profiles["x"] + idx
        if abs(x_peak - centre_prior) > profiles["w"] * 0.055:
            return None
        top_idx = a + int(np.argmax(gt[a:b]))
        bottom_idx = a + int(np.argmax(-gb[a:b]))
        # Require reasonable top/bottom fold agreement; otherwise use the combined peak.
        if abs(top_idx - bottom_idx) > w * 0.035:
            top_idx = bottom_idx = idx
    x_top = profiles["x"] + top_idx
    x_bottom = profiles["x"] + bottom_idx
    # x(t) = x_top + (x_bottom - x_top) * (t + 1) / 2  ->  a1*t + a0
    a1 = (x_bottom - x_top) * 0.5
    a0 = (x_bottom + x_top) * 0.5
    return (np.array([a1, a0], np.float64), y_top, y_bottom, 0.0), peak


def _spine_sample_curve(
    image: np.ndarray,
    mask: np.ndarray,
    profiles: dict,
    left_fit,
    right_fit,
    top_fit,
    bottom_fit,
    centre_prior: float,
) -> tuple[np.ndarray, float, float, float] | None:
    """Locate the neutral shadow valley of the binding as a smooth x(y) line."""
    h, w = image.shape[:2]
    if profiles["h"] < h * 0.35 or profiles["w"] < w * 0.45:
        return None
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    neutral = (hsv[..., 1].astype(np.float32) < 55.0).astype(np.float32)
    # Normalized convolution interpolates across saturated graphics instead of
    # creating artificial bright plates around them.
    den = cv2.GaussianBlur(neutral, (0, 0), sigmaX=3, sigmaY=3)
    num = cv2.GaussianBlur(gray * neutral, (0, 0), sigmaX=3, sigmaY=3)
    filled = num / np.maximum(den, 0.05)
    wide = cv2.GaussianBlur(filled, (0, 0), sigmaX=28, sigmaY=3)
    narrow = cv2.GaussianBlur(filled, (0, 0), sigmaX=2, sigmaY=2)
    valley = (wide - narrow) * np.clip(den * 1.5, 0.2, 1.0)

    y0 = int(profiles["y"] + profiles["h"] * 0.10)
    y1 = int(profiles["y"] + profiles["h"] * 0.90)
    if y1 - y0 < 80:
        return None
    sample_y = np.linspace(y0, y1 - 1, 25)
    xs, ys, strengths = [], [], []
    search = max(30.0, profiles["w"] * 0.05)
    for y in sample_y:
        yi = int(round(y))
        if yi < 0 or yi >= h:
            continue
        left_x = float(_eval_curve(left_fit, y))
        right_x = float(_eval_curve(right_fit, y))
        prior = (
            0.5 * (left_x + right_x)
            if np.isfinite(left_x) and np.isfinite(right_x)
            else centre_prior
        )
        a = max(0, int(round(prior - search)))
        b = min(w, int(round(prior + search)) + 1)
        if b - a < 15:
            continue
        profile = np.median(valley[max(0, yi - 10) : min(h, yi + 11), :], axis=0)
        profile = cv2.GaussianBlur(profile.reshape(1, -1), (0, 0), sigmaX=3).ravel()
        candidates = profile[a:b]
        x = a + int(np.argmax(candidates))
        prominence = float(profile[x] - np.median(candidates))
        if prominence < 2.0:
            continue
        lo = max(a, x - 4)
        hi = min(b, x + 5)
        weights = np.maximum(profile[lo:hi] - np.median(candidates), 0.0)
        if float(weights.sum()) > 1e-3:
            x_refined = float((np.arange(lo, hi) * weights).sum() / weights.sum())
        else:
            x_refined = float(x)
        xs.append(x_refined)
        ys.append(float(y))
        strengths.append(prominence)
    if len(xs) < 9:
        return None
    xs_arr = np.asarray(xs, np.float64)
    ys_arr = np.asarray(ys, np.float64)
    st_arr = np.asarray(strengths, np.float64)
    tolerance = max(4.0, profiles["w"] * 0.010)
    rng = np.random.default_rng(20261214)
    best_score = -1.0
    best_inliers = None
    best_coef = None
    y_span = float(ys_arr.max() - ys_arr.min())
    if y_span < 40:
        return None
    for _ in range(200):
        i, j = rng.choice(len(xs_arr), size=2, replace=False)
        if abs(ys_arr[i] - ys_arr[j]) < y_span * 0.35:
            continue
        slope = (xs_arr[i] - xs_arr[j]) / (ys_arr[i] - ys_arr[j])
        intercept = xs_arr[i] - slope * ys_arr[i]
        errors = np.abs(xs_arr - (slope * ys_arr + intercept))
        inliers = errors <= tolerance
        if int(inliers.sum()) < 5:
            continue
        score = float(st_arr[inliers].sum())
        if abs(slope) > 0.08:
            score *= 0.4
        if score > best_score:
            best_score = score
            best_inliers = inliers
            best_coef = np.array([slope, intercept], np.float64)
    if best_inliers is None or best_coef is None:
        return None
    inliers = best_inliers
    coef = best_coef
    for _ in range(3):
        errors = np.abs(xs_arr - np.polyval(coef, ys_arr))
        new = errors <= tolerance
        if int(new.sum()) < 5:
            break
        inliers = new
        wts = np.sqrt(np.maximum(st_arr[inliers], 0.1))
        coef = np.polyfit(ys_arr[inliers], xs_arr[inliers], 1, w=wts)
    mid_y = float(ys_arr[inliers].mean())
    if abs(float(np.polyval(coef, mid_y)) - centre_prior) > profiles["w"] * 0.08:
        return None
    if abs(float(coef[0])) > 0.10:
        return None
    residual = float(
        np.sqrt(np.mean((xs_arr[inliers] - np.polyval(coef, ys_arr[inliers])) ** 2))
    )
    if residual > max(6.0, profiles["w"] * 0.012):
        return None
    span = float(ys_arr[inliers].max() - ys_arr[inliers].min())
    if span < (y1 - y0) * 0.45:
        return None
    lo = float(profiles["y"] + profiles["h"] * 0.05)
    hi = float(profiles["y"] + profiles["h"] * 0.95)
    mid = (lo + hi) * 0.5
    half = max(1.0, (hi - lo) * 0.5)
    norm = np.array([coef[0] * half, coef[0] * mid + coef[1]], np.float64)
    return (
        (norm, lo, hi, residual),
        float(ys_arr[inliers].min()),
        float(ys_arr[inliers].max()),
    )


def _build_boundary(
    profiles: dict,
    horizontal_top,
    horizontal_bottom,
    vertical_left,
    vertical_right,
    x_hint_top: float,
    x_hint_bottom: float,
    frame_shape: tuple[int, int],
) -> BoundaryCurves | None:
    frame_h, frame_w = frame_shape[:2]
    y_top = float(_eval_curve(horizontal_top, x_hint_top))
    y_bottom = float(_eval_curve(horizontal_bottom, x_hint_bottom))
    tl = _boundary_intersection(horizontal_top, vertical_left, x_hint_top, y_top)
    tr = _boundary_intersection(horizontal_top, vertical_right, x_hint_top, y_top)
    br = _boundary_intersection(
        horizontal_bottom, vertical_right, x_hint_bottom, y_bottom
    )
    bl = _boundary_intersection(
        horizontal_bottom, vertical_left, x_hint_bottom, y_bottom
    )
    for point in (tl, tr, br, bl):
        point[0] = float(np.clip(point[0], 0.0, max(0.0, frame_w - 1.0)))
        point[1] = float(np.clip(point[1], 0.0, max(0.0, frame_h - 1.0)))
    quad = np.array([tl, tr, br, bl], np.float32)
    if not np.isfinite(quad).all():
        return None
    if cv2.contourArea(quad.reshape(-1, 1, 2)) < profiles["w"] * profiles["h"] * 0.08:
        return None
    u = np.linspace(0.0, 1.0, CURVE_SAMPLES)
    top_x = tl[0] + (tr[0] - tl[0]) * u
    bottom_x = bl[0] + (br[0] - bl[0]) * u
    left_y = tl[1] + (bl[1] - tl[1]) * u
    right_y = tr[1] + (br[1] - tr[1]) * u
    top_pts = np.column_stack([top_x, _eval_curve(horizontal_top, top_x)]).astype(
        np.float32
    )
    bottom_pts = np.column_stack(
        [bottom_x, _eval_curve(horizontal_bottom, bottom_x)]
    ).astype(np.float32)
    left_pts = np.column_stack([_eval_curve(vertical_left, left_y), left_y]).astype(
        np.float32
    )
    right_pts = np.column_stack([_eval_curve(vertical_right, right_y), right_y]).astype(
        np.float32
    )
    # Pin the curve endpoints exactly to the corners and clamp any extrapolated
    # overshoot back into the camera frame.
    top_pts[0], top_pts[-1] = tl, tr
    bottom_pts[0], bottom_pts[-1] = bl, br
    left_pts[0], left_pts[-1] = tl, bl
    right_pts[0], right_pts[-1] = tr, br
    for curve in (top_pts, bottom_pts, left_pts, right_pts):
        curve[:, 0] = np.clip(curve[:, 0], 0.0, max(0.0, frame_w - 1.0))
        curve[:, 1] = np.clip(curve[:, 1], 0.0, max(0.0, frame_h - 1.0))
    return BoundaryCurves(
        top=top_pts, right=right_pts, bottom=bottom_pts, left=left_pts, quad=quad
    )


def _scan_silhouette_candidates(
    image: np.ndarray, *, lab_blur3: np.ndarray | None = None
) -> dict[str, np.ndarray]:
    """Locate outer page edges by scanning inward from the frame background.

    The background colour is sampled from the frame strip on the same row or
    column. Darker pixels with the same hue/chroma are treated as a soft shadow
    on the desk rather than as page content, so the book's cast shadow does not
    drag the detected boundary out into the table. Inside the detected edge the
    page may be bright paper *or* any sustained non-background content (dark
    full-bleed photo pages), and the edge position is snapped to the strongest
    local LAB gradient.

    Besides the primary (bright-content) edge, every scan line records the
    first background->content transition whose inward content is dark but
    clearly distinct from the background chromaticity. The primary scan gate
    rejects dark inward content, so on a dark full-bleed page it can skip the
    real desk->page edge and stop at a later change inside the photo (e.g.
    water/land). The recorded dark transitions let the side fitter recover the
    real edge when the primary fit leaves non-background content outside it.

    On neutral mats, neutral dark page content can have the same chromaticity
    as a cast shadow. The scan therefore also records the outer boundary of any
    sustained shadow-like run (depth >= 8% of the frame dimension with a sharp
    mat-to-dark transition). The side fitter only uses those outer candidates
    when they cover most of the side, stay within the perpendicular page
    extents and lie outside the current fit, so thin/soft/spilling cast shadows
    are not included while deep dark full-bleed content is preserved.
    """
    h, w = image.shape[:2]
    lab = (
        lab_blur3
        if lab_blur3 is not None
        else cv2.GaussianBlur(
            cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32), (3, 3), 0
        )
    )
    ex, ey = _edge_maps(image)
    margin_x = max(6, int(w * 0.02))
    margin_y = max(6, int(h * 0.02))
    strip_x = max(6, int(w * 0.015))
    strip_y = max(6, int(h * 0.018))

    def scan_line(
        profile: np.ndarray,
        background: np.ndarray,
        edge_line: np.ndarray,
        start: int,
        end: int,
        step: int,
        min_outer_depth: int,
    ) -> tuple[int | None, int | None, int | None]:
        bg = np.median(background, axis=0)
        bg_chroma = bg[1:3] - 128.0
        raw_distance = np.linalg.norm(profile - bg, axis=1)
        chroma_distance = np.hypot(
            profile[:, 1] - 128.0 - bg_chroma[0],
            profile[:, 2] - 128.0 - bg_chroma[1],
        )
        ratio = profile[:, 0] / max(float(bg[0]), 6.0)
        mat_like = raw_distance <= 14.0
        shadow_like = (
            (~mat_like)
            & (chroma_distance <= 11.0)
            & ((ratio >= 0.30) & (ratio <= 0.97))
        )
        # Desk background or its darker cast shadow (same chromaticity, darker).
        # Brighter warm margins/sidebars are deliberately NOT shadow candidates.
        bg_like = mat_like | shadow_like
        length = len(profile)

        def snap(idx: int) -> int:
            edge = idx
            lo = max(1, edge - 5)
            hi = min(length - 1, edge + 6)
            if hi - lo >= 2:
                grad = edge_line[lo:hi]
                edge = lo + int(np.argmax(grad))
            return int(edge)

        dark_edge = None
        outer_edge = None
        run_start = None
        last_idx = None
        seen_mat = False
        luma = profile[:, 0]

        def sharp_outer_edge(start_idx: int) -> bool:
            # Distinguish a real page-material edge from a soft cast shadow:
            # measure the 25%-75% luminance transition width across the outer
            # boundary. A sharp edge changes within a few pixels; a penumbra
            # spreads the same step over many.
            k0 = max(3, min_outer_depth // 3)
            k1 = max(k0 + 2, (min_outer_depth * 2) // 3)
            out_pos = [
                start_idx - k * step
                for k in range(3, 12)
                if 0 <= start_idx - k * step < length
            ]
            in_pos = [
                start_idx + k * step
                for k in range(k0, k1)
                if 0 <= start_idx + k * step < length
            ]
            if len(out_pos) < 2 or len(in_pos) < 2:
                return True
            outer_l = float(np.median(luma[out_pos]))
            inner_l = float(np.median(luma[in_pos]))
            step_amp = outer_l - inner_l
            if step_amp < 6.0:
                return False
            seq_pos = [
                pos
                for pos in (start_idx + k * step for k in range(-10, k1 + 1))
                if 0 <= pos < length
            ]
            if len(seq_pos) < 4:
                return False
            t = (outer_l - luma[seq_pos]) / step_amp
            hits25 = np.flatnonzero(t >= 0.25)
            hits75 = np.flatnonzero(t >= 0.75)
            if not len(hits25) or not len(hits75):
                return False
            width = float(hits75[0] - hits25[0])
            return width <= max(5.0, 0.16 * min_outer_depth)

        def record_outer(start_idx: int, depth: int) -> None:
            nonlocal outer_edge
            if (
                outer_edge is None
                and depth >= min_outer_depth
                and sharp_outer_edge(start_idx)
            ):
                outer_edge = snap(start_idx)

        for idx in range(start, end, step):
            last_idx = idx
            probe = [idx + k * step for k in range(4)]
            if any(pos < 0 or pos >= length for pos in probe):
                break
            if all(mat_like[pos] for pos in probe):
                if run_start is not None:
                    record_outer(run_start, abs(idx - run_start))
                    run_start = None
                seen_mat = True
                continue
            shadow_votes = sum(1 for pos in probe if shadow_like[pos])
            if run_start is None:
                if seen_mat and shadow_votes >= 3:
                    run_start = idx
            elif shadow_votes < 3:
                # The mat-like -> shadow-like run ended. Only a sustained dark
                # region can be page content (dark full-bleed photo/sidebar);
                # thin cast shadows fall below min_outer_depth and are ignored.
                record_outer(run_start, abs(idx - run_start))
                run_start = None
            if any(bg_like[pos] for pos in probe):
                continue
            inward = [idx + (4 + k) * step for k in range(16)]
            inward = [pos for pos in inward if 0 <= pos < length]
            if len(inward) < 10:
                break
            inward_luma = float(np.median([profile[pos, 0] for pos in inward]))
            inward_nonbg = float(np.mean([not bg_like[pos] for pos in inward]))
            # Require page-like content inward: bright paper as before, or a
            # sustained non-background region for dark/photo pages. Very dark
            # regions (black cradle/clamp bars, deep desk shadows) are never
            # accepted as page content; dark full-bleed photos still carry some
            # luminance and non-background colour.
            if inward_luma >= 90.0 and not (
                inward_luma < 150.0 and inward_nonbg < 0.65
            ):
                return snap(idx), dark_edge, outer_edge
            if dark_edge is None and inward_luma >= 24.0 and inward_nonbg >= 0.90:
                # Dark page content is credible when its chromaticity is
                # clearly not the background (rejects lit desk patches, bright
                # wood grain and neutral dark clamps on chromatic desks). On
                # neutral gray/black mats, neutral dark photo content is still
                # credible when its luminance clearly differs from the mat.
                in_a = float(np.median(profile[inward, 1])) - 128.0
                in_b = float(np.median(profile[inward, 2])) - 128.0
                chroma_gap = float(np.hypot(in_a - bg_chroma[0], in_b - bg_chroma[1]))
                neutral_bg = float(np.hypot(bg_chroma[0], bg_chroma[1])) < 12.0
                if chroma_gap >= 18.0 or (
                    neutral_bg and abs(inward_luma - float(bg[0])) >= 12.0
                ):
                    dark_edge = snap(idx)
        if outer_edge is None and run_start is not None and last_idx is not None:
            # The scan window may end inside a deep dark region on a page with
            # wide mat margins; extend the shadow-like run beyond the primary
            # scan limit to measure its true depth.
            ext = last_idx
            while True:
                nxt = ext + step
                probe = [nxt + k * step for k in range(4)]
                if any(pos < 0 or pos >= length for pos in probe):
                    break
                if sum(1 for pos in probe if shadow_like[pos]) < 3:
                    break
                ext = nxt
                if abs(ext - run_start) > length // 2:
                    break
            record_outer(run_start, abs(ext - run_start))
        return None, dark_edge, outer_edge

    left: list[tuple[int, int]] = []
    right: list[tuple[int, int]] = []
    top: list[tuple[int, int]] = []
    bottom: list[tuple[int, int]] = []
    dark: dict[str, list[tuple[int, int]]] = {
        "left": [],
        "right": [],
        "top": [],
        "bottom": [],
    }
    outer: dict[str, list[tuple[int, int]]] = {
        "left": [],
        "right": [],
        "top": [],
        "bottom": [],
    }
    min_depth_x = max(10, round(w * 0.08))
    min_depth_y = max(10, round(h * 0.08))
    for y in range(int(h * 0.04), int(h * 0.96), 4):
        row = lab[y]
        xl, dl, ol = scan_line(
            row, row[:strip_x], ex[y], margin_x, int(w * 0.30), 1, min_depth_x
        )
        xr, dr, oright = scan_line(
            row,
            row[w - strip_x :],
            ex[y],
            w - margin_x - 1,
            int(w * 0.70),
            -1,
            min_depth_x,
        )
        if xl is not None:
            left.append((xl, y))
        if xr is not None:
            right.append((xr, y))
        if dl is not None:
            dark["left"].append((dl, y))
        if dr is not None:
            dark["right"].append((dr, y))
        if ol is not None:
            outer["left"].append((ol, y))
        if oright is not None:
            outer["right"].append((oright, y))
    for x in range(int(w * 0.04), int(w * 0.96), 4):
        column = lab[:, x]
        yt, dt, ot = scan_line(
            column, column[:strip_y], ey[:, x], margin_y, int(h * 0.30), 1, min_depth_y
        )
        yb, db, ob = scan_line(
            column,
            column[h - strip_y :],
            ey[:, x],
            h - margin_y - 1,
            int(h * 0.70),
            -1,
            min_depth_y,
        )
        if yt is not None:
            top.append((x, yt))
        if yb is not None:
            bottom.append((x, yb))
        if dt is not None:
            dark["top"].append((x, dt))
        if db is not None:
            dark["bottom"].append((x, db))
        if ot is not None:
            outer["top"].append((x, ot))
        if ob is not None:
            outer["bottom"].append((x, ob))
    result = {
        "left": np.asarray(left, np.float64).reshape(-1, 2),
        "right": np.asarray(right, np.float64).reshape(-1, 2),
        "top": np.asarray(top, np.float64).reshape(-1, 2),
        "bottom": np.asarray(bottom, np.float64).reshape(-1, 2),
    }
    for key, points in dark.items():
        result[f"{key}_dark"] = np.asarray(points, np.float64).reshape(-1, 2)
    for key, points in outer.items():
        result[f"{key}_outer"] = np.asarray(points, np.float64).reshape(-1, 2)
    return result


def _outside_background_fraction(
    small: np.ndarray,
    side: str,
    fit,
    *,
    lab_blur3: np.ndarray | None = None,
) -> float:
    """Share of photo samples just outside a fitted outer edge that look like
    frame background (desk/cradle) rather than continued page content."""
    h, w = small.shape[:2]
    lab = (
        lab_blur3
        if lab_blur3 is not None
        else cv2.GaussianBlur(
            cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32), (3, 3), 0
        )
    )
    strip_x = max(6, int(w * 0.015))
    strip_y = max(6, int(h * 0.018))
    horizontal = side in ("top", "bottom")
    if side == "top":
        bg = np.median(lab[:strip_y, :], axis=0)
    elif side == "bottom":
        bg = np.median(lab[h - strip_y :, :], axis=0)
    elif side == "left":
        bg = np.median(lab[:, :strip_x], axis=1)
    else:
        bg = np.median(lab[:, w - strip_x :], axis=1)
    length = w if horizontal else h
    dim = h if horizontal else w
    hits = 0
    total = 0
    for t in np.linspace(length * 0.04, length * 0.96, 48):
        coord = float(_eval_curve(fit, float(t)))
        for depth_frac in (0.010, 0.024):
            step = depth_frac * dim
            if side == "top":
                x, y = t, coord - step
            elif side == "bottom":
                x, y = t, coord + step
            elif side == "left":
                x, y = coord - step, t
            else:
                x, y = coord + step, t
            total += 1
            if not (0 <= x <= w - 1 and 0 <= y <= h - 1):
                # Beyond the frame border: nothing but background can be there.
                hits += 1
                continue
            xi = int(round(x))
            yi = int(round(y))
            sample = lab[yi, xi]
            b = bg[xi] if horizontal else bg[yi]
            raw = float(np.linalg.norm(sample - b))
            cd = float(np.hypot(sample[1] - b[1], sample[2] - b[2]))
            ratio = float(sample[0] / max(float(b[0]), 6.0))
            if raw <= 14.0 or (cd <= 12.0 and 0.30 <= ratio <= 1.22):
                hits += 1
    return hits / max(total, 1)


def _stabilize_fit(
    fit: tuple[np.ndarray, float, float, float], limit: float
) -> tuple[np.ndarray, float, float, float]:
    """Replace over-bowed quadratic fits by their chord when they exceed sanity."""
    coef, lo, hi, residual = fit
    t = np.linspace(-1.0, 1.0, 25)
    values = np.polyval(coef, t)
    chord = values[0] + (values[-1] - values[0]) * (t + 1.0) * 0.5
    if float(np.max(np.abs(values - chord))) > limit:
        coef = np.array(
            [(values[-1] - values[0]) * 0.5, (values[-1] + values[0]) * 0.5],
            np.float64,
        )
    return (np.asarray(coef, np.float64), lo, hi, residual)


def _ransac_poly_raw(
    t: np.ndarray,
    values: np.ndarray,
    degree: int,
    tolerance: float,
    need: int,
):
    """RANSAC + IRLS polynomial fit on raw edge candidate points."""
    rng = np.random.default_rng(20261214)
    trials = 500 if degree == 2 else 260
    best = None
    for _ in range(trials):
        idx = rng.choice(len(t), size=degree + 1, replace=False)
        if np.ptp(t[idx]) < (0.6 if degree == 2 else 0.5):
            continue
        try:
            coef = np.polyfit(t[idx], values[idx], degree)
        except (ValueError, np.linalg.LinAlgError):
            continue
        if not np.isfinite(coef).all():
            continue
        errors = np.abs(values - np.polyval(coef, t))
        inliers = errors <= tolerance
        count = int(inliers.sum())
        if count < need:
            continue
        rms = float(np.sqrt(np.mean(errors[inliers] ** 2)))
        score = (count, -rms)
        if best is None or score > best[0]:
            best = (score, coef, inliers)
    if best is None:
        return None
    _, coef, inliers = best
    for _ in range(4):
        errors = np.abs(values - np.polyval(coef, t))
        mad = float(np.median(errors[inliers])) if inliers.any() else 0.0
        keep = errors <= max(tolerance, mad * 3.0 + 1.0)
        if int(keep.sum()) < need:
            break
        inliers = keep
        coef = np.polyfit(t[inliers], values[inliers], degree)
    errors = np.abs(values - np.polyval(coef, t))
    fixed = errors <= tolerance
    if int(fixed.sum()) >= need:
        rms = float(np.sqrt(np.mean(errors[fixed] ** 2)))
        return coef, int(fixed.sum()), rms
    rms = float(np.sqrt(np.mean(errors[inliers] ** 2)))
    return coef, int(inliers.sum()), rms


def _fit_candidate_curve(
    parameter: np.ndarray,
    values: np.ndarray,
    curvature_limit: float,
):
    """Robust silhouette curve fit preferring simple shapes.

    Raw candidate points can mix the book-cover edge and the paper edge when
    thick page stacks catch light differently. Binned medians would blend the
    two modes into a wildly curved boundary. RANSAC on raw points selects one
    consistent edge; a quadratic is kept only when it adds inliers and stays
    within a modest curvature budget, otherwise a straight line is used.
    """
    parameter = np.asarray(parameter, np.float64)
    values = np.asarray(values, np.float64)
    if len(parameter) < 12:
        return None
    order = np.argsort(parameter)
    parameter, values = parameter[order], values[order]
    lo, hi = float(parameter[0]), float(parameter[-1])
    span = hi - lo
    if span < 8:
        return None
    mid = (lo + hi) * 0.5
    half = max(1.0, span * 0.5)
    t = (parameter - mid) / half
    tolerance = max(2.5, 0.0045 * span)
    need = max(5, int(len(t) * 0.25))
    linear = _ransac_poly_raw(t, values, 1, tolerance, max(4, need))
    quadratic = _ransac_poly_raw(t, values, 2, tolerance, need)
    chosen = linear
    if quadratic is not None:
        coef_q, count_q, _rms_q = quadratic
        sample = np.linspace(-1.0, 1.0, 25)
        vals = np.polyval(coef_q, sample)
        chord = vals[0] + (vals[-1] - vals[0]) * (sample + 1.0) * 0.5
        deviation = float(np.max(np.abs(vals - chord)))
        if deviation <= curvature_limit and (
            linear is None or count_q >= linear[1] + 2
        ):
            chosen = quadratic
    if chosen is None:
        return None
    coef, _count, rms = chosen
    return (np.asarray(coef, np.float64), lo, hi, rms)


def _fit_four_sides(
    small: np.ndarray,
    mask: np.ndarray | None,
    profiles: dict,
    candidates: dict[str, np.ndarray],
    *,
    lab_blur3: np.ndarray | None = None,
) -> tuple | None:
    """Fit left/right/top/bottom boundary curves from silhouette scan + fallback."""
    sh, sw = small.shape[:2]
    _lab_blur3 = lab_blur3

    def outside_bg(side: str, fit) -> float:
        nonlocal _lab_blur3
        if _lab_blur3 is None:
            _lab_blur3 = cv2.GaussianBlur(
                cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32), (3, 3), 0
            )
        return _outside_background_fraction(small, side, fit, lab_blur3=_lab_blur3)

    def fit_points(points: np.ndarray, horizontal: bool, curvature_limit: float):
        if points is None or len(points) < 12:
            return None
        if horizontal:
            return _fit_candidate_curve(points[:, 0], points[:, 1], curvature_limit)
        return _fit_candidate_curve(points[:, 1], points[:, 0], curvature_limit)

    sides = ("left", "right", "top", "bottom")

    def perpendicular_filter(points: np.ndarray, side: str, fits: list):
        # Restrict candidate points to the span between the perpendicular edges
        # so unrelated dark objects beside the book cannot pull a fit sideways.
        if points is None or len(points) == 0:
            return points
        horizontal = side in ("top", "bottom")
        if horizontal:
            lf, rf = fits[0], fits[1]
            if lf is not None and rf is not None:
                mid_y = sh * 0.5
                lx = float(_eval_curve(lf, mid_y))
                rx = float(_eval_curve(rf, mid_y))
                if rx - lx > sw * 0.30:
                    keep = (points[:, 0] > lx - sw * 0.02) & (
                        points[:, 0] < rx + sw * 0.02
                    )
                    return points[keep]
        else:
            tf, bf = fits[2], fits[3]
            if tf is not None and bf is not None:
                mid_x = sw * 0.5
                ty = float(_eval_curve(tf, mid_x))
                by = float(_eval_curve(bf, mid_x))
                if by - ty > sh * 0.30:
                    keep = (points[:, 1] > ty - sh * 0.02) & (
                        points[:, 1] < by + sh * 0.02
                    )
                    return points[keep]
        return points

    def outer_spills_beyond_page(points: np.ndarray, side: str, fits: list) -> bool:
        # A cast shadow lying behind the book usually continues past the page's
        # left/right (or top/bottom) extents; dark full-bleed page content ends
        # at the page edges. Reject outer-shadow candidates that continue
        # materially beyond the perpendicular primary edges.
        if points is None or len(points) == 0:
            return False
        horizontal = side in ("top", "bottom")
        if horizontal:
            lf, rf = fits[0], fits[1]
            if lf is None or rf is None:
                return False
            mid_y = sh * 0.5
            lx = float(_eval_curve(lf, mid_y))
            rx = float(_eval_curve(rf, mid_y))
            if rx - lx <= sw * 0.30:
                return False
            tol = max(3.0, sw * 0.006)
            outside = (points[:, 0] < lx - tol) | (points[:, 0] > rx + tol)
        else:
            tf, bf = fits[2], fits[3]
            if tf is None or bf is None:
                return False
            mid_x = sw * 0.5
            ty = float(_eval_curve(tf, mid_x))
            by = float(_eval_curve(bf, mid_x))
            if by - ty <= sh * 0.30:
                return False
            tol = max(3.0, sh * 0.006)
            outside = (points[:, 1] < ty - tol) | (points[:, 1] > by + tol)
        return float(outside.mean()) > 0.01

    def candidate_covers_side(points: np.ndarray, side: str, fits: list) -> bool:
        # A sparse cluster of transition points on a small part of one side
        # (e.g. a dark patch or shadow near one corner) cannot define the whole
        # side; require at least ~45% of the page span.
        if points is None or len(points) == 0:
            return False
        horizontal = side in ("top", "bottom")
        coord = points[:, 0] if horizontal else points[:, 1]
        pts_span = float(coord.max() - coord.min())
        if horizontal:
            lf, rf = fits[0], fits[1]
            if lf is not None and rf is not None:
                mid_y = sh * 0.5
                page_span = float(_eval_curve(rf, mid_y) - _eval_curve(lf, mid_y))
            else:
                page_span = float(sw)
        else:
            tf, bf = fits[2], fits[3]
            if tf is not None and bf is not None:
                mid_x = sw * 0.5
                page_span = float(_eval_curve(bf, mid_x) - _eval_curve(tf, mid_x))
            else:
                page_span = float(sh)
        return page_span > 0 and pts_span >= 0.45 * page_span

    def reliable_candidate_fit(
        side: str, fits: list, keys: tuple[str, ...], curve_limit: float, dim: int
    ):
        horizontal = side in ("top", "bottom")
        best = None
        for key in keys:
            pts = candidates.get(key)
            if key.endswith("_outer") and outer_spills_beyond_page(pts, side, fits):
                continue
            pts = perpendicular_filter(pts, side, fits)
            if not candidate_covers_side(pts, side, fits):
                continue
            fit = fit_points(pts, horizontal, curve_limit)
            if fit is None:
                continue
            fit = _stabilize_fit(fit, sh * 0.04 if horizontal else sw * 0.015)
            if fit[3] > dim * 0.035:
                continue
            if outside_bg(side, fit) < 0.60:
                continue
            if best is None or fit[3] < best[3]:
                best = fit
        return best

    def side_geometry(side: str) -> tuple[bool, int, float]:
        horizontal = side in ("top", "bottom")
        dim = sh if horizontal else sw
        curve_limit = sh * 0.035 if horizontal else sw * 0.012
        return horizontal, dim, curve_limit

    left_fit = fit_points(candidates.get("left"), False, sw * 0.012)
    right_fit = fit_points(candidates.get("right"), False, sw * 0.012)
    if left_fit is not None and right_fit is not None:
        mid_y = sh * 0.5
        lx = float(_eval_curve(left_fit, mid_y))
        rx = float(_eval_curve(right_fit, mid_y))
        span = rx - lx
        if span > sw * 0.30:
            for key in ("top", "bottom"):
                pts = candidates.get(key)
                if pts is not None and len(pts):
                    keep = (pts[:, 0] > lx + span * 0.03) & (
                        pts[:, 0] < rx - span * 0.03
                    )
                    candidates[key] = pts[keep]
    top_fit = fit_points(candidates.get("top"), True, sh * 0.035)
    bottom_fit = fit_points(candidates.get("bottom"), True, sh * 0.035)
    fits = [left_fit, right_fit, top_fit, bottom_fit]

    # When the primary bright-content scan found no edge on a side (for
    # example a dark full-bleed region, or a deep dark band on a light mat
    # where the profile mask is full-frame), prefer a well-supported dark or
    # sustained-shadow-run transition fit over the mask profile fallback.
    for index, side in enumerate(sides):
        if fits[index] is not None:
            continue
        horizontal, dim, curve_limit = side_geometry(side)
        fit = reliable_candidate_fit(
            side, fits, (f"{side}_outer", f"{side}_dark"), curve_limit, dim
        )
        if fit is not None:
            fits[index] = fit

    if profiles and any(fit is None for fit in fits):
        cols, rows = profiles["cols"], profiles["rows"]
        trim_x = max(1, int(profiles["w"] * 0.01))
        trim_y = max(1, int(profiles["h"] * 0.01))
        cols_t = cols[(cols >= trim_x) & (cols <= profiles["w"] - 1 - trim_x)]
        rows_t = rows[(rows >= trim_y) & (rows <= profiles["h"] - 1 - trim_y)]
        if len(cols_t) >= 12 and len(rows_t) >= 12:
            xs = cols_t.astype(np.float64) + profiles["x"]
            ys = rows_t.astype(np.float64) + profiles["y"]
            if fits[0] is None:
                fits[0] = _fit_curve(ys, profiles["left"][rows_t], degree=2)
            if fits[1] is None:
                fits[1] = _fit_curve(ys, profiles["right"][rows_t], degree=2)
            if fits[2] is None:
                fits[2] = _fit_curve(xs, profiles["top"][cols_t], degree=2)
            if fits[3] is None:
                fits[3] = _fit_curve(xs, profiles["bottom"][cols_t], degree=2)

    # A fitted outer edge must separate page content from background. When the
    # primary edge leaves clearly non-background content outside it (for example
    # a dark full-bleed photo page whose real desk->page edge was skipped by the
    # bright-content scan gate), refit that side from its dark-transition
    # candidates and keep the replacement only if it cleanly separates page
    # from background. This leaves every already-consistent fit untouched.
    for index, side in enumerate(sides):
        horizontal, dim, curve_limit = side_geometry(side)
        current = fits[index]
        if (
            current is not None
            and outside_bg(side, current) >= 0.25
        ):
            continue
        pts = perpendicular_filter(candidates.get(f"{side}_dark"), side, fits)
        dark_fit = fit_points(pts, horizontal, curve_limit)
        if dark_fit is None:
            continue
        dark_fit = _stabilize_fit(dark_fit, sh * 0.04 if horizontal else sw * 0.015)
        if dark_fit[3] > dim * 0.035:
            continue
        if current is not None:
            mid = 0.5 * (current[1] + current[2])
            if (
                abs(
                    float(_eval_curve(dark_fit, mid)) - float(_eval_curve(current, mid))
                )
                < dim * 0.02
            ):
                continue
        if outside_bg(side, dark_fit) < 0.60:
            continue
        fits[index] = dark_fit

    # Neutral mats: a deep dark region behind a bright-content edge may be dark
    # page content (full-bleed photo or sidebar) rather than cast shadow. The
    # scan only emits outer-shadow candidates when the mat->dark transition is
    # followed by a sustained shadow-like run (>= 8% of the frame dimension), so
    # thin/soft cast shadows never qualify. Replace the side only when the outer
    # fit is supported, cleanly outside the current edge, and separates the
    # page from the frame background.
    for index, side in enumerate(sides):
        horizontal, dim, curve_limit = side_geometry(side)
        current = fits[index]
        raw_outer = candidates.get(f"{side}_outer")
        if outer_spills_beyond_page(raw_outer, side, fits):
            continue
        pts = perpendicular_filter(raw_outer, side, fits)
        if not candidate_covers_side(pts, side, fits):
            continue
        outer_fit = fit_points(pts, horizontal, curve_limit)
        if outer_fit is None:
            continue
        outer_fit = _stabilize_fit(outer_fit, sh * 0.04 if horizontal else sw * 0.015)
        if outer_fit[3] > dim * 0.035:
            continue
        if current is not None:
            mid = 0.5 * (current[1] + current[2])
            cur_val = float(_eval_curve(current, mid))
            out_val = float(_eval_curve(outer_fit, mid))
            outward = (
                out_val - cur_val if side in ("bottom", "right") else cur_val - out_val
            )
            if outward < dim * 0.02:
                continue
        if outside_bg(side, outer_fit) < 0.60:
            continue
        fits[index] = outer_fit
    left_fit, right_fit, top_fit, bottom_fit = fits
    if any(fit is None for fit in (left_fit, right_fit, top_fit, bottom_fit)):
        return None
    return (
        _stabilize_fit(left_fit, sw * 0.015),
        _stabilize_fit(right_fit, sw * 0.015),
        _stabilize_fit(top_fit, sh * 0.04),
        _stabilize_fit(bottom_fit, sh * 0.04),
    )


def _fit_gutter_line(
    small: np.ndarray,
    prior: float,
    left_fit,
    right_fit,
    y_top: float,
    y_bottom: float,
    *,
    lab: np.ndarray | None = None,
):
    """Find the full-height binding crease as a smooth line-integral optimum.

    A narrow dark-valley response is evaluated along candidate lines spanning
    the page height. Requiring a high lower percentile plus header/footer
    support favours the continuous physical crease over dark photos, colour
    boxes or text columns that only cover part of the page height.
    """
    h, w = small.shape[:2]
    if lab is None:
        lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    lightness = cv2.GaussianBlur(lab[..., 0], (0, 0), sigmaX=1.0, sigmaY=1.5)
    valley = np.zeros_like(lightness)
    for delta in (4, 8, 14):
        shifted = 0.5 * (
            np.roll(lightness, delta, axis=1) + np.roll(lightness, -delta, axis=1)
        )
        valley = np.maximum(valley, shifted - lightness)
    valley[:, :20] = 0.0
    valley[:, -20:] = 0.0
    response = np.clip(valley, 0.0, 35.0)

    height = y_bottom - y_top
    if height < h * 0.30:
        return None
    ys = np.arange(
        int(round(y_top + height * 0.04)),
        int(round(y_bottom - height * 0.04)) + 1,
        2,
    )
    if len(ys) < 40:
        return None
    y_mid = (y_top + y_bottom) * 0.5
    left_at = _eval_curve(left_fit, ys)
    right_at = _eval_curve(right_fit, ys)
    book_width = float(np.median(right_at - left_at))
    if book_width < w * 0.35:
        return None
    lo = np.maximum(left_at + 0.25 * book_width, 0.0)
    hi = np.minimum(right_at - 0.25 * book_width, w - 1.0)
    valid_rows = (hi - lo) > 20.0
    if int(valid_rows.sum()) < len(ys) * 0.6:
        return None
    ys = ys[valid_rows]
    response_at_rows = response[ys]
    lo = lo[valid_rows]
    hi = hi[valid_rows]
    margin_n = max(4, int(len(ys) * 0.10))
    margin_mask = np.zeros(len(ys), dtype=bool)
    margin_mask[:margin_n] = True
    margin_mask[-margin_n:] = True

    slopes = np.linspace(-0.08, 0.08, 33)
    columns = np.arange(len(ys))[None, :]

    def search(radius: float):
        mids = np.arange(
            max(0.0, prior - radius), min(w - 1.0, prior + radius) + 1.0, 1.0
        )
        if len(mids) < 2:
            return None
        best_score = -1e9
        best = None
        for slope in slopes:
            xmat = np.rint(mids[:, None] + slope * (ys[None, :] - y_mid)).astype(
                np.int32
            )
            inside = (xmat >= lo[None, :]) & (xmat <= hi[None, :])
            values = response_at_rows[columns, np.clip(xmat, 0, w - 1)] * inside
            p20 = np.percentile(values, 20, axis=1)
            mean = values.mean(axis=1)
            band = values[:, margin_mask].mean(axis=1) if margin_mask.any() else mean
            score = p20 * 2.0 + mean * 0.8 + band * 1.0
            idx = int(np.argmax(score))
            if float(score[idx]) > best_score:
                best_score = float(score[idx])
                best = (
                    float(slope),
                    float(mids[idx]),
                    float(p20[idx]),
                    float(mean[idx]),
                    float(band[idx]),
                )
        return (best_score, best) if best is not None else None

    global_result = search(max(24.0, book_width * 0.09))
    if global_result is None:
        return None
    # A dark edge of a spiral pad, sticky note or content block lying on one
    # page can produce a stronger valley than the true binding crease. Prefer
    # the best crease near the silhouette midpoint when it has substantial
    # evidence (>=45% of the global optimum); otherwise keep a genuinely
    # off-centre binding (e.g. thick page stacks near the end of a book).
    near_result = search(max(8.0, book_width * 0.015))
    chosen = global_result
    if near_result is not None and near_result[0] >= global_result[0] * 0.45:
        chosen = near_result
    best_score, best = chosen
    slope, x_mid, p20, mean, band = best
    if p20 < 4.5:
        try:
            gray_f = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            bx0 = max(0, int(round(float(left_at.min()))))
            bx1 = min(w, int(round(float(right_at.max()))) + 1)
            by0 = max(0, int(round(y_top)))
            by1 = min(h, int(round(y_bottom)) + 1)
            if bx1 - bx0 > 60 and by1 - by0 > 60:
                det = _spine_detect(
                    gray_f, (bx0, by0, bx1 - bx0, by1 - by0), color_bgr=small
                )
                f_best = det.get("best")
                if f_best is not None and f_best.get("cue") == "ink_gap":
                    lo_y, hi_y = float(y_top), float(y_bottom)
                    half = max(1.0, (hi_y - lo_y) * 0.5)
                    f_slope = float(f_best["slope"])
                    f_x = float(f_best["x"])
                    fit = (np.array([f_slope * half, f_x], np.float64), lo_y, hi_y, 0.0)
                    return fit, max(best_score, float(f_best["score"]))
        except Exception:
            pass
    if not ((p20 >= 1.5 and mean >= 2.5) or (mean >= 3.0 and band >= 6.0)):
        return None
    lo_y, hi_y = float(y_top), float(y_bottom)
    half = max(1.0, (hi_y - lo_y) * 0.5)
    fit = (np.array([slope * half, x_mid], np.float64), lo_y, hi_y, 0.0)
    return fit, best_score


def _detect_spread_boundaries_legacy(
    image: np.ndarray, *, cache: _FrameCache | None = None
) -> list[BoundaryCurves] | None:
    """Detect curved [left, right] page boundaries of an open spread."""
    if cache is None:
        cache = _FrameCache(image, 1200)
    small, scale = cache.small, cache.scale
    mask = cache.page_mask(min_area_ratio=0.06)
    if mask is None:
        return None
    profiles = _profiles(mask)
    if not profiles:
        return None
    ex, ey = _edge_maps(small)
    profiles = _refine_profiles_outward(small, profiles, ex, ey)
    sh, sw = small.shape[:2]
    # Reject single centered covers (the spread path should not split them).
    if (
        profiles["w"] / max(1, profiles["h"]) < 0.95
        and profiles["x"] > sw * 0.05
        and profiles["x"] + profiles["w"] < sw * 0.95
    ):
        return None
    cols, rows = profiles["cols"], profiles["rows"]
    trim_x = max(1, int(profiles["w"] * 0.01))
    trim_y = max(1, int(profiles["h"] * 0.01))
    cols = cols[(cols >= trim_x) & (cols <= profiles["w"] - 1 - trim_x)]
    rows = rows[(rows >= trim_y) & (rows <= profiles["h"] - 1 - trim_y)]
    if len(cols) < 40 or len(rows) < 40:
        return None
    xs = cols.astype(np.float64) + profiles["x"]
    ys = rows.astype(np.float64) + profiles["y"]
    top_fit = _fit_curve(xs, profiles["top"][cols], degree=2)
    bottom_fit = _fit_curve(xs, profiles["bottom"][cols], degree=2)
    left_fit = _fit_curve(ys, profiles["left"][rows], degree=2)
    right_fit = _fit_curve(ys, profiles["right"][rows], degree=2)
    if any(fit is None for fit in (top_fit, bottom_fit, left_fit, right_fit)):
        return None
    for fit, tolerance in (
        (top_fit, profiles["h"] * 0.04),
        (bottom_fit, profiles["h"] * 0.04),
        (left_fit, profiles["w"] * 0.04),
        (right_fit, profiles["w"] * 0.04),
    ):
        if fit[3] > tolerance:
            return None

    # Midpoint of outer edges is a stable prior for books imaged roughly centred.
    mid_rows = rows[(rows >= profiles["h"] * 0.20) & (rows <= profiles["h"] * 0.80)]
    if len(mid_rows) < 10:
        return None
    mid_y = float(np.median(mid_rows)) + profiles["y"]
    centre_prior = float(
        0.5 * (_eval_curve(left_fit, mid_y) + _eval_curve(right_fit, mid_y))
    )
    spine_fit = None
    edge_fold = _edge_fold_fit(profiles, centre_prior)
    if edge_fold is not None:
        candidate, _peak = edge_fold
        spine_fit = candidate
    if spine_fit is None:
        spine = _spine_sample_curve(
            small,
            mask,
            profiles,
            left_fit,
            right_fit,
            top_fit,
            bottom_fit,
            centre_prior,
        )
        if spine is not None:
            spine_fit = spine[0]
    if spine_fit is None:
        # A straight constant fold at the mid-width is represented as a
        # constant polynomial.
        y_lo = float(_eval_curve(top_fit, centre_prior))
        y_hi = float(_eval_curve(bottom_fit, centre_prior))
        spine_fit = (np.array([centre_prior], np.float64), y_lo, y_hi, 0.0)

    # Sample spine over the full page height (linear extrapolation is fine for
    # the small overshoot to the corners).
    y_top_prior = float(_eval_curve(top_fit, centre_prior))
    y_bottom_prior = float(_eval_curve(bottom_fit, centre_prior))
    gutter_y = np.linspace(y_top_prior, y_bottom_prior, 45)
    gutter_x = _eval_curve(spine_fit, gutter_y)
    # Clamp the crease inside the outer edge curves; avoids crossing at corners.
    left_at_y = _eval_curve(left_fit, gutter_y)
    right_at_y = _eval_curve(right_fit, gutter_y)
    gutter_x = np.clip(
        gutter_x, left_at_y + profiles["w"] * 0.30, right_at_y - profiles["w"] * 0.30
    )
    # Represent the gutter curve through the same normalized evaluator form.
    y_lo, y_hi = float(gutter_y[0]), float(gutter_y[-1])
    mid, half = (y_lo + y_hi) * 0.5, max(1.0, (y_hi - y_lo) * 0.5)
    tn = (gutter_y - mid) / half
    gutter_fit = (np.polyfit(tn, gutter_x, 2), y_lo, y_hi, 0.0)

    left_page = _build_boundary(
        profiles,
        top_fit,
        bottom_fit,
        left_fit,
        gutter_fit,
        float(
            _eval_curve(left_fit, y_top_prior)
            + (
                _eval_curve(gutter_fit, y_top_prior)
                - _eval_curve(left_fit, y_top_prior)
            )
            * 0.5
        ),
        float(
            _eval_curve(left_fit, y_bottom_prior)
            + (
                _eval_curve(gutter_fit, y_bottom_prior)
                - _eval_curve(left_fit, y_bottom_prior)
            )
            * 0.5
        ),
        small.shape,
    )
    right_page = _build_boundary(
        profiles,
        top_fit,
        bottom_fit,
        gutter_fit,
        right_fit,
        float(
            _eval_curve(gutter_fit, y_top_prior)
            + (
                _eval_curve(right_fit, y_top_prior)
                - _eval_curve(gutter_fit, y_top_prior)
            )
            * 0.5
        ),
        float(
            _eval_curve(gutter_fit, y_bottom_prior)
            + (
                _eval_curve(right_fit, y_bottom_prior)
                - _eval_curve(gutter_fit, y_bottom_prior)
            )
            * 0.5
        ),
        small.shape,
    )
    if left_page is None or right_page is None:
        return None
    # Validate page-shape sanity and reject wildly asymmetric splits.
    left_q, right_q = left_page.quad, right_page.quad
    if not all(
        q[:, 0].min() >= -sw * 0.04
        and q[:, 0].max() <= sw * 1.04
        and q[:, 1].min() >= -sh * 0.04
        and q[:, 1].max() <= sh * 1.04
        for q in (left_q, right_q)
    ):
        return None
    lw = (
        float(
            np.linalg.norm(left_q[1] - left_q[0])
            + np.linalg.norm(left_q[2] - left_q[3])
        )
        * 0.5
    )
    rw = (
        float(
            np.linalg.norm(right_q[1] - right_q[0])
            + np.linalg.norm(right_q[2] - right_q[3])
        )
        * 0.5
    )
    lh = (
        float(
            np.linalg.norm(left_q[3] - left_q[0])
            + np.linalg.norm(left_q[2] - left_q[1])
        )
        * 0.5
    )
    rh = (
        float(
            np.linalg.norm(right_q[3] - right_q[0])
            + np.linalg.norm(right_q[2] - right_q[1])
        )
        * 0.5
    )
    if min(lw, rw) < sw * 0.22 or min(lh, rh) < sh * 0.35:
        return None
    if min(lw, rw) / max(lw, rw) < 0.72 or min(lh, rh) / max(lh, rh) < 0.80:
        return None
    if not (0.65 <= lh / max(lw, 1.0) <= 2.35 and 0.65 <= rh / max(rw, 1.0) <= 2.35):
        return None
    # The two inner corners should stay close horizontally (sanity check).
    if (
        abs(float(left_q[1, 0] - right_q[0, 0])) > sw * 0.05
        or abs(float(left_q[2, 0] - right_q[3, 0])) > sw * 0.05
    ):
        return None
    # Convert from 1200px analysis coordinates back to source coordinates.
    inv = 1.0 / scale
    return [left_page.scaled(inv), right_page.scaled(inv)]


def _detect_spread_boundaries_scan(
    image: np.ndarray, *, cache: _FrameCache | None = None
) -> list[BoundaryCurves] | None:
    """Detect curved [left, right] page boundaries of an open spread."""
    if cache is None:
        cache = _FrameCache(image, 1200)
    small, scale = cache.small, cache.scale
    sh, sw = small.shape[:2]
    mask = cache.page_mask(min_area_ratio=0.06)
    profiles = _profiles(mask) if mask is not None else {}
    candidates = _scan_silhouette_candidates(small, lab_blur3=cache.lab_blur3)
    fits = _fit_four_sides(
        small, mask, profiles, candidates, lab_blur3=cache.lab_blur3
    )
    if fits is None:
        return None
    left_fit, right_fit, top_fit, bottom_fit = fits
    for fit, tolerance, label in (
        (top_fit, sh * 0.05, "top"),
        (bottom_fit, sh * 0.05, "bottom"),
        (left_fit, sw * 0.05, "left"),
        (right_fit, sw * 0.05, "right"),
    ):
        if fit[3] > tolerance:
            return None
        del label

    mid_y = sh * 0.5
    book_left = float(_eval_curve(left_fit, mid_y))
    book_right = float(_eval_curve(right_fit, mid_y))
    book_width = book_right - book_left
    if book_width < sw * 0.35:
        return None
    # Reject single centered covers (the spread path should not split them).
    if (
        book_width / max(1.0, sh) < 0.95
        and book_left > sw * 0.05
        and book_right < sw * 0.95
    ):
        return None
    centre_prior = 0.5 * (book_left + book_right)
    y_top_prior = float(_eval_curve(top_fit, centre_prior))
    y_bottom_prior = float(_eval_curve(bottom_fit, centre_prior))
    if y_bottom_prior - y_top_prior < sh * 0.35:
        return None

    spine_fit = None
    gutter = _fit_gutter_line(
        small,
        centre_prior,
        left_fit,
        right_fit,
        y_top_prior,
        y_bottom_prior,
        lab=cache.lab,
    )
    if gutter is not None:
        spine_fit = gutter[0]
    if spine_fit is None and profiles:
        edge_fold = _edge_fold_fit(profiles, centre_prior)
        if edge_fold is not None:
            spine_fit = edge_fold[0]
        else:
            spine = _spine_sample_curve(
                small,
                mask,
                profiles,
                left_fit,
                right_fit,
                top_fit,
                bottom_fit,
                centre_prior,
            )
            if spine is not None:
                spine_fit = spine[0]
    if spine_fit is None:
        spine_fit = (
            np.array([centre_prior], np.float64),
            y_top_prior,
            y_bottom_prior,
            0.0,
        )

    # Sample spine over the page height, then clamp inside the outer curves.
    gutter_y = np.linspace(y_top_prior, y_bottom_prior, 45)
    gutter_x = _eval_curve(spine_fit, gutter_y)
    left_at_y = _eval_curve(left_fit, gutter_y)
    right_at_y = _eval_curve(right_fit, gutter_y)
    gutter_x = np.clip(
        gutter_x,
        left_at_y + book_width * 0.25,
        right_at_y - book_width * 0.25,
    )
    y_lo, y_hi = float(gutter_y[0]), float(gutter_y[-1])
    mid, half = (y_lo + y_hi) * 0.5, max(1.0, (y_hi - y_lo) * 0.5)
    tn = (gutter_y - mid) / half
    gutter_fit = (np.polyfit(tn, gutter_x, 2), y_lo, y_hi, 0.0)

    layout = profiles if profiles else {"w": sw, "h": sh}
    left_hint_top = float(
        _eval_curve(left_fit, y_top_prior)
        + (_eval_curve(gutter_fit, y_top_prior) - _eval_curve(left_fit, y_top_prior))
        * 0.5
    )
    left_hint_bottom = float(
        _eval_curve(left_fit, y_bottom_prior)
        + (
            _eval_curve(gutter_fit, y_bottom_prior)
            - _eval_curve(left_fit, y_bottom_prior)
        )
        * 0.5
    )
    right_hint_top = float(
        _eval_curve(gutter_fit, y_top_prior)
        + (_eval_curve(right_fit, y_top_prior) - _eval_curve(gutter_fit, y_top_prior))
        * 0.5
    )
    right_hint_bottom = float(
        _eval_curve(gutter_fit, y_bottom_prior)
        + (
            _eval_curve(right_fit, y_bottom_prior)
            - _eval_curve(gutter_fit, y_bottom_prior)
        )
        * 0.5
    )
    left_page = _build_boundary(
        layout,
        top_fit,
        bottom_fit,
        left_fit,
        gutter_fit,
        left_hint_top,
        left_hint_bottom,
        small.shape,
    )
    right_page = _build_boundary(
        layout,
        top_fit,
        bottom_fit,
        gutter_fit,
        right_fit,
        right_hint_top,
        right_hint_bottom,
        small.shape,
    )
    if left_page is None or right_page is None:
        return None
    # Validate page-shape sanity and reject wildly asymmetric splits.
    left_q, right_q = left_page.quad, right_page.quad
    if not all(
        q[:, 0].min() >= -sw * 0.04
        and q[:, 0].max() <= sw * 1.04
        and q[:, 1].min() >= -sh * 0.04
        and q[:, 1].max() <= sh * 1.04
        for q in (left_q, right_q)
    ):
        return None
    lw = (
        float(
            np.linalg.norm(left_q[1] - left_q[0])
            + np.linalg.norm(left_q[2] - left_q[3])
        )
        * 0.5
    )
    rw = (
        float(
            np.linalg.norm(right_q[1] - right_q[0])
            + np.linalg.norm(right_q[2] - right_q[3])
        )
        * 0.5
    )
    lh = (
        float(
            np.linalg.norm(left_q[3] - left_q[0])
            + np.linalg.norm(left_q[2] - left_q[1])
        )
        * 0.5
    )
    rh = (
        float(
            np.linalg.norm(right_q[3] - right_q[0])
            + np.linalg.norm(right_q[2] - right_q[1])
        )
        * 0.5
    )
    if min(lw, rw) < sw * 0.22 or min(lh, rh) < sh * 0.35:
        return None
    if min(lw, rw) / max(lw, rw) < 0.72 or min(lh, rh) / max(lh, rh) < 0.80:
        return None
    if not (0.65 <= lh / max(lw, 1.0) <= 2.35 and 0.65 <= rh / max(rw, 1.0) <= 2.35):
        return None
    if (
        abs(float(left_q[1, 0] - right_q[0, 0])) > sw * 0.05
        or abs(float(left_q[2, 0] - right_q[3, 0])) > sw * 0.05
    ):
        return None
    inv = 1.0 / scale
    return [left_page.scaled(inv), right_page.scaled(inv)]


def _spread_geometry_sane(boundaries: list[BoundaryCurves]) -> bool:
    """Reject scan results whose page shapes are geometrically inconsistent."""
    if len(boundaries) != 2:
        return False
    left_q, right_q = boundaries[0].quad, boundaries[1].quad
    if not (np.isfinite(left_q).all() and np.isfinite(right_q).all()):
        return False
    lh = 0.5 * (
        np.linalg.norm(left_q[2] - left_q[1]) + np.linalg.norm(left_q[3] - left_q[0])
    )
    rh = 0.5 * (
        np.linalg.norm(right_q[2] - right_q[1])
        + np.linalg.norm(right_q[3] - right_q[0])
    )
    if min(lh, rh) / max(lh, rh, 1.0) < 0.90:
        return False
    l_left = np.linalg.norm(left_q[3] - left_q[0])
    l_right = np.linalg.norm(left_q[2] - left_q[1])
    r_left = np.linalg.norm(right_q[3] - right_q[0])
    r_right = np.linalg.norm(right_q[2] - right_q[1])
    if min(l_left, l_right) / max(l_left, l_right, 1.0) < 0.88:
        return False
    if min(r_left, r_right) / max(r_left, r_right, 1.0) < 0.88:
        return False
    lw = 0.5 * (
        np.linalg.norm(left_q[1] - left_q[0]) + np.linalg.norm(left_q[2] - left_q[3])
    )
    rw = 0.5 * (
        np.linalg.norm(right_q[1] - right_q[0])
        + np.linalg.norm(right_q[2] - right_q[3])
    )
    if min(lw, rw) / max(lw, rw, 1.0) < 0.70:
        return False

    def horizontal_slope(a: np.ndarray, b: np.ndarray) -> float:
        dx = float(b[0] - a[0])
        if abs(dx) < 1e-6:
            return 99.0
        return float(b[1] - a[1]) / dx

    top_left = horizontal_slope(left_q[0], left_q[1])
    bottom_left = horizontal_slope(left_q[3], left_q[2])
    top_right = horizontal_slope(right_q[0], right_q[1])
    bottom_right = horizontal_slope(right_q[3], right_q[2])
    if (
        max(
            abs(top_left - bottom_left),
            abs(top_right - bottom_right),
        )
        > 0.12
    ):
        return False
    return True


def detect_spread_boundaries(image: np.ndarray) -> list[BoundaryCurves] | None:
    """Detect spread boundaries, falling back to the mask-based fit when needed."""
    cache = _FrameCache(image, 1200)
    boundaries = _detect_spread_boundaries_scan(image, cache=cache)
    if boundaries is not None and not _spread_geometry_sane(boundaries):
        boundaries = None
    if boundaries is not None:
        return boundaries
    return _detect_spread_boundaries_legacy(image, cache=cache)


def detect_single_boundary(image: np.ndarray) -> BoundaryCurves | None:
    """Detect a single page's curved boundary; returns None when unsure."""
    cache = _FrameCache(image, 1200)
    small, scale = cache.small, cache.scale
    sh, sw = small.shape[:2]
    mask = cache.page_mask(min_area_ratio=0.15)
    profiles = _profiles(mask) if mask is not None else {}
    candidates = _scan_silhouette_candidates(small, lab_blur3=cache.lab_blur3)
    fits = _fit_four_sides(
        small, mask, profiles, candidates, lab_blur3=cache.lab_blur3
    )
    if fits is None:
        return None
    left_fit, right_fit, top_fit, bottom_fit = fits
    for fit, tolerance in (
        (top_fit, sh * 0.05),
        (bottom_fit, sh * 0.05),
        (left_fit, sw * 0.05),
        (right_fit, sw * 0.05),
    ):
        if fit[3] > tolerance:
            return None
    mid_y = sh * 0.5
    left_mid = float(_eval_curve(left_fit, mid_y))
    right_mid = float(_eval_curve(right_fit, mid_y))
    mid_x = 0.5 * (left_mid + right_mid)
    top_mid = float(_eval_curve(top_fit, mid_x))
    bottom_mid = float(_eval_curve(bottom_fit, mid_x))
    width_mid = right_mid - left_mid
    height_mid = bottom_mid - top_mid
    if width_mid < sw * 0.15 or height_mid < sh * 0.25:
        return None
    # Reject a full-width open spread; the single-page path expects one page.
    if width_mid > sw * 0.92 and height_mid < width_mid * 0.95:
        return None
    y_mid = float(_eval_curve(top_fit, mid_x) + _eval_curve(bottom_fit, mid_x)) * 0.5
    x_mid = float(_eval_curve(left_fit, y_mid) + _eval_curve(right_fit, y_mid)) * 0.5
    layout = profiles if profiles else {"w": sw, "h": sh}
    boundary = _build_boundary(
        layout, top_fit, bottom_fit, left_fit, right_fit, x_mid, x_mid, small.shape
    )
    if boundary is None:
        return None
    quad = boundary.quad
    if not (
        np.isfinite(quad).all()
        and quad[:, 0].min() >= -sw * 0.08
        and quad[:, 0].max() <= sw * 1.08
        and quad[:, 1].min() >= -sh * 0.08
        and quad[:, 1].max() <= sh * 1.08
    ):
        return None
    w_top = float(np.linalg.norm(quad[1] - quad[0]))
    w_bot = float(np.linalg.norm(quad[2] - quad[3]))
    h_left = float(np.linalg.norm(quad[3] - quad[0]))
    h_right = float(np.linalg.norm(quad[2] - quad[1]))
    if min(w_top, w_bot) < sw * 0.20 or min(h_left, h_right) < sh * 0.30:
        return None
    if (
        min(w_top, w_bot) / max(w_top, w_bot, 1.0) < 0.72
        or min(h_left, h_right) / max(h_left, h_right, 1.0) < 0.72
    ):
        return None
    aspect = max(h_left, h_right) / max((w_top + w_bot) * 0.5, 1.0)
    if not 0.55 <= aspect <= 2.6:
        return None
    if cv2.contourArea(quad.reshape(-1, 1, 2)) < sh * sw * 0.12:
        return None
    if not cv2.isContourConvex(quad.astype(np.float32)):
        return None
    inv = 1.0 / scale
    return boundary.scaled(inv)


def _resample_x_curve(curve: np.ndarray, u: np.ndarray) -> np.ndarray:
    """Given curve points (source), sample y at normalized parameter along x ordering."""
    x = curve[:, 0].astype(np.float64)
    y = curve[:, 1].astype(np.float64)
    order = np.argsort(x)
    x, y = x[order], y[order]
    target = x[0] + (x[-1] - x[0]) * u
    return np.interp(target, x, y)


def _resample_y_curve(curve: np.ndarray, v: np.ndarray) -> np.ndarray:
    x = curve[:, 0].astype(np.float64)
    y = curve[:, 1].astype(np.float64)
    order = np.argsort(y)
    x, y = x[order], y[order]
    target = y[0] + (y[-1] - y[0]) * v
    return np.interp(target, y, x)


def warp_boundary_image(
    image: np.ndarray, boundary: BoundaryCurves, aspect: float | None = None
) -> np.ndarray:
    """Rectify a page following its curved boundary (projective + Coons mesh)."""
    quad = boundary.quad.astype(np.float32)
    top_chord = float(np.linalg.norm(quad[1] - quad[0]))
    bottom_chord = float(np.linalg.norm(quad[2] - quad[3]))
    left_chord = float(np.linalg.norm(quad[3] - quad[0]))
    right_chord = float(np.linalg.norm(quad[2] - quad[1]))
    out_w = int(round((top_chord + bottom_chord) * 0.5))
    out_h = int(round(max(left_chord, right_chord)))
    if aspect is not None:
        if not np.isfinite(aspect) or aspect <= 0:
            raise ValueError("Page aspect must be a positive finite number")
        out_h = int(round(out_w * aspect))
    if out_w < 50 or out_h < 50:
        raise ValueError("Detected page is too small")

    destination = np.array(
        [[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]],
        dtype=np.float32,
    )
    matrix = cv2.getPerspectiveTransform(quad, destination)

    # Transform boundary curves into the rectified coordinate system.
    def transform(points: np.ndarray) -> np.ndarray:
        return cv2.perspectiveTransform(
            points.reshape(-1, 1, 2).astype(np.float32), matrix
        ).reshape(-1, 2)

    top_rect = transform(boundary.top)
    bottom_rect = transform(boundary.bottom)
    left_rect = transform(boundary.left)
    right_rect = transform(boundary.right)
    curve_deviation = max(
        float(np.abs(top_rect[:, 1]).max()),
        float(np.abs(bottom_rect[:, 1] - (out_h - 1)).max()),
        float(np.abs(left_rect[:, 0]).max()),
        float(np.abs(right_rect[:, 0] - (out_w - 1)).max()),
    )
    if curve_deviation <= 0.75:
        # Straight edges: use the exact legacy homography mapping so
        # straight-edge pages and calibration references stay identical to
        # the established perspective warp behaviour.
        legacy_destination = np.array(
            [[0, 0], [out_w, 0], [out_w, out_h], [0, out_h]], dtype=np.float32
        )
        homography = cv2.getPerspectiveTransform(quad, legacy_destination)
        return cv2.warpPerspective(
            image,
            homography,
            (out_w, out_h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REPLICATE,
        )

    u = np.linspace(0.0, 1.0, max(out_w, 2), dtype=np.float32)
    v = np.linspace(0.0, 1.0, max(out_h, 2), dtype=np.float32)
    # Curves in rectified space: parameterize top/bottom by x fraction and
    # left/right by y fraction. Straight edges collapse to exact identity.
    top_y = _resample_x_curve(top_rect, u)
    bottom_y = _resample_x_curve(bottom_rect, u)
    left_x = _resample_y_curve(left_rect, v)
    right_x = _resample_y_curve(right_rect, v)

    X = ((1.0 - u)[None, :] * left_x[:, None] + u[None, :] * right_x[:, None]).astype(
        np.float32
    )
    Y = ((1.0 - v)[:, None] * top_y[None, :] + v[:, None] * bottom_y[None, :]).astype(
        np.float32
    )
    inverse = np.linalg.inv(matrix.astype(np.float64))
    denom = inverse[2, 0] * X + inverse[2, 1] * Y + inverse[2, 2]
    denom = np.where(np.abs(denom) < 1e-8, 1e-8, denom).astype(np.float32)
    map_x = ((inverse[0, 0] * X + inverse[0, 1] * Y + inverse[0, 2]) / denom).astype(
        np.float32
    )
    map_y = ((inverse[1, 0] * X + inverse[1, 1] * Y + inverse[1, 2]) / denom).astype(
        np.float32
    )
    return cv2.remap(
        image,
        map_x,
        map_y,
        interpolation=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
