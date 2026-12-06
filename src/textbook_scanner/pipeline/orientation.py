"""Detect and correct page orientation.

Tesseract OSD is fast but can return "0" with low confidence on a double-page
spread. In that case, OCR all four rotations at low resolution and pick the one
with the most confident text in the available project language.
"""

from __future__ import annotations

import csv
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from .. import settings


def _rotate(image: np.ndarray, angle: int) -> np.ndarray:
    if angle == 90:
        return cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
    if angle == 180:
        return cv2.rotate(image, cv2.ROTATE_180)
    if angle == 270:
        return cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return image


def _score_rotation(
    image: np.ndarray, angle: int, temp_dir: Path, language: str
) -> float:
    """OCR a rotation and score it by confident words."""
    tesseract = settings.find_tesseract()
    if not tesseract:
        return 0.0
    rotated = _rotate(image, angle)
    sample_path = temp_dir / f"orientation_{angle}.jpg"
    cv2.imwrite(str(sample_path), rotated, [cv2.IMWRITE_JPEG_QUALITY, 90])
    try:
        result = subprocess.run(
            [
                str(tesseract),
                str(sample_path),
                "stdout",
                "-l",
                language,
                "--psm",
                "3",
                "-c",
                "tessedit_create_tsv=1",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            env=settings.tesseract_env(),
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except Exception:
        return 0.0
    confidences: list[float] = []
    words = 0
    for row in csv.reader((result.stdout or "").splitlines(), delimiter="\t"):
        if len(row) < 12 or row[0] != "5":
            continue
        try:
            confidence = float(row[10])
        except ValueError:
            continue
        if row[11].strip() and confidence > 0:
            confidences.append(confidence)
            words += 1
    if not confidences or words < 3:
        return 0.0
    mean = sum(confidences) / len(confidences)
    return mean * (words**0.5)


def _downscaled(image: np.ndarray, longest: int = 1800) -> np.ndarray:
    height, width = image.shape[:2]
    if max(height, width) <= longest:
        return image
    scale = longest / max(height, width)
    return cv2.resize(
        image,
        (max(1, int(width * scale)), max(1, int(height * scale))),
        interpolation=cv2.INTER_AREA,
    )


def detect_rotation(
    image: np.ndarray, *, detailed: bool = False, language: str = "deu"
):
    """Return the clockwise correction angle (0, 90, 180 or 270)."""
    if not settings.find_tesseract():
        return {"angle": 0, "status": "unavailable"} if detailed else 0
    directory = settings.DATA_DIR / "tmp"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="orientation-", dir=directory) as temporary:
        angle, status = _detect_rotation(image, Path(temporary), language)
    return {"angle": angle, "status": status} if detailed else angle


def _detect_rotation(
    image: np.ndarray, temp_dir: Path, language: str
) -> tuple[int, str]:
    tesseract = settings.find_tesseract()
    if not tesseract:
        return 0, "unavailable"
    sample = _downscaled(image)
    sample_path = temp_dir / "orientation.jpg"
    cv2.imwrite(str(sample_path), sample, [cv2.IMWRITE_JPEG_QUALITY, 90])
    try:
        result = subprocess.run(
            [str(tesseract), str(sample_path), "stdout", "--psm", "0", "-l", "osd"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            env=settings.tesseract_env(),
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        output = (result.stdout or "") + (result.stderr or "")
        rotate_match = re.search(r"Rotate:\s*(\d+)", output)
        confidence_match = re.search(r"Orientation confidence:\s*([0-9.]+)", output)
        if rotate_match:
            angle = int(rotate_match.group(1))
            confidence = float(confidence_match.group(1)) if confidence_match else 1.0
            if angle == 0 and confidence >= 2.0:
                return 0, "checked"
            if angle in (90, 180, 270) and confidence >= 2.0:
                return angle, "checked"
        # OSD was unsure (or said 0 with low confidence): score OCR rotations.
        available = set(settings.tesseract_languages())
        choices = [part for part in language.split("+") if part in available]
        if not choices:
            fallback = next(
                (part for part in ("deu", "eng") if part in available), None
            )
            if fallback is None:
                return 0, "review"
            choices = [fallback]
        fallback_language = "+".join(choices)
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="orient") as pool:
            futures = {
                candidate: pool.submit(
                    _score_rotation, sample, candidate, temp_dir, fallback_language
                )
                for candidate in (0, 90, 180, 270)
            }
            scores = {
                candidate: future.result() for candidate, future in futures.items()
            }
        best_angle, best_score = max(scores.items(), key=lambda item: item[1])
        if best_score >= 15.0 and best_angle in (0, 90, 180, 270):
            return best_angle, "checked"
    except Exception:
        return 0, "review"
    return 0, "review"


def apply_rotation(image: np.ndarray, angle: int) -> np.ndarray:
    return _rotate(image, angle)
