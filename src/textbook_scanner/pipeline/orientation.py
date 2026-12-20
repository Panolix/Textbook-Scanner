"""Detect and correct page orientation.

Uses bundled PP-OCRv6 text-line orientation + upright recognition scoring when
available, so double-page spreads, covers, and illustrated pages are not falsely
flipped 180° by noisy OSD heuristics. Falls back to Tesseract OSD verified by
directional OCR scoring when neural models are not present.
"""

from __future__ import annotations

import csv
import logging
import re
import subprocess
import sys
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from .. import gpu, settings
from ..models import bundled_rapidocr_rec_type

_RAPID_ORIENT_LOCK = gpu.execution_lock()
_RAPID_ORIENT_KEY: tuple | None = None
_RAPID_ORIENT_ENGINE = None
_LOGGER = logging.getLogger(__name__)
_WARNED: set[str] = set()


def _warn_once(message: str) -> None:
    if message not in _WARNED:
        _WARNED.add(message)
        _LOGGER.warning("%s", message)


def _rotate(image: np.ndarray, angle: int) -> np.ndarray:
    if angle == 90:
        return cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
    if angle == 180:
        return cv2.rotate(image, cv2.ROTATE_180)
    if angle == 270:
        return cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return image


def _rapidocr_available() -> bool:
    return bundled_rapidocr_rec_type(settings.RAPIDOCR_DIR) is not None


def _get_rapid_orient_engine():
    global _RAPID_ORIENT_KEY, _RAPID_ORIENT_ENGINE
    directory = settings.RAPIDOCR_DIR
    rec_type = bundled_rapidocr_rec_type(directory)
    if rec_type is None:
        return None
    providers = tuple(gpu.onnx_providers())
    key = (directory, providers, rec_type)
    try:
        import rapidocr

        with _RAPID_ORIENT_LOCK:
            if _RAPID_ORIENT_ENGINE is None or _RAPID_ORIENT_KEY != key:
                params = {
                    "Global.model_root_dir": str(directory),
                    "Global.max_side_len": 4096,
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
                with gpu.coreml_compile_lock():
                    engine = rapidocr.RapidOCR(params=params)
                    gpu.load_rapidocr_models(engine)
                _RAPID_ORIENT_ENGINE = engine
                _RAPID_ORIENT_KEY = key
            return _RAPID_ORIENT_ENGINE
    except Exception as exc:  # noqa: BLE001 - fall back to Tesseract orientation
        _warn_once(
            "RapidOCR orientation engine unavailable "
            f"({type(exc).__name__}: {exc}); using Tesseract orientation fallback"
        )
        return None


def _rapid_score(engine, sample: np.ndarray, angle: int) -> tuple[float, int, float]:
    rotated = _rotate(sample, angle)
    with _RAPID_ORIENT_LOCK:
        result = engine(rotated, use_det=True, use_cls=False, use_rec=True)
    boxes = getattr(result, "boxes", None)
    texts = getattr(result, "txts", None) or []
    scores = getattr(result, "scores", None) or []
    total_chars = 0
    weighted_conf = 0.0
    for idx, (text, conf) in enumerate(zip(texts, scores)):
        score = float(conf)
        if score < 0.55:
            continue
        # RapidOCR internally rotates tall vertical boxes 90° CCW before Rec.
        # Only credit text boxes that are horizontally oriented in `rotated`.
        if boxes is not None and idx < len(boxes):
            pts = np.asarray(boxes[idx], dtype=np.float32)
            bw = float(pts[:, 0].max() - pts[:, 0].min())
            bh = float(pts[:, 1].max() - pts[:, 1].min())
            if bh > bw * 1.25:
                continue
        tokens = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", str(text)))
        chars = sum(len(tok) for tok in tokens)
        if chars == 0:
            continue
        total_chars += chars
        weighted_conf += score * chars
    if total_chars == 0:
        return 0.0, 0, 0.0
    mean_conf = weighted_conf / total_chars
    return mean_conf * (total_chars**0.5), total_chars, mean_conf


def _rapid_detect_rotation(image: np.ndarray) -> tuple[int, str] | None:
    engine = _get_rapid_orient_engine()
    if engine is None:
        return None
    sample = _downscaled(image, 1600)
    try:
        with _RAPID_ORIENT_LOCK:
            det_res = engine(sample, use_det=True, use_cls=False, use_rec=False)
        boxes = getattr(det_res, "boxes", None)
        if boxes is None or len(boxes) == 0:
            return 0, "review"
        horiz_area = 0.0
        vert_area = 0.0
        for box in boxes:
            pts = np.asarray(box, dtype=np.float32)
            bw = float(pts[:, 0].max() - pts[:, 0].min())
            bh = float(pts[:, 1].max() - pts[:, 1].min())
            if bw > bh * 1.25:
                horiz_area += bw * bh
            elif bh > bw * 1.25:
                vert_area += bw * bh
        if horiz_area > vert_area * 1.5 and horiz_area > 0:
            candidates = (0, 180)
        elif vert_area > horiz_area * 1.5 and vert_area > 0:
            candidates = (90, 270)
        else:
            candidates = (0, 90, 180, 270)
        scores = {angle: _rapid_score(engine, sample, angle) for angle in candidates}
        best_angle, (best_score, best_chars, best_conf) = max(
            scores.items(), key=lambda kv: kv[1][0]
        )
        if best_chars < 6 or best_conf < 0.72:
            return 0, "review"
        if best_angle != 0:
            zero_score = (
                scores[0][0] if 0 in scores else _rapid_score(engine, sample, 0)[0]
            )
            if best_score < zero_score * 1.25 + 1.0:
                return 0, "checked"
        return best_angle, "checked"
    except Exception as exc:  # noqa: BLE001 - fall back to Tesseract orientation
        _warn_once(
            "RapidOCR orientation detection failed "
            f"({type(exc).__name__}: {exc}); using Tesseract orientation fallback"
        )
        return None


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
    rapid_decision = _rapid_detect_rotation(image)
    if rapid_decision is not None:
        angle, status = rapid_decision
        return {"angle": angle, "status": status} if detailed else angle
    if not settings.find_tesseract():
        return {"angle": 0, "status": "unavailable"} if detailed else 0
    directory = settings.DATA_DIR / "tmp"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="orientation-", dir=directory) as temporary:
        angle, status = _detect_rotation(image, Path(temporary), language)
    return {"angle": angle, "status": status} if detailed else angle


