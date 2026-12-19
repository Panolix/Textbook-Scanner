"""Live pipeline evaluation for Textbook Scanner.

Runs live checks, objective quality metrics and A/B comparisons of the
processing pipeline on real captured book photos.

Subcommands
-----------
analyze   Inspect an existing project folder (project.json + work outputs):
          per-page/per-photo metrics, boundary overlays, contact sheets,
          PDF checks and pass/fail live checks.
live-run  Run import + preprocess (optionally + PDF/OCR) in an isolated app
          state on a photo folder, using the app's own pipeline functions.
ab        Run controlled preprocessing variants on selected pages of an
          existing project and write side-by-side A/B comparisons.

Everything is read-only with respect to the project folder and the source
photos; all artifacts are written under --out.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from PIL import Image, ImageOps  # noqa: E402

LONG_EDGE = 1600

# ---------------------------------------------------------------------------
# Image helpers
# ---------------------------------------------------------------------------


def resize_long(image: np.ndarray, target: int = LONG_EDGE) -> np.ndarray:
    h, w = image.shape[:2]
    scale = min(1.0, float(target) / max(h, w))
    if scale >= 0.999:
        return image
    return cv2.resize(
        image,
        (max(1, round(w * scale)), max(1, round(h * scale))),
        interpolation=cv2.INTER_AREA,
    )


def read_bgr(path: Path, max_long: int | None = None) -> np.ndarray:
    with Image.open(path) as img:
        rgb = ImageOps.exif_transpose(img).convert("RGB")
        if max_long is not None and max(rgb.size) > max_long:
            scale = max_long / max(rgb.size)
            rgb = rgb.resize(
                (
                    max(1, round(rgb.size[0] * scale)),
                    max(1, round(rgb.size[1] * scale)),
                ),
                Image.Resampling.LANCZOS,
            )
        arr = np.asarray(rgb)[:, :, ::-1]
    return np.ascontiguousarray(arr)


def lab_float(bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """OpenCV Lab scaled to L in 0..255 and a/b centred on 0."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    return lab[..., 0], lab[..., 1] - 128.0, lab[..., 2] - 128.0


def imwrite(path: Path, image: np.ndarray, quality: int = 88) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    params = (
        [cv2.IMWRITE_JPEG_QUALITY, quality]
        if path.suffix.lower() in (".jpg", ".jpeg")
        else []
    )
    cv2.imwrite(str(path), image, params)


# ---------------------------------------------------------------------------
# Objective page metrics (operate on a ~1600 px long-edge BGR image)
# ---------------------------------------------------------------------------


def tone_and_paper(small: np.ndarray) -> dict:
    L, a, b = lab_float(small)
    h, w = L.shape
    paper_L = float(np.percentile(L, 85))
    ink_L = float(np.percentile(L, 5))
    chroma = np.sqrt(a * a + b * b)
    paper_mask = (L >= np.percentile(L, 80)) & (chroma <= 40)
    if int(paper_mask.sum()) > 100:
        paper_a = float(np.median(a[paper_mask]))
        paper_b = float(np.median(b[paper_mask]))
    else:
        paper_a = paper_b = 0.0
    # Paper brightness grid (12 rows x 9 cols): per-cell 85th percentile
    rows, cols = 12, 9
    ys = np.linspace(0, h, rows + 1).astype(int)
    xs = np.linspace(0, w, cols + 1).astype(int)
    cells = []
    for iy in range(rows):
        for ix in range(cols):
            cell = L[ys[iy] : ys[iy + 1], xs[ix] : xs[ix + 1]]
            cells.append(float(np.percentile(cell, 85)))
    cells_a = np.asarray(cells)
    return {
        "paper_L": paper_L,
        "ink_L": ink_L,
        "contrast": paper_L - ink_L,
        "paper_uniformity": float(
            np.percentile(cells_a, 95) - np.percentile(cells_a, 5)
        ),
        "paper_a": paper_a,
        "paper_b": paper_b,
        "clip_hi_pct": float(np.mean(L >= 250.0) * 100.0),
        "clip_lo_pct": float(np.mean(L <= 8.0) * 100.0),
    }


def glare_metrics(small: np.ndarray) -> dict:
    """Specular-glare indicators on a ~1600 px image (tile based).

    A tile counts as glare-affected when its paper is near-clipped
    (p95 >= 244) while any printed content inside it is lifted to a pale,
    low-contrast, neutral range (p05 >= 120, range 35..70). Blank paper
    (tiny range) and normal dark print (p05 < 120) are not counted.
    hot_tile_pct: share of tiles whose paper p95 is already clipped (>= 250).
    """
    L, a, b = lab_float(small)
    chroma = np.sqrt(a * a + b * b)
    h, w = L.shape
    tile = max(24, int(round(min(h, w) / 22.0)))
    n = 0
    glare = 0
    hot = 0
    for y in range(0, h - tile + 1, tile):
        for x in range(0, w - tile + 1, tile):
            tL = L[y : y + tile, x : x + tile]
            p95 = float(np.percentile(tL, 95))
            p05 = float(np.percentile(tL, 5))
            rng = p95 - p05
            n += 1
            if p95 >= 250.0:
                hot += 1
            if (
                p95 >= 244.0
                and p05 >= 120.0
                and 35.0 <= rng <= 70.0
                and float(np.median(chroma[y : y + tile, x : x + tile])) <= 14.0
                and float(np.mean((tL > p05 + 12) & (tL < p95 - 22))) >= 0.12
            ):
                glare += 1
    return {
        "glare_pct": float(glare / max(n, 1) * 100.0),
        "hot_tile_pct": float(hot / max(n, 1) * 100.0),
    }


def edge_metrics(small: np.ndarray, paper_L: float) -> dict:
    """Border/edge analysis: dark or coloured strips, edge uniformity and how far
    printed content sits from each border (inset as % of the dimension)."""
    L, a, b = lab_float(small)
    h, w = L.shape
    chroma = np.sqrt(a * a + b * b)
    out: dict = {}
    for side in ("left", "right", "top", "bottom"):
        dim = w if side in ("left", "right") else h
        t = max(3, int(round(dim * 0.006)))
        if side == "left":
            Lb, cb = L[:, :t], chroma[:, :t]
            prof = L[:, : max(5, int(w * 0.15))].mean(axis=1)
        elif side == "right":
            Lb, cb = L[:, w - t :], chroma[:, w - t :]
            prof = L[:, w - max(5, int(w * 0.15)) :].mean(axis=1)
        elif side == "top":
            Lb, cb = L[:t, :], chroma[:t, :]
            prof = L[: max(5, int(h * 0.15)), :].mean(axis=0)
        else:
            Lb, cb = L[h - t :, :], chroma[h - t :, :]
            prof = L[h - max(5, int(h * 0.15)) :, :].mean(axis=0)
        out[f"edge_dark_{side}"] = float(np.mean(Lb < 115.0) * 100.0)
        out[f"edge_chroma_{side}"] = float(np.mean(cb > 32.0) * 100.0)
        out[f"edge_uni_{side}"] = float(np.std(prof))
        out[f"edge_mean_{side}"] = float(np.mean(Lb))

    # Content inset: scan inward from each border for the first sustained
    # non-paper row/column (ink, artwork or colour).
    nonpaper = (L < paper_L * 0.62) | (chroma > 36.0)
    limit_side = int(w * 0.18)
    limit_tb = int(h * 0.18)

    def inset_x(from_right: bool) -> float:
        prof = nonpaper[:, ::-1] if from_right else nonpaper
        prof = prof.mean(axis=0)
        lim = min(limit_side, prof.size - 1)
        for i in range(lim):
            if (
                prof[i] >= 0.02
                and prof[min(i + 1, lim)] >= 0.02
                and prof[min(i + 2, lim)] >= 0.02
            ):
                return (i / w) * 100.0
        return (lim / w) * 100.0

    def inset_y(from_bottom: bool) -> float:
        prof = nonpaper[::-1, :] if from_bottom else nonpaper
        prof = prof.mean(axis=1)
        lim = min(limit_tb, prof.size - 1)
        for i in range(lim):
            if (
                prof[i] >= 0.02
                and prof[min(i + 1, lim)] >= 0.02
                and prof[min(i + 2, lim)] >= 0.02
            ):
                return (i / h) * 100.0
        return (lim / h) * 100.0

    out["inset_left_pct"] = inset_x(False)
    out["inset_right_pct"] = inset_x(True)
    out["inset_top_pct"] = inset_y(False)
    out["inset_bottom_pct"] = inset_y(True)
    return out


def _empty_geometry() -> dict:
    return {
        "text_lines": 0,
        "curl": 0.0,
        "curved_lines": 0,
        "max_bow_px": 0.0,
        "max_bow_pct_w": 0.0,
        "skew_med_deg": 0.0,
        "skew_max_deg": 0.0,
        "chord_med_deg": 0.0,
        "chord_p90_deg": 0.0,
        "dev_mean_deg": 0.0,
        "dev_p90_deg": 0.0,
        "worst_col_dev_p90_deg": 0.0,
        "worst_col_tilt_p90_deg": 0.0,
        "worst_col_abs_med_deg": 0.0,
        "text_columns": 0,
        "columns_json": "[]",
    }


