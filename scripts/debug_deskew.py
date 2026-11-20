"""Prototype a projection-profile deskew and check the UVDoc margin shift."""

from pathlib import Path

import cv2
import numpy as np

from textbook_scanner.pipeline.preprocess import deskew

DATA = Path(r"C:\Users\panag\Documents\GitHub\textbook-scanner\data")
PROJECT = Path(
    r"C:\Users\panag\Documents\GitHub\textbook-scanner\projects"
    r"\dscf3529-doppelseite-verbessert-b0b50b\work"
)


def text_angle(gray: np.ndarray, limit: float = 1.5, step: float = 0.02) -> float:
    h, w = gray.shape
    scale = 1600 / max(h, w)
    if scale < 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    ch, cw = binary.shape
    best_angle, best_score = 0.0, -1.0
    for angle in np.arange(-limit, limit + step / 2, step):
        matrix = cv2.getRotationMatrix2D((cw / 2, ch / 2), angle, 1.0)
        rotated = cv2.warpAffine(
            binary,
            matrix,
            (cw, ch),
            flags=cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        profile = rotated.sum(axis=1, dtype=np.float64)
        score = float(profile.var())
        if score > best_score:
            best_score, best_angle = score, float(angle)
    return best_angle


def rotate(image: np.ndarray, angle: float) -> np.ndarray:
    h, w = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(
        image,
        matrix,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def top_dark_row(path: Path) -> int:
    gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    rows = np.flatnonzero((binary > 0).sum(axis=1) > 5)
    return int(rows[0]) if len(rows) else -1


for name in ("cradle_page1.jpg", "cradle_page2.jpg"):
    p = DATA / name
    gray = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
    angle = text_angle(gray)
    print(name, "angle", angle, "top dark row", top_dark_row(p), "of", gray.shape)

for name in ("page_0001.jpg", "page_0002.jpg"):
    p = PROJECT / name
    gray = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
    angle = text_angle(gray)
    rotated = rotate(cv2.imread(str(p)), angle)
    print(
        name,
        "angle",
        angle,
        "after",
        text_angle(cv2.cvtColor(rotated, cv2.COLOR_BGR2GRAY)),
        "top dark row",
        top_dark_row(p),
        "of",
        gray.shape,
        "hough",
        deskew(cv2.imread(str(p)))[1],
    )
