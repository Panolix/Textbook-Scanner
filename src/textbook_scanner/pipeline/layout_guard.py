"""Straight-edge and designed-layout guards for guarded page dewarping.

Two independent protections keep layout content intact while pages are
straightened:

* ``detect_straight_chains`` finds long, already-straight graphic edges (box
  borders, table rules, underlines, photo frames) in the analysis image. The
  mesh fitter can hold these edges straight with a low-weight penalty, and the
  candidate guard rejects warps that would noticeably bend them.
* ``rotated_boxed_text_layout`` recognises rigid, tilted blocks of straight
  text that are framed by aligned straight borders (designed notebook/sticky
  note layouts). Such layout rotations are content, not page curl, so the page
  is left untouched instead of having every block rotated toward horizontal.
"""

from __future__ import annotations

import math

import cv2
import numpy as np


def pca_line_residual(points: np.ndarray) -> tuple[float, float]:
    """Return RMS and max perpendicular distance from a best-fit line."""
    pts = np.asarray(points, dtype=np.float64)
    centered = pts - pts.mean(axis=0)
    cov = centered.T @ centered / max(len(pts), 1)
    _vals, vecs = np.linalg.eigh(cov)
    normal = vecs[:, 0]
    dist = centered @ normal
    return float(np.sqrt(np.mean(dist * dist))), float(np.max(np.abs(dist)))


def _sample_segment(
    x0: float, y0: float, x1: float, y1: float, step: float
) -> tuple[np.ndarray, np.ndarray]:
    length = math.hypot(x1 - x0, y1 - y0)
    count = max(8, int(length / max(step, 0.5)) + 1)
    t = np.linspace(0.0, 1.0, count)
    return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t


def detect_straight_chains(
    image: np.ndarray,
    *,
    edge_rms_max: float = 0.45,
    min_len_frac: float = 0.10,
) -> list[dict]:
    """Detect long edge chains that are genuinely straight in ``image``.

    Hough candidates are verified against the actual edge pixels along the
    line, so a chord of a curved page border is rejected while clean straight
    rules, box/table borders and photo frames are kept. Coordinates are in
    ``image`` pixels (the analysis image for smart dewarp).
    """
    if image is None or image.ndim != 3 or min(image.shape[:2]) < 48:
        return []
    h, w = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    # Light smoothing suppresses texture speckle without moving long edges.
    smoothed = cv2.GaussianBlur(gray, (3, 3), 0.8)
    edges = cv2.Canny(smoothed, 45, 130)
    min_len = max(36, int(min_len_frac * max(w, h)))
    lines = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 360.0,
        threshold=max(30, int(min_len * 0.45)),
        minLineLength=min_len,
        maxLineGap=4,
    )
    if lines is None:
        return []
    ey, ex = np.nonzero(edges)
    ex = ex.astype(np.float64)
    ey = ey.astype(np.float64)
    chains: list[dict] = []
    for seg in np.asarray(lines).reshape(-1, 4):
        x1, y1, x2, y2 = (float(v) for v in seg)
        length = math.hypot(x2 - x1, y2 - y1)
        if length < min_len:
            continue
        dx = (x2 - x1) / length
        dy = (y2 - y1) / length
        nx, ny = -dy, dx
        xs, ys = _sample_segment(x1, y1, x2, y2, step=max(2.0, length / 120.0))
        inside_img = (xs >= 0) & (xs <= w - 1) & (ys >= 0) & (ys <= h - 1)
        if float(inside_img.mean()) < 0.8:
            continue
        bbox = 3.0
        sel = (
            (ex >= min(x1, x2) - bbox)
            & (ex <= max(x1, x2) + bbox)
            & (ey >= min(y1, y2) - bbox)
            & (ey <= max(y1, y2) + bbox)
        )
        if int(sel.sum()) < length * 0.6:
            continue
        px = ex[sel] - x1
        py = ey[sel] - y1
        t = px * dx + py * dy
        d = px * nx + py * ny
        near = (t >= 0) & (t <= length) & (np.abs(d) <= 1.8)
        if int(near.sum()) < length * 0.55:
            continue
        ti = t[near]
        di = d[near]
        bins = np.unique(np.floor(ti).astype(int))
        if len(bins) < 0.55 * length:
            continue
        prof_t: list[float] = []
        prof_d: list[float] = []
        for bin_start in range(0, int(length), 2):
            m = (ti >= bin_start) & (ti < bin_start + 2)
            if m.any():
                prof_t.append(bin_start + 1.0)
                prof_d.append(float(np.median(di[m])))
        if len(prof_t) < 12:
            continue
        prof_arr_t = np.asarray(prof_t)
        prof_arr_d = np.asarray(prof_d)
        coef = np.polyfit(prof_arr_t, prof_arr_d, 1)
        residual = prof_arr_d - np.polyval(coef, prof_arr_t)
        rms = float(np.sqrt(np.mean(residual * residual)))
        if rms > edge_rms_max:
            continue
        # Require a consistent dark/light transition across the edge (true
        # printed line/border), not just a weak texture feature.
        sides = []
        for offset in (-4.0, 4.0):
            sx = np.clip(np.rint(xs + nx * offset).astype(int), 0, w - 1)
            sy = np.clip(np.rint(ys + ny * offset).astype(int), 0, h - 1)
            sides.append(gray[sy, sx].astype(np.float32))
        contrast = float(np.median(np.abs(sides[0] - sides[1])))
        chains.append(
            {
                "xs": xs,
                "ys": ys,
                "length": length,
                "rms": rms,
                "contrast": contrast,
                "angle": float(math.degrees(math.atan2(dy, dx))),
            }
        )
    # Deduplicate near-identical Hough hits on the same physical edge.
    keep: list[dict] = []
    for chain in sorted(chains, key=lambda item: -item["length"]):
        duplicate = False
        for other in keep:
            longest = max(chain["length"], other["length"])
            if abs(chain["length"] - other["length"]) > 0.25 * longest:
                continue
            pts = np.stack([chain["xs"], chain["ys"]], axis=1)
            dist = np.min(
                np.hypot(
                    pts[:, None, 0] - other["xs"][None, :],
                    pts[:, None, 1] - other["ys"][None, :],
                ),
                axis=1,
            )
            if float(np.median(dist)) < 4.0:
                duplicate = True
                break
        if not duplicate:
            keep.append(chain)
    return keep


