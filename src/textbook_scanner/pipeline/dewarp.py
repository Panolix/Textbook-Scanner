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
import requests

from .. import settings

MODEL_DIR = settings.UVDOC_DIR
MODEL_FILES = {
    "UVDoc_grid.onnx": "https://huggingface.co/fredcallagan/uvdoc-grid-onnx/resolve/main/UVDoc_grid.onnx",
    "UVDoc_grid.onnx.data": "https://huggingface.co/fredcallagan/uvdoc-grid-onnx/resolve/main/UVDoc_grid.onnx.data",
}
_SESSION: ort.InferenceSession | None = None


def ensure_model() -> Path:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for name, url in MODEL_FILES.items():
        target = MODEL_DIR / name
        if target.exists() and target.stat().st_size > 1000:
            continue
        response = requests.get(url, timeout=300)
        response.raise_for_status()
        target.write_bytes(response.content)
    return MODEL_DIR / "UVDoc_grid.onnx"


def _session() -> ort.InferenceSession:
    global _SESSION
    if _SESSION is None:
        model = ensure_model()
        _SESSION = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    return _SESSION


def dewarp_page(image: np.ndarray) -> np.ndarray:
    """Return a flattened version of a photographed page."""
    height, width = image.shape[:2]
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    resized = cv2.resize(rgb, (496, 720), interpolation=cv2.INTER_AREA)
    blob = resized.astype(np.float32) / 255.0
    blob = np.transpose(blob, (2, 0, 1))[None, ...]
    session = _session()
    result = session.run(None, {session.get_inputs()[0].name: blob})[0]
    grid = np.transpose(result[0], (1, 2, 0))
    grid = cv2.resize(grid, (width, height), interpolation=cv2.INTER_LINEAR)
    map_x = ((grid[..., 0] + 1.0) / 2.0) * (width - 1)
    map_y = ((grid[..., 1] + 1.0) / 2.0) * (height - 1)
    return cv2.remap(
        image,
        map_x.astype(np.float32),
        map_y.astype(np.float32),
        interpolation=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
