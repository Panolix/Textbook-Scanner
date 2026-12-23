"""SyntheticDoc high-resolution page unwarping (ONNX).

Uses the MIT-licensed SyntheticDoc ``highres_121x177`` checkpoint, exported to
ONNX as a 2D backward-grid model (input 1x3x1440x1024 RGB in [-1, 1], output
1x2x121x177 normalized coordinates).

The model expects a page crop with breathing room around the paper edge. We add
a 6% neutral outer margin before inference (the setting chosen in the round-2
comparison over 3% and 9%), map the full padded canvas through the predicted
grid, and return the unwarped page. The caller then applies the normal tone
pipeline, fit_to_page and clarity pass.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image

from .. import gpu, settings
from .dewarp import _interpolate_grid
from .layout_guard import detect_straight_chains, rotated_boxed_text_layout
from .smart_dewarp import (
    SmartDewarpResult,
    _geometry_report,
    _intentionally_rotated_layout,
    analysis_image,
    inclusive_text_lines,
)

MODEL_NAME = "SyntheticDoc_highres_121x177.onnx"
MODEL_SHA256 = "8e64a29c1c7a8e027448059be809882bbc43e1f2b8bcf1568d372112c64d57ac"
MODEL_INPUT_HEIGHT = 1440
MODEL_INPUT_WIDTH = 1024
DEFAULT_MARGIN = 0.06
# Neutral padding colour in BGR order: RGB (118, 118, 122), matching the
# SyntheticDoc round-1/round-2 evaluation harness.
NEUTRAL_PAD_BGR = (122, 118, 118)
# Edge safety guard: only when real detected text lines are sliced by the
# predicted grid, add a thin paper-coloured inner border and rerun once.
# Looking at glyph-component extents (not just any dark ink in the discarded
# strip) keeps photos, illustrations, tables and empty coloured borders from
# triggering; requiring several clipped lines keeps incidental captions or
# poster lettering on graphic pages from qualifying.
SAFETY_BORDER_FRACTION = 0.012
SAFETY_BORDER_BGR = (235, 235, 235)
EDGE_CLIP_MIN_PX = 2.0
EDGE_TEXT_CROSS_MIN_PX = 1.0
EDGE_CLIPPED_TEXT_MIN_LINES = 4

_SESSION: ort.InferenceSession | None = None
_SESSION_LOCK = gpu.execution_lock()
_VERIFIED_MODEL: Path | None = None


def model_path() -> Path | None:
    """Return the local SyntheticDoc ONNX model path, or None if absent.

    Resolution deliberately follows the mutable ``settings.DATA_DIR`` (plus an
    explicit env override and bundled assets) so isolated/test data roots do not
    accidentally load a developer model from another tree.
    """
    override = os.environ.get("TEXTBOOK_SCANNER_SYNTHETICDOC_MODEL", "").strip()
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override).expanduser())
    bundled = getattr(settings, "BUNDLED_DATA_DIR", None)
    if bundled is not None:
        candidates.append(Path(bundled) / "syntheticdoc" / MODEL_NAME)
    data_dir = Path(settings.DATA_DIR)
    candidates.append(data_dir / "syntheticdoc" / MODEL_NAME)
    # Custom TEXTBOOK_SCANNER_HOME installs keep downloaded models under
    # MODEL_ROOT; only follow MODEL_ROOT when it is not a separate test root.
    try:
        root = getattr(settings, "MODEL_ROOT", None)
        if root is not None and Path(root).resolve() == data_dir.resolve():
            candidates.append(Path(root) / "syntheticdoc" / MODEL_NAME)
    except OSError:
        pass
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def model_available() -> bool:
    return model_path() is not None


def _verify_model(path: Path) -> None:
    global _VERIFIED_MODEL
    if _VERIFIED_MODEL == path:
        return
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != MODEL_SHA256:
        raise RuntimeError(f"SyntheticDoc model checksum mismatch: {path.name}")
    _VERIFIED_MODEL = path


def _session(cancel_check=None) -> ort.InferenceSession:
    global _SESSION
    if _SESSION is None:
        with _SESSION_LOCK:
            if _SESSION is None:
                path = model_path()
                if path is None:
                    raise FileNotFoundError(
                        "SyntheticDoc model not found (expected "
                        f"{Path(settings.DATA_DIR) / 'syntheticdoc' / MODEL_NAME})"
                    )
                _verify_model(path)
                opts = ort.SessionOptions()
                opts.graph_optimization_level = (
                    ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                )
                opts.log_severity_level = 3
                _SESSION = gpu.create_inference_session(path, sess_options=opts)
    return _SESSION


def pad_image(image: np.ndarray, margin: float = DEFAULT_MARGIN) -> np.ndarray:
    """Pad a BGR page with the neutral SyntheticDoc outer margin."""
    margin = max(0.0, float(margin))
    pad = int(round(min(image.shape[:2]) * margin))
    if pad <= 0:
        return image.copy()
    return cv2.copyMakeBorder(
        image,
        pad,
        pad,
        pad,
        pad,
        cv2.BORDER_CONSTANT,
        value=NEUTRAL_PAD_BGR,
    )


def model_grid(padded_image: np.ndarray, *, cancel_check=None) -> np.ndarray:
    """Predict SyntheticDoc's normalized backward grid for a padded BGR page.

    Returns an array shaped ``(grid_h, grid_w, 2)`` in ``[-1, 1]`` coordinates.
    """
    rgb = cv2.cvtColor(padded_image, cv2.COLOR_BGR2RGB)
    # Match torchvision.transforms.Resize((1440, 1024)) on a PIL image, which
    # uses antialiased bilinear resampling; this is the preprocessing the
    # round-1/round-2 SyntheticDoc results were generated with.
    resized = np.asarray(
        Image.fromarray(rgb).resize(
            (MODEL_INPUT_WIDTH, MODEL_INPUT_HEIGHT),
            Image.Resampling.BILINEAR,
        ),
        dtype=np.uint8,
    )
    blob = ((resized.astype(np.float32) / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[
        None, ...
    ]
    session = _session(cancel_check)
    with _SESSION_LOCK:
        result = session.run(None, {session.get_inputs()[0].name: blob})[0]
    grid = np.asarray(result[0], dtype=np.float32)
    if grid.ndim != 3 or grid.shape[0] != 2 or min(grid.shape[1:]) < 8:
        raise ValueError(f"Unexpected SyntheticDoc grid shape: {grid.shape}")
    return np.transpose(grid, (1, 2, 0))


def grid_is_safe(grid: np.ndarray) -> bool:
    """Reject non-finite, wild or folded grids from a broken model output."""
    if grid.ndim != 3 or grid.shape[2] != 2 or min(grid.shape[:2]) < 8:
        return False
    if not np.isfinite(grid).all():
        return False
    if float(np.max(np.abs(grid))) > 1.25:
        return False
    gx = grid[..., 0].astype(np.float64)
    gy = grid[..., 1].astype(np.float64)
    # Normalized-grid partial derivatives: identity-ish backward maps have
    # determinant ~1 and monotonic axes; folds/zoom pops show up as tiny or
    # negative/oversized determinants.
    dgx_dc = np.gradient(gx, axis=1) * (grid.shape[1] - 1) / 2.0
    dgx_dr = np.gradient(gx, axis=0) * (grid.shape[0] - 1) / 2.0
    dgy_dc = np.gradient(gy, axis=1) * (grid.shape[1] - 1) / 2.0
    dgy_dr = np.gradient(gy, axis=0) * (grid.shape[0] - 1) / 2.0
    det = dgx_dc * dgy_dr - dgx_dr * dgy_dc
    if not np.isfinite(det).all():
        return False
    return bool(
        float(det.min()) >= 0.01
        and float(det.max()) <= 10.0
        and float(np.max(np.abs([dgx_dc, dgx_dr, dgy_dc, dgy_dr]))) <= 5.0
    )


def unwarp_padded(padded_image: np.ndarray, grid: np.ndarray) -> np.ndarray:
    """Remap the full padded canvas through a normalized backward grid."""
    height, width = padded_image.shape[:2]
    sampled = _interpolate_grid(grid, width, height).astype(np.float32, copy=False)
    map_x = ((sampled[..., 0] + 1.0) * 0.5) * (width - 1)
    map_y = ((sampled[..., 1] + 1.0) * 0.5) * (height - 1)
    return cv2.remap(
        padded_image,
        map_x,
        map_y,
        interpolation=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _boundary_raw_coverage(
    grid: np.ndarray,
    padded_shape: tuple[int, int],
    raw_shape: tuple[int, int],
    pad: int,
    border: int = 0,
) -> dict:
    """Map grid boundary coordinates back into raw-page pixel coordinates."""
    ph, pw = int(padded_shape[0]), int(padded_shape[1])
    height, width = int(raw_shape[0]), int(raw_shape[1])
    offset = float(pad + border)
    grid = np.asarray(grid, dtype=np.float64)

    def raw_x(values):
        return ((values + 1.0) * 0.5) * (pw - 1) - offset

    def raw_y(values):
        return ((values + 1.0) * 0.5) * (ph - 1) - offset

    left = raw_x(grid[:, 0, 0])
    right = raw_x(grid[:, -1, 0])
    top = raw_y(grid[0, :, 1])
    bottom = raw_y(grid[-1, :, 1])
    return {
        "width": width,
        "height": height,
        "left_boundary_max": float(left.max()),
        "right_boundary_min": float(right.min()),
        "top_boundary_max": float(top.max()),
        "bottom_boundary_min": float(bottom.min()),
    }


def _line_bbox_raw(
    line, scale_x: float, scale_y: float
) -> tuple[float, float, float, float]:
    """Return a text line's glyph bounds in raw-page pixels.

    Production ``TextLine`` objects carry exact component bounds; fall back to
    their sampled points for lightweight test doubles.
    """
    raw_x_min = getattr(line, "x_min", None)
    raw_x_max = getattr(line, "x_max", None)
    raw_y_min = getattr(line, "y_min", None)
    raw_y_max = getattr(line, "y_max", None)
    if (
        raw_x_min is not None
        and raw_x_max is not None
        and raw_y_min is not None
        and raw_y_max is not None
    ):
        x_min = float(raw_x_min)
        x_max = float(raw_x_max)
        y_min = float(raw_y_min)
        y_max = float(raw_y_max)
        if x_max > x_min and y_max >= y_min:
            return (
                x_min * scale_x,
                x_max * scale_x,
                y_min * scale_y,
                y_max * scale_y,
            )
    xs = np.asarray(getattr(line, "x", ()), dtype=np.float64).ravel()
    ys = np.asarray(getattr(line, "y", ()), dtype=np.float64).ravel()
    if xs.size == 0 or ys.size == 0:
        return (0.0, 0.0, 0.0, 0.0)
    return (
        float(xs.min()) * scale_x,
        float(xs.max()) * scale_x,
        float(ys.min()) * scale_y,
        float(ys.max()) * scale_y,
    )


def _detect_clipped_text(
    image: np.ndarray,
    grid: np.ndarray,
    padded_shape: tuple[int, int],
    pad: int,
) -> dict:
    """Return boundary sides where real text glyphs are sliced by the grid.

    Each line's actual glyph-component bounding box is compared against the
    grid cut coordinate. A side only qualifies when at least
    ``EDGE_CLIPPED_TEXT_MIN_LINES`` distinct text lines cross the cut line by
    more than ``EDGE_TEXT_CROSS_MIN_PX`` pixels. Photos, illustrations, tables,
    empty coloured borders and isolated poster/caption lettering therefore do
    not trigger a border retry.
    """
    height, width = image.shape[:2]
    cov = _boundary_raw_coverage(grid, padded_shape, (height, width), pad)
    left_cut = float(cov["left_boundary_max"])
    right_cut = float(width - 1 - cov["right_boundary_min"])
    top_cut = float(cov["top_boundary_max"])
    bottom_cut = float(height - 1 - cov["bottom_boundary_min"])
    clips = {
        "L": max(0.0, left_cut),
        "R": max(0.0, right_cut),
        "T": max(0.0, top_cut),
        "B": max(0.0, bottom_cut),
    }
    candidate_sides = [s for s, clip in clips.items() if clip > EDGE_CLIP_MIN_PX]
    info = {
        "clip_px": {k: round(v, 2) for k, v in clips.items()},
        "sides": [],
        "text_lines": 0,
        "clipped_lines": {},
        "max_text_overlap_px": {},
    }
    if not candidate_sides:
        return info

    sample = analysis_image(image)
    lines = inclusive_text_lines(sample)
    info["text_lines"] = len(lines)
    if not lines:
        return info
    sh, sw = sample.shape[:2]
    scale_x = width / float(sw)
    scale_y = height / float(sh)
    counts = {side: 0 for side in candidate_sides}
    overlaps = {side: 0.0 for side in candidate_sides}
    for line in lines:
        x_min, x_max, y_min, y_max = _line_bbox_raw(line, scale_x, scale_y)
        crossed = {
            "L": left_cut - x_min,
            "R": x_max - float(cov["right_boundary_min"]),
            "T": top_cut - y_min,
            "B": y_max - float(cov["bottom_boundary_min"]),
        }
        for side in candidate_sides:
            overlap = float(crossed[side])
            if overlap > EDGE_TEXT_CROSS_MIN_PX:
                counts[side] += 1
                overlaps[side] = max(overlaps[side], overlap)
    info["clipped_lines"] = {side: counts[side] for side in candidate_sides}
    info["max_text_overlap_px"] = {
        side: round(overlaps[side], 2) for side in candidate_sides
    }
    info["sides"] = [
        side for side in candidate_sides if counts[side] >= EDGE_CLIPPED_TEXT_MIN_LINES
    ]
    return info


def _unwarp_with_safety_border(
    image: np.ndarray,
    *,
    margin: float,
    border_fraction: float,
    cancel_check=None,
) -> tuple[np.ndarray | None, dict]:
    """Retry once with a thin paper-coloured inner border around the raw page."""
    height, width = image.shape[:2]
    border = max(8, int(round(min(height, width) * float(border_fraction))))
    inner = cv2.copyMakeBorder(
        image,
        border,
        border,
        border,
        border,
        cv2.BORDER_CONSTANT,
        value=SAFETY_BORDER_BGR,
    )
    pad = int(round(min(height, width) * max(0.0, float(margin))))
    padded = cv2.copyMakeBorder(
        inner,
        pad,
        pad,
        pad,
        pad,
        cv2.BORDER_CONSTANT,
        value=NEUTRAL_PAD_BGR,
    )
    grid = model_grid(padded, cancel_check=cancel_check)
    if not grid_is_safe(grid):
        raise ValueError("SyntheticDoc produced an unsafe grid on edge-guard retry")
    cov = _boundary_raw_coverage(
        grid, (padded.shape[0], padded.shape[1]), (height, width), pad, border=border
    )
    tolerance = max(2.0, 0.0025 * max(height, width))
    covered = bool(
        cov["left_boundary_max"] <= tolerance
        and cov["right_boundary_min"] >= width - 1 - tolerance
        and cov["top_boundary_max"] <= tolerance
        and cov["bottom_boundary_min"] >= height - 1 - tolerance
    )
    details = {
        "border_fraction": float(border_fraction),
        "border_px": border,
        "pad_px": pad,
        "padded_shape": [int(padded.shape[0]), int(padded.shape[1])],
        "grid_shape": [int(grid.shape[0]), int(grid.shape[1])],
        "raw_coverage": {
            "left_boundary_max": round(cov["left_boundary_max"], 2),
            "right_boundary_min": round(cov["right_boundary_min"], 2),
            "top_boundary_max": round(cov["top_boundary_max"], 2),
            "bottom_boundary_min": round(cov["bottom_boundary_min"], 2),
        },
        "covered": covered,
    }
    if not covered:
        return None, details
    return unwarp_padded(padded, grid), details


def unwarp_page(
    image: np.ndarray,
    *,
    margin: float = DEFAULT_MARGIN,
    grid: np.ndarray | None = None,
    cancel_check=None,
) -> tuple[np.ndarray, dict]:
    """Pad, predict (unless ``grid`` is supplied) and unwarp a BGR page."""
    padded = pad_image(image, margin)
    pad = int(round(min(image.shape[:2]) * max(0.0, float(margin))))
    raw_grid = (
        grid if grid is not None else model_grid(padded, cancel_check=cancel_check)
    )
    if not grid_is_safe(raw_grid):
        raise ValueError("SyntheticDoc produced an unsafe grid")
    padded_shape = [int(padded.shape[0]), int(padded.shape[1])]
    grid_shape = [int(raw_grid.shape[0]), int(raw_grid.shape[1])]
    edge_guard = {
        "triggered": False,
        "applied": False,
        "sides": [],
        "text_lines": 0,
        "clip_px": {},
        "clipped_lines": {},
        "max_text_overlap_px": {},
    }
    detail = _detect_clipped_text(image, raw_grid, padded.shape, pad)
    edge_guard.update(
        {
            "triggered": bool(detail.get("sides")),
            "sides": list(detail.get("sides", [])),
            "text_lines": int(detail.get("text_lines", 0)),
            "clip_px": detail.get("clip_px", {}),
            "clipped_lines": detail.get("clipped_lines", {}),
            "max_text_overlap_px": detail.get("max_text_overlap_px", {}),
        }
    )
    output = None
    if edge_guard["triggered"]:
        attempts = []
        for border_fraction in (SAFETY_BORDER_FRACTION, 0.025):
            try:
                retried, retry_info = _unwarp_with_safety_border(
                    image,
                    margin=margin,
                    border_fraction=border_fraction,
                    cancel_check=cancel_check,
                )
            except Exception as exc:  # noqa: BLE001
                attempts.append(
                    {
                        "border_fraction": border_fraction,
                        "error": str(exc)[:200],
                    }
                )
                continue
            attempts.append(retry_info)
            if retried is not None:
                output = retried
                pad = int(retry_info["pad_px"])
                padded_shape = list(retry_info["padded_shape"])
                grid_shape = list(retry_info["grid_shape"])
                edge_guard["applied"] = True
                edge_guard["retry"] = retry_info
                break
        edge_guard["attempts"] = attempts
        if not edge_guard["applied"]:
            edge_guard["note"] = "retry did not cover the raw page; kept first pass"
    if output is None:
        output = unwarp_padded(padded, raw_grid)
    metrics = {
        "engine": "syntheticdoc_highres_121x177",
        "margin": float(margin),
        "input_shape": [int(image.shape[0]), int(image.shape[1])],
        "padded_shape": padded_shape,
        "pad_px": pad,
        "grid_shape": grid_shape,
        "edge_guard": edge_guard,
    }
    return output, metrics


def _intentional_layout(image: np.ndarray) -> tuple[bool, int]:
    sample = analysis_image(image)
    lines = inclusive_text_lines(sample)
    report = _geometry_report(lines, sample.shape[1], sample.shape[0])
    chains = detect_straight_chains(sample)
    skip = bool(
        _intentionally_rotated_layout(report, chains)
        or rotated_boxed_text_layout(report, chains, sample.shape[1], sample.shape[0])
    )
    return skip, len(lines)


def syntheticdoc_dewarp_page(
    image: np.ndarray,
    language: str = "deu",
    scorer=None,
    side: str = "single",
    *,
    cancel_check=None,
    grid: np.ndarray | None = None,
    margin: float = DEFAULT_MARGIN,
    check_layout: bool = True,
) -> SmartDewarpResult:
    """Unwarp a rectified page with SyntheticDoc high-res (6% outer margin)."""
    del language, scorer, side
    metrics: dict = {"engine": "syntheticdoc_highres_121x177", "margin": float(margin)}
    if check_layout:
        try:
            skip, lines = _intentional_layout(image)
        except Exception:  # pragma: no cover - layout guard is best-effort
            skip, lines = False, 0
        metrics["lines_before"] = int(lines)
        if skip:
            return SmartDewarpResult(
                image,
                "flat",
                "intentional_rotated_layout",
                metrics,
            )
    if grid is None and model_path() is None:
        return SmartDewarpResult(
            image, "review", "syntheticdoc_model_unavailable", metrics
        )
    try:
        output, info = unwarp_page(
            image,
            margin=margin,
            grid=grid,
            cancel_check=cancel_check,
        )
    except FileNotFoundError:
        return SmartDewarpResult(
            image, "review", "syntheticdoc_model_unavailable", metrics
        )
    except Exception as exc:  # noqa: BLE001 - quality stage must not crash import
        metrics["error"] = str(exc)[:300]
        return SmartDewarpResult(image, "review", "syntheticdoc_unwarp_failed", metrics)
    metrics.update(info)
    metrics["output_shape"] = [int(output.shape[0]), int(output.shape[1])]
    return SmartDewarpResult(
        output,
        "accepted",
        "syntheticdoc_unwarp_accepted",
        metrics,
    )