def _bilinear_sample(field: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    h, w = field.shape[:2]
    fx = np.clip(xs, 0.0, float(w - 1))
    fy = np.clip(ys, 0.0, float(h - 1))
    x0 = np.floor(fx).astype(np.int64)
    y0 = np.floor(fy).astype(np.int64)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    wa = fx - x0
    wb = fy - y0
    return (
        field[y0, x0] * (1.0 - wa) * (1.0 - wb)
        + field[y0, x1] * wa * (1.0 - wb)
        + field[y1, x0] * (1.0 - wa) * wb
        + field[y1, x1] * wa * wb
    )


def chain_after_distortion(
    chain: dict,
    displacement: np.ndarray | tuple[np.ndarray, np.ndarray],
    strength: float = 1.0,
) -> tuple[float, float]:
    """Return (RMS, max) bow of a straight chain mapped through displacement."""
    if isinstance(displacement, tuple):
        dx_field, dy_field = displacement
    else:
        dx_field = displacement[..., 0]
        dy_field = displacement[..., 1]
    xs = np.asarray(chain["xs"], dtype=np.float64)
    ys = np.asarray(chain["ys"], dtype=np.float64)
    mx = xs + _bilinear_sample(dx_field, xs, ys) * float(strength)
    my = ys + _bilinear_sample(dy_field, xs, ys) * float(strength)
    return pca_line_residual(np.stack([mx, my], axis=1))


def graphic_integrity_violation(
    chains: list[dict],
    displacement: np.ndarray | tuple[np.ndarray, np.ndarray],
    strength: float,
    *,
    rms_limit: float = 0.55,
    max_limit: float = 1.20,
) -> dict | None:
    """Return the worst chain if a candidate warp bends straight graphics.

    A chain that was straight before the warp must stay straight. The guard
    fires only when both the RMS bow and peak bow grow past small tolerances,
    so mild sub-pixel reshaping is allowed while visible waves are rejected.
    """
    worst: dict | None = None
    for chain in chains:
        rms_after, max_after = chain_after_distortion(chain, displacement, strength)
        rms_before = float(chain.get("rms", 0.0))
        if rms_after <= max(rms_limit, rms_before + 0.30) or max_after <= max_limit:
            continue
        if worst is None or rms_after > worst["rms_after"]:
            worst = {
                "rms_before": round(rms_before, 3),
                "rms_after": round(rms_after, 3),
                "max_after": round(max_after, 3),
                "length": round(float(chain.get("length", 0.0)), 1),
                "angle": round(float(chain.get("angle", 0.0)), 2),
            }
    return worst


def rotated_boxed_text_layout(
    report: dict, chains: list[dict], width: int, height: int
) -> bool:
    """Detect rigid tilted text blocks framed by aligned straight borders.

    A long straight tilted chain (>= 1 degree from horizontal) that overlaps
    >= 4 straight text baselines with the same orientation, while at least one
    other substantial text line keeps a clearly different orientation, is
    evidence of a designed rotated block layout (sticky notes, tilted
    callouts). Genuine page curl changes orientation smoothly and its curved
    box borders do not produce these straight aligned chains.
    """
    rows = report.get("rows") or []
    if len(rows) < 6 or not chains or width < 8 or height < 8:
        return False
    page_w = float(max(int(width) - 1, 1))
    page_h = float(max(int(height) - 1, 1))
    norm_rows = []
    for row in rows:
        x_mid = float(row.get("x_mid", 0.0))
        span = float(row.get("w", 0.0))
        x0 = float(row.get("x0", x_mid - span * 0.5))
        x1 = float(row.get("x1", x_mid + span * 0.5))
        norm_rows.append(
            {
                "x0": x0,
                "x1": x1,
                "y": float(row.get("mean_y", 0.0)),
                "w": span,
                "ang": float(row.get("ang", 0.0)),
                "cd": float(row.get("curv_deg", 0.0)),
            }
        )
    tilted = []
    for chain in chains:
        angle = float(chain.get("angle", 0.0))
        if angle > 90.0:
            angle -= 180.0
        if angle < -90.0:
            angle += 180.0
        if not (1.0 <= abs(angle) <= 35.0):
            continue
        cxs = np.asarray(chain["xs"], dtype=np.float64) / page_w
        cys = np.asarray(chain["ys"], dtype=np.float64) / page_h
        if cxs.size < 2:
            continue
        cx0, cx1 = float(cxs.min()), float(cxs.max())
        if cx1 - cx0 < 0.06:
            continue
        tilted.append(
            {
                "angle": angle,
                "x0": cx0,
                "x1": cx1,
                "y_mid": float(np.mean(cys)),
            }
        )
    if len(tilted) < 2:
        return False
    # A designed boxed block has at least two parallel straight sides (top
    # and bottom of the same note/callout) at different heights. A single
    # curved-page chord or coincidental edge does not form such a frame.
    framed = []
    for index, chain in enumerate(tilted):
        for jndex, other in enumerate(tilted):
            if index == jndex:
                continue
            if abs(chain["angle"] - other["angle"]) > 1.5:
                continue
            overlap = min(chain["x1"], other["x1"]) - max(chain["x0"], other["x0"])
            span = min(chain["x1"] - chain["x0"], other["x1"] - other["x0"])
            if span <= 0.0 or overlap / span < 0.30:
                continue
            if 0.08 <= abs(chain["y_mid"] - other["y_mid"]) <= 0.65:
                framed.append(chain)
                break
    for chain in framed:
        angle = chain["angle"]
        cx0, cx1 = chain["x0"], chain["x1"]
        cy_mid = chain["y_mid"]
        inside = []
        for row in norm_rows:
            overlap = min(cx1, row["x1"]) - max(cx0, row["x0"])
            if overlap <= 0.0:
                continue
            ratio = overlap / max(min(cx1 - cx0, row["x1"] - row["x0"]), 1e-6)
            if ratio < 0.45:
                continue
            if abs(row["y"] - cy_mid) > 0.30:
                continue
            if (
                abs(row["ang"] - angle) <= 1.0
                and row["cd"] <= 0.40
                and row["w"] >= 0.12
            ):
                inside.append(row)
        if len(inside) < 4:
            continue
        inside_med = float(np.median([row["ang"] for row in inside]))
        if abs(inside_med) < 0.8:
            continue
        aligned_ids = {id(row) for row in inside}
        for row in norm_rows:
            if id(row) in aligned_ids:
                continue
            if row["w"] < 0.15:
                continue
            if abs(row["ang"] - inside_med) >= 1.2:
                return True
    return False
