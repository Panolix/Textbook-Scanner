"""Self-contained spine/gutter detector for book spread processing.

This is the processing-pipeline copy of the slope-aware crease/shadow/paper-gap
spine detector used to locate the book gutter between two facing pages. It is
standalone and intentionally has no dependency on the camera/tether runtime.
"""

from __future__ import annotations

from typing import Any, Optional

import cv2
import numpy as np

GUTTER_GRADIENT_MIN = 5.0
GUTTER_GRADIENT_CONTINUITY = 0.55
GUTTER_VALLEY_MIN = 9.0
GUTTER_VALLEY_CONTINUITY = 0.60
GUTTER_PRIOR_SIGMA = (
    0.025  # gutter stays near the page-block centre; text/photo edges are further out
)
GUTTER_NOTCH_PRIOR_SIGMA = (
    0.05  # only with a confident V-notch prior: thick books sit 5-8% off-centre
)
GUTTER_SLOPE_MAX = 0.14  # perspective tilt: gutter x can drift ±14% of height
GUTTER_SLOPE_STEPS = 15
# Top/bottom book-edge V-notch cue. On an open book the pages curve inward at
# the spine, so the top and bottom silhouette of the page block dip toward the
# gutter. This geometric cue is independent of printed content and lamp
# direction, so it still works on illustrated/map/yellow-strip spreads where
# the 1D intensity profiles saturate. The notch centre is used as the spatial
# prior centre for _spine_detect() instead of assuming a perfectly centred fold
# (thick-book front/back pages can sit 5-8% off-centre).
GUTTER_NOTCH_DEPTH_MIN = 0.015  # peak indentation >=1.5% of book height
GUTTER_NOTCH_X_LO = 0.38
GUTTER_NOTCH_X_HI = 0.62
GUTTER_NOTCH_BASE_BAND = 0.24  # outer fractions used to fit the straight edges
GUTTER_NOTCH_SMOOTH_FRAC = 0.012  # Gaussian sigma for the indentation profile
# Content/ink-gap cue: the gutter is a low-ink paper band between the two text
# blocks. Local morphology (page colour vs slightly darker ink) is illumination-
# and background-independent, unlike the Lab paper mask, and finds bright
# gutters that the dark-valley cue misses. The gap centre is blended with the
# geometric prior so asymmetric inner margins do not drag the line into a page.
GUTTER_INK_CLOSE_FRAC = 0.020  # morphology-close size for the local paper field
GUTTER_INK_DELTA = 16.0  # local dark-ink contrast in gray levels
GUTTER_INK_GAP_MIN_FRAC = 0.010  # narrowest believable text gutter
GUTTER_INK_GAP_MAX_FRAC = 0.120  # wider runs are blank areas/background, not a fold
GUTTER_INK_GAP_MIN_BLOCK_FRAC = 0.050  # both sides must be real printed blocks
GUTTER_INK_GAP_THRESHOLD_FRAC = 0.22  # activity threshold relative to p75
GUTTER_INK_GAP_MIN_ACTIVITY = 0.06  # p75 ink floor: rejects one-line/blank pages
GUTTER_INK_GAP_BALANCE_MIN = 0.04  # content required on both sides of the gap
GUTTER_INK_GAP_BRIGHT_FRAC = 0.85  # gap must be paper-bright vs the text bands
GUTTER_INK_GAP_PRIOR_SIGMA = 0.05  # broad prior for gap-hint selection
GUTTER_INK_GAP_PRIOR_BLEND = 0.40  # ink-hint weight when recentering the prior
GUTTER_INK_PRIOR_SIGMA = 0.04  # prior width after an ink-gap recenter
GUTTER_INK_GAP_SCORE_WEIGHT = 6.0  # bright-gap candidate score weight
# Dark-fold rule (ScanTailor/Patchy): the 80th-percentile column luminance is
# paper underneath most text lines, but a real fold shadow darkens every row.
# A fold with >=6 gray-levels contrast beats text/illustration edges.
GUTTER_DARK_FOLD_CONTRAST_MIN = 6.0
GUTTER_DARK_FOLD_SCORE_WEIGHT = 2.0
GUTTER_DARK_FOLD_SEARCH_FRAC = 0.10  # search +-10% of book width around the gap
GUTTER_FOLD_PRIOR_SIGMA = 0.04  # fold must sit near the geometric/ink-gap centre
GUTTER_FOLD_MAX_OFFSET_FRAC = 0.07  # thick-book off-centre allowance
GUTTER_FOLD_SCORE_WEIGHT = 3.0  # fold line is the strongest gutter evidence
# Patchy/ScanTailor middle fallback: when there is page content but no
# confident gutter cue, split at the page-block centre instead of snapping to a
# text/photo edge. Low score so any real fold/ink cue still wins.
GUTTER_GEOMETRIC_SCORE = 40.0
GUTTER_GEOMETRIC_STRENGTH = 9.0
GUTTER_GEOMETRIC_CONTINUITY = 0.5
GUTTER_INK_HINT_SCORE = 90.0  # global content-gap centre when no slope cue lands
# A real book gutter is primarily the dark curved shadow band between pages.
# The plain brightness-gradient cue is also strongly triggered by the sharp
# left/right edge of a text column (real frame: gradient peak x=288/560 =
# 0.514 while the true dark crease valley was x~266/560 = 0.475), so rank the
# dark-valley cue higher and penalise gradient-only peaks with no supporting
# dark valley.
GUTTER_VALLEY_SCORE_WEIGHT = 2.0
GUTTER_GRADIENT_NO_VALLEY_PENALTY = 0.45
GUTTER_VALLEY_SUPPORT_MIN_FRAC = 0.35  # other cue must be >=35% of its min strength
GUTTER_VALLEY_SUPPORT_MIN_CONT = 0.35
# Paper-gap cue: the gutter is the narrow non-paper fold/strip between the two
# page text blocks, with paper margins on BOTH sides. A text-column edge or a
# photo edge has non-paper on one side and therefore cannot fake this. This is
# the main fix for books with a coloured/printed gutter strip (e.g. the yellow
# Geschichte-Geschehen fold strip) where the grayscale valley is weak.
GUTTER_PAPER_GAP_MIN = 0.25
GUTTER_PAPER_BALANCE_MIN = 0.42
GUTTER_PAPER_SCORE_WEIGHT = 2.2
GUTTER_PAPER_LOW_BALANCE_PENALTY = 0.45
GUTTER_PAPER_MID_BALANCE_PENALTY = 0.75
GUTTER_PAPER_L_MIN = 145.0  # Lab L floor for bright paper
GUTTER_PAPER_CHROMA_MAX = 12.0  # neutral paper; coloured bars/strips excluded
# Wide/soft gutter shadow cue: a real book fold is often a 15-30 px soft dark
# band, while text/photo edges are thin. A medium-scale valley sees the fold
# but blurs thin edges away (the fine valley cue is the opposite).
GUTTER_VALLEY_WIDE_MIN = 8.0
GUTTER_VALLEY_WIDE_CONTINUITY = 0.40
GUTTER_VALLEY_WIDE_SIGMA_FRAC = 0.012
# Fold refinement: the darkest valley column is the shadow inside the left
# page's curved margin, typically ~10 px (560 scale) left of the visual page
# fold / bright edge between pages. After choosing the valley line, fit the
# positive shadow->paper gradient edge near it to place the overlay on the
# actual gutter fold.
SPINE_FOLD_BACK_FRAC = 0.010
SPINE_FOLD_FWD_FRAC = 0.050
SPINE_FOLD_GRAD_MIN = 6.0
SPINE_FOLD_TOL = 1.3
SPINE_FOLD_MIN_INLIER_FRAC = 0.25
# Spine/gutter temporal stabilisation (v2): confidence + runner-up margin,
# narrow re-search around the last confident line, hold through ambiguous or
# missing frames, and require sustained evidence before switching lines.
SPINE_HOLD_TTL_S = 0.90  # hold last confident spine through ambiguous/missing frames
SPINE_PRIOR_MAX_AGE_S = 2.0  # max age of the prior line used to narrow the search
SPINE_NARROW_X_FRAC = 0.028  # narrow x window half-width (bbox width fraction)
SPINE_NARROW_X_MIN = 8.0
SPINE_NARROW_SLOPE_HALF = 0.035
SPINE_NARROW_SLOPE_STEPS = 7
SPINE_SWITCH_CONFIRM_FRAMES = 3  # sustained frames before switching to another line
SPINE_SWITCH_X_FRAC = 0.015
SPINE_SWITCH_X_MIN = 6.0
SPINE_SWITCH_SLOPE_TOL = 0.040
SPINE_LOCK_CONF = 0.50


