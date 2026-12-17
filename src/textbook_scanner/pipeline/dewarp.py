"""Optional UVDoc page-unwarping (ONNX, CPU).

The model is the grid-output UVDoc export:
  https://huggingface.co/fredcallagan/uvdoc-grid-onnx
Input: 1x3x720x496 RGB, output: 1x2x45x31 coordinate grid.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from .. import gpu, settings
from ..models import ensure_file

_SESSION: ort.InferenceSession | None = None
_SESSION_LOCK = gpu.execution_lock()


def ensure_model(cancel_check=None) -> Path:
    for name in ("UVDoc_grid.onnx", "UVDoc_grid.onnx.data"):
        ensure_file("uvdoc", name, cancel_check)
    return settings.UVDOC_DIR / "UVDoc_grid.onnx"


def _session(cancel_check=None) -> ort.InferenceSession:
    global _SESSION
    if _SESSION is None:
        with _SESSION_LOCK:
            if _SESSION is None:
                model = ensure_model(cancel_check)
                opts = ort.SessionOptions()
                opts.graph_optimization_level = (
                    ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                )
                opts.log_severity_level = 3
                _SESSION = gpu.create_inference_session(model, sess_options=opts)
    return _SESSION


def _interpolate_grid(grid: np.ndarray, width: int, height: int) -> np.ndarray:
    # Model grid nodes span the first and last pixel centers, matching UVDoc's
    # align_corners=True interpolation. A neutral grid must remain neutral.
    rows = np.linspace(0, grid.shape[0] - 1, height, dtype=np.float32)
    cols = np.linspace(0, grid.shape[1] - 1, width, dtype=np.float32)
    top = np.minimum(rows.astype(int), grid.shape[0] - 2)
    left = np.minimum(cols.astype(int), grid.shape[1] - 2)
    y = (rows - top).astype(np.float32)[:, None, None]
    x = (cols - left).astype(np.float32)[None, :, None]
    vertical = grid[top] * (1 - y) + grid[top + 1] * y
    return vertical[:, left] * (1 - x) + vertical[:, left + 1] * x


def model_grid(image: np.ndarray, *, cancel_check=None) -> np.ndarray:
    """Return UVDoc's raw 45x31 normalized coordinate grid for an image."""
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    resized = cv2.resize(rgb, (496, 720), interpolation=cv2.INTER_AREA)
    blob = resized.astype(np.float32) / 255.0
    blob = np.transpose(blob, (2, 0, 1))[None, ...]
    session = _session(cancel_check)
    with _SESSION_LOCK:
        result = session.run(None, {session.get_inputs()[0].name: blob})[0]
    return np.transpose(result[0], (1, 2, 0))


def dewarp_page(image: np.ndarray, *, cancel_check=None) -> np.ndarray:
    """Return a flattened version of a photographed page."""
    height, width = image.shape[:2]
    grid = _interpolate_grid(model_grid(image, cancel_check=cancel_check), width, height)
    map_x = ((grid[..., 0] + 1.0) / 2.0) * (width - 1)
    map_y = ((grid[..., 1] + 1.0) / 2.0) * (height - 1)
    return cv2.remap(
        image,
        map_x.astype(np.float32),
        map_y.astype(np.float32),
        interpolation=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