def text_geometry(small: np.ndarray) -> dict:
    """All-line, all-column text geometry using the pipeline's own analyzer.

    Uses ``inclusive_text_lines`` (strict long lines plus relaxed narrow-column
    baselines) and span-normalized angle metrics so narrow/sidebar columns
    cannot be silently missed by the old strict detector blind spot.
    """
    from textbook_scanner.pipeline import smart_dewarp as sd

    sample = sd.analysis_image(small)
    lines = sd.inclusive_text_lines(sample)
    if not lines:
        return _empty_geometry()
    h, w = sample.shape[:2]
    report = sd._geometry_report(lines, w, h)
    bows = [float(line.curvature) for line in lines]
    skews = []
    for line in lines:
        coef = np.asarray(line.polynomial, dtype=np.float64)
        slope = float(coef[-2])  # derivative at center (gx=0)
        angle = math.degrees(math.atan(slope * 2.0 / max(w - 1, 1)))
        skews.append(abs(angle))
    align = sd._line_chord_stats(lines, w)
    columns = []
    worst_dev = 0.0
    worst_tilt = 0.0
    worst_abs_med = 0.0
    for column, stat in zip(report["columns"], report["col_stats"]):
        if stat.get("n", 0) < 3:
            continue
        columns.append(
            {
                "n": int(stat["n"]),
                "center": round(float(column["center"]), 3),
                "signed_tilt_deg": round(float(stat["signed_med"]), 3),
                "abs_tilt_med_deg": round(float(stat["abs_med"]), 3),
                "abs_tilt_p90_deg": round(float(stat["abs_p90"]), 3),
                "dev_mean_deg": round(float(stat["dev_mean"]), 3),
                "dev_p90_deg": round(float(stat["dev_p90"]), 3),
                "curv_p90_px": round(float(stat["curv_p90"]), 3),
            }
        )
        worst_dev = max(worst_dev, float(stat["dev_p90"]))
        worst_tilt = max(worst_tilt, float(stat["abs_p90"]))
        worst_abs_med = max(worst_abs_med, float(stat["abs_med"]))
    if not columns:
        worst_dev = float(report["dev_p90"])
        worst_tilt = float(report["tilt_p90"])
        worst_abs_med = float(np.median(np.abs([s["ang"] for s in report["rows"]])))
    return {
        "text_lines": len(lines),
        "curl": round(float(report["curv_score"]), 4),
        "curved_lines": int(report["curved_lines"]),
        "max_bow_px": round(max(bows), 3),
        "max_bow_pct_w": round(max(bows) / max(w - 1, 1) * 100.0, 3),
        "skew_med_deg": round(float(np.median(skews)), 3),
        "skew_max_deg": round(float(np.max(skews)), 3),
        "chord_med_deg": align["tilt_med"],
        "chord_p90_deg": align["tilt_p90"],
        "dev_mean_deg": round(float(report["dev_mean"]), 3),
        "dev_p90_deg": round(float(report["dev_p90"]), 3),
        "worst_col_dev_p90_deg": round(worst_dev, 3),
        "worst_col_tilt_p90_deg": round(worst_tilt, 3),
        "worst_col_abs_med_deg": round(worst_abs_med, 3),
        "text_columns": len(columns),
        "columns_json": json.dumps(columns, separators=(",", ":")),
    }


def sharpness(small: np.ndarray) -> dict:
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
    lap = cv2.Laplacian(gray, cv2.CV_32F).var()
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    ten = float(np.mean(gx * gx + gy * gy))
    return {"lap_var": float(lap), "tenengrad": ten}


def gutter_metrics(small: np.ndarray, side: str, paper_L: float) -> dict:
    """Residual inner-gutter shading in the final page (portrait orientation)."""
    if side not in ("left", "right"):
        return {"gutter_shade_pct": 0.0}
    L, _, _ = lab_float(small)
    h, w = L.shape
    strip = max(4, int(w * 0.05))
    if side == "left":
        inner = L[:, w - strip :]
        mid = L[:, int(w * 0.35) : int(w * 0.65)]
    else:
        inner = L[:, :strip]
        mid = L[:, int(w * 0.35) : int(w * 0.65)]
    inner_paper = float(np.median(np.percentile(inner, 85, axis=0)))
    mid_paper = float(np.median(np.percentile(mid, 85, axis=0)))
    return {
        "gutter_shade_pct": round(
            (mid_paper - inner_paper) / max(mid_paper, 1.0) * 100.0, 2
        )
    }


def before_after_metrics(
    before_img: np.ndarray,
    after_small: np.ndarray,
    after_metrics: dict | None = None,
) -> dict:
    """Compare the pre-curl raster with the published page at 1600 px height."""
    h, w = after_small.shape[:2]
    before = cv2.resize(before_img, (w, h), interpolation=cv2.INTER_AREA)
    out: dict = {}
    ta = tone_and_paper(before)
    out.update(
        {
            f"before_{k}": v
            for k, v in ta.items()
            if k in ("paper_L", "contrast", "paper_uniformity")
        }
    )
    ea = edge_metrics(before, ta["paper_L"])
    eg = edge_metrics(after_small, tone_and_paper(after_small)["paper_L"])
    for side in ("left", "right", "top", "bottom"):
        out[f"dewarp_inset_delta_{side}_pct"] = round(
            eg[f"inset_{side}_pct"] - ea[f"inset_{side}_pct"], 3
        )
    tg = text_geometry(before)
    after = after_metrics if after_metrics is not None else text_geometry(after_small)
    out["before_curl"] = tg["curl"]
    out["before_text_lines"] = tg["text_lines"]
    out["before_chord_med_deg"] = tg["chord_med_deg"]
    out["before_chord_p90_deg"] = tg["chord_p90_deg"]
    out["before_dev_mean_deg"] = tg["dev_mean_deg"]
    out["before_dev_p90_deg"] = tg["dev_p90_deg"]
    out["before_worst_col_dev_p90_deg"] = tg["worst_col_dev_p90_deg"]
    out["before_worst_col_tilt_p90_deg"] = tg["worst_col_tilt_p90_deg"]
    out["dewarp_dev_delta_mean_deg"] = round(
        float(after.get("dev_mean_deg", 0.0)) - tg["dev_mean_deg"], 3
    )
    out["dewarp_dev_delta_p90_deg"] = round(
        float(after.get("dev_p90_deg", 0.0)) - tg["dev_p90_deg"], 3
    )
    out["dewarp_worst_col_dev_delta_deg"] = round(
        float(after.get("worst_col_dev_p90_deg", 0.0)) - tg["worst_col_dev_p90_deg"],
        3,
    )
    out["dewarp_worst_col_tilt_delta_deg"] = round(
        float(after.get("worst_col_tilt_p90_deg", 0.0)) - tg["worst_col_tilt_p90_deg"],
        3,
    )
    out["dewarp_dev_reduction_pct"] = (
        round(
            (tg["dev_mean_deg"] - float(after.get("dev_mean_deg", 0.0)))
            / max(tg["dev_mean_deg"], 1e-6)
            * 100.0,
            1,
        )
        if tg["dev_mean_deg"] > 0
        else 0.0
    )
    ga = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gb = cv2.cvtColor(after_small, cv2.COLOR_BGR2GRAY).astype(np.float32)
    try:
        (dx, dy), response = cv2.phaseCorrelate(ga, gb)
        out["global_shift_px"] = round(float(math.hypot(dx, dy)), 3)
        out["global_shift_pct_w"] = round(float(math.hypot(dx, dy) / w * 100.0), 3)
        out["phase_response"] = round(float(response), 3)
    except cv2.error:
        pass
    return out


# ---------------------------------------------------------------------------
# Photo-level boundary probes (original photo vs detected boundary)
# ---------------------------------------------------------------------------


def _curve_points(curve) -> np.ndarray:
    return np.asarray(curve, dtype=np.float64).reshape(-1, 2)


def probe_boundary_outside(
    photo_small: np.ndarray,
    geometry: dict,
    outer_keys: list[str],
    page_paper_L: float,
) -> dict:
    """Sample the photo just outside/inside each outer boundary curve.

    A boundary that sits *inside* the page (under-crop) leaves page-like
    surface outside: bright neutral paper or content that continues the
    photo inside the curve.  Returns per-side and aggregate fractions.
    """
    h, w = photo_small.shape[:2]
    boundary = geometry.get("boundary") or {}
    fx, fy = geometry.get("frame_size", [w, h])
    sx, sy = w / float(fx), h / float(fy)
    L, a, b = lab_float(photo_small)
    chroma = np.sqrt(a * a + b * b)
    # boundary points are in upright rotated frame coordinates; when rotation
    # is 90/270 the caller passes a matching rotated photo_small (shape swap).
    res: dict = {"out_paper_frac": {}, "out_similar_frac": {}, "in_paper_frac": {}}
    for key in outer_keys:
        pts = _curve_points(boundary.get(key) or []) * [sx, sy]
        if len(pts) < 5:
            continue
        out_paper = []
        out_similar = []
        in_paper = []
        for idx in range(2, len(pts) - 2):
            p = pts[idx]
            tan = pts[idx + 2] - pts[idx - 2]
            norm = math.hypot(tan[0], tan[1])
            if norm < 1e-6:
                continue
            tx, ty = tan[0] / norm, tan[1] / norm
            nx, ny = ty, -tx
            # orient outward
            if key == "top" and ny > 0:
                nx, ny = -nx, -ny
            elif key == "bottom" and ny < 0:
                nx, ny = -nx, -ny
            elif key == "left" and nx > 0:
                nx, ny = -nx, -ny
            elif key == "right" and nx < 0:
                nx, ny = -nx, -ny

            def sample(depth: float):
                x = p[0] + nx * depth
                y = p[1] + ny * depth
                if x < 1 or y < 1 or x > w - 2 or y > h - 2:
                    return None
                xi, yi = int(round(x)), int(round(y))
                return (
                    float(L[yi, xi]),
                    float(chroma[yi, xi]),
                    float(a[yi, xi]),
                    float(b[yi, xi]),
                )

            inside = [
                s for d in (0.010, 0.022, 0.035) if (s := sample(-d * w)) is not None
            ]
            outside = [s for d in (0.008, 0.018) if (s := sample(d * w)) is not None]
            if not inside or not outside:
                continue
            in_L = float(np.median([s[0] for s in inside]))
            in_c = float(np.median([s[1] for s in inside]))
            in_paper.append(
                1.0 if (in_L >= 0.72 * page_paper_L and in_c <= 26.0) else 0.0
            )
            in_a = float(np.median([q[2] for q in inside]))
            in_b = float(np.median([q[3] for q in inside]))
            for s in outside:
                out_paper.append(
                    1.0 if (s[0] >= 0.72 * page_paper_L and s[1] <= 26.0) else 0.0
                )
                # Lab distance to the inside reference (surface continuation)
                dist = math.sqrt(
                    (s[0] - in_L) ** 2 + (s[2] - in_a) ** 2 + (s[3] - in_b) ** 2
                )
                out_similar.append(1.0 if dist < 13.0 else 0.0)
        if out_paper:
            res["out_paper_frac"][key] = round(float(np.mean(out_paper)) * 100.0, 1)
            res["out_similar_frac"][key] = round(float(np.mean(out_similar)) * 100.0, 1)
            res["in_paper_frac"][key] = round(float(np.mean(in_paper)) * 100.0, 1)
    all_paper = [v for v in res["out_paper_frac"].values()]
    all_sim = [v for v in res["out_similar_frac"].values()]
    res["outside_paper_max"] = max(all_paper) if all_paper else 0.0
    res["outside_similar_max"] = max(all_sim) if all_sim else 0.0
    return res