def quick_verify_rotation(
    image: np.ndarray, expected_angle: int, *, language: str = "deu"
) -> dict:
    """Verify the expected consensus angle in one pass; fall back to full check on outliers."""
    engine = _get_rapid_orient_engine()
    if engine is not None:
        sample = _downscaled(image, 1600)
        try:
            _, chars, mean_conf = _rapid_score(engine, sample, int(expected_angle))
            if chars >= 30 and mean_conf >= 0.85:
                return {"angle": int(expected_angle), "status": "checked"}
        except Exception:
            pass
        res = detect_rotation(sample, detailed=True, language=language)
        return res if isinstance(res, dict) else {"angle": int(res), "status": "checked"}
    res = detect_rotation(image, detailed=True, language=language)
    return res if isinstance(res, dict) else {"angle": int(res), "status": "checked"}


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
        available = set(settings.tesseract_languages())
        choices = [part for part in language.split("+") if part in available]
        if not choices:
            fallback = next(
                (part for part in ("deu", "eng") if part in available), None
            )
            choices = [fallback] if fallback is not None else []
        fallback_language = "+".join(choices)

        if rotate_match:
            angle = int(rotate_match.group(1))
            confidence = float(confidence_match.group(1)) if confidence_match else 1.0
            if angle == 0 and confidence >= 2.0:
                return 0, "checked"
            if angle in (90, 180, 270) and confidence >= 2.0:
                # Confirm OSD flips against upright 0° text recognition to prevent
                # noisy 180° hallucinations on spreads and multi-column layouts.
                if angle == 180 and fallback_language:
                    s0 = _score_rotation(sample, 0, temp_dir, fallback_language)
                    s180 = _score_rotation(sample, 180, temp_dir, fallback_language)
                    if max(s0, s180) >= 15.0:
                        return (180 if s180 > s0 * 1.15 else 0), "checked"
                return angle, "checked"
        if not fallback_language:
            return 0, "review"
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