def _percentile_small(values: np.ndarray, q: float) -> float:
    """Fast NumPy-compatible linear percentile for the tiny spine profiles.

    ``np.percentile`` re-validates and goes through dispatch/unique on every
    call; the spine detector evaluates ~160 small column profiles per frame
    (per slope and band), where that overhead dominated ~5 ms/frame.  This
    uses ``np.partition`` directly with the same linear interpolation formula
    so values match ``np.percentile`` exactly.
    """
    arr = np.asarray(values).ravel()
    n = int(arr.size)
    if n == 0:
        return float("nan")
    if n == 1:
        return float(arr[0])
    k = (n - 1) * (float(q) / 100.0)
    lo = int(k)
    if lo >= n - 1:
        return float(arr.max())
    hi = lo + 1
    frac = k - lo
    part = np.partition(arr, [lo, hi])
    a = float(part[lo])
    b = float(part[hi])
    return a + (b - a) * frac


def _ransac_line(
    points: np.ndarray, *, tol: float = 1.8, iters: int = 200, seed: int = 7
) -> tuple[np.ndarray, np.ndarray, int] | None:
    """Robust line fit (point + direction + inlier count) for a page edge."""
    pts = np.asarray(points, np.float32).reshape(-1, 2)
    n = len(pts)
    if n < 4:
        return None
    rng = np.random.default_rng(seed)
    i_idx = rng.integers(0, n, iters)
    j_idx = rng.integers(0, n, iters)
    keep = i_idx != j_idx
    i_idx = i_idx[keep]
    j_idx = j_idx[keep]
    if i_idx.size == 0:
        return None
    p = pts[i_idx]
    d = pts[j_idx] - p
    length = np.hypot(d[:, 0], d[:, 1])
    ok = length >= 3.0
    if not bool(ok.any()):
        return None
    p = p[ok]
    d = d[ok]
    length = length[ok]
    nx = -d[:, 1] / length
    ny = d[:, 0] / length
    # Vectorised inlier counts: (K candidate lines, N points).
    dx = pts[None, :, 0] - p[:, None, 0]
    dy = pts[None, :, 1] - p[:, None, 1]
    dist = np.abs(dx * nx[:, None] + dy * ny[:, None])
    inlier_counts = (dist <= tol).sum(axis=1)
    best = int(np.argmax(inlier_counts))
    best_count = int(inlier_counts[best])
    if best_count < 4:
        return None
    sel = pts[dist[best] <= tol]
    line = cv2.fitLine(sel, cv2.DIST_L2, 0, 0.01, 0.01).reshape(-1)
    vx, vy, x0, y0 = [float(v) for v in line]
    dist = np.abs((sel[:, 0] - x0) * vy - (sel[:, 1] - y0) * vx)
    refined = sel[dist <= tol * 1.5]
    if len(refined) >= 4:
        line = cv2.fitLine(refined, cv2.DIST_L2, 0, 0.01, 0.01).reshape(-1)
        vx, vy, x0, y0 = [float(v) for v in line]
    return (
        np.array([x0, y0], np.float32),
        np.array([vx, vy], np.float32),
        int(best_count),
    )


def _paper_gap_metrics(
    profile: np.ndarray | None,
    x_start: float,
    xc: float,
    bw: float,
) -> tuple[float | None, float | None]:
    """Return (paper balance, paper gap) at a candidate x.

    Balance = min(paper fraction left, paper fraction right); gap = balance -
    paper fraction in a narrow centre window. The gutter has paper margins on
    both sides and a non-paper fold/strip in the middle, so both are high.
    """
    if profile is None or profile.size < 12:
        return None, None
    i = int(round(float(xc) - float(x_start)))
    n = int(profile.size)
    near = max(2, int(round(0.006 * bw)))
    lo = max(near + 1, int(round(0.020 * bw)))
    hi = max(lo + 2, int(round(0.055 * bw)))
    if i - hi - 1 < 0 or i + hi + 1 >= n:
        return None, None
    center = float(profile[i - near : i + near + 1].mean())
    left = float(profile[i - hi : i - lo + 1].mean())
    right = float(profile[i + lo : i + hi + 1].mean())
    balance = float(min(left, right))
    return balance, float(balance - center)