# ---------------------------------------------------------------------------
# Project loading / per-page analysis
# ---------------------------------------------------------------------------


def load_project(project_dir: Path) -> tuple[dict, list[dict]]:
    pj_path = project_dir / "project.json"
    if not pj_path.is_file():
        raise SystemExit(f"project.json not found in {project_dir}")
    data = json.loads(pj_path.read_text(encoding="utf-8"))
    return data["project"], data["pages"]


def _resolve(root: Path, value: str | None) -> Path | None:
    if not value:
        return None
    p = Path(value)
    return p if p.is_absolute() else root / p


def analyze_page(root: Path, page: dict) -> dict:
    from textbook_scanner.pipeline import spread as spread_mod

    page_no = int(page["page_no"])
    source = _resolve(root, page.get("source_path"))
    work = _resolve(root, page.get("work_path"))
    flags = [f for f in (page.get("flags") or "").split(",") if f]
    rec: dict = {
        "page_no": page_no,
        "source_name": page.get("source_name", ""),
        "side": page.get("side", "single"),
        "flags": ",".join(flags),
        "width": int(page.get("width") or 0),
        "height": int(page.get("height") or 0),
        "status": page.get("status", ""),
    }
    geometry = {}
    if source is not None:
        gpath = source.with_suffix(".geometry.json")
        if gpath.is_file():
            geometry = json.loads(gpath.read_text(encoding="utf-8"))
    rec["aspect"] = float(geometry.get("aspect") or 0.0)
    rec["effective_dpi"] = float(
        geometry.get("effective_dpi")
        or 0.335 * max(rec["width"], rec["height"]) / 3508 * 300
    )
    rec["src_sharpness"] = float(geometry.get("sharpness") or 0.0)
    rec["rotation"] = int(geometry.get("rotation") or 0)
    quad = geometry.get("quad")
    if quad:
        try:
            rec["quad_aspect"] = round(
                float(spread_mod.quad_aspect(np.asarray(quad, float))), 4
            )
        except Exception:
            rec["quad_aspect"] = 0.0
    else:
        rec["quad_aspect"] = 0.0

    report = {}
    if work is not None:
        rpath = work.with_suffix(".dewarp.json")
        if rpath.is_file():
            try:
                report = json.loads(rpath.read_text(encoding="utf-8"))
            except Exception:
                report = {}
    rec["dewarp_status"] = report.get("status", "")
    rec["dewarp_reason"] = report.get("reason", "")
    metrics = report.get("metrics") or {}
    rec["dewarp_curl_before"] = float(metrics.get("curl_before") or 0.0)
    rec["dewarp_lines_before"] = int(metrics.get("lines_before") or 0)
    rec["dewarp_strength"] = float(metrics.get("strength") or 0.0)
    rec["dewarp_max_disp_pct"] = round(
        float(metrics.get("max_displacement_fraction") or 0.0) * 100.0, 3
    )
    rec["neural"] = (
        "neural_dewarped" in flags or "neural_straightness" in rec["dewarp_reason"]
    )

    before_path = None
    if work is not None:
        cand = work.with_name(work.stem + "_before_dewarp.jpg")
        if cand.is_file():
            before_path = cand

    if work is None or not work.is_file():
        rec["missing_work"] = True
        return rec

    work_full = cv2.imread(str(work))
    if work_full is None:
        rec["missing_work"] = True
        return rec
    small = resize_long(work_full)
    tm = tone_and_paper(small)
    rec.update(tm)
    rec.update(glare_metrics(small))
    rec.update(edge_metrics(small, tm["paper_L"]))
    rec.update(text_geometry(small))
    sh = sharpness(small)
    rec.update(sh)
    rec.update(gutter_metrics(small, rec["side"], tm["paper_L"]))

    # Source (rectified) comparison at the same analysis scale
    if source is not None and source.is_file():
        src_full = cv2.imread(str(source))
        if src_full is not None:
            src_small = resize_long(src_full)
            st = tone_and_paper(src_small)
            rec["src_paper_L"] = st["paper_L"]
            rec["src_contrast"] = st["contrast"]
            rec["src_paper_uniformity"] = st["paper_uniformity"]
            rec["src_clip_hi_pct"] = st["clip_hi_pct"]
            sgl = glare_metrics(src_small)
            rec["src_glare_pct"] = sgl["glare_pct"]
            rec["src_hot_tile_pct"] = sgl["hot_tile_pct"]
            rec["sharp_ratio"] = round(
                sh["lap_var"] / max(sharpness(src_small)["lap_var"], 1e-6), 3
            )
    # Before-dewarp comparison
    if before_path is not None:
        before_img = cv2.imread(str(before_path))
        if before_img is not None:
            rec.update(before_after_metrics(before_img, small, rec))
    return rec


def analyze_photos(
    project_dir: Path,
    pages: list[dict],
    page_recs: dict[int, dict],
    source_dir: Path | None,
) -> list[dict]:
    """Per-photo geometry: spine, coverage, aspect consistency, boundary probes."""
    from textbook_scanner.pipeline.orientation import apply_rotation

    by_photo: dict[str, list[dict]] = {}
    for p in pages:
        by_photo.setdefault(p["source_name"], []).append(p)
    rows: list[dict] = []
    spreads_aspects: list[float] = []
    for name, items in by_photo.items():
        items = sorted(items, key=lambda p: int(p["page_no"]))
        geoms = []
        for p in items:
            sp = _resolve(project_dir, p["source_path"])
            gp = sp.with_suffix(".geometry.json") if sp else None
            g = (
                json.loads(gp.read_text(encoding="utf-8"))
                if gp and gp.is_file()
                else {}
            )
            geoms.append(g)
        g0 = geoms[0]
        fw, fh = g0.get("frame_size", [0, 0])
        rec: dict = {
            "photo": name,
            "pages": ",".join(str(p["page_no"]) for p in items),
            "page_count": len(items),
            "kind": "spread"
            if len(items) > 1
            else ("single" if items[0].get("side") == "single" else "split_fallback"),
            "rotation": int(g0.get("rotation") or 0),
            "frame_w": int(fw),
            "frame_h": int(fh),
            "aspect": round(float(g0.get("aspect") or 0.0), 4),
        }
        if len(items) == 2:
            spreads_aspects.append(rec["aspect"])
            quads = [np.asarray(g["quad"], float) for g in geoms]
            # spine = inner edge of the left page (right side of its quad)
            lq, rq = quads
            spine_l = ((lq[1][0] + lq[2][0]) / 2.0) / fw * 100.0
            spine_r = ((rq[0][0] + rq[3][0]) / 2.0) / fw * 100.0
            outer_l = ((lq[0][0] + lq[3][0]) / 2.0) / fw * 100.0
            outer_r = ((rq[1][0] + rq[2][0]) / 2.0) / fw * 100.0
            width_l = spine_l - outer_l
            width_r = outer_r - spine_r
            # top/bottom extents of each page (frame coverage)
            rec.update(
                spine_pct=round(spine_l, 3),
                spine_mismatch_pct=round(abs(spine_l - spine_r), 3),
                outer_left_pct=round(outer_l, 3),
                outer_right_pct=round(outer_r, 3),
                width_left_pct=round(width_l, 3),
                width_right_pct=round(width_r, 3),
                width_balance_pct=round(
                    (width_r - width_l) / max((width_l + width_r) / 2, 1e-6) * 100.0, 2
                ),
                top_min=round(float(min(lq[:, 1].min(), rq[:, 1].min())), 1),
                bottom_max=round(float(max(lq[:, 1].max(), rq[:, 1].max())), 1),
            )
            # quad aspect from each page
            rec["quad_aspect_mean"] = round(
                float(
                    np.mean(
                        [
                            page_recs[int(p["page_no"])].get("quad_aspect", 0.0)
                            for p in items
                        ]
                    )
                ),
                4,
            )
        else:
            q = np.asarray(g0["quad"], float) if g0.get("quad") else None
            rec["quad_aspect_mean"] = page_recs[int(items[0]["page_no"])].get(
                "quad_aspect", 0.0
            )
            if q is not None:
                rec.update(
                    outer_left_pct=round(float(q[[0, 3], 0].mean()) / fw * 100.0, 3),
                    outer_right_pct=round(float(q[[1, 2], 0].mean()) / fw * 100.0, 3),
                    top_min=round(float(q[:, 1].min()), 1),
                    bottom_max=round(float(q[:, 1].max()), 1),
                )
        # Boundary probes against the source photo
        if source_dir is not None and (source_dir / name).is_file():
            try:
                photo = read_bgr(source_dir / name, max_long=2400)
                rot = rec["rotation"]
                if rot:
                    photo = apply_rotation(photo, rot)
                probe_agg_paper, probe_agg_sim = [], []
                for p, g in zip(items, geoms):
                    pr = page_recs[int(p["page_no"])]
                    keys = ["top", "bottom"]
                    side = p.get("side")
                    if side == "left":
                        keys.append("left")
                    elif side == "right":
                        keys.append("right")
                    else:
                        keys.extend(["left", "right"])
                    probe = probe_boundary_outside(
                        photo, g, keys, float(pr.get("paper_L") or 200.0)
                    )
                    for k, v in probe["out_paper_frac"].items():
                        rec[f"out_paper_{int(p['page_no'])}_{k}"] = v
                    for k, v in probe["out_similar_frac"].items():
                        rec[f"out_similar_{int(p['page_no'])}_{k}"] = v
                    probe_agg_paper.extend(probe["out_paper_frac"].values())
                    probe_agg_sim.extend(probe["out_similar_frac"].values())
                rec["outside_paper_max"] = (
                    max(probe_agg_paper) if probe_agg_paper else 0.0
                )
                rec["outside_similar_max"] = (
                    max(probe_agg_sim) if probe_agg_sim else 0.0
                )
            except Exception as exc:  # noqa: BLE001
                rec["probe_error"] = str(exc)
        rows.append(rec)
    if spreads_aspects:
        med = statistics.median(spreads_aspects)
        for rec in rows:
            if rec["kind"] == "spread" and rec["aspect"] > 0:
                rec["aspect_dev_pct"] = round((rec["aspect"] - med) / med * 100.0, 2)
            else:
                rec["aspect_dev_pct"] = 0.0
        # spine deviation against nearby spreads (window 9)
        spread_rows = [r for r in rows if r["kind"] == "spread"]
        for i, rec in enumerate(spread_rows):
            lo, hi = max(0, i - 6), min(len(spread_rows), i + 7)
            neigh = [r["spine_pct"] for r in spread_rows[lo:hi] if r is not rec]
            rec["spine_local_dev_pct"] = (
                round(rec["spine_pct"] - statistics.median(neigh), 2) if neigh else 0.0
            )
        for rec in rows:
            rec.setdefault("spine_local_dev_pct", 0.0)
    return rows


