"""Measure document skew from the horizontal projection profile."""

import sys
from pathlib import Path

import cv2
import numpy as np


def skew_angle(path: Path) -> float:
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    h, w = image.shape
    scale = 1400 / max(h, w)
    if scale < 1:
        image = cv2.resize(
            image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA
        )
    # Binarize text: dark pixels only.
    _, binary = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    binary = (binary > 0).astype(np.float32)
    best_angle, best_score = 0.0, -1.0
    for angle in np.arange(-2.0, 2.001, 0.05):
        matrix = cv2.getRotationMatrix2D(
            (binary.shape[1] / 2, binary.shape[0] / 2), angle, 1.0
        )
        rotated = cv2.warpAffine(binary, matrix, (binary.shape[1], binary.shape[0]))
        profile = rotated.sum(axis=1)
        score = float(np.var(profile))
        if score > best_score:
            best_score, best_angle = score, float(angle)
    return best_angle


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        print(f"{arg}: {skew_angle(Path(arg)):+.2f} deg")
