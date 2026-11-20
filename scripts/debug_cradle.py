"""Visual check of the spread quad detection on one photo."""

import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from textbook_scanner.pipeline.spread import (
    spread_page_quads,
    warp_spread_page,
)

ROOT = Path(__file__).resolve().parent.parent
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "testdata" / "spread" / "DSCF3529.JPG"
OUT = Path(r"C:\Users\panag\Documents\GitHub\textbook-scanner\data")
OUT.mkdir(exist_ok=True)

with Image.open(SRC) as im:
    rgb = np.array(ImageOps.exif_transpose(im).convert("RGB"))
bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
bgr = cv2.rotate(bgr, cv2.ROTATE_180)

quads = spread_page_quads(bgr)
print("quads:", "none" if quads is None else len(quads))
if quads is None:
    raise SystemExit(0)

overlay = bgr.copy()
for page_no, quad in enumerate(quads, start=1):
    cv2.polylines(overlay, [quad.astype(np.int32)], True, (0, 0, 255), 6)
    for point in quad.astype(int):
        cv2.circle(overlay, tuple(point), 18, (255, 0, 255), -1)
    warped = warp_spread_page(bgr, quad, "a4")
    print(
        f"page {page_no}: quad {quad.astype(int).tolist()} -> {warped.shape[1]}x{warped.shape[0]}"
    )
    cv2.imwrite(
        str(OUT / f"cradle_page{page_no}.jpg"),
        warped,
        [cv2.IMWRITE_JPEG_QUALITY, 92],
    )

cv2.imwrite(
    str(OUT / "cradle_overlay.jpg"),
    cv2.resize(overlay, None, fx=0.16, fy=0.16),
)