# ---------------------------------------------------------------------------
# PDF checks
# ---------------------------------------------------------------------------


def analyze_pdf(
    pdf_path: Path,
    pages: list[dict],
    out_dir: Path | None = None,
    render_pages: list[int] | None = None,
) -> dict:
    info: dict = {"path": str(pdf_path), "exists": pdf_path.is_file()}
    if not pdf_path.is_file():
        return info
    from pypdf import PdfReader

    size_bytes = pdf_path.stat().st_size
    try:
        reader = PdfReader(str(pdf_path))
    except Exception as exc:  # noqa: BLE001
        info["error"] = str(exc)
        return info
    n = len(reader.pages)
    info.update(
        page_count=n,
        size_mb=round(size_bytes / 1e6, 2),
        bytes_per_page_mb=round(size_bytes / max(n, 1) / 1e6, 3),
        encrypted=bool(reader.is_encrypted),
        metadata={str(k): str(v) for k, v in (reader.metadata or {}).items()},
    )
    try:
        bookmarks = reader.outline

        def count_items(items) -> int:
            total = 0
            for it in items:
                if isinstance(it, list):
                    total += count_items(it)
                else:
                    total += 1
            return total

        info["bookmarks"] = count_items(bookmarks)
    except Exception:
        info["bookmarks"] = None

    per_page = []
    edge_text_pages = []
    for idx, pg in enumerate(reader.pages):
        rec: dict = {"page_no": idx + 1}
        mb = None
        try:
            mb = pg.mediabox
            rec["pdf_w_pt"] = round(float(mb.width), 2)
            rec["pdf_h_pt"] = round(float(mb.height), 2)
            rec["pdf_aspect"] = round(float(mb.height) / max(float(mb.width), 1e-6), 4)
            xo = pg.get("/Resources", {}).get("/XObject", {})
            xo = xo.get_object() if hasattr(xo, "get_object") else xo
            best = None
            for _, ref in (xo or {}).items():
                obj = ref.get_object() if hasattr(ref, "get_object") else ref
                if obj.get("/Subtype") == "/Image":
                    w, h = int(obj.get("/Width", 0)), int(obj.get("/Height", 0))
                    if best is None or w * h > best[0] * best[1]:
                        best = (w, h)
                        rec["img_filter"] = str(obj.get("/Filter"))
                        rec["img_bits"] = int(obj.get("/BitsPerComponent", 0) or 0)
            if best:
                rec["img_w"], rec["img_h"] = best
                rec["img_aspect"] = round(best[1] / max(best[0], 1), 4)
        except Exception as exc:  # noqa: BLE001
            rec["xobject_error"] = str(exc)
        # Text layer with bounding boxes (line chunks)
        try:
            chunks: list[tuple[str, list[float]]] = []

            def visitor(text, cm, tm, _font, _size, chunks=chunks):
                if text and text.strip():
                    x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                    y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                    chunks.append((text, [float(x), float(y)]))

            plain = pg.extract_text(visitor_text=visitor) or ""
            rec["text_chars"] = len(plain)
            if chunks:
                if mb is None:
                    raise ValueError("page media box unavailable")
                xs = [c[1][0] for c in chunks]
                ys = [c[1][1] for c in chunks]
                width = float(mb.width)
                height = float(mb.height)
                rec["text_min_x_frac"] = round(min(xs) / width, 4)
                rec["text_max_x_frac"] = round(max(xs) / width, 4)
                rec["text_min_y_frac"] = round(min(ys) / height, 4)
                rec["text_max_y_frac"] = round(max(ys) / height, 4)
                # text anchors are line origins; flag origins extremely close to
                # the outer edges (possible cropped/clipped text lines)
                for label, vals, bound, sign in (
                    ("left", xs, width, 1),
                    ("right", xs, width, -1),
                    ("bottom", ys, height, 1),
                    ("top", ys, height, -1),
                ):
                    limit = 0.004 if label in ("left", "right") else 0.006
                    if sign > 0:
                        n_edge = sum(1 for v in vals if v / bound < limit)
                    else:
                        n_edge = sum(1 for v in vals if (1 - v / bound) < limit)
                    if n_edge:
                        rec[f"text_edge_{label}"] = n_edge
        except Exception as exc:  # noqa: BLE001
            rec["text_error"] = str(exc)
        per_page.append(rec)
        if any(rec.get(f"text_edge_{s}") for s in ("left", "right", "top", "bottom")):
            edge_text_pages.append(idx + 1)
    info["pages"] = per_page
    info["pages_with_edge_text"] = edge_text_pages
    info["text_chars_total"] = sum(p.get("text_chars", 0) for p in per_page)
    # Render selected pages for visual verification of the actual PDF output
    if out_dir is not None and render_pages:
        try:
            import pypdfium2 as pdfium

            doc = pdfium.PdfDocument(str(pdf_path))
            rd = out_dir / "pdf_renders"
            rd.mkdir(parents=True, exist_ok=True)
            for pno in render_pages:
                if 1 <= pno <= n:
                    page_obj = doc[pno - 1]
                    bitmap = page_obj.render(scale=1.2)
                    pil = bitmap.to_pil().convert("RGB")
                    pil.save(rd / f"pdf_page_{pno:04d}.jpg", quality=88)
                    page_obj.close()
            doc.close()
        except Exception as exc:  # noqa: BLE001
            info["render_error"] = str(exc)
    return info


# ---------------------------------------------------------------------------
# Visual sheets
# ---------------------------------------------------------------------------


def _fit_into(image: np.ndarray, box_w: int, box_h: int) -> np.ndarray:
    h, w = image.shape[:2]
    scale = min(box_w / w, box_h / h)
    return cv2.resize(
        image,
        (max(1, round(w * scale)), max(1, round(h * scale))),
        interpolation=cv2.INTER_AREA,
    )


def _label(canvas, text, xy, scale=0.5, color=(240, 240, 240), thick=1) -> None:
    cv2.putText(
        canvas,
        text,
        xy,
        cv2.FONT_HERSHEY_SIMPLEX,
        scale,
        (0, 0, 0),
        thick + 2,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas, text, xy, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA
    )


def make_overlay_sheets(
    project_dir: Path,
    pages: list[dict],
    photo_rows: list[dict],
    source_dir: Path | None,
    out_dir: Path,
    cols=4,
    rows=3,
    tile_w=680,
) -> list[str]:
    """Contact sheets of all source photos with detected boundaries + spine."""
    from textbook_scanner.pipeline.orientation import apply_rotation

    if source_dir is None:
        return []
    by_photo: dict[str, list[dict]] = {}
    for p in pages:
        by_photo.setdefault(p["source_name"], []).append(p)
    photo_metric = {r["photo"]: r for r in photo_rows}
    tile_h = int(tile_w * 0.667) + 30
    sheet_paths = []
    names = sorted(by_photo)
    per_sheet = cols * rows
    for s in range(0, len(names), per_sheet):
        canvas = np.full((rows * tile_h, cols * tile_w, 3), 26, np.uint8)
        for idx, name in enumerate(names[s : s + per_sheet]):
            r, c = divmod(idx, cols)
            tile = np.full((tile_h, tile_w, 3), 26, np.uint8)
            try:
                photo = read_bgr(source_dir / name, max_long=1500)
                items = sorted(by_photo[name], key=lambda p: int(p["page_no"]))
                g0_path = _resolve(project_dir, items[0]["source_path"]).with_suffix(
                    ".geometry.json"
                )
                g0 = json.loads(g0_path.read_text(encoding="utf-8"))
                rot = int(g0.get("rotation") or 0)
                if rot:
                    photo = apply_rotation(photo, rot)
                ph, pw = photo.shape[:2]
                fw, fh = g0.get("frame_size", [pw, ph])
                if rot in (90, 270):
                    fw, fh = fh, fw
                sx, sy = pw / float(fw), ph / float(fh)
                for i, p in enumerate(items):
                    g = json.loads(
                        _resolve(project_dir, p["source_path"])
                        .with_suffix(".geometry.json")
                        .read_text(encoding="utf-8")
                    )
                    color = (60, 230, 60) if i == 0 else (0, 190, 255)
                    b = g.get("boundary") or {}
                    if b:
                        for key in ("top", "right", "bottom", "left"):
                            pts = np.asarray(b.get(key), np.float32) * [sx, sy]
                            cv2.polylines(
                                photo,
                                [pts.astype(np.int32)],
                                False,
                                color,
                                3,
                                cv2.LINE_AA,
                            )
                    elif g.get("quad"):
                        q = np.asarray(g["quad"], np.float32) * [sx, sy]
                        cv2.polylines(
                            photo, [q.astype(np.int32)], True, color, 3, cv2.LINE_AA
                        )
                    q = np.asarray(g["quad"], np.float32) * [sx, sy]
                    cx, cy = q.mean(axis=0)
                    _label(
                        photo,
                        f"p{p['page_no']} {p.get('side', '')}",
                        (int(cx) - 60, int(cy)),
                        0.8,
                        (0, 0, 255),
                        2,
                    )
                fitted = _fit_into(photo, tile_w - 4, tile_h - 30)
                y0 = 28 + (tile_h - 30 - fitted.shape[0]) // 2
                x0 = (tile_w - fitted.shape[1]) // 2
                tile[y0 : y0 + fitted.shape[0], x0 : x0 + fitted.shape[1]] = fitted
                pm = photo_metric.get(name, {})
                extra = ""
                if "aspect_dev_pct" in pm and pm["kind"] == "spread":
                    extra = f" asp={pm['aspect']:.3f}({pm['aspect_dev_pct']:+.1f}%) spine={pm.get('spine_pct', 0):.1f}%"
                    if abs(pm["aspect_dev_pct"]) > 3.0:
                        extra += "  <<< ASPECT"
                elif pm:
                    extra = f" asp={pm.get('aspect', 0):.3f}"
                _label(
                    tile,
                    f"{name.replace('.JPG', '')} p{pm.get('pages', '')}{extra}",
                    (6, 19),
                    0.45,
                )
            except Exception as exc:  # noqa: BLE001
                _label(tile, f"{name} ERR {exc}", (6, 19), 0.45, (0, 0, 255))
            canvas[r * tile_h : (r + 1) * tile_h, c * tile_w : (c + 1) * tile_w] = tile
        path = out_dir / "overlays" / f"overlay_sheet_{s // per_sheet + 1:02d}.jpg"
        imwrite(path, canvas, 86)
        sheet_paths.append(str(path))
    return sheet_paths


