from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

root = Path(__file__).resolve().parents[1]
src = (
    root / "projects" / "smoke-test-weimarer-republik-4436a0" / "work" / "page_0003.jpg"
)
out = root / "data"
img = Image.open(src).convert("RGB")

# 1. white border
w, h = img.size
bordered = Image.new("RGB", (w + 160, h + 160), "white")
bordered.paste(img, (80, 80))
bordered.save(out / "variant_border.jpg", quality=95)

# 2. gentle levels: push the paper background to white, keep dark ink
arr = np.array(img).astype(np.float32)
gray = cv2.cvtColor(arr.astype(np.uint8), cv2.COLOR_RGB2GRAY)
paper = np.percentile(gray, 95)
scale = 255.0 / max(paper, 1)
levelled = np.clip(arr * scale, 0, 255).astype(np.uint8)
Image.fromarray(levelled).save(out / "variant_levels.jpg", quality=95)

# 3. Otsu grayscale
_, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
Image.fromarray(bw).save(out / "variant_otsu.png")

print("paper 95th percentile", paper)
print("written variants")
