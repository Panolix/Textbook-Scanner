"""Conservative, measurable curl correction without changing page content.

Text baselines provide evidence, not a guarantee. A candidate must preserve the
canvas, have a regular smooth mapping and pass independent readability checks.
"""

from __future__ import annotations

import csv
import math
import re
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .. import gpu, settings
from ..models import bundled_rapidocr_rec_type
from .layout_guard import (
    detect_straight_chains,
    graphic_integrity_violation,
    rotated_boxed_text_layout,
)

ANALYSIS_LONG_EDGE = 1600


@dataclass
class TextLine:
    x: np.ndarray
    y: np.ndarray
    polynomial: np.ndarray
    width: float
    middle_y: float
    curvature: float
    residual: float
    # Glyph-component bounding box in analysis-image pixels. ``x``/``y`` are
    # binned medians and can sit well inside the real line ends, so edge-clip
    # checks use these exact extents instead.
    x_min: float = 0.0
    x_max: float = 0.0
    y_min: float = 0.0
    y_max: float = 0.0
    members: int = 0


def analysis_image(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    scale = min(1.0, ANALYSIS_LONG_EDGE / max(h, w))
    if scale == 1:
        return image
    return cv2.resize(
        image, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA
    )


def text_lines(
    image: np.ndarray,
    *,
    min_width_frac: float = 0.28,
    min_members: int = 18,
    adaptive_bins: bool = False,
) -> list[TextLine]:
    """Group small glyph-like components; reject large figures and short labels.

    Default thresholds target long full-width textbook lines. The keyword-only
    arguments expose a narrower-line mode (``min_width_frac=0.15``,
    ``min_members=10``, ``adaptive_bins=True``) used by
    ``inclusive_text_lines`` to add multi-column and sidebar baselines without
    discarding the conservative fits for long lines.
    """
    h, w = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    ink = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 41, 12
    )
    _, labels, stats, centres = cv2.connectedComponentsWithStats(ink, 8)
    widths = stats[:, cv2.CC_STAT_WIDTH]
    heights = stats[:, cv2.CC_STAT_HEIGHT]
    areas = stats[:, cv2.CC_STAT_AREA]
    density = areas / np.maximum(widths * heights, 1)
    keep = (
        (heights >= 4)
        & (heights <= max(16, h * 0.028))
        & (widths >= 1)
        & (widths <= heights * 2.5)
        & (areas >= 5)
        & (density >= 0.12)
        & (density <= 0.95)
    )
    keep[0] = False
    indices = np.flatnonzero(keep)
    if len(indices) < 150:
        return []
    glyph_ink = keep[labels].astype(np.uint8) * 255
    glyph_height = float(np.median(heights[indices]))
    joined = cv2.dilate(
        glyph_ink, np.ones((3, max(9, round(glyph_height * 2))), np.uint8)
    )
    _, line_labels, line_stats, _ = cv2.connectedComponentsWithStats(joined, 8)
    cx = np.clip(np.rint(centres[indices, 0]).astype(int), 0, w - 1)
    cy = np.clip(np.rint(centres[indices, 1]).astype(int), 0, h - 1)
    groups = line_labels[cy, cx]
    result = []
    for label in np.unique(groups):
        if label == 0:
            continue
        x0, y0, line_width, line_height, _ = line_stats[label]
        members = indices[groups == label]
        if (
            len(members) < min_members
            or line_width < w * min_width_frac
            # A strongly curled single line has a tall bounding box; merged
            # adjacent lines are rejected later by the baseline residual test.
            or line_height > max(glyph_height * 8, h * 0.10)
            or line_width / max(line_height, 1) < 4
        ):
            continue
        x = centres[members, 0]
        bottom = stats[members, cv2.CC_STAT_TOP] + stats[members, cv2.CC_STAT_HEIGHT]
        # Median character bottoms in bins suppress ascenders/descenders and
        # avoid letting a single letter dictate an entire line's bend.
        if adaptive_bins:
            n_bins = int(np.clip(len(members) // 2, 7, 14))
            min_points = max(5, min(8, n_bins - 3))
            good_min = None
        else:
            # Original default detector: 14 bin edges (13 bins).
            n_bins = 13
            min_points = 8
            good_min = 7
        edges = np.linspace(x.min(), x.max() + 0.01, n_bins + 1)
        points = [
            (
                float(np.median(x[(x >= a) & (x < b)])),
                float(np.median(bottom[(x >= a) & (x < b)])),
            )
            for a, b in zip(edges[:-1], edges[1:])
            if int(((x >= a) & (x < b)).sum()) >= 2
        ]
        if len(points) < min_points:
            continue
        points = np.asarray(points)
        gx = points[:, 0] / max(w - 1, 1) * 2 - 1
        yy = points[:, 1]
        poly2 = np.polyfit(gx, yy, 2)
        for _ in range(2):
            errors = yy - np.polyval(poly2, gx)
            good = np.abs(errors) <= max(1.5, float(np.median(np.abs(errors))) * 2.5)
            threshold = max(5, len(points) - 2) if good_min is None else good_min
            if int(good.sum()) < threshold:
                break
            poly2 = np.polyfit(gx[good], yy[good], 2)
        res2 = float(np.median(np.abs(yy - np.polyval(poly2, gx))))
        c3 = 0.0
        if len(points) >= 10 and (gx.max() - gx.min()) >= 1.1:
            poly3 = np.polyfit(gx, yy, 3)
            for _ in range(2):
                err3 = yy - np.polyval(poly3, gx)
                good3 = np.abs(err3) <= max(1.5, float(np.median(np.abs(err3))) * 2.5)
                if int(good3.sum()) < 8:
                    break
                poly3 = np.polyfit(gx[good3], yy[good3], 3)
            res3 = float(np.median(np.abs(yy - np.polyval(poly3, gx))))
            # Only attribute asymmetric cubic curl when degree-3 genuinely improves fit
            # beyond degree-2, keeping poly2[0] uncorrupted on symmetric/local curves.
            if res3 < res2 * 0.75 and abs(poly3[0]) <= 35.0:
                c3 = float(poly3[0])
                residual = res3
                polynomial = poly3
            else:
                residual = res2
                polynomial = np.r_[0.0, poly2]
        else:
            residual = res2
            polynomial = np.r_[0.0, poly2]
        if residual > max(1.5, glyph_height * 0.25):
            continue
        sample_gx = np.linspace(float(gx.min()), float(gx.max()), 25)
        curve_y = np.polyval(polynomial, sample_gx)
        chord = np.interp(
            sample_gx, [sample_gx[0], sample_gx[-1]], [curve_y[0], curve_y[-1]]
        )
        curvature = float(np.max(np.abs(curve_y - chord)))
        if c3 == 0.0:
            polynomial = np.r_[0.0, poly2]
        member_left = float(np.min(centres[members, 0] - widths[members] / 2.0))
        member_right = float(np.max(centres[members, 0] + widths[members] / 2.0))
        member_top = float(np.min(stats[members, cv2.CC_STAT_TOP]))
        member_bottom = float(np.max(bottom))
        result.append(
            TextLine(
                points[:, 0],
                yy,
                polynomial,
                float(line_width / w),
                float(np.median(yy) / h),
                curvature,
                residual,
                member_left,
                member_right,
                member_top,
                member_bottom,
                int(len(members)),
            )
        )
    return result


def _relaxed_text_lines(image: np.ndarray) -> list[TextLine]:
    """Narrow-column/sparse-page detector used by the inclusive line set."""
    return text_lines(image, min_width_frac=0.15, min_members=10, adaptive_bins=True)


def _line_x_span(line: TextLine) -> tuple[float, float]:
    xs = np.asarray(getattr(line, "x", ()), dtype=np.float64).ravel()
    if xs.size >= 2:
        return float(xs.min()), float(xs.max())
    return 0.0, 1.0


def _same_physical_line(a: TextLine, b: TextLine, height: int) -> bool:
    ax0, ax1 = _line_x_span(a)
    bx0, bx1 = _line_x_span(b)
    overlap = min(ax1, bx1) - max(ax0, bx0)
    if overlap <= 0.0:
        return False
    span_a = max(ax1 - ax0, 1.0)
    span_b = max(bx1 - bx0, 1.0)
    if overlap / min(span_a, span_b) < 0.5:
        return False
    return abs(float(a.middle_y) - float(b.middle_y)) * height <= max(
        4.0, height * 0.004
    )


def inclusive_text_lines(image: np.ndarray) -> list[TextLine]:
    """All usable text baselines, including narrow columns and sidebars.

    Long full-width lines keep the conservative default detector's fits; extra
    lines from the relaxed narrow-column detector are appended only when they
    do not duplicate an already detected physical line (same vertical position
    and overlapping horizontal span). This prevents narrow columns from being
    invisible to mesh fitting and to the independent geometry guards.
    """
    strict = text_lines(image)
    relaxed = _relaxed_text_lines(image)
    if not strict:
        return relaxed
    if not relaxed:
        return strict
    height = image.shape[0]
    extras = [
        line
        for line in relaxed
        if not any(_same_physical_line(line, s, height) for s in strict)
    ]
    return strict + extras


def curl_score(lines: list[TextLine]) -> float:
    if not lines:
        return 0.0
    # The upper quartile remains sensitive to gutter/top curl without allowing
    # one decorative heading to overrule a full page of straight body text.
    values = sorted(line.curvature for line in lines)
    return float(np.median(values[max(0, len(values) * 3 // 4) :]))


def _line_geometry_rows(lines: list[TextLine], width: int) -> list[dict]:
    """Per-line horizontal deviation metrics in degrees, normalized by span."""
    page_w = max(int(width) - 1, 1)
    rows: list[dict] = []
    for line in lines:
        coef = np.asarray(line.polynomial, dtype=np.float64)
        xs = np.asarray(getattr(line, "x", ()), dtype=np.float64).ravel()
        if xs.size >= 2:
            x0, x1 = float(xs.min()), float(xs.max())
        else:
            x0, x1 = 0.0, float(page_w)
        span = x1 - x0
        if not np.isfinite(span) or span < 1.0:
            continue
        gx0 = x0 / page_w * 2.0 - 1.0
        gx1 = x1 / page_w * 2.0 - 1.0
        sample_gx = np.linspace(gx0, gx1, 21)
        values = np.polyval(coef, sample_gx)
        rms = float(np.sqrt(np.mean((values - float(np.mean(values))) ** 2)))
        chord = np.interp(sample_gx, [gx0, gx1], [values[0], values[-1]])
        rows.append(
            {
                "x0": x0 / page_w,
                "x1": x1 / page_w,
                "x_mid": (x0 + x1) * 0.5 / page_w,
                "w": float(line.width),
                "ang": math.degrees(math.atan2(float(values[-1] - values[0]), span)),
                "dev": math.degrees(rms / span),
                "curv": float(line.curvature),
                "curv_deg": math.degrees(float(np.max(np.abs(values - chord))) / span),
                "mean_y": float(line.middle_y),
            }
        )
    return rows


def _derive_columns(rows: list[dict], gap_frac: float = 0.35) -> list[dict]:
    """Group line midpoints into columns separated by horizontal gaps."""
    if not rows:
        return []
    median_width = float(np.median([row["w"] for row in rows]))
    gap = max(0.05, gap_frac * median_width)
    ordered = sorted(rows, key=lambda row: row["x_mid"])
    groups = [[ordered[0]]]
    for row in ordered[1:]:
        if row["x_mid"] - groups[-1][-1]["x_mid"] > gap:
            groups.append([row])
        else:
            groups[-1].append(row)
    columns = []
    for group in groups:
        xs = np.asarray([row["x_mid"] for row in group], dtype=np.float64)
        columns.append(
            {
                "lo": float(xs.min()),
                "hi": float(xs.max()),
                "center": float(np.median(xs)),
                "n": len(group),
            }
        )
    return columns


def _column_geometry(rows: list[dict], columns: list[dict]) -> list[dict]:
    stats: list[dict] = []
    for column in columns:
        lo = column["lo"] - 0.04
        hi = column["hi"] + 0.04
        subset = [row for row in rows if lo <= row["x_mid"] <= hi]
        if not subset:
            stats.append({"n": 0})
            continue
        angles = np.asarray([row["ang"] for row in subset], dtype=np.float64)
        devs = np.asarray([row["dev"] for row in subset], dtype=np.float64)
        curvs = np.asarray([row["curv"] for row in subset], dtype=np.float64)
        stats.append(
            {
                "n": len(subset),
                "signed_med": float(np.median(angles)),
                "abs_med": float(np.median(np.abs(angles))),
                "abs_p90": float(np.percentile(np.abs(angles), 90)),
                "dev_mean": float(np.mean(devs)),
                "dev_p90": float(np.percentile(devs, 90)),
                "curv_p90": float(np.percentile(curvs, 90)),
            }
        )
    return stats


def _geometry_report(lines: list[TextLine], width: int, height: int) -> dict:
    """Whole-page and per-column baseline geometry on all detected lines."""
    rows = _line_geometry_rows(lines, width)
    if not rows:
        return {
            "n": 0,
            "rows": [],
            "columns": [],
            "col_stats": [],
            "dev_mean": 0.0,
            "dev_p90": 0.0,
            "tilt_p90": 0.0,
            "signed_med": 0.0,
            "curv_med": 0.0,
            "curv_p90": 0.0,
            "curv_deg_p90": 0.0,
            "curv_score": 0.0,
            "curved_lines": 0,
            "curved_lines_deg": 0,
            "ptp_y": 0.0,
            "worst_col_dev": 0.0,
        }
    del height
    angles = np.asarray([row["ang"] for row in rows], dtype=np.float64)
    abs_angles = np.abs(angles)
    devs = np.asarray([row["dev"] for row in rows], dtype=np.float64)
    curvs = np.asarray([row["curv"] for row in rows], dtype=np.float64)
    curv_degrees = np.asarray([row["curv_deg"] for row in rows], dtype=np.float64)
    columns = _derive_columns(rows)
    col_stats = _column_geometry(rows, columns)
    multi_line_cols = [stat["dev_p90"] for stat in col_stats if stat.get("n", 0) >= 3]
    return {
        "n": len(rows),
        "rows": rows,
        "columns": columns,
        "col_stats": col_stats,
        "dev_mean": float(np.mean(devs)),
        "dev_p90": float(np.percentile(devs, 90)),
        "tilt_p90": float(np.percentile(abs_angles, 90)),
        "signed_med": float(np.median(angles)),
        "curv_med": float(np.median(curvs)),
        "curv_p90": float(np.percentile(curvs, 90)),
        "curv_deg_p90": float(np.percentile(curv_degrees, 90)),
        "curv_score": float(curl_score(lines)),
        "curved_lines": int(sum(1 for value in curvs if value >= 1.2)),
        "curved_lines_deg": int(sum(1 for value in curv_degrees if value >= 0.05)),
        "ptp_y": float(np.ptp([row["mean_y"] for row in rows])),
        "worst_col_dev": (
            float(max(multi_line_cols))
            if multi_line_cols
            else float(np.percentile(devs, 90))
        ),
    }


def _intentionally_rotated_layout(
    report: dict, chains: list[dict] | None = None
) -> bool:
    """Detect printed blocks placed at opposing angles (e.g., sticky notes).

    A flat page can contain collateral intentionally arranged at different
    orientations. Flattening every baseline to horizontal would then rotate
    text inside those blocks and bend their straight borders. When the
    baseline angles split into two substantial clusters on opposite sides of
    horizontal (at least 4 lines each, medians <= -2 and >= +2 degrees), the
    orientation difference is layout content rather than page curl.
    """
    angles = sorted(float(row["ang"]) for row in report.get("rows", ()))
    n = len(angles)
    if n < 8:
        return False
    prefix = 0.0
    prefix_sq = 0.0
    total = sum(angles)
    total_sq = sum(value * value for value in angles)
    best: tuple[float, int] | None = None
    for index in range(1, n):
        value = angles[index - 1]
        prefix += value
        prefix_sq += value * value
        left_n = index
        right_n = n - index
        if left_n < 4 or right_n < 4:
            continue
        right_sum = total - prefix
        left_sse = prefix_sq - prefix * prefix / left_n
        right_sse = total_sq - prefix_sq - right_sum * right_sum / right_n
        sse = left_sse + right_sse
        if best is None or sse < best[0]:
            best = (sse, index)
    if best is None:
        return False
    split = best[1]
    negative_med = float(np.median(angles[:split]))
    positive_med = float(np.median(angles[split:]))
    if not (negative_med <= -2.0 and positive_med >= 2.0):
        return False
    rows = list(report.get("rows") or ())
    # Rigidly rotated printed blocks have straight baselines, and their
    # opposing orientations are discontinuous layout structure rather than a
    # single smooth page-curl field. A strong bowl curl can also produce
    # opposing column angles, so require both straight lines and a spatial
    # angle pattern that a smooth quadratic field cannot explain.
    curvatures = np.asarray(
        [float(row.get("curv_deg", 0.0)) for row in rows], dtype=np.float64
    )
    if curvatures.size != n:
        return False
    curv_med = float(np.median(curvatures))
    if curv_med > 0.22:
        return False
    straight_frac = float(np.mean(curvatures <= 0.25))
    if straight_frac < 0.55:
        return False
    # Designed boxed/note layouts also contain straight printed rules or box
    # borders (verified straight edges). Genuine bowl curl bends those edges,
    # so a page with fewer than two verified straight chains is left for the
    # flattening path (or its normal guards) instead of being waved off.
    if chains is not None and len(chains) < 2:
        return False
    # Extremely straight, high-precision baselines are already unambiguous
    # rigid printed blocks (e.g. two clean notes with no other text).
    if curv_med <= 0.08 and straight_frac >= 0.60:
        return True
    xs = np.asarray([float(row["x_mid"]) for row in rows], dtype=np.float64)
    ys = np.asarray([float(row["mean_y"]) for row in rows], dtype=np.float64)
    angle_arr = np.asarray([float(row["ang"]) for row in rows], dtype=np.float64)
    weights = np.asarray(
        [max(0.15, float(row.get("w", 0.0))) for row in rows], dtype=np.float64
    )
    design = np.column_stack(
        [
            np.ones(n),
            xs,
            ys,
            xs * xs,
            xs * ys,
            ys * ys,
        ]
    )
    try:
        coef, *_ = np.linalg.lstsq(
            design * weights[:, None], angle_arr * weights, rcond=None
        )
    except np.linalg.LinAlgError:
        return False
    residual = angle_arr - design @ coef
    rms_xy = float(np.sqrt(np.mean(residual * residual)))
    tilt90 = float(np.percentile(np.abs(angle_arr), 90))
    if tilt90 <= 1e-6 or rms_xy < 0.14 * tilt90:
        return False
    return True


def _geometry_gate(
    before: dict, chains: list[dict] | None = None
) -> tuple[str, str] | None:
    """Early exit states shared by smart and verification paths."""
    if before["n"] < SPARSE_MIN_LINES:
        return "skipped", "insufficient_text_baselines"
    if _intentionally_rotated_layout(before, chains):
        return "flat", "intentional_rotated_layout"
    if before["n"] < 12:
        # Sparse pages (letters, large-print books) need baselines spread
        # vertically and are validated with leave-one-line-out generalization.
        if before["ptp_y"] < SPARSE_MIN_VERTICAL_SPREAD:
            return "skipped", "insufficient_text_baselines"
        if (
            before["dev_mean"] < 0.075
            and before["dev_p90"] < 0.17
            and before["tilt_p90"] < 0.65
        ):
            return "flat", "no_meaningful_curl"
        return None
    if (
        before["curv_score"] < 1.2
        and before["dev_mean"] < 0.075
        and before["dev_p90"] < 0.17
        and before["tilt_p90"] < 0.65
    ):
        return "flat", "no_meaningful_curl"
    if before["curved_lines_deg"] < 6 or before["ptp_y"] < 0.25:
        return "review", "curl_evidence_too_local"
    return None


def _geometry_rejection(before: dict, after: dict) -> str | None:
    """Reject a candidate that worsens any detected region or loses lines.

    Thresholds are in baseline-angle degrees (normalized by each line's true
    horizontal span) so narrow columns and short baselines count as much as
    full-width text. Every pre-existing multi-line column must keep its lines,
    its deviation tail and its median alignment.
    """
    if before["n"] >= 12:
        min_after = max(12, int(before["n"] * 0.85))
    else:
        min_after = max(5, int(round(before["n"] * 0.80)))
    if after["n"] < min_after:
        return "text_lines_lost"
    if not (
        after["dev_mean"] <= before["dev_mean"] * 0.92
        and before["dev_mean"] - after["dev_mean"] >= 0.015
    ):
        return "no_stable_straightness_improvement"
    if after["dev_p90"] > before["dev_p90"] + 0.10:
        return "line_deviation_worse"
    # Curvature is judged as chord deviation angle (degrees of bow normalized
    # by each line's horizontal span), not raw pixels, so narrow lines and
    # large-tilt pages are not falsely rejected. On very skewed pages a large
    # reduction in overall deviation/tilt may leave a modest residual angular
    # bow; allow that when the flattening gain is decisive and the residual
    # angular curvature stays bounded.
    if after["curv_deg_p90"] > before["curv_deg_p90"] + 0.45:
        strong_flatten = (
            after["dev_mean"] <= before["dev_mean"] * 0.55
            and after["tilt_p90"] <= before["tilt_p90"] * 0.55
            and after["curv_deg_p90"] <= max(before["curv_deg_p90"] + 0.45, 1.45)
        )
        if not strong_flatten:
            return "curvature_worse"
    if after["tilt_p90"] > before["tilt_p90"] + 0.35:
        return "line_alignment_worse"
    if abs(after["signed_med"]) > abs(before["signed_med"]) + 0.45:
        return "line_alignment_worse"
    after_cols = _column_geometry(after["rows"], before["columns"])
    for before_col, after_col in zip(before["col_stats"], after_cols):
        if before_col.get("n", 0) < 3:
            continue
        if after_col.get("n", 0) < max(2, int(before_col["n"] * 0.55)):
            return "column_lines_lost"
        if after_col.get("dev_p90", 99.0) > before_col["dev_p90"] + 0.15:
            return "column_deviation_worse"
        if after_col.get("abs_med", 99.0) > before_col["abs_med"] + 0.30:
            return "column_alignment_worse"
    return None


_MESH_KNOTS = 13
_MESH_RIDGE = 1e-5
_MESH_SMOOTH = 1e-4
_CHAIN_WEIGHT = 8.0
SPARSE_MIN_LINES = 6
SPARSE_MIN_VERTICAL_SPREAD = 0.20
_SPARSE_RIDGE_SCALE = 2.0
_SPARSE_SMOOTH_SCALE = 1.5


def _mesh_horizontal_bases(gx: np.ndarray, knots: int = _MESH_KNOTS) -> np.ndarray:
    """Localized smooth horizontal cubic B-spline basis functions.

    Knots span ``[-1, 1]`` with compact support (about one sixth of the page
    width), so the fitted vertical field can follow curvature and tilt
    independently on multi-column pages right up to text columns near the page
    margins. Frame edges are fixed by an explicit boundary penalty in the fit
    (plus the border taper), which keeps the field smooth all the way to the
    margin instead of starving edge columns of displacement.
    """
    gx = np.asarray(gx, dtype=np.float64).ravel()
    spacing = 2.0 / (knots - 1)
    centers = np.linspace(-1.0, 1.0, knots)
    u = (gx[:, None] - centers[None, :]) / spacing
    au = np.abs(u)
    basis = np.zeros_like(u)
    inner = au <= 1.0
    basis[inner] = (2.0 / 3.0) - au[inner] ** 2 + 0.5 * au[inner] ** 3
    outer = (au > 1.0) & (au < 2.0)
    basis[outer] = ((2.0 - au[outer]) ** 3) / 6.0
    return basis


def baseline_mesh(
    lines: list[TextLine],
    shape: tuple[int, int],
    side: str = "single",
    *,
    tilt_preserve: float = 0.0,
    min_lines: int = 12,
    straight_chains: list[dict] | None = None,
    chain_weight: float = _CHAIN_WEIGHT,
) -> np.ndarray | None:
    """Smooth vertical displacement surface fitted across all detected baselines.

    Each baseline is fitted toward the horizontal (its own mean height), so the
    localized 13-knot cubic B-spline surface flattens curl and residual local
    tilt jointly across every column, including narrow ones. ``tilt_preserve``
    in ``[0, 1]`` optionally retains that fraction of each line's chord tilt
    (``1`` reproduces a curvature-only chord-preserving fit); the default fully
    flattens baselines so no column is left tilted relative to its neighbours.
    IRLS down-weights outlier baselines and ridge/smoothness penalties keep the
    field regular and the frame edges fixed. When ``straight_chains`` are
    supplied, any long straight rule/border that the unconstrained fit would
    visibly bow is additionally constrained to stay straight (tilt/translation
    remain free), which prevents wavy graphics on otherwise well-behaved pages.
    """
    del side  # retained for API compatibility; the flexible basis needs no side prior
    h, w = shape
    if len(lines) < min_lines or h < 8 or w < 8:
        return None
    sparse = len(lines) < 12

    # A cubic vertical mode captures pages bent differently at the top, middle
    # and bottom (S-curves / lifted corners). Only enable it when enough
    # baselines span the page height to identify the mode safely; sparse pages
    # stay quadratic with stronger regularization.
    y_values = [line.middle_y for line in lines]
    use_cubic = bool(np.ptp(y_values) >= 0.35 and not sparse)
    n_h = _MESH_KNOTS
    n_y = 4 if use_cubic else 3
    n_params = n_h * n_y
    blocks = []
    rhss = []
    line_weights = []
    preserve = float(np.clip(tilt_preserve, 0.0, 1.0))
    for line in lines:
        gx = line.x / max(w - 1, 1) * 2.0 - 1.0
        if len(gx) < 3 or float(np.ptp(gx)) < 1e-4:
            continue
        gy = line.middle_y * 2.0 - 1.0
        yy = line.y
        hb = _mesh_horizontal_bases(gx)
        basis_lin = np.column_stack([np.ones_like(gx), gx])
        q_orth, _ = np.linalg.qr(basis_lin)
        baseline = q_orth @ (q_orth.T @ yy)
        const_part = float(np.mean(baseline))
        slope_part = baseline - const_part
        target = (yy - const_part) - preserve * slope_part
        scale_pts = 1.0 / max(1.0, len(gx) ** 0.5)
        yb = np.array([1.0, gy, gy * gy, gy**3][:n_y], dtype=np.float64)
        x_i = np.einsum("kh,y->khy", hb, yb).reshape(len(gx), n_params) * scale_pts
        blocks.append(x_i)
        rhss.append(target * scale_pts)
        line_weights.append(max(0.2, float(line.width)))
    if not blocks:
        return None

    total_w = max(1.0, float(sum(line_weights)))
    ridge_scale = _SPARSE_RIDGE_SCALE if sparse else 1.0
    smooth_scale = _SPARSE_SMOOTH_SCALE if sparse else 1.0
    ridge = np.zeros((n_params, n_params), dtype=np.float64)
    for k in range(n_h):
        for y in range(n_y):
            idx = k * n_y + y
            ridge[idx, idx] += _MESH_RIDGE * (1.0 + 4.0 * y) * ridge_scale
    smooth = np.zeros((n_params, n_params), dtype=np.float64)
    if _MESH_SMOOTH > 0.0 and n_h >= 4:
        for y in range(n_y):
            second_diff = np.zeros((n_h - 2, n_params), dtype=np.float64)
            for i in range(n_h - 2):
                second_diff[i, i * n_y + y] = 1.0
                second_diff[i, (i + 1) * n_y + y] = -2.0
                second_diff[i, (i + 2) * n_y + y] = 1.0
            smooth += _MESH_SMOOTH * smooth_scale * (second_diff.T @ second_diff)
    reg_base = (ridge + smooth) * total_w
    # Pin the fitted field at the left/right frame edges without suppressing
    # the basis functions near the margins (which would force huge coefficients
    # and steep gradients under edge columns of text).
    edge_basis = _mesh_horizontal_bases(np.array([-1.0, 1.0]))
    edge_penalty = edge_basis.T @ edge_basis
    for y in range(n_y):
        for i in range(n_h):
            if edge_penalty[i].any():
                for j in range(n_h):
                    if edge_penalty[i, j]:
                        reg_base[i * n_y + y, j * n_y + y] += (
                            100.0 * total_w * edge_penalty[i, j]
                        )

    # Candidate straight structural lines (rules, borders, photo edges). Each
    # term penalises the non-affine part of the displacement along the chain so
    # the line can translate/tilt freely but cannot bow.
    chain_terms: list[tuple[np.ndarray, np.ndarray, np.ndarray, float]] = []
    if straight_chains and chain_weight > 0.0:
        for chain in straight_chains:
            xs_c = np.asarray(chain["xs"], dtype=np.float64)
            ys_c = np.asarray(chain["ys"], dtype=np.float64)
            if len(xs_c) < 8:
                continue
            angle = float(chain.get("angle", 0.0))
            cos_abs = abs(float(np.cos(np.radians(angle))))
            if cos_abs < 0.25:
                continue
            stride = max(1, len(xs_c) // 64)
            xn = xs_c[::stride]
            yn = ys_c[::stride]
            m = len(xn)
            if m < 6:
                continue
            gx_c = xn / max(w - 1, 1) * 2.0 - 1.0
            gy_c = yn / max(h - 1, 1) * 2.0 - 1.0
            hb_c = _mesh_horizontal_bases(gx_c)
            yb_c = np.stack([np.ones(m), gy_c, gy_c * gy_c, gy_c**3], axis=0)[:n_y]
            xc = np.einsum("mk,ym->mky", hb_c, yb_c).reshape(m, n_params) / np.sqrt(m)
            t = np.linspace(-1.0, 1.0, m)
            p_aff = np.column_stack([np.ones(m), t])
            q_aff, _ = np.linalg.qr(p_aff)
            cc = xc - q_aff @ (q_aff.T @ xc)
            length_scale = min(1.5, max(0.5, float(chain.get("length", 200.0)) / 250.0))
            wmat = chain_weight * length_scale * (cos_abs**2) * (cc.T @ cc)
            chain_terms.append((wmat, xs_c, ys_c, float(chain.get("rms", 0.0))))

    weights = np.array(line_weights, dtype=np.float64)
    theta = np.zeros(n_params, dtype=np.float64)
    for _ in range(4):
        gram = reg_base.copy()
        rhs = np.zeros(n_params, dtype=np.float64)
        for x_i, y_i, wi in zip(blocks, rhss, weights):
            gram += wi * (x_i.T @ x_i)
            rhs += wi * (x_i.T @ y_i)
        try:
            theta = np.linalg.solve(gram, rhs)
        except np.linalg.LinAlgError:
            return None
        errors = np.array(
            [
                float(np.median(np.abs(y_i - x_i @ theta)))
                for x_i, y_i in zip(blocks, rhss)
            ]
        )
        scale = max(0.3, float(np.median(errors)) * 1.5)
        weights = np.array(line_weights, dtype=np.float64) / np.maximum(
            1.0, errors / (scale * 2.0)
        )

    gh, gw = max(64, h // 8), max(48, w // 8)
    gy_grid = np.linspace(-1.0, 1.0, gh)
    gx_grid = np.linspace(-1.0, 1.0, gw)
    hb_grid = _mesh_horizontal_bases(gx_grid)
    ys = np.linspace(0.0, h - 1.0, gh)
    protected = max(2, round(min(w, h) * 0.0125))
    edge_rows = max(2, gh // 20)

    def _vertical_taper(dist: np.ndarray, edge_disp: float) -> np.ndarray:
        depth = max(h * 0.04, 2.2 * edge_disp / 0.30, 12.0)
        factor = np.clip((dist - protected) / depth, 0.0, 1.0)
        return factor * factor * (3.0 - 2.0 * factor)

    def _render(theta_vec: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        theta_m = theta_vec.reshape(n_h, n_y)
        gy_grid_arr = gy_grid[None, :]
        vertical = theta_m[:, 0:1] + theta_m[:, 1:2] * gy_grid_arr
        if n_y >= 3:
            vertical = vertical + theta_m[:, 2:3] * (gy_grid_arr**2)
        if n_y >= 4:
            vertical = vertical + theta_m[:, 3:4] * (gy_grid_arr**3)
        raw = (hb_grid @ vertical).T.astype(np.float32)
        # Smoothly preserve all four frame edges without a steep interior
        # pincushion pinch. Strong warps need a longer vertical taper so the
        # taper itself does not exceed the mesh safety gradient limit.
        top_disp = float(np.max(np.abs(raw[:edge_rows, :])))
        bottom_disp = float(np.max(np.abs(raw[-edge_rows:, :])))
        taper = _vertical_taper(ys, top_disp) * _vertical_taper(
            (h - 1.0) - ys, bottom_disp
        )
        out = (raw * taper[:, None]).astype(np.float32)
        # The boundary penalty keeps these columns near zero; pin every frame
        # edge exactly so remapping never moves the canvas boundary.
        out[0, :] = 0.0
        out[-1, :] = 0.0
        out[:, 0] = 0.0
        out[:, -1] = 0.0
        return out, raw

    def _chain_bow(raw_field: np.ndarray, xs: np.ndarray, ys_c: np.ndarray):
        gh_, gw_ = raw_field.shape
        fx = xs / max(w - 1, 1) * (gw_ - 1)
        fy = ys_c / max(h - 1, 1) * (gh_ - 1)
        x0 = np.clip(np.floor(fx).astype(int), 0, gw_ - 1)
        y0 = np.clip(np.floor(fy).astype(int), 0, gh_ - 1)
        x1 = np.minimum(x0 + 1, gw_ - 1)
        y1 = np.minimum(y0 + 1, gh_ - 1)
        wa = fx - x0
        wb = fy - y0
        dyv = (
            raw_field[y0, x0] * (1.0 - wa) * (1.0 - wb)
            + raw_field[y0, x1] * wa * (1.0 - wb)
            + raw_field[y1, x0] * (1.0 - wa) * wb
            + raw_field[y1, x1] * wa * wb
        )
        t = np.linspace(-1.0, 1.0, len(xs))
        p = np.column_stack([np.ones(len(xs)), t])
        coef, *_ = np.linalg.lstsq(p, dyv, rcond=None)
        residual = dyv - p @ coef
        return (
            float(np.sqrt(np.mean(residual * residual))),
            float(np.max(np.abs(residual))),
        )

    theta_final = theta
    dy_small, raw_small = _render(theta)
    if chain_terms:
        # Only constrain chains that the unconstrained fit would visibly bow;
        # pages whose rules already stay straight keep the baseline solution.
        selected = []
        for wmat, xs_c, ys_c, before_rms in chain_terms:
            rms_after, max_after = _chain_bow(raw_small, xs_c, ys_c)
            if rms_after > max(0.50, 0.20 + 1.5 * before_rms) and max_after > 1.15:
                selected.append(wmat)
        if selected:
            w_cur = weights.copy()
            for _ in range(3):
                gram = reg_base.copy()
                for wmat in selected:
                    gram += wmat
                rhs = np.zeros(n_params, dtype=np.float64)
                for x_i, y_i, wi in zip(blocks, rhss, w_cur):
                    gram += wi * (x_i.T @ x_i)
                    rhs += wi * (x_i.T @ y_i)
                try:
                    theta_final = np.linalg.solve(gram, rhs)
                except np.linalg.LinAlgError:
                    return None
                errors = np.array(
                    [
                        float(np.median(np.abs(y_i - x_i @ theta_final)))
                        for x_i, y_i in zip(blocks, rhss)
                    ]
                )
                scale = max(0.3, float(np.median(errors)) * 1.5)
                w_cur = np.array(line_weights, dtype=np.float64) / np.maximum(
                    1.0, errors / (scale * 2.0)
                )
            dy_small, _raw_final = _render(theta_final)

    dy = cv2.resize(dy_small, (w, h), interpolation=cv2.INTER_LINEAR)
    # This is only a sanity cap for the fitted model. Every candidate actually
    # applied is still checked by mesh_is_safe (<=3.5% displacement per pass);
    # stronger warps are handled by successive guarded passes.
    if not np.isfinite(dy).all() or float(np.abs(dy).max()) > h * 0.12:
        return None
    return np.stack([np.zeros_like(dy), dy], axis=-1).astype(np.float32)


def warp_with_mesh(
    image: np.ndarray, displacement: np.ndarray, strength: float = 1.0
) -> np.ndarray:
    h, w = image.shape[:2]
    dh, dw = displacement.shape[:2]
    field = cv2.resize(displacement, (w, h), interpolation=cv2.INTER_LINEAR)
    field[..., 0] *= (w - 1) / max(dw - 1, 1) * strength
    field[..., 1] *= (h - 1) / max(dh - 1, 1) * strength
    yy, xx = np.indices((h, w), dtype=np.float32)
    # No sharpening here: post-resample clarity is applied once, consolidated
    # in preprocess.restore_text_crispness (Y-channel only, noise-cored).
    return cv2.remap(
        image,
        xx + field[..., 0],
        yy + field[..., 1],
        cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def mesh_is_safe(displacement: np.ndarray) -> bool:
    """Reject foldovers, excessive stretch and any movement of frame boundaries."""
    h, w = displacement.shape[:2]
    if h < 8 or w < 8 or not np.isfinite(displacement).all():
        return False
    dx, dy = displacement[..., 0], displacement[..., 1]
    if (
        max(
            float(np.abs(dx[:, [0, -1]]).max()),
            float(np.abs(dx[[0, -1], :]).max()),
            float(np.abs(dy[:, [0, -1]]).max()),
            float(np.abs(dy[[0, -1], :]).max()),
        )
        > 0.01
    ):
        return False
    if float(np.abs(dx).max()) > w * 0.035 or float(np.abs(dy).max()) > h * 0.035:
        return False
    dxy, dxx = np.gradient(dx)
    dyy, dyx = np.gradient(dy)
    determinant = (1 + dxx) * (1 + dyy) - dxy * dyx
    return bool(
        float(determinant.min()) >= 0.55
        and float(determinant.max()) <= 1.65
        and float(np.max(np.abs([dxx, dyy, dxy, dyx]))) <= 0.45
    )


@dataclass(frozen=True)
class Readability:
    confidence: float
    characters: int
    tokens: frozenset[str]
    backend: str = "tesseract"


_RAPID_GUARD_LOCK = gpu.execution_lock()
_RAPID_GUARD_KEY: tuple | None = None
_RAPID_GUARD_ENGINE = None
# The readability guard only measures relative word retention/confidence at
# analysis and full resolution. Capping native-resolution guard images keeps
# large camera captures fast and avoids DirectML contention without changing
# the decision the guard needs to make.
RAPID_GUARD_MAX_SIDE = 2400


def _guard_ocr_image(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    long_edge = max(h, w)
    if long_edge <= RAPID_GUARD_MAX_SIDE:
        return image
    scale = RAPID_GUARD_MAX_SIDE / float(long_edge)
    return cv2.resize(
        image,
        (max(1, round(w * scale)), max(1, round(h * scale))),
        interpolation=cv2.INTER_AREA,
    )


def _rapid_models_available() -> bool:
    return bundled_rapidocr_rec_type(settings.RAPIDOCR_DIR) is not None


def _rapid_readability(image: np.ndarray) -> Readability | None:
    """Use bundled offline OCR when an external Tesseract binary is unavailable."""
    global _RAPID_GUARD_KEY, _RAPID_GUARD_ENGINE
    if not _rapid_models_available():
        return None  # The guard must not initiate model downloads.
    directory = settings.RAPIDOCR_DIR
    rec_type = bundled_rapidocr_rec_type(directory) or "medium"
    try:
        import rapidocr

        guard_image = _guard_ocr_image(image)
        providers = tuple(gpu.onnx_providers())
        with _RAPID_GUARD_LOCK:
            config_key = (directory, RAPID_GUARD_MAX_SIDE, providers, rec_type)
            if _RAPID_GUARD_ENGINE is None or _RAPID_GUARD_KEY != config_key:
                params = {
                    "Global.model_root_dir": str(directory),
                    "Global.max_side_len": RAPID_GUARD_MAX_SIDE,
                    "Global.use_cls": False,
                    "Global.log_level": "error",
                    "Det.ocr_version": rapidocr.OCRVersion("PP-OCRv6"),
                    "Det.model_type": rapidocr.ModelType("small"),
                    "Det.box_thresh": 0.3,
                    "Rec.ocr_version": rapidocr.OCRVersion("PP-OCRv6"),
                    "Rec.model_type": rapidocr.ModelType(rec_type),
                    "Rec.lang_type": rapidocr.LangRec("ch"),
                    **gpu.rapidocr_provider_params(),
                }
                with gpu.coreml_compile_lock():
                    engine = rapidocr.RapidOCR(params=params)
                    gpu.load_rapidocr_models(engine)
                _RAPID_GUARD_ENGINE = engine
                _RAPID_GUARD_KEY = config_key
            result = _RAPID_GUARD_ENGINE(guard_image)
        texts = result.txts if result.txts is not None else []
        scores = result.scores if result.scores is not None else []
        weighted = 0.0
        characters = 0
        tokens = set()
        for text, score in zip(texts, scores):
            if float(score) < 0.6:
                continue
            words = [_token(word) for word in str(text).split()]
            size = sum(map(len, words))
            weighted += float(score) * 100 * size
            characters += size
            if float(score) >= 0.7:
                tokens.update(word for word in words if len(word) >= 3)
        if characters < 150 or len(tokens) < 20:
            return None
        return Readability(
            weighted / characters, characters, frozenset(tokens), "rapidocr"
        )
    except Exception:
        return None


def _token(text: str) -> str:
    return "".join(
        re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold())
    )


def _tesseract_readability(
    image: np.ndarray, language: str = "deu"
) -> Readability | None:
    """Measure readable text via external Tesseract without relying on configs/tsv."""
    tesseract = settings.find_tesseract()
    if tesseract is None:
        return None
    directory = settings.DATA_DIR / "tmp"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="dewarp-check-", dir=directory
    ) as temporary:
        source = Path(temporary) / "page.bmp"
        if not cv2.imwrite(str(source), image):
            return None
        env = settings.tesseract_env()
        env["OMP_THREAD_LIMIT"] = "1"
        try:
            result = subprocess.run(
                [
                    str(tesseract),
                    str(source),
                    "stdout",
                    "-l",
                    language,
                    "--psm",
                    "11",
                    "-c",
                    "tessedit_create_tsv=1",
                ],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                env=env,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW
                if sys.platform == "win32"
                else 0,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode:
            return None
    weighted = 0.0
    characters = 0
    tokens = set()
    for row in csv.reader(result.stdout.splitlines(), delimiter="\t"):
        if len(row) < 12 or row[0] != "5":
            continue
        try:
            confidence = float(row[10])
        except ValueError:
            continue
        word = _token(row[11])
        if not word or confidence < 60:
            continue
        characters += len(word)
        weighted += confidence * len(word)
        if confidence >= 70 and len(word) >= 3:
            tokens.add(word)
    if characters < 150 or len(tokens) < 20:
        return None
    return Readability(
        weighted / characters, characters, frozenset(tokens), "tesseract"
    )


def readability_score(
    image: np.ndarray, language: str = "deu", *, backend: str | None = None
) -> Readability | None:
    """Independent word evidence. Failure is unavailable evidence, not approval."""
    if backend == "tesseract":
        return _tesseract_readability(image, language)
    if backend == "rapidocr":
        return _rapid_readability(image)
    if _rapid_models_available():
        rapid = _rapid_readability(image)
        if rapid is not None:
            return rapid
    tesseract = settings.find_tesseract()
    if tesseract is None:
        return _rapid_readability(image)
    langs = [part for part in language.split("+") if part] or ["deu"]
    if not all(
        (settings.TESSDATA_DIR / f"{lang}.traineddata").is_file() for lang in langs
    ):
        return _rapid_readability(image)
    return _tesseract_readability(image, language)


def readability_not_worse(
    before: Readability, after: Readability, min_retention: float = 0.95
) -> bool:
    retained = len(before.tokens & after.tokens) / max(len(before.tokens), 1)
    return bool(
        after.confidence >= before.confidence - 1.5
        and after.characters >= before.characters * min_retention
        and retained >= min_retention
    )


def neural_page_grid(image: np.ndarray) -> np.ndarray:
    """Return UVDoc's normalized coordinate grid for an image (model call)."""
    from .dewarp import model_grid

    return model_grid(image)


def _neural_displacement(
    shape: tuple[int, int], grid: np.ndarray, strength: float = 1.0
) -> tuple[np.ndarray, np.ndarray] | None:
    from .dewarp import _interpolate_grid

    h, w = int(shape[0]), int(shape[1])
    grid = np.asarray(grid, dtype=np.float64)
    if h < 64 or w < 64 or grid.ndim != 3 or grid.shape[2] != 2:
        return None
    if not np.isfinite(grid).all():
        return None
    normalized = np.empty_like(grid)
    for axis in range(2):
        values = grid[..., axis]
        lo, hi = np.percentile(values, [0.5, 99.5])
        if hi - lo < 0.05:
            return None
        normalized[..., axis] = (values - (lo + hi) * 0.5) / ((hi - lo) * 0.5)
    normalized = np.clip(normalized, -1.0, 1.0)
    sampled = _interpolate_grid(normalized, w, h).astype(np.float64)
    xs = np.linspace(-1.0, 1.0, w, dtype=np.float64)
    ys = np.linspace(-1.0, 1.0, h, dtype=np.float64)
    dx = (sampled[..., 0] - xs[None, :]) * 0.5 * (w - 1)
    dy = (sampled[..., 1] - ys[:, None]) * 0.5 * (h - 1)
    protected = max(3, round(min(h, w) * 0.02))
    dist_y = np.minimum(np.arange(h), np.arange(h)[::-1])
    ty = np.clip((dist_y - protected) / max(h * 0.08, 24.0), 0.0, 1.0)
    ty = ty * ty * (3.0 - 2.0 * ty)
    dist_x = np.minimum(np.arange(w), np.arange(w)[::-1])
    tx = np.clip((dist_x - protected) / max(w * 0.08, 24.0), 0.0, 1.0)
    tx = tx * tx * (3.0 - 2.0 * tx)
    taper = ty[:, None] * tx[None, :]
    dx = (dx * taper * float(strength)).astype(np.float32)
    dy = (dy * taper * float(strength)).astype(np.float32)
    if not np.isfinite(dx).all() or not np.isfinite(dy).all():
        return None
    return dx, dy


def neural_mesh_is_safe(dx: np.ndarray, dy: np.ndarray) -> bool:
    """Reject foldovers, extreme stretch and moving frame edges."""
    if dx.ndim != 2 or dx.shape != dy.shape:
        return False
    h, w = dx.shape
    if h < 8 or w < 8 or not np.isfinite(dx).all() or not np.isfinite(dy).all():
        return False
    if (
        max(
            float(np.abs(dx[:, [0, -1]]).max()),
            float(np.abs(dy[[0, -1], :]).max()),
            float(np.abs(dx[[0, -1], :]).max()),
            float(np.abs(dy[:, [0, -1]]).max()),
        )
        > 0.05
    ):
        return False
    if float(np.abs(dx).max()) > w * 0.08 or float(np.abs(dy).max()) > h * 0.08:
        return False
    dxy, dxx = np.gradient(dx)
    dyy, dyx = np.gradient(dy)
    determinant = (1.0 + dxx) * (1.0 + dyy) - dxy * dyx
    return bool(
        float(determinant.min()) >= 0.55
        and float(determinant.max()) <= 1.65
        and float(np.max(np.abs([dxx, dyy, dxy, dyx]))) <= 0.45
    )


def _remap_displacement(
    image: np.ndarray, dx: np.ndarray, dy: np.ndarray
) -> np.ndarray:
    h, w = image.shape[:2]
    yy, xx = np.indices((h, w), dtype=np.float32)
    # No sharpening here: post-resample clarity is applied once, consolidated
    # in preprocess.restore_text_crispness (Y-channel only, noise-cored).
    return cv2.remap(
        image,
        xx + dx,
        yy + dy,
        cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _line_chord_stats(lines: list[TextLine], width: int) -> dict:
    """Text-baseline tilt statistics (degrees) for alignment guards.

    Each line's chord angle is the angle of the straight chord between the
    polynomial's values at the line's actual sampled horizontal endpoints
    (``line.x.min()`` .. ``line.x.max()``), divided by that pixel span, so
    narrow multi-column lines are not extrapolated across the full page.
    ``tilt_med`` is the width-weighted median absolute chord angle of the
    dominant (long) lines; ``tilt_p90`` is the 90th percentile absolute chord
    angle. A neural unwarp that reduces curvature while rotating or shearing
    the text block raises these values.
    """
    page_w = max(int(width) - 1, 1)
    angles: list[float] = []
    weights: list[float] = []
    for line in lines:
        coef = np.asarray(line.polynomial, dtype=np.float64)
        # Evaluate the fitted polynomial only over the line's actual sampled
        # horizontal span; extrapolating narrow multi-column lines across the
        # full page width exaggerates tilt angles.
        xs = np.asarray(getattr(line, "x", ()), dtype=np.float64).ravel()
        if xs.size >= 2:
            x0, x1 = float(xs.min()), float(xs.max())
        else:
            x0, x1 = 0.0, float(page_w)
        span = x1 - x0
        if not np.isfinite(span) or span < 1.0:
            continue
        gx0 = x0 / page_w * 2.0 - 1.0
        gx1 = x1 / page_w * 2.0 - 1.0
        dy = float(np.polyval(coef, gx1) - np.polyval(coef, gx0))
        angles.append(abs(math.degrees(math.atan2(dy, span))))
        weights.append(float(line.width))
    if not angles:
        return {"tilt_med": 0.0, "tilt_p90": 0.0}
    angle_arr = np.asarray(angles, dtype=np.float64)
    weight_arr = np.asarray(weights, dtype=np.float64)
    long_lines = weight_arr >= 0.25
    if int(long_lines.sum()) >= 3:
        sel_angles = angle_arr[long_lines]
        sel_weights = weight_arr[long_lines]
    else:
        sel_angles, sel_weights = angle_arr, weight_arr
    order = np.argsort(sel_angles)
    cumulative = np.cumsum(sel_weights[order])
    weighted_median = float(
        sel_angles[order][
            min(int(np.searchsorted(cumulative, cumulative[-1] * 0.5)), len(order) - 1)
        ]
    )
    return {
        "tilt_med": round(weighted_median, 3),
        "tilt_p90": round(float(np.percentile(sel_angles, 90)), 3),
    }


def neural_dewarp_page(
    image: np.ndarray,
    language: str = "deu",
    scorer: Callable[[np.ndarray, str], Readability | None] | None = None,
    side: str = "single",
    *,
    backend: str | None = None,
    grid: np.ndarray | None = None,
    force: bool = False,
    passes_left: int = 1,
) -> SmartDewarpResult:
    """Guarded 2D neural unwarp for rectified pages.

    UVDoc is renormalized to keep the page's full canvas rather than zooming
    into its centre. The candidate must pass regular-geometry, straightness
    and readability gates at analysis and native resolution before it can
    replace the page; a guard failure keeps the original image.
    """
    del side
    sample = analysis_image(image)
    layout_lines = inclusive_text_lines(sample)
    layout_report = _geometry_report(layout_lines, sample.shape[1], sample.shape[0])
    layout_chains = detect_straight_chains(sample)
    if _intentionally_rotated_layout(layout_report, layout_chains):
        return SmartDewarpResult(
            image,
            "flat",
            "intentional_rotated_layout",
            {"mode": "neural", "lines_before": layout_report["n"]},
        )
    if rotated_boxed_text_layout(
        layout_report, layout_chains, sample.shape[1], sample.shape[0]
    ):
        return SmartDewarpResult(
            image,
            "flat",
            "intentional_rotated_layout",
            {"mode": "neural", "lines_before": layout_report["n"]},
        )
    before_lines = text_lines(sample)
    before_score = curl_score(before_lines)
    before_align = _line_chord_stats(before_lines, sample.shape[1])
    metrics = {
        "mode": "neural",
        "analysis_long_edge": max(sample.shape[:2]),
        "lines_before": len(before_lines),
        "curl_before": round(before_score, 4),
        "tilt_before_med": before_align["tilt_med"],
        "tilt_before_p90": before_align["tilt_p90"],
    }
    if len(before_lines) < 4:
        return SmartDewarpResult(
            image, "skipped", "insufficient_text_baselines", metrics
        )
    if before_score < 0.9 and not force:
        return SmartDewarpResult(image, "flat", "no_meaningful_curl", metrics)
    try:
        raw_grid = grid if grid is not None else neural_page_grid(image)
    except Exception as exc:  # noqa: BLE001 - missing model is a review state
        metrics["error"] = str(exc)[:300]
        return SmartDewarpResult(image, "review", "neural_model_unavailable", metrics)
    scorer = scorer or readability_score
    before_readability = None
    approved = []
    trials = []
    needs_vertical_gain = before_score >= 0.9
    for strength in (1.0, 0.75, 0.5, 0.35):
        trial = {"strength": strength}
        displacement = _neural_displacement(sample.shape[:2], raw_grid, strength)
        if displacement is None or not neural_mesh_is_safe(*displacement):
            trial["rejected"] = "unsafe_geometry"
            trials.append(trial)
            continue
        candidate = _remap_displacement(sample, *displacement)
        after_lines = text_lines(candidate)
        after_score = curl_score(after_lines)
        after_align = _line_chord_stats(after_lines, sample.shape[1])
        trial.update(
            curl_after=round(after_score, 4),
            lines_after=len(after_lines),
            tilt_after_med=after_align["tilt_med"],
            tilt_after_p90=after_align["tilt_p90"],
        )
        if len(after_lines) < max(3, int(len(before_lines) * 0.80)):
            trial["rejected"] = "text_lines_lost"
            trials.append(trial)
            continue
        # A neural unwarp must not trade curvature for a rotated or sheared
        # text block: reject candidates whose baseline tilt gets worse.
        if (
            after_align["tilt_p90"] > before_align["tilt_p90"] + 0.35
            or after_align["tilt_med"] > before_align["tilt_med"] + 0.40
        ):
            trial["rejected"] = "line_alignment_worse"
            trials.append(trial)
            continue
        violation = graphic_integrity_violation(layout_chains, displacement, 1.0)
        if violation is not None:
            trial["rejected"] = "graphic_edges_worsened"
            trial["graphic_violation"] = violation
            trials.append(trial)
            continue
        if needs_vertical_gain:
            if after_score > before_score * 0.95 or before_score - after_score < 0.15:
                trial["rejected"] = "no_stable_straightness_improvement"
                trials.append(trial)
                continue
        elif after_score > before_score * 1.05 + 0.15:
            trial["rejected"] = "straightness_worse"
            trials.append(trial)
            continue
        if before_readability is None:
            before_readability = (
                readability_score(sample, language, backend=backend)
                if scorer is readability_score
                else scorer(sample, language)
            )
        if before_readability is None:
            trial["rejected"] = "readability_guard_unavailable"
            trials.append(trial)
            break
        after_readability = (
            readability_score(candidate, language, backend=before_readability.backend)
            if scorer is readability_score
            else scorer(candidate, language)
        )
        if after_readability is None or not readability_not_worse(
            before_readability, after_readability
        ):
            trial["rejected"] = "readability_or_word_coverage_worse"
            trials.append(trial)
            continue
        trial.update(
            confidence_before=round(before_readability.confidence, 3),
            confidence_after=round(after_readability.confidence, 3),
            retained_tokens=round(
                len(before_readability.tokens & after_readability.tokens)
                / max(len(before_readability.tokens), 1),
                4,
            ),
        )
        trials.append(trial)
        approved.append((after_score, strength))
    metrics["trials"] = trials
    if not approved:
        return SmartDewarpResult(image, "review", "no_candidate_passed_checks", metrics)
    native_trials = []
    native_before = None
    if image.shape != sample.shape:
        native_before = (
            readability_score(
                image,
                language,
                backend=before_readability.backend if before_readability else backend,
            )
            if scorer is readability_score
            else scorer(image, language)
        )
        if native_before is None:
            metrics["native_trials"] = [
                {"rejected": "full_resolution_reference_unavailable"}
            ]
            return SmartDewarpResult(
                image, "review", "full_resolution_guard_rejected_candidates", metrics
            )
    for after_score, strength in sorted(approved):
        native_displacement = _neural_displacement(image.shape[:2], raw_grid, strength)
        if native_displacement is None or not neural_mesh_is_safe(*native_displacement):
            native_trials.append(
                {"strength": strength, "rejected": "unsafe_full_resolution_geometry"}
            )
            continue
        violation = graphic_integrity_violation(layout_chains, native_displacement, 1.0)
        if violation is not None:
            native_trials.append(
                {
                    "strength": strength,
                    "rejected": "full_resolution_graphic_edges_worsened",
                    "graphic_violation": violation,
                }
            )
            continue
        corrected = _remap_displacement(image, *native_displacement)
        if native_before is not None:
            native_after = (
                readability_score(
                    corrected,
                    language,
                    backend=native_before.backend,
                )
                if scorer is readability_score
                else scorer(corrected, language)
            )
            if native_after is None or not readability_not_worse(
                native_before, native_after, min_retention=0.95
            ):
                native_trials.append(
                    {"strength": strength, "rejected": "full_resolution_readability"}
                )
                continue
            native_trials.append(
                {
                    "strength": strength,
                    "confidence_before": round(native_before.confidence, 3),
                    "confidence_after": round(native_after.confidence, 3),
                    "retained_tokens": round(
                        len(native_before.tokens & native_after.tokens)
                        / max(len(native_before.tokens), 1),
                        4,
                    ),
                    "backend": native_before.backend,
                }
            )
        dx, dy = native_displacement
        metrics.update(
            strength=strength,
            curl_after=round(after_score, 4),
            curl_reduction=round(max(0.0, 1.0 - after_score / before_score), 4)
            if before_score > 0
            else 0.0,
            max_displacement_fraction=round(
                max(
                    float(np.abs(dx).max()) / image.shape[1],
                    float(np.abs(dy).max()) / image.shape[0],
                ),
                5,
            ),
            native_trials=native_trials,
        )
        reason = (
            "neural_straightness_improved_readability_retained"
            if needs_vertical_gain
            else "neural_geometry_regular_readability_retained"
        )
        return SmartDewarpResult(corrected, "accepted", reason, metrics)
    metrics["native_trials"] = native_trials
    return SmartDewarpResult(
        image, "review", "full_resolution_guard_rejected_candidates", metrics
    )


@dataclass
class SmartDewarpResult:
    image: np.ndarray
    status: str
    reason: str
    metrics: dict = field(default_factory=dict)


def _sparse_mesh_generalizes(
    lines: list[TextLine],
    shape: tuple[int, int],
    straight_chains: list[dict] | None = None,
) -> tuple[bool, dict]:
    """Leave-one-line-out check for <12-baseline pages.

    For each detected line, fit the mesh on the remaining lines and verify
    that the held-out line's deviation from horizontal improves. Rejects
    overfitted/noisy fits before any candidate can be warped.
    """
    h, w = shape
    if len(lines) < SPARSE_MIN_LINES:
        return False, {"sparse_loo_lines": 0}
    ratios: list[float] = []
    for index, line in enumerate(lines):
        rest = [other for j, other in enumerate(lines) if j != index]
        sub_mesh = baseline_mesh(
            rest,
            shape,
            min_lines=SPARSE_MIN_LINES - 1,
            straight_chains=straight_chains,
        )
        if sub_mesh is None:
            return False, {"sparse_loo_lines": len(ratios)}
        coords_x = np.clip(np.rint(line.x).astype(np.int32), 0, w - 1)
        coords_y = np.clip(np.rint(line.y).astype(np.int32), 0, h - 1)
        dy = sub_mesh[coords_y, coords_x, 1].astype(np.float64)
        centered = line.y - float(np.mean(line.y))
        flattened = line.y - dy
        flattened = flattened - float(np.mean(flattened))
        rms_before = float(np.sqrt(np.mean(centered**2)))
        rms_after = float(np.sqrt(np.mean(flattened**2)))
        ratios.append(rms_after / max(rms_before, 0.35))
    median_ratio = float(np.median(ratios))
    worst_ratio = float(np.max(ratios))
    improved_fraction = float(np.mean([ratio <= 0.98 for ratio in ratios]))
    valid = bool(
        median_ratio <= 0.90 and improved_fraction >= 0.70 and worst_ratio <= 1.75
    )
    return valid, {
        "sparse_loo_lines": len(ratios),
        "sparse_loo_median_ratio": round(median_ratio, 4),
        "sparse_loo_worst_ratio": round(worst_ratio, 4),
        "sparse_loo_improved_fraction": round(improved_fraction, 3),
    }


def smart_dewarp_page(
    image: np.ndarray,
    language: str = "deu",
    scorer: Callable[[np.ndarray, str], Readability | None] | None = None,
    side: str = "single",
    *,
    backend: str | None = None,
    passes_left: int = 2,
) -> SmartDewarpResult:
    """Try a smooth baseline-flattening warp; accept only regular, verified results.

    Baselines from both the conservative long-line detector and the relaxed
    narrow-column detector feed mesh fitting and every guard, so narrow
    multi-column or sidebar text cannot be overlooked. The localized 13-knot
    spline mesh flattens each baseline toward horizontal; candidates must
    reduce overall baseline deviation, keep every multi-line column's
    deviation, alignment and line retention intact, have regular safe geometry
    and preserve independently measured readability at analysis and native
    resolution. Pages without enough baselines are left untouched.
    """
    sample = analysis_image(image)
    lines = inclusive_text_lines(sample)
    return _smart_dewarp_core(
        image,
        language,
        scorer,
        side,
        backend=backend,
        passes_left=passes_left,
        detector=inclusive_text_lines,
        sample=sample,
        before_lines=lines,
    )


def _smart_dewarp_core(
    image: np.ndarray,
    language: str,
    scorer: Callable[[np.ndarray, str], Readability | None] | None,
    side: str,
    *,
    backend: str | None,
    passes_left: int,
    detector: Callable[[np.ndarray], list[TextLine]],
    sample: np.ndarray,
    before_lines: list[TextLine],
) -> SmartDewarpResult:
    h, w = sample.shape[:2]
    before = _geometry_report(before_lines, w, h)
    before_score = before["curv_score"]
    before_align = _line_chord_stats(before_lines, w)
    metrics = {
        "analysis_long_edge": max(sample.shape[:2]),
        "lines_before": len(before_lines),
        "curl_before": round(before_score, 4),
        "tilt_before_med": before_align["tilt_med"],
        "tilt_before_p90": before_align["tilt_p90"],
        "dev_before_mean": round(before["dev_mean"], 4),
        "dev_before_p90": round(before["dev_p90"], 4),
        "worst_column_dev_before": round(before["worst_col_dev"], 4),
        "signed_tilt_before_med": round(before["signed_med"], 4),
        "side": side,
    }
    # Long straight graphic edges are protected by the mesh fit and candidate
    # guard. They also distinguish rigid tilted note/callout layouts (aligned
    # straight borders + straight text blocks) from smooth page curl.
    graphic_chains = detect_straight_chains(sample)
    gate = _geometry_gate(before, graphic_chains)
    if gate is not None:
        return SmartDewarpResult(image, gate[0], gate[1], metrics)
    if rotated_boxed_text_layout(before, graphic_chains, w, h):
        return SmartDewarpResult(image, "flat", "intentional_rotated_layout", metrics)
    metrics["graphic_chains"] = len(graphic_chains)
    sparse = before["n"] < 12

    def _not_accepted(reason: str) -> SmartDewarpResult:
        if sparse:
            return SmartDewarpResult(
                image, "skipped", "insufficient_text_baselines", metrics
            )
        return SmartDewarpResult(image, "review", reason, metrics)

    mesh = baseline_mesh(
        before_lines,
        sample.shape[:2],
        side=side,
        min_lines=SPARSE_MIN_LINES if sparse else 12,
        straight_chains=graphic_chains,
    )
    if mesh is None:
        metrics["sparse_rejected"] = "no_restrained_mesh"
        return _not_accepted("no_restrained_mesh")
    if sparse:
        generalizes, loo_metrics = _sparse_mesh_generalizes(
            before_lines, sample.shape[:2], graphic_chains
        )
        metrics.update(loo_metrics)
        if not generalizes:
            metrics["sparse_rejected"] = "leave_one_out_not_generalizing"
            return _not_accepted("no_candidate_passed_checks")
    scorer = scorer or readability_score
    trials: list[dict] = []
    geometry_approved: list[dict] = []
    for strength in (1.0, 0.75, 0.5, 0.4):
        trial: dict = {"strength": strength}
        if not mesh_is_safe(mesh * strength):
            trial["rejected"] = "unsafe_geometry"
            trials.append(trial)
            continue
        violation = graphic_integrity_violation(graphic_chains, mesh, strength)
        if violation is not None:
            trial["rejected"] = "graphic_edges_worsened"
            trial["graphic_violation"] = violation
            trials.append(trial)
            continue
        candidate = warp_with_mesh(sample, mesh, strength)
        after_lines = detector(candidate)
        after = _geometry_report(after_lines, w, h)
        after_align = _line_chord_stats(after_lines, w)
        trial.update(
            lines_after=after["n"],
            curl_after=round(after["curv_score"], 4),
            tilt_after_med=after_align["tilt_med"],
            tilt_after_p90=after_align["tilt_p90"],
            dev_after_mean=round(after["dev_mean"], 4),
            dev_after_p90=round(after["dev_p90"], 4),
            worst_column_dev_after=round(after["worst_col_dev"], 4),
            signed_tilt_after_med=round(after["signed_med"], 4),
        )
        rejected = _geometry_rejection(before, after)
        if rejected is not None:
            trial["rejected"] = rejected
            trials.append(trial)
            continue
        trials.append(trial)
        geometry_approved.append(
            {
                "strength": strength,
                "report": after,
                "trial": trial,
                "candidate": candidate,
            }
        )
    metrics["trials"] = trials
    if not geometry_approved:
        return _not_accepted("no_candidate_passed_checks")
    geometry_approved.sort(
        key=lambda item: (
            item["report"]["dev_mean"],
            item["report"]["curv_p90"],
            -item["strength"],
        )
    )
    native_trials: list[dict] = []
    native_needed = image.shape != sample.shape
    native_before = None
    native_reference_checked = False
    before_readability = None
    analysis_passed_any = False
    chosen: tuple[dict, np.ndarray] | None = None
    for item in geometry_approved:
        trial = item["trial"]
        strength = item["strength"]
        after = item["report"]
        if before_readability is None:
            before_readability = (
                readability_score(sample, language, backend=backend)
                if scorer is readability_score
                else scorer(sample, language)
            )
        if before_readability is None:
            trial["rejected"] = "readability_guard_unavailable"
            break
        after_readability = (
            readability_score(
                item["candidate"], language, backend=before_readability.backend
            )
            if scorer is readability_score
            else scorer(item["candidate"], language)
        )
        if after_readability is None or not readability_not_worse(
            before_readability, after_readability
        ):
            trial["rejected"] = "readability_or_word_coverage_worse"
            continue
        trial.update(
            confidence_before=round(before_readability.confidence, 3),
            confidence_after=round(after_readability.confidence, 3),
            retained_tokens=round(
                len(before_readability.tokens & after_readability.tokens)
                / max(len(before_readability.tokens), 1),
                4,
            ),
        )
        analysis_passed_any = True
        corrected = warp_with_mesh(image, mesh, strength)
        if native_needed:
            if not native_reference_checked:
                native_reference_checked = True
                native_before = (
                    readability_score(
                        image, language, backend=before_readability.backend
                    )
                    if scorer is readability_score
                    else scorer(image, language)
                )
                if native_before is None:
                    metrics["native_trials"] = [
                        {"rejected": "full_resolution_reference_unavailable"}
                    ]
                    return SmartDewarpResult(
                        image,
                        "review",
                        "full_resolution_guard_rejected_candidates",
                        metrics,
                    )
            native_after = (
                readability_score(corrected, language, backend=native_before.backend)
                if scorer is readability_score
                else scorer(corrected, language)
            )
            if native_after is None or not readability_not_worse(
                native_before, native_after, min_retention=0.95
            ):
                native_trials.append(
                    {"strength": strength, "rejected": "full_resolution_readability"}
                )
                continue
            native_trials.append(
                {
                    "strength": strength,
                    "confidence_before": round(native_before.confidence, 3),
                    "confidence_after": round(native_after.confidence, 3),
                    "retained_tokens": round(
                        len(native_before.tokens & native_after.tokens)
                        / max(len(native_before.tokens), 1),
                        4,
                    ),
                    "backend": native_before.backend,
                }
            )
        chosen = (item, corrected)
        break
    metrics["native_trials"] = native_trials
    if chosen is None:
        reason = (
            "full_resolution_guard_rejected_candidates"
            if analysis_passed_any
            else "no_candidate_passed_checks"
        )
        return _not_accepted(reason)
    item, corrected = chosen
    report = item["report"]
    strength = item["strength"]
    after_score = report["curv_score"]
    metrics.update(
        strength=strength,
        curl_after=round(after_score, 4),
        curl_reduction=round(1 - after_score / before_score, 4)
        if before_score > 0
        else 0.0,
        tilt_after_p90=item["trial"]["tilt_after_p90"],
        tilt_after_med=item["trial"]["tilt_after_med"],
        dev_after_mean=round(report["dev_mean"], 4),
        dev_after_p90=round(report["dev_p90"], 4),
        dev_reduction=round(1 - report["dev_mean"] / before["dev_mean"], 4)
        if before["dev_mean"] > 0
        else 0.0,
        worst_column_dev_after=round(report["worst_col_dev"], 4),
        signed_tilt_after_med=round(report["signed_med"], 4),
        max_displacement_fraction=round(
            float(np.abs(mesh[..., 1]).max()) / sample.shape[0] * strength, 5
        ),
        native_trials=native_trials,
    )
    if passes_left > 1:
        residual_sample = analysis_image(corrected)
        residual_lines = detector(residual_sample)
        residual_score = curl_score(residual_lines)
        if len(residual_lines) >= 12 and residual_score >= max(
            1.5, before_score * 0.40
        ):
            follow = _smart_dewarp_core(
                corrected,
                language,
                scorer,
                side,
                backend=(
                    before_readability.backend
                    if before_readability is not None
                    else backend
                ),
                passes_left=passes_left - 1,
                detector=detector,
                sample=residual_sample,
                before_lines=residual_lines,
            )
            if follow.status == "accepted":
                metrics["passes"] = [
                    {
                        "strength": strength,
                        "curl_before": round(before_score, 4),
                        "curl_after": round(after_score, 4),
                    },
                    {
                        **follow.metrics,
                        "strength": follow.metrics.get("strength"),
                    },
                ]
                final_dev = float(
                    follow.metrics.get("dev_after_mean", round(report["dev_mean"], 4))
                )
                metrics.update(
                    strength=strength,
                    curl_after=follow.metrics.get("curl_after", after_score),
                    curl_reduction=round(
                        1.0
                        - float(follow.metrics.get("curl_after", after_score))
                        / before_score,
                        4,
                    ),
                    tilt_after_p90=follow.metrics.get(
                        "tilt_after_p90", item["trial"]["tilt_after_p90"]
                    ),
                    tilt_after_med=follow.metrics.get(
                        "tilt_after_med", item["trial"]["tilt_after_med"]
                    ),
                    dev_after_mean=final_dev,
                    dev_after_p90=follow.metrics.get(
                        "dev_after_p90", round(report["dev_p90"], 4)
                    ),
                    dev_reduction=round(1.0 - final_dev / before["dev_mean"], 4)
                    if before["dev_mean"] > 0
                    else 0.0,
                    worst_column_dev_after=follow.metrics.get(
                        "worst_column_dev_after", round(report["worst_col_dev"], 4)
                    ),
                    signed_tilt_after_med=follow.metrics.get(
                        "signed_tilt_after_med", round(report["signed_med"], 4)
                    ),
                    passes=2,
                )
                return SmartDewarpResult(
                    follow.image,
                    "accepted",
                    "straightness_improved_readability_retained",
                    metrics,
                )
    return SmartDewarpResult(
        corrected, "accepted", "straightness_improved_readability_retained", metrics
    )