def make_page_sheets(
    project_dir: Path, pages: list[dict], out_dir: Path, cols=10, rows=5, cw=210, ch=290
) -> list[str]:
    paths = []
    per_sheet = cols * rows
    sheets = (len(pages) + per_sheet - 1) // per_sheet
    for s in range(sheets):
        canvas = np.full((rows * (ch + 26), cols * cw, 3), 30, np.uint8)
        for idx in range(per_sheet):
            pi = s * per_sheet + idx
            if pi >= len(pages):
                break
            p = pages[pi]
            thumb = None
            for key in ("thumb_path", "work_path"):
                tp = _resolve(project_dir, p.get(key))
                if tp is not None and tp.is_file():
                    thumb = cv2.imread(str(tp))
                    if thumb is not None:
                        break
            if thumb is None:
                continue
            im = _fit_into(thumb, cw - 8, ch - 6)
            r, c = divmod(idx, cols)
            y0 = r * (ch + 26) + 22
            x0 = c * cw + (cw - im.shape[1]) // 2
            canvas[y0 : y0 + im.shape[0], x0 : x0 + im.shape[1]] = im
            fl = p.get("flags") or ""
            mark = "D" if "smart_dewarped" in fl else ""
            if "neural_dewarped" in fl:
                mark = "N"
            if "dewarp_review" in fl and not mark:
                mark = "R"
            label = f"p{p['page_no']} {str(p.get('source_name', '')).replace('DSCF', '').replace('.JPG', '')} {str(p.get('side', ''))[:1].upper()} {mark}"
            _label(canvas, label, (c * cw + 5, r * (ch + 26) + 16), 0.44)
        path = out_dir / "pages" / f"page_sheet_{s + 1:02d}.jpg"
        imwrite(path, canvas, 86)
        paths.append(str(path))
    return paths


def make_corner_sheet(
    root: Path,
    pages: list[dict],
    page_nos: list[int],
    out_path: Path,
    per_sheet: int = 6,
    corner_w: int = 300,
    corner_h: int = 220,
) -> None:
    """Zoomed 4-corner audit of selected pages (2x3 pages per sheet)."""
    cols, rows = 2, 3
    canvas = np.full(
        (rows * (corner_h * 2 + 26), cols * (corner_w * 2 + 8), 3), 26, np.uint8
    )
    for idx, pno in enumerate(page_nos[:per_sheet]):
        p = next((q for q in pages if int(q["page_no"]) == int(pno)), None)
        if p is None:
            continue
        wp = _resolve(root, p["work_path"])
        img = cv2.imread(str(wp)) if wp and wp.is_file() else None
        if img is None:
            continue
        h, w = img.shape[:2]
        cw, ch = int(w * 0.16), int(h * 0.11)
        corners = {
            "TL": img[:ch, :cw],
            "TR": img[:ch, w - cw :],
            "BL": img[h - ch :, :cw],
            "BR": img[h - ch :, w - cw :],
        }
        r, c = divmod(idx, cols)
        x0 = c * (corner_w * 2 + 8)
        y0 = r * (corner_h * 2 + 26)
        _label(
            canvas,
            f"p{pno} {p.get('source_name', '').replace('DSCF', '')} {p.get('side', '')}",
            (x0 + 6, y0 + 18),
            0.55,
        )
        for k, key in enumerate(("TL", "TR", "BL", "BR")):
            cr, cc = divmod(k, 2)
            tile = _fit_into(corners[key], corner_w, corner_h)
            yy = y0 + 24 + cr * corner_h
            xx = x0 + 4 + cc * corner_w
            canvas[yy : yy + tile.shape[0], xx : xx + tile.shape[1]] = tile
            _label(canvas, key, (xx + 4, yy + 14), 0.42, (0, 255, 255))
    imwrite(out_path, canvas, 86)


# ---------------------------------------------------------------------------
# Live checks
# ---------------------------------------------------------------------------