def _spine_notch_prior(
    book_mask: np.ndarray | None,
    bbox: tuple[int, int, int, int],
) -> tuple[float | None, float]:
    """Estimate the gutter x from the top/bottom V-notch of the book mask.

    On an open book the pages curve inward at the spine, so the top and bottom
    outer edges of the page block dip toward the gutter. Unlike the 1-D
    intensity profiles this silhouette cue is independent of printed content
    and lamp direction, so it still works on illustrated/map spreads where the
    brightness cues saturate.

    Returns ``(x_centre, depth_frac)``. ``x_centre`` is None when the mask is
    unavailable or the notch is not clear; ``depth_frac`` is the peak inward
    indentation as a fraction of the book height.
    """
    if book_mask is None:
        return None, 0.0
    mask = np.asarray(book_mask)
    if mask.ndim != 2 or mask.size == 0:
        return None, 0.0
    mh, mw = mask.shape[:2]
    x, y, bw, bh = bbox
    if bw < 40 or bh < 40:
        return None, 0.0
    xa = max(0, int(round(x)))
    xb = min(mw, int(round(x + bw)))
    if xb - xa < 20:
        return None, 0.0
    pad = max(2, int(round(0.06 * bh)))
    ya = max(0, int(round(y)) - pad)
    yb = min(mh, int(round(y + bh)) + pad)
    if yb - ya < 20:
        return None, 0.0
    roi = (mask[ya:yb, xa:xb] > 0).astype(np.uint8)
    if not roi.any():
        return None, 0.0
    roi = cv2.morphologyEx(roi, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    any_col = roi.any(axis=0)
    if int(any_col.sum()) < 8:
        return None, 0.0

    # First/last mask row per column = silhouette. Columns missing from the
    # mask (rounded page corners, dark cover edge) are interpolated before the
    # straight-edge baseline is fitted.
    top = ya + np.argmax(roi, axis=0).astype(np.float32)
    bot = ya + (roi.shape[0] - 1 - np.argmax(roi[::-1], axis=0)).astype(np.float32)
    cols = np.arange(xb - xa, dtype=np.float32)
    rel = cols / max(1.0, float(xb - xa - 1))
    for profile in (top, bot):
        missing = ~any_col
        if missing.any():
            profile[missing] = np.interp(cols[missing], cols[any_col], profile[any_col])
    top = cv2.medianBlur(np.ascontiguousarray(top.reshape(1, -1)), 3).ravel()
    bot = cv2.medianBlur(np.ascontiguousarray(bot.reshape(1, -1)), 3).ravel()

    outer = (rel <= GUTTER_NOTCH_BASE_BAND) | (rel >= 1.0 - GUTTER_NOTCH_BASE_BAND)
    if int(outer.sum()) < 8:
        return None, 0.0
    try:
        top_line = np.polyval(np.polyfit(rel[outer], top[outer], 1), rel)
        bot_line = np.polyval(np.polyfit(rel[outer], bot[outer], 1), rel)
    except (np.linalg.LinAlgError, ValueError, TypeError):
        return None, 0.0
    central = (rel >= GUTTER_NOTCH_X_LO) & (rel <= GUTTER_NOTCH_X_HI)
    if int(central.sum()) < 6:
        return None, 0.0

    # Inward indentation: top dips down from its straight edge, bottom dips up.
    top_indent = np.clip(top - top_line, 0.0, None)
    bot_indent = np.clip(bot_line - bot, 0.0, None)
    combined = 0.5 * (top_indent + bot_indent)
    sigma = max(1.0, GUTTER_NOTCH_SMOOTH_FRAC * bw)
    smooth = cv2.GaussianBlur(
        np.ascontiguousarray(combined.reshape(1, -1)), (0, 0), sigmaX=sigma
    ).ravel()
    peak_i = int(np.argmax(np.where(central, smooth, -1.0)))
    depth = float(smooth[peak_i]) / max(1.0, float(bh))
    if depth < GUTTER_NOTCH_DEPTH_MIN:
        return None, depth
    # A real open-book notch dips on BOTH silhouettes; a one-sided dent is
    # usually a rounded corner/cover/background artifact and must not steer
    # the gutter prior.
    if min(float(top_indent[peak_i]), float(bot_indent[peak_i])) < (
        0.25 * GUTTER_NOTCH_DEPTH_MIN * bh
    ):
        return None, depth
    return float(xa + peak_i) + 0.5, depth


def _ink_mask(gray: np.ndarray, bbox: tuple[int, int, int, int]) -> np.ndarray:
    """Local-contrast ink/print mask (dark print vs the nearby paper field).

    A morphological close estimates the local paper brightness; anything
    materially darker than that field is ink/content. This works on cream,
    yellowed, unevenly lit or coloured paper and is independent of the scene
    background, unlike an absolute luminance/paper threshold.
    """
    _x, _y, bw, bh = bbox
    size = max(5, int(round(GUTTER_INK_CLOSE_FRAC * min(bw, bh))) | 1)
    background = cv2.morphologyEx(
        gray, cv2.MORPH_CLOSE, np.ones((size, size), np.uint8)
    )
    diff = background.astype(np.float32) - gray.astype(np.float32)
    return (diff > GUTTER_INK_DELTA).astype(np.float32)


def _ink_gap_hint(
    gray: np.ndarray,
    bbox: tuple[int, int, int, int],
    prior_center: float,
) -> tuple[float, float] | None:
    """Return ``(gap_centre, balance)`` for a bright paper gutter, or None.

    The gutter is a content-free paper band between two printed blocks. The
    gap centre is a robust prior hint (not a direct competing cue): it recenters
    the search while the intensity/valley cues still place the actual line.
    It is deliberately slope-agnostic; the line search owns the slope.
    """
    x, y, bw, bh = bbox
    if bw < 40 or bh < 40:
        return None
    y0 = max(0, int(y + 0.13 * bh))
    y1 = min(gray.shape[0], int(y + 0.87 * bh))
    if y1 - y0 < 20:
        return None
    xa = max(0, int(round(x + 0.30 * bw)))
    xb = min(gray.shape[1], int(round(x + 0.70 * bw)) + 1)
    if xb - xa < 12:
        return None
    ink = _ink_mask(gray, bbox)
    luma_prof = cv2.GaussianBlur(
        np.ascontiguousarray(
            gray[y0:y1, :].mean(axis=0, dtype=np.float32).reshape(1, -1)
        ),
        (0, 0),
        sigmaX=max(1.0, 0.004 * bw),
    ).ravel()
    ink_prof = cv2.GaussianBlur(
        np.ascontiguousarray(ink[y0:y1, :].mean(axis=0).reshape(1, -1)),
        (0, 0),
        sigmaX=max(1.0, 0.004 * bw),
    ).ravel()
    seg = ink_prof[xa:xb]
    seg_luma = luma_prof[xa:xb]
    seg_x = np.arange(xa, xb, dtype=np.float32)
    p75 = _percentile_small(seg, 75.0)
    if p75 < GUTTER_INK_GAP_MIN_ACTIVITY:  # title/blank pages
        return None
    threshold = max(0.015, GUTTER_INK_GAP_THRESHOLD_FRAC * p75)
    active = seg >= threshold
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, is_content in enumerate(active):
        if is_content and start is None:
            start = i
        elif not is_content and start is not None:
            runs.append((start, i - 1))
            start = None
    if start is not None:
        runs.append((start, len(active) - 1))
    if len(runs) < 2:
        return None
    edge_n = max(2, int(round(0.006 * bw)))
    block_min = max(4, int(round(GUTTER_INK_GAP_MIN_BLOCK_FRAC * bw)))
    best: tuple[float, float] | None = None
    best_score = -1.0
    for (l0, l1), (r0, r1) in zip(runs, runs[1:], strict=False):
        # A dark fold shadow is itself "ink"; requiring real printed blocks on
        # both sides keeps the hint from splitting a shadow gutter.
        if (l1 - l0 + 1) < block_min or (r1 - r0 + 1) < block_min:
            continue
        gap_w = float(seg_x[r0] - seg_x[l1] - 1.0)
        if not (GUTTER_INK_GAP_MIN_FRAC * bw <= gap_w <= GUTTER_INK_GAP_MAX_FRAC * bw):
            continue
        center = 0.5 * (float(seg_x[l1]) + float(seg_x[r0]))
        if abs(center - prior_center) > 0.14 * bw:
            continue
        left = float(seg[max(0, l1 - edge_n + 1) : l1 + 1].mean())
        right = float(seg[r0 : min(len(seg), r0 + edge_n)].mean())
        balance = min(left, right)
        if balance < max(GUTTER_INK_GAP_BALANCE_MIN, 0.5 * threshold):
            continue
        center_ink = float(seg[l1 + 1 : r0].mean()) if r0 > l1 + 1 else 0.0
        if balance - center_ink <= 0.0:
            continue
        # Bright paper gutter only; dark shadow folds are handled by the
        # valley/crease cues.
        if r0 > l1 + 1:
            center_luma = float(seg_luma[l1 + 1 : r0].mean())
            left_luma = float(seg_luma[max(0, l1 - edge_n + 1) : l1 + 1].mean())
            right_luma = float(seg_luma[r0 : min(len(seg), r0 + edge_n)].mean())
            if center_luma < GUTTER_INK_GAP_BRIGHT_FRAC * max(
                left_luma, right_luma, 1.0
            ):
                continue
        prior_w = float(
            np.exp(
                -0.5
                * ((center - prior_center) / max(4.0, bw * GUTTER_INK_GAP_PRIOR_SIGMA))
                ** 2
            )
        )
        width_factor = min(1.0, gap_w / max(1.0, 0.035 * bw))
        score = balance * width_factor * prior_w
        if score > best_score:
            best_score = score
            best = (center, balance)
    return best


def _fold_candidate(
    luma80: np.ndarray,
    xs0: np.ndarray,
    bbox: tuple[int, int, int, int],
    prior_center: float,
    slope: float,
    slope_w: float,
    luma80_bands: list[np.ndarray] | None = None,
) -> dict[str, Any] | None:
    """Dark fold-line cue from the 80th-percentile column luminance.

    Text lines are dark marks on paper, so a column's 80th-percentile luminance
    stays paper-bright; a real fold shadow darkens every row and therefore the
    80th percentile. This is the ScanTailor/Patchy fold rule and is independent
    of the page's printed content.
    """
    x, _y, bw, _bh = bbox
    band = (xs0 >= x + 0.36 * bw) & (xs0 <= x + 0.64 * bw)
    if int(band.sum()) < 12:
        return None
    seg = luma80[band]
    seg_x = xs0[band]
    page_luma = _percentile_small(luma80, 90.0)
    if page_luma < 20.0:
        return None
    threshold = page_luma - GUTTER_DARK_FOLD_CONTRAST_MIN
    dark = seg < threshold
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, is_dark in enumerate(dark):
        if is_dark and start is None:
            start = i
        elif not is_dark and start is not None:
            runs.append((start, i - 1))
            start = None
    if start is not None:
        runs.append((start, len(dark) - 1))
    best: dict[str, Any] | None = None
    for r0, r1 in runs:
        width = float(seg_x[r1] - seg_x[r0] + 1.0)
        if not (0.010 * bw <= width <= 0.150 * bw):
            continue
        fold_luma = float(seg[r0 : r1 + 1].min())
        contrast = page_luma - fold_luma
        if contrast < GUTTER_DARK_FOLD_CONTRAST_MIN:
            continue
        center = 0.5 * (float(seg_x[r0]) + float(seg_x[r1]))
        if abs(center - prior_center) > GUTTER_FOLD_MAX_OFFSET_FRAC * bw:
            continue
        prior_w = float(
            np.exp(
                -0.5
                * ((center - prior_center) / max(4.0, bw * GUTTER_FOLD_PRIOR_SIGMA))
                ** 2
            )
        )
        width_factor = min(1.0, width / max(1.0, 0.030 * bw))
        strength = contrast * (0.5 + width_factor)
        band_factor = 1.0
        if luma80_bands:
            fold_hits = 0
            for lb in luma80_bands:
                lb_seg = lb[band]
                lb_page = _percentile_small(lb, 90.0)
                if lb_page >= 20.0:
                    lb_min = float(lb_seg[r0 : r1 + 1].min())
                    if (lb_page - lb_min) >= 0.5 * GUTTER_DARK_FOLD_CONTRAST_MIN:
                        fold_hits += 1
            band_factor = 0.4 + 0.6 * (fold_hits / len(luma80_bands))
        score = strength * GUTTER_FOLD_SCORE_WEIGHT * prior_w * slope_w * band_factor
        if best is None or score > float(best["score"]):
            best = {
                "cue": "fold",
                "x": float(center),
                "slope": float(slope),
                "strength": float(strength),
                "continuity": 1.0,
                "support": 1.0,
                "score": float(score),
                "other_strength": float(contrast),
                "other_continuity": 1.0,
                "paper_balance": None,
            }
    return best


def _ink_gap_candidate(
    profile: np.ndarray,
    luma_profile: np.ndarray,
    xs0: np.ndarray,
    bbox: tuple[int, int, int, int],
    prior_center: float,
    slope: float,
    slope_w: float,
    ink_bands: list[np.ndarray] | None = None,
    luma_bands: list[np.ndarray] | None = None,
) -> dict[str, Any] | None:
    """Bright paper-gutter candidate from the content-free band between blocks.

    ScanTailor-style whitespace analysis: both sides must be real printed
    blocks and the content gap must be balanced. A fold shadow is handled by
    _fold_candidate, so this cue deliberately targets bright/flat gutters.
    """
    if profile.size < 12 or xs0.size != profile.size:
        return None
    x, _y, bw, _bh = bbox
    central = (xs0 >= x + 0.30 * bw) & (xs0 <= x + 0.70 * bw)
    if int(central.sum()) < 12:
        return None
    seg = profile[central]
    seg_luma = luma_profile[central]
    seg_x = xs0[central]
    p75 = _percentile_small(seg, 75.0)
    if p75 < GUTTER_INK_GAP_MIN_ACTIVITY:
        return None
    threshold = max(0.015, GUTTER_INK_GAP_THRESHOLD_FRAC * p75)
    active = seg >= threshold
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, is_content in enumerate(active):
        if is_content and start is None:
            start = i
        elif not is_content and start is not None:
            runs.append((start, i - 1))
            start = None
    if start is not None:
        runs.append((start, len(active) - 1))
    if len(runs) < 2:
        return None
    edge_n = max(2, int(round(0.006 * bw)))
    block_min = max(4, int(round(GUTTER_INK_GAP_MIN_BLOCK_FRAC * bw)))
    best: dict[str, Any] | None = None
    for (l0, l1), (r0, r1) in zip(runs, runs[1:], strict=False):
        if (l1 - l0 + 1) < block_min or (r1 - r0 + 1) < block_min:
            continue
        gap_w = float(seg_x[r0] - seg_x[l1] - 1.0)
        if not (GUTTER_INK_GAP_MIN_FRAC * bw <= gap_w <= GUTTER_INK_GAP_MAX_FRAC * bw):
            continue
        center = 0.5 * (float(seg_x[l1]) + float(seg_x[r0]))
        if abs(center - prior_center) > 0.14 * bw:
            continue
        left = float(seg[max(0, l1 - edge_n + 1) : l1 + 1].mean())
        right = float(seg[r0 : min(len(seg), r0 + edge_n)].mean())
        balance = min(left, right)
        if balance < max(GUTTER_INK_GAP_BALANCE_MIN, 0.5 * threshold):
            continue
        center_ink = float(seg[l1 + 1 : r0].mean()) if r0 > l1 + 1 else 0.0
        gap_depth = balance - center_ink
        if gap_depth <= 0.0:
            continue
        if r0 > l1 + 1:
            center_luma = float(seg_luma[l1 + 1 : r0].mean())
            left_luma = float(seg_luma[max(0, l1 - edge_n + 1) : l1 + 1].mean())
            right_luma = float(seg_luma[r0 : min(len(seg), r0 + edge_n)].mean())
            if center_luma < GUTTER_INK_GAP_BRIGHT_FRAC * max(
                left_luma, right_luma, 1.0
            ):
                continue
        broad_prior = float(
            np.exp(
                -0.5
                * ((center - prior_center) / max(4.0, bw * GUTTER_INK_GAP_PRIOR_SIGMA))
                ** 2
            )
        )
        width_factor = min(1.0, gap_w / max(1.0, 0.035 * bw))
        strength = gap_depth * 100.0 * (0.5 + balance) * width_factor
        band_factor = 1.0
        if ink_bands and luma_bands and len(ink_bands) == len(luma_bands):
            clean_bands = 0
            g0 = l1 + 1 if r0 > l1 + 1 else max(0, l1 - 1)
            g1 = r0 if r0 > l1 + 1 else min(len(seg), r0 + 2)
            ink_limit = max(0.08, threshold)
            for ib, lb in zip(ink_bands, luma_bands, strict=False):
                ib_seg = ib[central]
                lb_seg = lb[central]
                b_ink = float(ib_seg[g0:g1].mean())
                b_luma = float(lb_seg[g0:g1].mean())
                b_paper = _percentile_small(lb_seg, 85.0)
                if b_ink < ink_limit and b_luma >= GUTTER_INK_GAP_BRIGHT_FRAC * max(
                    b_paper, 1.0
                ):
                    clean_bands += 1
            clean_frac = clean_bands / len(ink_bands)
            band_factor = 0.25 + 0.75 * (clean_frac * clean_frac)
        score = (
            strength
            * GUTTER_INK_GAP_SCORE_WEIGHT
            * broad_prior
            * slope_w
            * band_factor
        )
        if best is None or score > float(best["score"]):
            x_cand = prior_center + (center - prior_center) * (
                1.0 - GUTTER_INK_GAP_PRIOR_BLEND
            )
            best = {
                "cue": "ink_gap",
                "x": float(x_cand),
                "slope": float(slope),
                "strength": float(strength),
                "continuity": float(balance),
                "support": float(balance),
                "score": float(score),
                "other_strength": float(center_ink * 100.0),
                "other_continuity": float(balance),
                "paper_balance": float(balance),
            }
    return best


def _spine_detect(
    gray: np.ndarray,
    bbox: tuple[int, int, int, int],
    prior: dict[str, Any] | None = None,
    *,
    color_bgr: np.ndarray | None = None,
    book_mask: np.ndarray | None = None,
    center_hint: float | None = None,
    center_slope: float = 0.0,
    prior_sigma_override: float | None = None,
    ink_fallback: bool = False,
) -> dict[str, Any]:
    """Locate the book gutter as a slope-aware crease/shadow band (v3).

    Evaluates THREE cues on every candidate slope: the brightness-step/crease
    gradient, the dark shadow valley, and a colour-independent **paper-gap**
    cue (paper margins on both sides of a narrow non-paper fold/strip). The
    paper-gap cue is what keeps the line on the actual gutter for books with a
    printed/coloured fold strip (weak grayscale valley) and rejects text-column
    or photo edges (non-paper on only one side).

    When a previous confident spine line is supplied, a narrow x/slope search
    around that line is used; if that narrow search finds nothing, a full
    global search is run so a real page/geometry change can still be
    re-acquired by the caller's sustained-evidence switch logic.

    ``book_mask`` (when supplied) enables the top/bottom V-notch silhouette
    cue: the pages curve inward at the spine, so the top/bottom book edge dips
    toward the gutter. The notch centre becomes the spatial prior centre for
    the search instead of assuming a perfectly centred fold.

    Returns a dict with ``best``/``runner`` candidate lines, ``margin``
    (relative score margin over the best distinct runner-up), the deduplicated
    candidate list, the notch prior and search metadata. Each candidate has
    ``x`` (gutter x at the bbox vertical midpoint, in gray-frame pixels),
    ``slope`` (dx/dy), ``strength``, ``continuity``, ``cue`` and ``score``.
    """
    h, w = gray.shape[:2]
    x, y, bw, bh = bbox
    geometric_center = x + bw * 0.5
    if center_hint is not None and np.isfinite(center_hint):
        hint = float(center_hint)
        if (x - 0.10 * bw) <= hint <= (x + 1.10 * bw):
            geometric_center = hint
    notch_x, notch_depth = _spine_notch_prior(book_mask, bbox)
    ink_hint = _ink_gap_hint(gray, bbox, geometric_center)
    empty: dict[str, Any] = {
        "best": None,
        "runner": None,
        "margin": 0.0,
        "candidates": [],
        "search": "none",
        "prior_x": None,
        "prior_slope": None,
        "geometric_center": float(geometric_center),
        "ink_gap_x": None if ink_hint is None else float(ink_hint[0]),
        "ink_gap_balance": 0.0 if ink_hint is None else float(ink_hint[1]),
        "notch_x": notch_x,
        "notch_depth": float(notch_depth),
    }
    if bh < 20 or bw < 20:
        return empty
    x0, x1 = x + int(bw * 0.05), x + max(int(bw * 0.05) + 1, int(bw * 0.95))
    y0, y1 = y + int(bh * 0.05), y + max(int(bh * 0.05) + 1, int(bh * 0.95))
    patch = gray[y0:y1, x0:x1]
    contrast = (
        float(_percentile_small(patch, 95.0) - _percentile_small(patch, 5.0))
        if patch.size
        else 1.0
    )
    gray_f = gray.astype(np.float32)
    paper_mask_f: np.ndarray | None = None
    if color_bgr is not None:
        try:
            color = np.asarray(color_bgr)
            if color.shape[:2] == gray.shape[:2] and color.ndim == 3:
                lab = cv2.cvtColor(color, cv2.COLOR_BGR2LAB).astype(np.float32)
                chroma = np.sqrt(
                    (lab[..., 1] - 128.0) ** 2 + (lab[..., 2] - 128.0) ** 2
                )
                paper_mask_f = (
                    (lab[..., 0] >= GUTTER_PAPER_L_MIN)
                    & (chroma <= GUTTER_PAPER_CHROMA_MAX)
                ).astype(np.float32)
                if float(paper_mask_f.mean()) < 0.05:
                    paper_mask_f = None
        except Exception:
            paper_mask_f = None
    cx_lo = max(0, int(x + bw * 0.36))
    cx_hi = min(w, int(x + bw * 0.64))
    if cx_hi - cx_lo < 8:
        return empty
    ink_mask_f = _ink_mask(gray, bbox)
    y_mid = y + bh * 0.5
    yg0 = max(0, int(y + bh * 0.13))
    yg1 = min(h, int(y + bh * 0.87))
    # Every 4th row keeps vertical support ample for line coherence while
    # cutting remap/blur/quantile cost 4x vs the old every-2nd-row search
    # (needed because both gradient and valley cues now run on every slope).
    ys = np.arange(yg0, yg1, 4, dtype=np.float32)
    if ys.size < 10:
        return empty
    prior_x: float | None = None
    prior_slope: float | None = None
    if prior:
        try:
            prior_slope = float(prior["slope"])
            prior_x = float(prior["x_mid"]) + prior_slope * (
                y_mid - float(prior["y_mid"])
            )
        except Exception:
            prior_x = None
            prior_slope = None
    narrow = False
    xs0: np.ndarray
    slopes: np.ndarray
    prior_kernel: np.ndarray
    if notch_x is not None:
        prior_center = notch_x
        prior_sigma = GUTTER_NOTCH_PRIOR_SIGMA
    else:
        prior_center = geometric_center
        prior_sigma = (
            float(prior_sigma_override)
            if prior_sigma_override is not None
            else GUTTER_PRIOR_SIGMA
        )
    # Real-frame A/B: a globally relaxed 0.05 prior lets text-column edges win
    # on flat spreads. The wide prior is only used for a confirmed notch or the
    # tight ink-gap second pass.
    if (
        prior_x is not None
        and prior_slope is not None
        and (x + bw * 0.25) <= prior_x <= (x + bw * 0.75)
    ):
        half = max(SPINE_NARROW_X_MIN, SPINE_NARROW_X_FRAC * bw)
        lo = max(cx_lo, int(round(prior_x - half)))
        hi = min(cx_hi, int(round(prior_x + half)) + 1)
        if hi - lo >= 6:
            xs0 = np.arange(lo, hi, dtype=np.float32)
            slopes = np.linspace(
                max(-GUTTER_SLOPE_MAX, prior_slope - SPINE_NARROW_SLOPE_HALF),
                min(GUTTER_SLOPE_MAX, prior_slope + SPINE_NARROW_SLOPE_HALF),
                SPINE_NARROW_SLOPE_STEPS,
            )
            prior_kernel = np.exp(-0.5 * ((xs0 - prior_x) / max(4.0, bw * 0.025)) ** 2)
            prior_center = prior_x
            narrow = True
    if not narrow:
        xs0 = np.arange(cx_lo, cx_hi, dtype=np.float32)
        slopes = np.linspace(-GUTTER_SLOPE_MAX, GUTTER_SLOPE_MAX, GUTTER_SLOPE_STEPS)
        prior_kernel = np.exp(
            -0.5 * ((xs0 - prior_center) / max(4.0, bw * prior_sigma)) ** 2
        )

    raw_candidates: list[dict[str, Any]] = []
    diffs_y = ys - y_mid
    kw_wide = max(11, int(round(bw * 0.25)) | 1)
    if xs0.size >= 3 and kw_wide > xs0.size:
        kw_wide = xs0.size if xs0.size % 2 == 1 else xs0.size - 1
    g_min = max(contrast, 1.0)
    use_3ch = paper_mask_f is not None and xs0.size > 0
    if use_3ch and paper_mask_f is not None:
        x_full_lo = min(int(x), int(xs0[0]))
        x_full_hi = max(int(x + bw), int(xs0[-1]) + 1)
        xs_remap = np.arange(x_full_lo, x_full_hi, dtype=np.float32)
        s0 = int(xs0[0]) - x_full_lo
        s1 = s0 + int(xs0.size)
        p0 = int(x) - x_full_lo
        p1 = p0 + int(bw)
        remap_src = np.dstack((gray_f, ink_mask_f, paper_mask_f))
        paper_x_start = float(x)
    else:
        xs_remap = xs0
        s0 = 0
        s1 = int(xs0.size)
        p0 = 0
        p1 = 0
        remap_src = np.dstack((gray_f, ink_mask_f))
        paper_x_start = float(x)
    for slope in slopes:
        slope_f = float(slope)
        map_x = xs_remap[None, :] + slope_f * diffs_y[:, None]
        map_y = np.broadcast_to(ys[:, None], map_x.shape)
        remapped = cv2.remap(remap_src, map_x, map_y, cv2.INTER_LINEAR)
        strip = remapped[:, s0:s1, 0]
        ink_strip = remapped[:, s0:s1, 1]
        # --- gradient/crease cue
        smooth = cv2.GaussianBlur(
            strip, (0, 0), sigmaX=1.0, sigmaY=max(1.5, bh * 0.018)
        )
        gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
        band = np.abs(gx)
        mean_g = band.mean(axis=0)
        k20 = max(0, int(round(0.20 * (band.shape[0] - 1))))
        p20_g = np.partition(band, k20, axis=0)[k20]
        grad_profile = 0.45 * mean_g + 0.55 * p20_g
        # --- dark shadow-valley cue (wide box average minus narrow blur)
        narrow_v = cv2.GaussianBlur(strip, (0, 0), sigmaX=2.0, sigmaY=1.5)
        wide = cv2.blur(narrow_v, (kw_wide, 1))
        valley = wide - narrow_v
        mean_v = valley.mean(axis=0)
        k50 = (valley.shape[0] - 1) // 2
        med_v = np.partition(valley, k50, axis=0)[k50]
        slope_w = 1.0
        if narrow and prior_slope is not None:
            slope_w = float(np.exp(-0.5 * ((slope_f - prior_slope) / 0.05) ** 2))
        w_col = prior_kernel * slope_w

        # --- ink/content-gap cue: a content-free paper band between the two
        # printed blocks. Solves bright cream/white gutters where the 1-D
        # intensity valley and paper-gap cues have no signal. A credible dark
        # crease inside the confirmed gap is fused in and fold-refined.
        ink_profile = cv2.GaussianBlur(
            ink_strip.mean(axis=0).reshape(1, -1),
            (0, 0),
            sigmaX=max(1.0, 0.004 * bw),
        ).ravel()
        luma_profile = cv2.GaussianBlur(
            strip.mean(axis=0).reshape(1, -1),
            (0, 0),
            sigmaX=max(1.0, 0.004 * bw),
        ).ravel()
        k80_all = max(0, min(strip.shape[0] - 1, int(round(0.80 * (strip.shape[0] - 1)))))
        luma80_profile = cv2.GaussianBlur(
            np.partition(strip, k80_all, axis=0)[k80_all]
            .astype(np.float32)
            .reshape(1, -1),
            (0, 0),
            sigmaX=max(1.0, 0.004 * bw),
        ).ravel()
        sigma_x = max(1.0, 0.004 * bw)
        n_rows = strip.shape[0]
        band_edges = np.linspace(0, n_rows, 6, dtype=int)
        ink_bands: list[np.ndarray] = []
        luma_bands: list[np.ndarray] = []
        luma80_bands: list[np.ndarray] = []
        for bi in range(5):
            r0, r1 = int(band_edges[bi]), int(band_edges[bi + 1])
            if r1 - r0 < 2:
                continue
            ink_bands.append(
                cv2.GaussianBlur(
                    np.ascontiguousarray(ink_strip[r0:r1].mean(axis=0).reshape(1, -1)),
                    (0, 0),
                    sigmaX=sigma_x,
                ).ravel()
            )
            luma_bands.append(
                cv2.GaussianBlur(
                    np.ascontiguousarray(strip[r0:r1].mean(axis=0).reshape(1, -1)),
                    (0, 0),
                    sigmaX=sigma_x,
                ).ravel()
            )
            b_len = r1 - r0
            k80_b = max(0, min(b_len - 1, int(round(0.80 * (b_len - 1)))))
            luma80_bands.append(
                cv2.GaussianBlur(
                    np.ascontiguousarray(
                        np.partition(strip[r0:r1], k80_b, axis=0)[k80_b]
                        .astype(np.float32)
                        .reshape(1, -1)
                    ),
                    (0, 0),
                    sigmaX=sigma_x,
                ).ravel()
            )
        fold_cand = _fold_candidate(
            luma80_profile,
            xs0,
            bbox,
            float(ink_hint[0]) if ink_hint is not None else prior_center,
            slope_f,
            slope_w,
            luma80_bands=luma80_bands,
        )
        if fold_cand is not None:
            raw_candidates.append(fold_cand)
        ink_cand = _ink_gap_candidate(
            ink_profile,
            luma_profile,
            xs0,
            bbox,
            prior_center,
            slope_f,
            slope_w,
            ink_bands=ink_bands,
            luma_bands=luma_bands,
        )
        if ink_cand is not None:
            raw_candidates.append(ink_cand)

        # --- paper-gap cue: paper margins on BOTH sides of a narrow non-paper
        # fold/strip. This is the semantically correct gutter model and rejects
        # text-column/photo edges (non-paper on one side).
        paper_profile: np.ndarray | None = None
        if use_3ch:
            p_strip = remapped[:, p0:p1, 2]
            paper_profile = cv2.GaussianBlur(
                p_strip.mean(axis=0).reshape(1, -1),
                (0, 0),
                sigmaX=max(1.0, 0.004 * bw),
            ).ravel()
            best_value = -1.0
            best_i = -1
            best_balance = 0.0
            best_gap = 0.0
            best_prior = 0.0
            p_n = int(paper_profile.size)
            near_w = max(2, int(round(0.006 * bw)))
            lo_w = max(near_w + 1, int(round(0.020 * bw)))
            hi_w = max(lo_w + 2, int(round(0.055 * bw)))
            i_lo = max(hi_w + 1, int(cx_lo - x))
            i_hi = min(p_n - hi_w - 1, int(cx_hi - x))
            if p_n >= 12 and i_hi > i_lo:
                cs = np.empty(p_n + 1, dtype=np.float64)
                cs[0] = 0.0
                np.cumsum(paper_profile, out=cs[1:])
                idxs = np.arange(i_lo, i_hi, dtype=np.int32)
                c_vals = (cs[idxs + near_w + 1] - cs[idxs - near_w]) / float(
                    2 * near_w + 1
                )
                l_vals = (cs[idxs - lo_w + 1] - cs[idxs - hi_w]) / float(
                    hi_w - lo_w + 1
                )
                r_vals = (cs[idxs + hi_w + 1] - cs[idxs + lo_w]) / float(
                    hi_w - lo_w + 1
                )
                bal_arr = np.minimum(l_vals, r_vals)
                gap_arr = bal_arr - c_vals
                xc_arr = float(x) + idxs.astype(np.float64)
                prior_arr = np.exp(
                    -0.5 * ((xc_arr - prior_center) / max(4.0, bw * prior_sigma)) ** 2
                )
                val_arr = np.where(
                    bal_arr >= GUTTER_PAPER_BALANCE_MIN,
                    gap_arr * prior_arr * slope_w,
                    -1.0,
                )
                k_best = int(np.argmax(val_arr))
                if float(val_arr[k_best]) > best_value:
                    best_value = float(val_arr[k_best])
                    best_i = int(idxs[k_best])
                    best_balance = float(bal_arr[k_best])
                    best_gap = float(gap_arr[k_best])
                    best_prior = float(prior_arr[k_best])
            if best_i >= 0 and best_gap >= GUTTER_PAPER_GAP_MIN:
                gap_strength = float(best_gap * 100.0)
                paper_score = (
                    gap_strength
                    * (0.4 + 0.6 * best_balance)
                    * GUTTER_PAPER_SCORE_WEIGHT
                    * best_prior
                    * slope_w
                )
                raw_candidates.append(
                    {
                        "cue": "paper_gap",
                        "x": float(x + best_i),
                        "slope": slope_f,
                        "strength": gap_strength,
                        "continuity": best_balance,
                        "support": best_balance,
                        "score": float(paper_score),
                        "other_strength": float(best_balance * 100.0),
                        "other_continuity": float(best_balance),
                        "paper_balance": best_balance,
                    }
                )

        # gradient-cue peak on this slope
        idx_g = int(np.argmax(grad_profile * w_col))
        g_strength = float(grad_profile[idx_g] * w_col[idx_g]) / g_min * 100.0
        g_cont = float(p20_g[idx_g]) / max(float(mean_g[idx_g]), 1e-3)
        if g_strength >= GUTTER_GRADIENT_MIN and g_cont >= GUTTER_GRADIENT_CONTINUITY:
            v_peak_at = float(mean_v[idx_g])
            v_strength_at = v_peak_at * float(w_col[idx_g]) / g_min * 100.0
            v_cont_at = (
                float(med_v[idx_g]) / max(v_peak_at, 1e-6) if v_peak_at > 1e-3 else 0.0
            )
            support = g_cont
            has_valley = (
                v_strength_at >= GUTTER_VALLEY_MIN * GUTTER_VALLEY_SUPPORT_MIN_FRAC
                and v_cont_at >= GUTTER_VALLEY_SUPPORT_MIN_CONT
            )
            if has_valley:
                support += (
                    0.18
                    * min(1.0, v_strength_at / max(GUTTER_VALLEY_MIN, 1.0))
                    * min(1.0, v_cont_at)
                )
            g_score = g_strength * support
            if not has_valley:
                # Brightness step with no dark shadow band: very often a
                # text-column / illustration edge rather than the gutter.
                g_score *= GUTTER_GRADIENT_NO_VALLEY_PENALTY
            # Wrong-sign gradient penalty: the true fold is a dark->bright
            # positive gradient (right edge of the shadow). The opposite
            # edge (bright->dark, negative gx) is the left edge of the
            # shadow band and must be rejected.
            g_balance: float | None = None
            if paper_profile is not None:
                g_balance, _ = _paper_gap_metrics(
                    paper_profile, paper_x_start, float(xs0[idx_g]), bw
                )
                if g_balance is not None:
                    if g_balance < 0.30:
                        g_score *= GUTTER_PAPER_LOW_BALANCE_PENALTY
                    elif g_balance < GUTTER_PAPER_BALANCE_MIN:
                        g_score *= GUTTER_PAPER_MID_BALANCE_PENALTY
            raw_candidates.append(
                {
                    "cue": "gradient",
                    "x": float(xs0[idx_g]),
                    "slope": slope_f,
                    "strength": float(g_strength),
                    "continuity": float(g_cont),
                    "support": float(support),
                    "score": float(g_score),
                    "other_strength": float(v_strength_at),
                    "other_continuity": float(v_cont_at),
                    "paper_balance": g_balance,
                }
            )
        # valley-cue peak on this slope
        idx_v = int(np.argmax(mean_v * w_col))
        v_peak = float(mean_v[idx_v])
        v_strength = v_peak * float(w_col[idx_v]) / g_min * 100.0
        v_cont = float(med_v[idx_v]) / max(v_peak, 1e-6) if v_peak > 1e-3 else 0.0
        if v_strength >= GUTTER_VALLEY_MIN and v_cont >= GUTTER_VALLEY_CONTINUITY:
            g_strength_at = float(grad_profile[idx_v] * w_col[idx_v]) / g_min * 100.0
            g_cont_at = float(p20_g[idx_v]) / max(float(mean_g[idx_v]), 1e-3)
            support = v_cont
            if g_strength_at >= GUTTER_GRADIENT_MIN * 0.6 and g_cont_at >= 0.40:
                support += (
                    0.12
                    * min(1.0, g_strength_at / max(GUTTER_GRADIENT_MIN, 1.0))
                    * min(1.0, g_cont_at)
                )
            raw_candidates.append(
                {
                    "cue": "valley",
                    "x": float(xs0[idx_v]),
                    "slope": slope_f,
                    "strength": float(v_strength),
                    "continuity": float(v_cont),
                    "support": float(support),
                    "score": float(v_strength * support * GUTTER_VALLEY_SCORE_WEIGHT),
                    "other_strength": float(g_strength_at),
                    "other_continuity": float(g_cont_at),
                    "paper_balance": (
                        _paper_gap_metrics(
                            paper_profile, paper_x_start, float(xs0[idx_v]), bw
                        )[0]
                        if paper_profile is not None
                        else None
                    ),
                }
            )
        # wide/soft valley: 15-30 px gutter shadow; thin text/photo edges are
        # blurred away, so this is the cue that survives a soft book fold.
        medium = cv2.GaussianBlur(
            strip,
            (0, 0),
            sigmaX=max(4.0, GUTTER_VALLEY_WIDE_SIGMA_FRAC * bw),
            sigmaY=max(2.0, bh * 0.02),
        )
        valley_w = wide - medium
        mean_vw = valley_w.mean(axis=0)
        k50w = (valley_w.shape[0] - 1) // 2
        med_vw = np.partition(valley_w, k50w, axis=0)[k50w]
        idx_vw = int(np.argmax(mean_vw * w_col))
        vw_peak = float(mean_vw[idx_vw])
        vw_strength = vw_peak * float(w_col[idx_vw]) / g_min * 100.0
        vw_cont = float(med_vw[idx_vw]) / max(vw_peak, 1e-6) if vw_peak > 1e-3 else 0.0
        if (
            vw_strength >= GUTTER_VALLEY_WIDE_MIN
            and vw_cont >= GUTTER_VALLEY_WIDE_CONTINUITY
        ):
            vw_balance = None
            g_balance: float | None = None
            if paper_profile is not None:
                vw_balance, _ = _paper_gap_metrics(
                    paper_profile, paper_x_start, float(xs0[idx_vw]), bw
                )
            vw_score = vw_strength * max(0.3, vw_cont) * GUTTER_VALLEY_SCORE_WEIGHT
            if vw_balance is not None and vw_balance < 0.30:
                vw_score *= GUTTER_PAPER_LOW_BALANCE_PENALTY
            raw_candidates.append(
                {
                    "cue": "valley_wide",
                    "x": float(xs0[idx_vw]),
                    "slope": slope_f,
                    "strength": float(vw_strength),
                    "continuity": float(vw_cont),
                    "support": float(max(0.3, vw_cont)),
                    "score": float(vw_score),
                    "other_strength": float(vw_strength),
                    "other_continuity": float(vw_cont),
                    "paper_balance": vw_balance,
                }
            )

    if raw_candidates and notch_x is None and ink_hint is None:
        # Middle fallback: page content exists (so this is a spread), but no
        # confident fold/ink cue. The geometric page-block centre is the best
        # neutral split; it prevents weak text-column gradients from winning.
        raw_candidates.append(
            {
                "cue": "geometry",
                "x": float(geometric_center),
                "slope": float(
                    np.clip(center_slope, -GUTTER_SLOPE_MAX, GUTTER_SLOPE_MAX)
                ),
                "strength": float(GUTTER_GEOMETRIC_STRENGTH),
                "continuity": float(GUTTER_GEOMETRIC_CONTINUITY),
                "support": float(GUTTER_GEOMETRIC_CONTINUITY),
                "score": float(GUTTER_GEOMETRIC_SCORE),
                "other_strength": 0.0,
                "other_continuity": 0.0,
                "paper_balance": None,
            }
        )

    if ink_hint is not None and raw_candidates:
        # The global content-gap centre is a stable, page-relative check. If no
        # slope-aware ink candidate landed near it (slanted gutter), add it as
        # a candidate so a strong text edge cannot win alone.
        near_hint = any(
            cand.get("cue") == "ink_gap"
            and abs(float(cand["x"]) - float(ink_hint[0])) <= 0.01 * bw
            for cand in raw_candidates
        )
        if not near_hint:
            raw_candidates.append(
                {
                    "cue": "ink_gap",
                    "x": float(ink_hint[0]),
                    "slope": 0.0,
                    "strength": float(max(GUTTER_VALLEY_MIN, ink_hint[1] * 100.0)),
                    "continuity": 0.80,
                    "support": 0.80,
                    "score": float(GUTTER_INK_HINT_SCORE),
                    "other_strength": 0.0,
                    "other_continuity": 0.0,
                    "paper_balance": None,
                }
            )

    if not raw_candidates and ink_fallback and center_hint is not None:
        # Second pass: the ink gap says there are two printed blocks and a
        # paper band between them, but no intensity cue fired. Keep a
        # low-confidence line for downstream splitting.
        raw_candidates.append(
            {
                "cue": "ink_gap",
                "x": float(center_hint),
                "slope": 0.0,
                "strength": float(GUTTER_VALLEY_MIN),
                "continuity": 0.55,
                "support": 0.55,
                "score": float(GUTTER_VALLEY_MIN * GUTTER_INK_GAP_SCORE_WEIGHT),
                "other_strength": 0.0,
                "other_continuity": 0.0,
                "paper_balance": None,
            }
        )

    if not raw_candidates:
        # Narrow search found nothing near the prior: fall back to a global
        # search so a genuine gutter/geometry change can be re-acquired.
        if narrow and prior is not None:
            global_result = _spine_detect(
                gray,
                bbox,
                prior=None,
                color_bgr=color_bgr,
                book_mask=book_mask,
                center_hint=center_hint,
                center_slope=center_slope,
            )
            global_result["search"] = "global_fallback"
            global_result["prior_x"] = prior_x
            global_result["prior_slope"] = prior_slope
            return global_result
        empty["search"] = "global"
        empty["prior_x"] = prior_x
        empty["prior_slope"] = prior_slope
        return empty

    # Deduplicate near-identical lines (same x at midpoint and slope) and rank.
    raw_candidates.sort(key=lambda item: float(item["score"]), reverse=True)
    x_tol = max(2.5, 0.012 * bw)
    kept: list[dict[str, Any]] = []
    for cand in raw_candidates:
        duplicate = False
        for prev in kept:
            if (
                abs(float(cand["x"]) - float(prev["x"])) <= x_tol
                and abs(float(cand["slope"]) - float(prev["slope"])) <= 0.012
            ):
                duplicate = True
                break
        if not duplicate:
            kept.append(cand)
    best = dict(kept[0])
    if ink_hint is not None:
        near_ink_raw = next(
            (
                cand
                for cand in raw_candidates
                if cand.get("cue") == "ink_gap"
                and abs(float(cand["x"]) - float(ink_hint[0])) <= 0.02 * bw
            ),
            None,
        )
        fold_best = next((cand for cand in kept if cand.get("cue") == "fold"), None)
        if near_ink_raw is not None and fold_best is not None:
            # Whitespace/content-gap centre is the page junction; the fold cue
            # can sit a few pixels into the right page on flat or warm-paper
            # spreads. Prefer the highest-scoring ink candidate when both agree
            # on the region (check raw_candidates so deduplication against fold
            # at the true slope does not leave only a wrong-slope ink_gap).
            promoted = dict(near_ink_raw)
            promoted["score"] = max(
                float(promoted["score"]), float(fold_best["score"]) + 1.0
            )
            best = promoted
    if best.get("cue") in ("valley", "valley_wide", "fold"):
        refined = _refine_spine_fold(gray, bbox, best)
        if refined is not None:
            best["x"], best["slope"] = refined
            best["fold_refined"] = True
    runner = kept[1] if len(kept) > 1 else None
    margin = (
        (float(best["score"]) - float(runner["score"]))
        / max(float(best["score"]), 1e-6)
        if runner is not None
        else 1.0
    )
    return {
        "best": best,
        "runner": runner,
        "margin": float(max(0.0, min(1.0, margin))),
        "candidates": kept[:5],
        "search": "narrow" if narrow else "global",
        "prior_x": prior_x,
        "prior_slope": prior_slope,
        "geometric_center": float(geometric_center),
        "ink_gap_x": None if ink_hint is None else float(ink_hint[0]),
        "ink_gap_balance": 0.0 if ink_hint is None else float(ink_hint[1]),
        "notch_x": notch_x,
        "notch_depth": float(notch_depth),
    }


def _refine_spine_fold(
    gray: np.ndarray,
    bbox: tuple[int, int, int, int],
    anchor: dict[str, Any],
) -> Optional[tuple[float, float]]:
    """Snap a valley-cue gutter anchor onto the bright-side fold edge.

    The darkest valley column sits inside the left page's curved inner margin
    (live: x=264/560=0.471), roughly 10 px left of the visual page fold
    (x~275/560=0.491) where the shadow rises into the bright right page.
    Sample the strongest positive horizontal gradient in a narrow window to
    the right of the valley line on many rows, fit a robust line, and return
    the refined (x_mid, slope). Returns None when the fit is not trustworthy.
    """
    h, w = gray.shape[:2]
    x, y, bw, bh = bbox
    x_mid = float(anchor["x"])
    slope = float(anchor["slope"])
    y_mid = y + bh * 0.5
    y0 = max(0, int(y + bh * 0.13))
    y1 = min(h, int(y + bh * 0.87))
    if y1 - y0 < 20 or bw < 20:
        return None
    blur = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), sigmaX=2.0, sigmaY=0.8)
    gx = cv2.Sobel(blur, cv2.CV_32F, 1, 0, ksize=3)
    off_lo = -SPINE_FOLD_BACK_FRAC * bw
    off_hi = SPINE_FOLD_FWD_FRAC * bw
    points: list[tuple[float, float]] = []
    rows_sampled = 0
    for row in range(y0, y1, 2):
        rows_sampled += 1
        xpred = x_mid + slope * (row - y_mid)
        lo = max(0, int(round(xpred + off_lo)))
        hi = min(w - 1, int(round(xpred + off_hi)) + 1)
        if hi - lo < 5:
            continue
        seg = gx[row, lo:hi]
        k = int(np.argmax(seg))
        val = float(seg[k])
        if val < SPINE_FOLD_GRAD_MIN:
            continue
        if 0 < k < len(seg) - 1:
            left = float(seg[k - 1])
            right = float(seg[k + 1])
            denom = left - 2.0 * val + right
            sub = 0.5 * (left - right) / denom if abs(denom) > 1e-5 else 0.0
            sub = float(np.clip(sub, -0.5, 0.5))
        else:
            sub = 0.0
        points.append((float(lo + k) + sub, float(row)))
    if len(points) < max(10, int(round(rows_sampled * SPINE_FOLD_MIN_INLIER_FRAC))):
        return None
    pts = np.asarray(points, np.float32)
    line = _ransac_line(pts, tol=SPINE_FOLD_TOL, iters=200, seed=37)
    if line is None:
        return None
    p0, direction, inliers = line
    vx, vy = float(direction[0]), float(direction[1])
    if abs(vy) < 1e-4:
        return None
    if inliers < max(10, int(round(rows_sampled * SPINE_FOLD_MIN_INLIER_FRAC))):
        return None
    ref_slope = vx / vy
    if abs(ref_slope) > GUTTER_SLOPE_MAX:
        return None
    ref_x = float(p0[0]) + ref_slope * (y_mid - float(p0[1]))
    if not np.isfinite(ref_x) or abs(ref_x - x_mid) > max(12.0, 0.07 * bw):
        return None
    return ref_x, ref_slope
