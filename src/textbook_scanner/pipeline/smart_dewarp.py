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


def analysis_image(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    scale = min(1.0, ANALYSIS_LONG_EDGE / max(h, w))
    if scale == 1:
        return image
    return cv2.resize(
        image, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA
    )


def text_lines(image: np.ndarray) -> list[TextLine]:
    """Group small glyph-like components; reject large figures and short labels."""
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
            len(members) < 18
            or line_width < w * 0.28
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
        edges = np.linspace(x.min(), x.max() + 0.01, 14)
        points = [
            (
                float(np.median(x[(x >= a) & (x < b)])),
                float(np.median(bottom[(x >= a) & (x < b)])),
            )
            for a, b in zip(edges[:-1], edges[1:])
            if int(((x >= a) & (x < b)).sum()) >= 2
        ]
        if len(points) < 8:
            continue
        points = np.asarray(points)
        gx = points[:, 0] / max(w - 1, 1) * 2 - 1
        yy = points[:, 1]
        poly2 = np.polyfit(gx, yy, 2)
        for _ in range(2):
            errors = yy - np.polyval(poly2, gx)
            good = np.abs(errors) <= max(1.5, float(np.median(np.abs(errors))) * 2.5)
            if int(good.sum()) < 7:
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
        result.append(
            TextLine(
                points[:, 0],
                yy,
                polynomial,
                float(line_width / w),
                float(np.median(yy) / h),
                curvature,
                residual,
            )
        )
    return result


def curl_score(lines: list[TextLine]) -> float:
    if not lines:
        return 0.0
    # The upper quartile remains sensitive to gutter/top curl without allowing
    # one decorative heading to overrule a full page of straight body text.
    values = sorted(line.curvature for line in lines)
    return float(np.median(values[max(0, len(values) * 3 // 4) :]))


def _horizontal_bases(gx: np.ndarray) -> np.ndarray:
    """Unit-peak horizontal basis functions anchored to 0 at gx = -1 and gx = +1."""
    u = (gx + 1.0) * 0.5
    b0 = gx * gx - 1.0
    b1 = (gx * gx * gx - gx) * (3.0 * np.sqrt(3.0) / 2.0)
    b2 = u * ((1.0 - u) ** 3) * (64.0 / 27.0)
    b3 = (1.0 - u) * (u**3) * (64.0 / 27.0)
    return np.column_stack([b0, b1, b2, b3])


def baseline_mesh(
    lines: list[TextLine], shape: tuple[int, int], side: str = "single"
) -> np.ndarray | None:
    """Smooth joint displacement surface fitted across all column text lines.

    Solves directly for a smooth global 2D vertical warp by projecting out each
    line's linear chord/tilt rather than extrapolating narrow-column quadratic
    coefficients across the full width, preventing pincushion distortion on
    multi-column and binding-folded textbook pages.
    """
    h, w = shape
    if len(lines) < 12 or h < 8 or w < 8:
        return None

    # A cubic vertical mode captures pages bent differently at the top, middle
    # and bottom (S-curves / lifted corners). Only enable it when baselines
    # span enough of the page height to identify the mode safely.
    y_values = [line.middle_y for line in lines]
    use_cubic = bool(np.ptp(y_values) >= 0.35)
    n_h, n_y = 4, (4 if use_cubic else 3)
    n_params = n_h * n_y
    blocks = []
    rhss = []
    line_weights = []
    for line in lines:
        gx = line.x / max(w - 1, 1) * 2.0 - 1.0
        if len(gx) < 3 or float(np.ptp(gx)) < 1e-4:
            continue
        gy = line.middle_y * 2.0 - 1.0
        yy = line.y
        basis_lin = np.column_stack([np.ones_like(gx), gx])
        q_orth, _ = np.linalg.qr(basis_lin)
        hb = _horizontal_bases(gx)
        hb_proj = hb - q_orth @ (q_orth.T @ hb)
        yy_proj = yy - q_orth @ (q_orth.T @ yy)
        scale_pts = 1.0 / max(1.0, len(gx) ** 0.5)
        yb = np.array([1.0, gy, gy * gy, gy**3][:n_y], dtype=np.float64)
        x_i = np.einsum("kh,y->khy", hb_proj, yb).reshape(len(gx), n_params) * scale_pts
        blocks.append(x_i)
        rhss.append(yy_proj * scale_pts)
        line_weights.append(max(0.2, float(line.width)))

    if not blocks:
        return None

    total_w = max(1.0, float(sum(line_weights)))
    r_left = 4e-4 if side == "right" else 2.5e-3
    r_right = 4e-4 if side == "left" else 2.5e-3
    base_reg = [
        4e-4,
        6e-4,
        r_left,
        r_right,
    ]
    reg_diag = []
    for h_reg in base_reg:
        reg_diag.extend([h_reg, h_reg * 3.5, h_reg * 11.0, h_reg * 16.0][:n_y])
    reg_diag = np.asarray(reg_diag, dtype=np.float64) * total_w

    weights = np.array(line_weights, dtype=np.float64)
    theta = np.zeros(n_params, dtype=np.float64)
    for _ in range(4):
        gram = np.diag(reg_diag)
        rhs = np.zeros(n_params, dtype=np.float64)
        for x_i, y_i, wi in zip(blocks, rhss, weights):
            gram += wi * (x_i.T @ x_i)
            rhs += wi * (x_i.T @ y_i)
        theta = np.linalg.solve(gram, rhs)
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
    hb_grid = _horizontal_bases(gx_grid)
    theta_m = theta.reshape(n_h, n_y)
    gy_grid_arr = gy_grid[None, :]
    vertical = theta_m[:, 0:1] + theta_m[:, 1:2] * gy_grid_arr
    if n_y >= 3:
        vertical = vertical + theta_m[:, 2:3] * (gy_grid_arr**2)
    if n_y >= 4:
        vertical = vertical + theta_m[:, 3:4] * (gy_grid_arr**3)
    dy_small = (hb_grid @ vertical).T.astype(np.float32)

    # Smoothly preserve all four frame edges without a steep interior pincushion pinch.
    protected = max(2, round(min(h, w) * 0.0125))
    edge_depth = max(h * 0.04, 12.0)
    dist_y = np.minimum(
        np.linspace(0.0, h - 1.0, gh), (h - 1.0) - np.linspace(0.0, h - 1.0, gh)
    )
    edge = np.clip((dist_y - protected) / edge_depth, 0.0, 1.0)
    dy_small *= (edge * edge * (3.0 - 2.0 * edge))[:, None]

    dist_x = np.minimum(
        np.linspace(0.0, w - 1.0, gw), (w - 1.0) - np.linspace(0.0, w - 1.0, gw)
    )
    side_taper = np.clip((dist_x - protected) / max(8.0, w * 0.02), 0.0, 1.0)
    dy_small *= (side_taper * side_taper * (3.0 - 2.0 * side_taper))[None, :]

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

        long_edge = max(image.shape[:2])
        providers = tuple(gpu.onnx_providers())
        with _RAPID_GUARD_LOCK:
            key = _RAPID_GUARD_KEY
            if (
                _RAPID_GUARD_ENGINE is None
                or key is None
                or key[0] != directory
                or long_edge > key[1]
                or key[2] != providers
                or (len(key) > 3 and key[3] != rec_type)
            ):
                next_max = max(4096, long_edge)
                params = {
                    "Global.model_root_dir": str(directory),
                    "Global.max_side_len": next_max,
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
                _RAPID_GUARD_ENGINE = rapidocr.RapidOCR(params=params)
                _RAPID_GUARD_KEY = (directory, next_max, providers, rec_type)
            result = _RAPID_GUARD_ENGINE(image)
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


def smart_dewarp_page(
    image: np.ndarray,
    language: str = "deu",
    scorer: Callable[[np.ndarray, str], Readability | None] | None = None,
    side: str = "single",
    *,
    backend: str | None = None,
    passes_left: int = 2,
) -> SmartDewarpResult:
    """Try a smooth baseline warp; accept only regular, measurable, readable results."""
    sample = analysis_image(image)
    before_lines = text_lines(sample)
    before_score = curl_score(before_lines)
    metrics = {
        "analysis_long_edge": max(sample.shape[:2]),
        "lines_before": len(before_lines),
        "curl_before": round(before_score, 4),
        "side": side,
    }
    if len(before_lines) < 12:
        return SmartDewarpResult(
            image, "skipped", "insufficient_text_baselines", metrics
        )
    if before_score < 1.2:
        return SmartDewarpResult(image, "flat", "no_meaningful_curl", metrics)
    curved = [line for line in before_lines if line.curvature >= 1.2]
    if len(curved) < 6 or np.ptp([line.middle_y for line in before_lines]) < 0.30:
        return SmartDewarpResult(image, "review", "curl_evidence_too_local", metrics)
    mesh = baseline_mesh(before_lines, sample.shape[:2], side=side)
    if mesh is None:
        return SmartDewarpResult(image, "review", "no_restrained_mesh", metrics)
    scorer = scorer or readability_score
    before_readability = None
    approved = []
    trials = []
    for strength in (1.0, 0.75, 0.5, 0.4):
        trial = {"strength": strength}
        scaled = mesh * strength
        if not mesh_is_safe(scaled):
            trial["rejected"] = "unsafe_geometry"
            trials.append(trial)
            continue
        candidate = warp_with_mesh(sample, mesh, strength)
        after_lines = text_lines(candidate)
        after_score = curl_score(after_lines)
        trial.update(curl_after=round(after_score, 4), lines_after=len(after_lines))
        if (
            len(after_lines) < len(before_lines) * 0.85
            or after_score > before_score * 0.80
            or before_score - after_score < 0.5
        ):
            trial["rejected"] = "no_stable_straightness_improvement"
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
                / len(before_readability.tokens),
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
            readability_score(image, language, backend=before_readability.backend)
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
        corrected = warp_with_mesh(image, mesh, strength)
        if native_before is not None:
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
                        / len(native_before.tokens),
                        4,
                    ),
                    "backend": native_before.backend,
                }
            )
        metrics.update(
            strength=strength,
            curl_after=round(after_score, 4),
            curl_reduction=round(1 - after_score / before_score, 4),
            max_displacement_fraction=round(
                float(np.abs(mesh[..., 1]).max()) / sample.shape[0] * strength, 5
            ),
            native_trials=native_trials,
        )
        if passes_left > 1:
            residual_sample = analysis_image(corrected)
            residual_lines = text_lines(residual_sample)
            residual_score = curl_score(residual_lines)
            if len(residual_lines) >= 12 and residual_score >= max(
                1.5, before_score * 0.40
            ):
                follow = smart_dewarp_page(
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
                    metrics.update(
                        strength=strength,
                        curl_after=follow.metrics.get("curl_after", after_score),
                        curl_reduction=round(
                            1.0
                            - float(follow.metrics.get("curl_after", after_score))
                            / before_score,
                            4,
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
    metrics["native_trials"] = native_trials
    return SmartDewarpResult(
        image, "review", "full_resolution_guard_rejected_candidates", metrics
    )