def run_live_checks(
    page_recs: list[dict], photo_rows: list[dict], pdf_info: dict | None
) -> dict:
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, severity: str = "fail"):
        checks.append(
            {
                "name": name,
                "status": "pass" if ok else ("warn" if severity == "warn" else "fail"),
                "detail": detail,
            }
        )

    n = len(page_recs)
    add(
        "all_pages_published",
        all(
            not r.get("missing_work") and r.get("status") == "preprocessed"
            for r in page_recs
        ),
        f"{sum(1 for r in page_recs if r.get('status') == 'preprocessed' and not r.get('missing_work'))}/{n} pages have a work image",
    )
    add(
        "no_error_flags",
        all("error" not in (r.get("flags") or "").split(",") for r in page_recs),
        "no page carries the 'error' flag",
    )
    rect = sum(
        1 for r in page_recs if "page_rectified" in (r.get("flags") or "").split(",")
    )
    add(
        "all_pages_rectified",
        rect == n,
        f"{rect}/{n} pages rectified from detected boundaries",
    )
    low_edge = [
        r["page_no"]
        for r in page_recs
        if "low_edge_confidence" in (r.get("flags") or "")
    ]
    add(
        "no_low_edge_confidence",
        not low_edge,
        f"pages: {low_edge}" if low_edge else "none",
    )

    aspects = [r["aspect"] for r in page_recs if r.get("aspect")]
    if aspects:
        med = statistics.median(aspects)
        outliers = [
            (
                r["page_no"],
                round(r["aspect"], 3),
                round((r["aspect"] - med) / med * 100, 1),
            )
            for r in page_recs
            if abs(r["aspect"] - med) / med > 0.03
        ]
        add(
            "page_aspect_outliers",
            not outliers,
            f"median {med:.3f}; >3% outliers: {outliers}"
            if outliers
            else f"median {med:.3f}; none beyond 3%",
            severity="fail",
        )

    spread_photos = [r for r in photo_rows if r.get("kind") == "spread"]
    if spread_photos:
        bad_spine = [
            (r["photo"], r["pages"], r.get("spine_pct"))
            for r in spread_photos
            if not (35.0 <= r.get("spine_pct", 0.0) <= 65.0)
        ]
        add(
            "spine_within_page_zone",
            not bad_spine,
            f"spine outside 35-65% of frame width: {bad_spine}"
            if bad_spine
            else f"{len(spread_photos)} spreads: spine "
            + f"{min(r['spine_pct'] for r in spread_photos):.1f}-{max(r['spine_pct'] for r in spread_photos):.1f}% of frame width",
        )
        spine_out = [
            (
                r["photo"],
                r["pages"],
                round(r.get("spine_local_dev_pct", 0.0), 2),
            )
            for r in spread_photos
            if abs(r.get("spine_local_dev_pct", 0.0)) > 2.5
        ]
        add(
            "spine_local_consistency",
            not spine_out,
            f">2.5% from neighbouring photos (usually camera/book repositioning between shots): {spine_out}"
            if spine_out
            else f"{len(spread_photos)} spreads, max local dev {max(abs(r.get('spine_local_dev_pct', 0.0)) for r in spread_photos):.2f}%",
            severity="warn",
        )
        clash = [
            (r["photo"], r.get("spine_mismatch_pct"))
            for r in spread_photos
            if r.get("spine_mismatch_pct", 0.0) > 0.2
        ]
        add(
            "spine_inner_alignment",
            not clash,
            f"left/right inner edge mismatch: {clash}"
            if clash
            else "left/right inner edges align (<0.2%)",
        )
        bal = [
            (r["photo"], r["pages"], r["width_balance_pct"])
            for r in spread_photos
            if abs(r.get("width_balance_pct", 0.0)) > 9.0
        ]
        add(
            "spread_width_balance",
            not bal,
            f">9% left/right frame width difference (strong perspective or clipped edge): {bal}"
            if bal
            else f"max left/right frame width difference {max(abs(r.get('width_balance_pct', 0.0)) for r in spread_photos):.2f}%",
            severity="warn",
        )

    dpis = [r["effective_dpi"] for r in page_recs if r.get("effective_dpi")]
    add(
        "effective_dpi_ge_300",
        bool(dpis) and min(dpis) >= 300.0,
        f"min {min(dpis):.1f} DPI, median {statistics.median(dpis):.1f} DPI"
        if dpis
        else "no data",
    )
    lowres = [
        r["page_no"] for r in page_recs if "low_resolution" in (r.get("flags") or "")
    ]
    add("no_low_resolution_flag", not lowres, f"pages: {lowres}" if lowres else "none")
    dim = [
        r["page_no"]
        for r in page_recs
        if r.get("width") and min(r["width"], r["height"]) < 800
    ]
    add(
        "page_pixel_dimensions",
        not dim,
        f"tiny pages: {dim}" if dim else "all pages have normal pixel dimensions",
    )

    # Dewarp: accepted pages must have before/after evidence and reduce curl
    accepted = [r for r in page_recs if r.get("dewarp_status") == "accepted"]
    no_before = [r["page_no"] for r in accepted if "before_curl" not in r]
    add(
        "dewarp_accepted_has_evidence",
        not no_before,
        f"accepted pages missing before-cur rasters: {no_before}"
        if no_before
        else f"{len(accepted)} accepted pages all carry pre-curl rasters",
    )
    # Flattening trades residual pixel bow for lower full-line deviation/tilt, so
    # independently require improvement in pixel bow OR all-line deviation from
    # horizontal (and no worse-column warning below).
    worse = [
        (
            r["page_no"],
            r.get("before_curl"),
            r.get("curl"),
            r.get("before_dev_mean_deg"),
            r.get("dev_mean_deg"),
            r.get("dewarp_dev_delta_mean_deg"),
        )
        for r in accepted
        if "before_curl" in r
        and r["curl"] > r["before_curl"] * 1.05 + 0.05
        and r.get("dewarp_dev_delta_mean_deg", 0.0) > 0.0
    ]
    add(
        "dewarp_accepted_reduces_curl",
        not worse,
        f"independent re-measure did not confirm improvement in pixel bow or all-line deviation (page, before/after curl, before/after dev, dev delta): {worse[:10]}"
        if worse
        else "independent re-measurement improved pixel bow or all-line horizontal deviation on every accepted page",
        severity="warn",
    )

    def _tilt_worse(rec: dict, tolerance: float = 0.55) -> bool:
        return "before_chord_p90_deg" in rec and (
            rec.get("chord_p90_deg", 0.0) > rec["before_chord_p90_deg"] + tolerance
        )

    neural_misaligned = [
        (
            r["page_no"],
            r.get("before_chord_med_deg"),
            r.get("chord_med_deg"),
            r.get("before_chord_p90_deg"),
            r.get("chord_p90_deg"),
        )
        for r in accepted
        if r.get("neural") and _tilt_worse(r)
    ]
    add(
        "neural_dewarp_alignment_preserved",
        not neural_misaligned,
        f"neural-dewarped pages with worse text-line tilt (page, before_med, after_med, before_p90, after_p90): {neural_misaligned[:12]}"
        if neural_misaligned
        else "no neural-dewarped page ends with materially worse line tilt than its pre-cur rasters",
    )
    smart_tilt = [
        (
            r["page_no"],
            r.get("before_chord_p90_deg"),
            r.get("chord_p90_deg"),
            round(
                r.get("chord_p90_deg", 0.0) - r.get("before_chord_p90_deg", 0.0),
                2,
            ),
        )
        for r in accepted
        if not r.get("neural") and _tilt_worse(r)
    ]
    smart_tilt.sort(key=lambda item: -item[3])
    add(
        "smart_dewarp_tilt_review",
        not smart_tilt,
        f"{len(smart_tilt)} smart-dewarped pages end with more baseline tilt than before (curvature straightened; multi-column trade-off; page, before_p90, after_p90, delta): {smart_tilt[:8]}"
        if smart_tilt
        else "smart-dewarped pages do not end with materially more baseline tilt than before",
        severity="warn",
    )
    # Multi-column blind-spot checks: all-line deviation and worst-column
    # deviation/tilt, using inclusive baselines rather than only long lines.
    dev_worse = [
        (
            r["page_no"],
            r.get("before_dev_mean_deg"),
            r.get("dev_mean_deg"),
            r.get("dewarp_dev_delta_mean_deg"),
        )
        for r in accepted
        if r.get("dewarp_dev_delta_mean_deg", 0.0) > 0.02
    ]
    dev_worse.sort(key=lambda item: -float(item[3] or 0.0))
    add(
        "dewarp_accepted_reduces_line_deviation",
        not dev_worse,
        f"{len(dev_worse)} accepted pages have worse all-line deviation from horizontal (page, before_mean_deg, after_mean_deg, delta): {dev_worse[:10]}"
        if dev_worse
        else "all accepted pages reduce all-line deviation from horizontal",
        severity="warn",
    )
    column_worse = [
        (
            r["page_no"],
            r.get("before_worst_col_dev_p90_deg"),
            r.get("worst_col_dev_p90_deg"),
            r.get("dewarp_worst_col_dev_delta_deg"),
            r.get("before_worst_col_tilt_p90_deg"),
            r.get("worst_col_tilt_p90_deg"),
            r.get("dewarp_worst_col_tilt_delta_deg"),
        )
        for r in accepted
        if not r.get("neural")
        and (
            r.get("dewarp_worst_col_dev_delta_deg", 0.0) > 0.15
            or r.get("dewarp_worst_col_tilt_delta_deg", 0.0) > 0.35
        )
    ]
    add(
        "smart_dewarp_columns_not_worse",
        not column_worse,
        f"{len(column_worse)} smart-dewarped pages worsen their worst column (page, b_dev90, a_dev90, d_dev, b_tilt90, a_tilt90, d_tilt): {column_worse[:10]}"
        if column_worse
        else "every smart-dewarped page keeps all detected columns at or below pre-warp worst-column deviation/tilt",
        severity="warn",
    )
    big_shift = [
        (
            r["page_no"],
            r.get("dewarp_inset_delta_left_pct"),
            r.get("dewarp_inset_delta_right_pct"),
            r.get("dewarp_inset_delta_top_pct"),
            r.get("dewarp_inset_delta_bottom_pct"),
        )
        for r in accepted
        if max(
            abs(r.get(k, 0.0))
            for k in (
                "dewarp_inset_delta_left_pct",
                "dewarp_inset_delta_right_pct",
                "dewarp_inset_delta_top_pct",
                "dewarp_inset_delta_bottom_pct",
            )
        )
        > 1.0
    ]
    add(
        "dewarp_content_shift_bounded",
        not big_shift,
        f"edge content inset moved >1%: {big_shift[:10]}"
        if big_shift
        else "content inset change <=1% of page dimension on all accepted pages",
        severity="warn",
    )

    # Glare
    gl = sorted(page_recs, key=lambda r: -r.get("glare_pct", 0.0))[:5]
    add(
        "glare_review",
        all(r.get("glare_pct", 0.0) < 2.0 for r in page_recs),
        "worst glare_pct: "
        + ", ".join(f"p{r['page_no']}={r.get('glare_pct', 0):.2f}%" for r in gl)
        + "; max hot_tile_pct "
        + f"{max(r.get('hot_tile_pct', 0.0) for r in page_recs):.2f}%",
        severity="warn",
    )

    if pdf_info and pdf_info.get("exists"):
        add(
            "pdf_page_count",
            pdf_info.get("page_count") == n,
            f"pdf pages {pdf_info.get('page_count')} vs project pages {n}",
        )
        mism = [
            (p["page_no"], p.get("img_w"), p.get("img_h"))
            for p, r in zip(pdf_info.get("pages", []), page_recs)
            if p.get("img_w")
            and (abs(p["img_w"] - r["width"]) > 2 or abs(p["img_h"] - r["height"]) > 2)
        ]
        add(
            "pdf_pages_match_work_size",
            not mism,
            f"mismatched embedded sizes: {mism[:8]}"
            if mism
            else "embedded image size equals processed page for every page",
        )
        no_text = [
            p["page_no"]
            for p, r in zip(pdf_info.get("pages", []), page_recs)
            if (p.get("text_chars", 0) == 0 and r.get("text_lines", 0) >= 12)
        ]
        add(
            "pdf_text_layer_on_text_pages",
            not no_text,
            f"text pages without text layer: {no_text[:12]}"
            if no_text
            else "every page with detected text lines has a PDF text layer",
        )
        add(
            "pdf_edge_text",
            not pdf_info.get("pages_with_edge_text"),
            f"pages with OCR text origins near page border: {pdf_info.get('pages_with_edge_text')[:15]}"
            if pdf_info.get("pages_with_edge_text")
            else "no OCR text origin within 0.4-0.6% of page border",
            severity="warn",
        )
    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    return {
        "checks": checks,
        "fail_count": len(fails),
        "warn_count": len(warns),
        "ok": not fails,
    }


