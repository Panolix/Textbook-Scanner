from pathlib import Path

import cv2
import numpy as np

from textbook_scanner.pipeline.dewarp import dewarp_page


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    src = root / "test_pages" / "LebensaderNil_p1.jpg"
    image = cv2.imread(str(src))
    h, w = image.shape[:2]

    # Synthetic page curl: horizontal displacement that is strongest at the
    # top and bottom, zero in the middle. This is only a smoke test for UVDoc.
    y = np.arange(h, dtype=np.float32)[:, None]
    x = np.arange(w, dtype=np.float32)[None, :]
    amp = 28.0
    shift = amp * np.sin(np.pi * y / h) * np.sin(np.pi * x / w)
    map_x = np.clip(x + shift, 0, w - 1).astype(np.float32)
    map_y = np.repeat(y, w, axis=1).astype(np.float32)
    curved = cv2.remap(
        image, map_x, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
    )
    cv2.imwrite(
        str(root / "data" / "curved_before.jpg"), curved, [cv2.IMWRITE_JPEG_QUALITY, 95]
    )

    flat = dewarp_page(curved)
    cv2.imwrite(
        str(root / "data" / "curved_after.jpg"), flat, [cv2.IMWRITE_JPEG_QUALITY, 95]
    )
    print("before", curved.shape, "after", flat.shape)


if __name__ == "__main__":
    main()