# ---------------------------------------------------------------------------
# analyze command
# ---------------------------------------------------------------------------


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    keys: list[str] = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def cmd_analyze(args) -> int:
    project_dir = Path(args.project).resolve()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    proj, pages = load_project(project_dir)
    source_dir = (
        Path(args.source).resolve()
        if args.source
        else (
            Path(proj["source_dir"])
            if proj.get("source_dir") and Path(proj["source_dir"]).is_dir()
            else None
        )
    )
    t0 = time.time()
    page_recs: dict[int, dict] = {}
    order = sorted(pages, key=lambda p: int(p["page_no"]))
    workers = max(1, min(8, os.cpu_count() or 4))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="eval") as pool:
        results = list(pool.map(lambda p: analyze_page(project_dir, p), order))
    for r in results:
        page_recs[int(r["page_no"])] = r
    page_list = [page_recs[int(p["page_no"])] for p in order]
    photo_rows = analyze_photos(project_dir, order, page_recs, source_dir)
    pdf_info = None
    pdf_path = project_dir / "out" / "book.pdf"
    if args.pdf or pdf_path.is_file():
        render = (
            [int(x) for x in args.render.split(",") if x.strip()]
            if args.render
            else None
        )
        pdf_info = analyze_pdf(pdf_path, order, out_dir, render)
    checks = run_live_checks(page_list, photo_rows, pdf_info)
    summary = {
        "project": str(project_dir),
        "source_dir": str(source_dir) if source_dir else None,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "analyze_seconds": round(time.time() - t0, 1),
        "page_count": len(page_list),
        "photo_count": len(photo_rows),
        "live_checks": checks,
        "pdf": {k: v for k, v in (pdf_info or {}).items() if k != "pages"},
        "aggregates": aggregate(page_list, photo_rows),
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (out_dir / "live_checks.json").write_text(
        json.dumps(checks, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    write_csv(out_dir / "pages.csv", page_list)
    write_csv(out_dir / "photos.csv", photo_rows)
    if pdf_info and pdf_info.get("pages"):
        write_csv(out_dir / "pdf_pages.csv", pdf_info["pages"])
    if not args.no_sheets:
        if source_dir is not None:
            make_overlay_sheets(project_dir, order, photo_rows, source_dir, out_dir)
        make_page_sheets(project_dir, order, out_dir)
    print(
        f"Analyzed {len(page_list)} pages / {len(photo_rows)} photos in {summary['analyze_seconds']}s -> {out_dir}"
    )
    for c in checks["checks"]:
        print(f"  [{c['status'].upper():4s}] {c['name']}: {c['detail']}")
    return 0 if checks["ok"] else 1


def aggregate(page_list: list[dict], photo_rows: list[dict]) -> dict:
    def stat(vals):
        vals = [v for v in vals if v is not None and v == v]
        if not vals:
            return None
        return {
            "n": len(vals),
            "min": round(float(min(vals)), 3),
            "p10": round(float(np.percentile(vals, 10)), 3),
            "median": round(float(statistics.median(vals)), 3),
            "p90": round(float(np.percentile(vals, 90)), 3),
            "max": round(float(max(vals)), 3),
        }

    keys = [
        "aspect",
        "paper_L",
        "contrast",
        "paper_uniformity",
        "paper_b",
        "clip_hi_pct",
        "glare_pct",
        "curl",
        "text_lines",
        "skew_med_deg",
        "skew_max_deg",
        "dev_mean_deg",
        "dev_p90_deg",
        "worst_col_dev_p90_deg",
        "worst_col_tilt_p90_deg",
        "worst_col_abs_med_deg",
        "text_columns",
        "before_dev_mean_deg",
        "before_worst_col_dev_p90_deg",
        "dewarp_dev_delta_mean_deg",
        "dewarp_dev_delta_p90_deg",
        "dewarp_worst_col_dev_delta_deg",
        "dewarp_worst_col_tilt_delta_deg",
        "dewarp_dev_reduction_pct",
        "lap_var",
        "sharp_ratio",
        "inset_left_pct",
        "inset_right_pct",
        "inset_top_pct",
        "inset_bottom_pct",
        "edge_dark_left",
        "edge_dark_right",
        "edge_dark_top",
        "edge_dark_bottom",
        "edge_chroma_left",
        "edge_chroma_right",
        "edge_chroma_top",
        "edge_chroma_bottom",
        "edge_uni_left",
        "edge_uni_right",
        "edge_uni_top",
        "edge_uni_bottom",
        "gutter_shade_pct",
        "src_paper_L",
        "src_paper_uniformity",
        "src_glare_pct",
        "src_clip_hi_pct",
        "effective_dpi",
        "src_sharpness",
    ]
    agg = {"pages": {k: stat([r.get(k) for r in page_list]) for k in keys}}
    agg["photos"] = {
        k: stat([r.get(k) for r in photo_rows])
        for k in (
            "aspect",
            "aspect_dev_pct",
            "spine_pct",
            "spine_local_dev_pct",
            "spine_mismatch_pct",
            "width_balance_pct",
            "outside_paper_max",
            "outside_similar_max",
        )
    }
    return agg


# ---------------------------------------------------------------------------
# A/B variants
# ---------------------------------------------------------------------------


AB_VARIANTS: dict[str, dict] = {
    "baseline": {},
    "no_curl": {"smart_dewarp": 0, "dewarp": 0},
    "glare_on": {"glare_reduction": 1},
    "light_100": {"lighting_strength": 100},
    "light_off": {"level_lighting": 0},
    "autowb_on": {"auto_wb": 1},
    "uvdoc": {"dewarp": 1, "smart_dewarp": 1},
}


def _quiet_ctx():
    class QuietCtx:
        cache = False

        def __init__(self):
            self.logs = []

        def log(self, message):
            self.logs.append(str(message))

        def progress(self, percent, message=None):
            pass

        def check_cancelled(self):
            pass

    return QuietCtx()


def _page_row_from_json(project_dir: Path, proj: dict, page: dict) -> dict:
    """Build the sqlite-row-like dict expected by _preprocess_one_page."""
    row = {
        k: page.get(k)
        for k in (
            "id",
            "page_no",
            "status",
            "flags",
            "work_path",
            "work_hash",
            "prep_revision",
            "source_path",
            "original_path",
            "quad_override",
            "crop_override",
            "rotation_override",
            "expected_phrases",
            "curl_override",
            "excluded",
            "approved",
            "side",
            "source_name",
        )
    }
    for k in ("id", "page_no", "excluded", "approved"):
        row[k] = int(row.get(k) or (page.get("page_no") if k == "page_no" else 0))
    for k in (
        "quad_override",
        "crop_override",
        "rotation_override",
        "work_path",
        "work_hash",
        "prep_revision",
    ):
        row[k] = row.get(k) or (
            0 if k == "rotation_override" else "" if k != "quad_override" else ""
        )
    row["curl_override"] = row.get("curl_override") or "inherit"
    row["original_path"] = (
        str(_resolve(project_dir, page.get("original_path")))
        if page.get("original_path")
        else ""
    )
    row["source_path"] = str(_resolve(project_dir, page.get("source_path")))
    row["source_name"] = page.get("source_name", "")
    row["side"] = page.get("side", "single")
    row["status"] = "imported"
    return row


def _project_dict_from_json(project_dir: Path, proj: dict, variant: dict) -> dict:
    d = dict(proj)
    d["id"] = 1
    d["root_dir"] = str(project_dir)
    d["flatfield_path"] = ""
    d["flatfield_page"] = None
    for key, value in variant.items():
        d[key] = value
    for key, default in (
        ("level_lighting", 1),
        ("lighting_strength", 75),
        ("glare_reduction", 0),
        ("smart_dewarp", 1),
        ("dewarp", 0),
        ("auto_wb", 0),
        ("auto_rotate", 1),
        ("smart_crop", 1),
        ("dpi", 300),
        ("page_size", "auto"),
    ):
        if d.get(key) is None:
            d[key] = default
    return d


def _variant_metrics(work_path: Path) -> dict:
    img = cv2.imread(str(work_path))
    if img is None:
        return {}
    small = resize_long(img)
    tm = tone_and_paper(small)
    gl = glare_metrics(small)
    ed = edge_metrics(small, tm["paper_L"])
    tg = text_geometry(small)
    sh = sharpness(small)
    rec = {**tm, **gl, **tg, "lap_var": sh["lap_var"]}
    rec.update(
        {
            k: v
            for k, v in ed.items()
            if k.startswith("inset_") or k.startswith("edge_dark_")
        }
    )
    return rec


def _ocr_tokens(image_small: np.ndarray) -> tuple[str, float]:
    """Cheap readability probe via the pipeline's RapidOCR readability helper."""
    from textbook_scanner.pipeline.smart_dewarp import _rapid_readability

    try:
        r = _rapid_readability(image_small)
    except Exception:
        return "", 0.0
    if r is None:
        return "", 0.0
    return " ".join(sorted(r.tokens)), float(r.confidence)


def _detail_crops(image: np.ndarray) -> dict[str, np.ndarray]:
    """Three 100% detail crops: inner-gutter text, outer margin text, centre text."""
    h, w = image.shape[:2]
    cw, ch = int(w * 0.30), int(h * 0.20)
    cy = int(h * 0.42)
    return {
        "inner": image[
            cy : cy + ch,
            int(w * 0.70) : int(w * 0.70) + cw,
        ].copy(),
        "outer": image[cy : cy + ch, 0:cw].copy(),
        "center": image[
            int(h * 0.14) : int(h * 0.14) + ch, int(w * 0.35) : int(w * 0.35) + cw
        ].copy(),
    }


def cmd_ab(args) -> int:
    from textbook_scanner.pipeline import preprocess as prep

    project_dir = Path(args.project).resolve()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    proj, pages = load_project(project_dir)
    page_by_no = {int(p["page_no"]): p for p in pages}
    if args.pages == "auto":
        page_nos = auto_sample_pages(project_dir, pages, int(args.count))
    else:
        page_nos = [int(x) for x in args.pages.split(",") if x.strip()]
    variants = (
        [v.strip() for v in args.variants.split(",") if v.strip()]
        if args.variants
        else list(AB_VARIANTS)
    )
    for v in variants:
        if v not in AB_VARIANTS:
            raise SystemExit(f"Unknown variant {v}; choose from {list(AB_VARIANTS)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    work_root = out_dir / "work"
    rows: list[dict] = []
    t0 = time.time()

    def run_one(page_no: int, variant: str):
        page = page_by_no[page_no]
        vdir = work_root / variant
        thumb_dir = vdir / "thumbs"
        thumb_dir.mkdir(parents=True, exist_ok=True)
        row = _page_row_from_json(project_dir, proj, page)
        pj = _project_dict_from_json(project_dir, proj, AB_VARIANTS[variant])
        ctx = _quiet_ctx()
        started = time.time()
        outcome, _pid, update, logs = prep._preprocess_one_page(
            row, pj, None, None, False, None, vdir, thumb_dir, False, ctx
        )
        return {
            "page_no": page_no,
            "variant": variant,
            "outcome": outcome,
            "seconds": round(time.time() - started, 2),
            "work_path": (update or {}).get("work_path", ""),
            "flags": (update or {}).get("flags", ""),
            "logs": logs,
        }

    jobs = [(pno, v) for pno in page_nos for v in variants]
    workers = max(1, min(int(args.workers), os.cpu_count() or 4, len(jobs)))
    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ab") as pool:
        futs = [pool.submit(run_one, pno, v) for pno, v in jobs]
        for fut in futs:
            try:
                res = fut.result()
            except Exception as exc:  # noqa: BLE001
                res = {
                    "page_no": 0,
                    "variant": "?",
                    "outcome": "error",
                    "error": str(exc),
                    "logs": [traceback.format_exc()],
                }
            results.append(res)
            print(
                f"  ab {res.get('variant')}: p{res.get('page_no')} -> {res.get('outcome')} ({res.get('seconds', 0)}s)"
            )
    by_key = {(r["page_no"], r["variant"]): r for r in results}

    # Metrics + token comparison against the baseline variant
    for pno in page_nos:
        base = by_key.get((pno, "baseline"))
        base_img = (
            cv2.imread(base["work_path"]) if base and base.get("work_path") else None
        )
        base_tokens, base_conf = ("", 0.0)
        if base_img is not None:
            base_tokens, base_conf = _ocr_tokens(resize_long(base_img))
        for variant in variants:
            r = by_key.get((pno, variant))
            if not r or r.get("outcome") != "ok" or not r.get("work_path"):
                rows.append(
                    {
                        "page_no": pno,
                        "variant": variant,
                        "outcome": r.get("outcome") if r else "missing",
                        "error": r.get("error", "") if r else "",
                    }
                )
                continue
            m = _variant_metrics(Path(r["work_path"]))
            img = cv2.imread(r["work_path"])
            tokens, conf = (
                (base_tokens, base_conf)
                if variant == "baseline"
                else _ocr_tokens(resize_long(img))
            )
            base_set = set(base_tokens.split())
            tok_set = set(tokens.split())
            retention = (len(base_set & tok_set) / len(base_set)) if base_set else None
            row = {
                "page_no": pno,
                "variant": variant,
                "outcome": r["outcome"],
                "seconds": r["seconds"],
                "flags": r["flags"],
                "tokens": len(tok_set),
                "confidence": round(conf, 3),
                "token_retention_vs_baseline": round(retention, 4)
                if retention is not None
                else None,
                **{
                    k: (round(v, 4) if isinstance(v, float) else v)
                    for k, v in m.items()
                },
            }
            rows.append(row)
    write_csv(out_dir / "ab_metrics.csv", rows)

    # Side-by-side comparisons: baseline | variant, full page + detail crops
    for pno in page_nos:
        base = by_key.get((pno, "baseline"))
        if not base or base.get("outcome") != "ok":
            continue
        base_img = cv2.imread(base["work_path"])
        if base_img is None:
            continue
        for variant in variants:
            if variant == "baseline":
                continue
            r = by_key.get((pno, variant))
            if not r or r.get("outcome") != "ok":
                continue
            vimg = cv2.imread(r["work_path"])
            if vimg is None:
                continue
            side = page_by_no[pno].get("side", "single")
            comp = side_by_side(
                base_img, vimg, f"p{pno} baseline", f"p{pno} {variant}", side=side
            )
            imwrite(
                out_dir / "side_by_side" / f"p{pno:04d}_baseline_vs_{variant}.jpg",
                comp,
                88,
            )
    print(
        f"A/B done: {len(page_nos)} pages x {len(variants)} variants in {time.time() - t0:.1f}s -> {out_dir}"
    )
    return 0


def side_by_side(
    left: np.ndarray,
    right: np.ndarray,
    left_label: str,
    right_label: str,
    full_h: int = 760,
    side: str = "left",
    col_w: int = 560,
) -> np.ndarray:
    """Full pages side by side on top, native 1:1 detail crops stacked below.

    Crops are taken from the full-resolution pages without any resampling:
    top heading area, inner/gutter text, outer edge and page footer.
    """
    pad = 10
    crop_h = 190
    h, w = left.shape[:2]
    top_h = full_h
    tile_w = min(col_w, int(round(full_h * (w / h))))
    crop_w = tile_w
    header = 34
    block_h = crop_h + 26
    canvas_h = header + top_h + 10 + 4 * block_h
    canvas = np.full((canvas_h, tile_w * 2 + pad * 3, 3), 24, np.uint8)
    for col, (img, label) in enumerate(((left, left_label), (right, right_label))):
        x0 = pad + col * (tile_w + pad)
        full = _fit_into(img, tile_w, top_h)
        canvas[header : header + full.shape[0], x0 : x0 + full.shape[1]] = full
        _label(canvas, label, (x0 + 4, 22), 0.62)
        ih, iw = img.shape[:2]

        def crop_at(fx: float, fy: float) -> np.ndarray:
            x = int(round(min(max(fx, 0.0), 1.0) * max(iw - crop_w, 0)))
            y = int(round(min(max(fy, 0.0), 1.0) * max(ih - crop_h, 0)))
            return img[y : y + crop_h, x : x + crop_w]

        # Inner/outer edge crops keep a small inset so the page border is
        # visible inside the crop alongside adjacent text.
        inset_x = int(round(0.018 * iw))
        edge_y = int(round(min(0.40 * ih, ih - crop_h)))
        if side == "left":
            inner_x0, outer_x0 = iw - crop_w - inset_x, inset_x
        elif side == "right":
            inner_x0, outer_x0 = inset_x, iw - crop_w - inset_x
        else:
            inner_x0, outer_x0 = (iw - crop_w) // 2, inset_x
        inner_x0 = max(0, min(inner_x0, iw - crop_w))
        outer_x0 = max(0, min(outer_x0, iw - crop_w))
        crops = [
            ("top/heading 1:1", crop_at(0.08, 0.05)),
            ("mid text 1:1", crop_at(0.30, 0.36)),
            (
                "inner gutter 1:1",
                img[edge_y : edge_y + crop_h, inner_x0 : inner_x0 + crop_w],
            ),
            (
                "outer edge 1:1",
                img[edge_y : edge_y + crop_h, outer_x0 : outer_x0 + crop_w],
            ),
        ]
        for i, (name, crop) in enumerate(crops):
            cy = header + top_h + 14 + i * block_h
            _label(canvas, name, (x0 + 4, cy + 14), 0.45, (255, 255, 0))
            ch_, cw_ = crop.shape[:2]
            canvas[cy + 20 : cy + 20 + ch_, x0 : x0 + cw_] = crop
    return canvas


def auto_sample_pages(
    project_dir: Path, pages: list[dict], count: int = 12
) -> list[int]:
    """Pick representative + interesting pages: problem geometry, accepted
    smart/neural dewarp, review pages, text-heavy pages, imagistic pages."""
    picked: list[int] = []

    def add(pno: int) -> None:
        if 1 <= pno <= len(pages) and pno not in picked:
            picked.append(pno)

    aspects = []
    for p in pages:
        gp = _resolve(project_dir, p["source_path"])
        gp = gp.with_suffix(".geometry.json") if gp else None
        if gp and gp.is_file():
            aspects.append(
                (
                    int(p["page_no"]),
                    float(
                        json.loads(gp.read_text(encoding="utf-8")).get("aspect") or 0.0
                    ),
                )
            )
    if aspects:
        med = statistics.median(a for _, a in aspects)
        for pno, a in sorted(aspects, key=lambda t: -abs(t[1] - med))[:2]:
            add(pno)
    neural = [
        int(p["page_no"]) for p in pages if "neural_dewarped" in (p.get("flags") or "")
    ]
    for pno in neural[:2] + neural[-1:] if neural else []:
        add(pno)
    smart = [
        int(p["page_no"]) for p in pages if "smart_dewarped" in (p.get("flags") or "")
    ]
    for pno in smart[:: max(1, len(smart) // 2)][:2]:
        add(pno)
    review = [
        int(p["page_no"]) for p in pages if "dewarp_review" in (p.get("flags") or "")
    ]
    for pno in review[:2]:
        add(pno)
    # typical spreads spread across the book
    n = len(pages)
    for frac in (0.05, 0.25, 0.5, 0.72, 0.9):
        add(max(1, min(n, int(round(frac * n)))))
    # fill with evenly spaced pages
    step = max(1, n // max(count, 1))
    for pno in range(1, n + 1, step):
        if len(picked) >= count:
            break
        add(pno)
    return sorted(picked[: max(count, 1)])


# ---------------------------------------------------------------------------
# live-run command
# ---------------------------------------------------------------------------


def cmd_live_run(args) -> int:
    from unittest.mock import patch

    from fastapi.testclient import TestClient

    from textbook_scanner import db, settings
    from textbook_scanner.jobs import JobContext
    from textbook_scanner.main import app, run_full_pipeline
    from textbook_scanner.pipeline.import_images import import_images

    source = Path(args.source).resolve()
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    images = sorted(
        p
        for p in source.iterdir()
        if p.is_file() and p.suffix.lower() in settings.IMAGE_EXTS
    )
    if args.limit and args.limit < len(images):
        # Take an evenly spread subset so the sample spans the whole folder and
        # stage it in its own folder; the original camera folder stays untouched.
        step = len(images) / float(args.limit)
        chosen = [images[int(i * step)] for i in range(args.limit)]
        subset = out_dir / "source_subset"
        subset.mkdir(parents=True, exist_ok=True)
        for path in chosen:
            target = subset / path.name
            if not target.exists():
                try:
                    os.link(path, target)
                except OSError:
                    import shutil

                    shutil.copy2(path, target)
        source = subset
    with patch.multiple(
        settings,
        APP_ROOT=out_dir,
        DATA_DIR=out_dir / "data",
        PROJECTS_DIR=out_dir / "projects",
        DB_PATH=out_dir / "data/app.db",
        LOG_DIR=out_dir / "data/logs",
    ):
        with TestClient(app) as client:
            resp = client.post(
                "/projects",
                data={
                    "title": "Live pipeline run",
                    "source_dir": str(source),
                    "page_size": "auto",
                },
                follow_redirects=False,
            )
            if resp.status_code not in (302, 303):
                raise SystemExit(
                    f"project create failed: {resp.status_code} {resp.text[:300]}"
                )
            pid = int(resp.headers["location"].split("?")[0].split("/")[-1])
            project = db.get_project(pid)
            root = Path(project["root_dir"])
            log_path = root / "logs" / "live_run.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)

            def run(func, kind):
                job = db.create_job(pid, kind, str(log_path))
                db.update_job(job, status="running", started_at=db.now())
                ctx = JobContext(job, log_path, project)
                started = time.monotonic()
                try:
                    func(pid, ctx)
                    db.update_job(
                        job, status="done", progress=100, finished_at=db.now()
                    )
                except Exception as exc:
                    db.update_job(
                        job, status="error", message=str(exc), finished_at=db.now()
                    )
                    raise
                elapsed = round(time.monotonic() - started, 2)
                print(f"  live-run {kind}: {elapsed}s")
                return elapsed

            timings = {}
            if args.pdf:
                timings["full_pipeline"] = run(run_full_pipeline, "full")
            else:
                timings["import"] = run(import_images, "import")
                from textbook_scanner.pipeline.preprocess import preprocess_project

                timings["preprocess"] = run(preprocess_project, "preprocess")
            pages = db.list_pages(pid)
            result = {
                "source": str(source),
                "out": str(out_dir),
                "project_id": pid,
                "root": str(root),
                "timings": timings,
                "page_count": len(pages),
                "statuses": {
                    s: sum(1 for p in pages if p["status"] == s)
                    for s in sorted({p["status"] for p in pages})
                },
                "flags": {},
            }
            for p in pages:
                for f in (p["flags"] or "").split(","):
                    if f:
                        key = f.split(":")[0]
                        result["flags"][key] = result["flags"].get(key, 0) + 1
            (out_dir / "live_run.json").write_text(
                json.dumps(result, indent=2), encoding="utf-8"
            )
            print(json.dumps(result, indent=2))
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="Analyze an existing project folder")
    p.add_argument("--project", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--source", help="Photo folder (defaults to project source_dir)")
    p.add_argument(
        "--pdf", action="store_true", help="Also inspect out/book.pdf when present"
    )
    p.add_argument(
        "--render", help="Comma-separated PDF pages to render for visual verification"
    )
    p.add_argument("--no-sheets", action="store_true")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser(
        "live-run", help="Run import+preprocess (or full pipeline) in isolated state"
    )
    p.add_argument("--source", required=True)
    p.add_argument("--out", required=True)
    p.add_argument(
        "--limit", type=int, default=0, help="Use an evenly spread subset of N photos"
    )
    p.add_argument(
        "--pdf", action="store_true", help="Run the full pipeline including PDF + OCR"
    )
    p.set_defaults(func=cmd_live_run)

    p = sub.add_parser("ab", help="Run A/B preprocessing variants on selected pages")
    p.add_argument("--project", required=True)
    p.add_argument("--out", required=True)
    p.add_argument(
        "--pages", default="auto", help="Comma-separated page numbers or 'auto'"
    )
    p.add_argument("--count", type=int, default=12)
    p.add_argument("--variants", help="Comma-separated variant names (default: all)")
    p.add_argument("--workers", type=int, default=4)
    p.set_defaults(func=cmd_ab)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
