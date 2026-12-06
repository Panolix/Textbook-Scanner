"""Conservative, measurable curl correction without changing page content.

Text baselines provide evidence, not a guarantee. A candidate must preserve the
canvas, have a regular smooth mapping and pass independent readability checks.
"""

from __future__ import annotations

import csv
import re
import subprocess
import sys
import tempfile
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .. import settings

ANALYSIS_LONG_EDGE = 1600


@dataclass
class TextLine:
    x: np.ndarray
    y: np.ndarray
    polynomial: np.ndarray
    width: float
    middle_y: float
    curvature: float
    residual: float


def analysis_image(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    scale = min(1.0, ANALYSIS_LONG_EDGE / max(h, w))
    if scale == 1:
        return image
    return cv2.resize(
        image, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA
    )


def text_lines(image: np.ndarray) -> list[TextLine]:
    """Group small glyph-like components; reject large figures and short labels."""
    h, w = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    ink = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 41, 12
    )
    _, labels, stats, centres = cv2.connectedComponentsWithStats(ink, 8)
    widths = stats[:, cv2.CC_STAT_WIDTH]
    heights = stats[:, cv2.CC_STAT_HEIGHT]
    areas = stats[:, cv2.CC_STAT_AREA]
    density = areas / np.maximum(widths * heights, 1)
    keep = (
        (heights >= 4)
        & (heights <= max(16, h * 0.028))
        & (widths >= 1)
        & (widths <= heights * 2.5)
        & (areas >= 5)
        & (density >= 0.12)
        & (density <= 0.95)
    )
    keep[0] = False
    indices = np.flatnonzero(keep)
    if len(indices) < 150:
        return []
    glyph_ink = keep[labels].astype(np.uint8) * 255
    glyph_height = float(np.median(heights[indices]))
    joined = cv2.dilate(
        glyph_ink, np.ones((3, max(9, round(glyph_height * 2))), np.uint8)
    )
    _, line_labels, line_stats, _ = cv2.connectedComponentsWithStats(joined, 8)
    cx = np.clip(np.rint(centres[indices, 0]).astype(int), 0, w - 1)
    cy = np.clip(np.rint(centres[indices, 1]).astype(int), 0, h - 1)
    groups = line_labels[cy, cx]
    result = []
    for label in np.unique(groups):
        if label == 0:
            continue
        x0, y0, line_width, line_height, _ = line_stats[label]
        members = indices[groups == label]
        if (
            len(members) < 18
            or line_width < w * 0.28
            or line_height > glyph_height * 4
            or line_width / max(line_height, 1) < 8
        ):
            continue
        x = centres[members, 0]
        bottom = stats[members, cv2.CC_STAT_TOP] + stats[members, cv2.CC_STAT_HEIGHT]
        # Median character bottoms in bins suppress ascenders/descenders and
        # avoid letting a single letter dictate an entire line's bend.
        edges = np.linspace(x.min(), x.max() + 0.01, 14)
        points = [
            (
                float(np.median(x[(x >= a) & (x < b)])),
                float(np.median(bottom[(x >= a) & (x < b)])),
            )
            for a, b in zip(edges[:-1], edges[1:])
            if int(((x >= a) & (x < b)).sum()) >= 2
        ]
        if len(points) < 8:
            continue
        points = np.asarray(points)
        gx = points[:, 0] / max(w - 1, 1) * 2 - 1
        yy = points[:, 1]
        polynomial = np.polyfit(gx, yy, 2)
        for _ in range(2):
            errors = yy - np.polyval(polynomial, gx)
            good = np.abs(errors) <= max(1.5, float(np.median(np.abs(errors))) * 2.5)
            if int(good.sum()) < 7:
                break
            polynomial = np.polyfit(gx[good], yy[good], 2)
        residual = float(np.median(np.abs(yy - np.polyval(polynomial, gx))))
        if residual > max(1.5, glyph_height * 0.25):
            continue
        chord = np.interp(
            gx, [gx.min(), gx.max()], np.polyval(polynomial, [gx.min(), gx.max()])
        )
        curvature = float(np.max(np.abs(np.polyval(polynomial, gx) - chord)))
        result.append(
            TextLine(
                points[:, 0],
                yy,
                polynomial,
                float(line_width / w),
                float(np.median(yy) / h),
                curvature,
                residual,
            )
        )
    return result


def curl_score(lines: list[TextLine]) -> float:
    if not lines:
        return 0.0
    # The upper quartile remains sensitive to gutter/top curl without allowing
    # one decorative heading to overrule a full page of straight body text.
    values = sorted(line.curvature for line in lines)
    return float(np.median(values[max(0, len(values) * 3 // 4) :]))


def baseline_mesh(lines: list[TextLine], shape: tuple[int, int]) -> np.ndarray | None:
    """A low-dimensional smooth vertical field, fitted across multiple text lines."""
    h, w = shape
    if len(lines) < 12:
        return None
    yy = np.array([line.middle_y * 2 - 1 for line in lines])
    coefficients = np.array([line.polynomial[0] for line in lines])
    weights = np.array([line.width for line in lines])
    basis = np.column_stack([np.ones(len(yy)), yy, yy * yy])
    fit = np.zeros(3)
    for _ in range(4):
        weighted = basis * np.sqrt(weights[:, None])
        fit = np.linalg.lstsq(
            np.vstack([weighted, np.eye(3) * 0.15]),
            np.r_[coefficients * np.sqrt(weights), np.zeros(3)],
            rcond=None,
        )[0]
        error = coefficients - basis @ fit
        scale = max(1.0, float(np.median(np.abs(error))) * 1.5)
        weights = np.array([line.width for line in lines]) / np.maximum(
            1, np.abs(error) / (scale * 2)
        )
    gx = np.linspace(-1, 1, w)
    gy = np.linspace(-1, 1, h)
    vertical = fit[0] + fit[1] * gy + fit[2] * gy * gy
    dy = vertical[:, None] * (gx[None, :] ** 2 - 1)
    # Preserve all four frame edges, not a model's guessed inward crop.
    edge_depth = max(h * 0.06, float(np.abs(dy).max()) * 4.5, 12)
    protected = max(2, round(min(h, w) * 0.0125))
    distance = np.minimum(np.arange(h), np.arange(h)[::-1])
    edge = np.clip((distance - protected) / edge_depth, 0, 1)
    dy *= (edge * edge * (3 - 2 * edge))[:, None]
    side_distance = np.minimum(np.arange(w), np.arange(w)[::-1])
    side = np.clip((side_distance - protected) / max(8, w * 0.025), 0, 1)
    dy *= (side * side * (3 - 2 * side))[None, :]
    if not np.isfinite(dy).all() or float(np.abs(dy).max()) > h * 0.035:
        return None
    return np.stack([np.zeros_like(dy), dy], axis=-1).astype(np.float32)


def warp_with_mesh(
    image: np.ndarray, displacement: np.ndarray, strength: float = 1.0
) -> np.ndarray:
    h, w = image.shape[:2]
    dh, dw = displacement.shape[:2]
    field = cv2.resize(displacement, (w, h), interpolation=cv2.INTER_LINEAR)
    field[..., 0] *= (w - 1) / max(dw - 1, 1) * strength
    field[..., 1] *= (h - 1) / max(dh - 1, 1) * strength
    yy, xx = np.indices((h, w), dtype=np.float32)
    return cv2.remap(
        image,
        xx + field[..., 0],
        yy + field[..., 1],
        cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def mesh_is_safe(displacement: np.ndarray) -> bool:
    """Reject foldovers, excessive stretch and any movement of frame boundaries."""
    h, w = displacement.shape[:2]
    if h < 8 or w < 8 or not np.isfinite(displacement).all():
        return False
    dx, dy = displacement[..., 0], displacement[..., 1]
    if (
        max(float(np.abs(dx[:, [0, -1]]).max()), float(np.abs(dy[[0, -1], :]).max()))
        > 0.01
    ):
        return False
    if float(np.abs(dx).max()) > w * 0.035 or float(np.abs(dy).max()) > h * 0.035:
        return False
    dxy, dxx = np.gradient(dx)
    dyy, dyx = np.gradient(dy)
    determinant = (1 + dxx) * (1 + dyy) - dxy * dyx
    return bool(
        float(determinant.min()) >= 0.55
        and float(determinant.max()) <= 1.65
        and float(np.max(np.abs([dxx, dyy, dxy, dyx]))) <= 0.45
    )


@dataclass(frozen=True)
class Readability:
    confidence: float
    characters: int
    tokens: frozenset[str]
    backend: str = "tesseract"


_rapid_guard = threading.local()


def _rapid_readability(image: np.ndarray) -> Readability | None:
    """Use bundled offline OCR when an external Tesseract binary is unavailable."""
    directory = settings.RAPIDOCR_DIR
    if not all(
        (directory / name).is_file()
        for name in ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx")
    ):
        return None  # The guard must not initiate model downloads.
    try:
        import rapidocr

        key = getattr(_rapid_guard, "key", None)
        long_edge = max(image.shape[:2])
        if key is None or key[0] != directory or long_edge > key[1]:
            key = (directory, max(4096, long_edge))
            _rapid_guard.engine = rapidocr.RapidOCR(
                params={
                    "Global.model_root_dir": str(directory),
                    "Global.max_side_len": key[1],
                    "Global.use_cls": False,
                    "Global.log_level": "error",
                    "Det.ocr_version": rapidocr.OCRVersion("PP-OCRv6"),
                    "Det.model_type": rapidocr.ModelType("small"),
                    "Rec.ocr_version": rapidocr.OCRVersion("PP-OCRv6"),
                    "Rec.model_type": rapidocr.ModelType("small"),
                    "Rec.lang_type": rapidocr.LangRec("ch"),
                    "EngineConfig.onnxruntime.intra_op_num_threads": 1,
                    "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                }
            )
            _rapid_guard.key = key
        result = _rapid_guard.engine(image)
        texts = result.txts if result.txts is not None else []
        scores = result.scores if result.scores is not None else []
        weighted = 0.0
        characters = 0
        tokens = set()
        for text, score in zip(texts, scores):
            if float(score) < 0.6:
                continue
            words = [_token(word) for word in str(text).split()]
            size = sum(map(len, words))
            weighted += float(score) * 100 * size
            characters += size
            if float(score) >= 0.7:
                tokens.update(word for word in words if len(word) >= 3)
        if characters < 150 or len(tokens) < 20:
            return None
        return Readability(
            weighted / characters, characters, frozenset(tokens), "rapidocr"
        )
    except Exception:
        return None


def _token(text: str) -> str:
    return "".join(
        re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold())
    )


def _tesseract_readability(
    image: np.ndarray, language: str = "deu"
) -> Readability | None:
    """Measure readable text via external Tesseract without relying on configs/tsv."""
    tesseract = settings.find_tesseract()
    if tesseract is None:
        return None
    directory = settings.DATA_DIR / "tmp"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="dewarp-check-", dir=directory
    ) as temporary:
        source = Path(temporary) / "page.bmp"
        if not cv2.imwrite(str(source), image):
            return None
        env = settings.tesseract_env()
        env["OMP_THREAD_LIMIT"] = "1"
        try:
            result = subprocess.run(
                [
                    str(tesseract),
                    str(source),
                    "stdout",
                    "-l",
                    language,
                    "--psm",
                    "11",
                    "-c",
                    "tessedit_create_tsv=1",
                ],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                env=env,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW
                if sys.platform == "win32"
                else 0,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode:
            return None
    weighted = 0.0
    characters = 0
    tokens = set()
    for row in csv.reader(result.stdout.splitlines(), delimiter="\t"):
        if len(row) < 12 or row[0] != "5":
            continue
        try:
            confidence = float(row[10])
        except ValueError:
            continue
        word = _token(row[11])
        if not word or confidence < 60:
            continue
        characters += len(word)
        weighted += confidence * len(word)
        if confidence >= 70 and len(word) >= 3:
            tokens.add(word)
    if characters < 150 or len(tokens) < 20:
        return None
    return Readability(weighted / characters, characters, frozenset(tokens), "tesseract")


def readability_score(
    image: np.ndarray, language: str = "deu", *, backend: str | None = None
) -> Readability | None:
    """Independent word evidence. Failure is unavailable evidence, not approval."""
    if backend == "tesseract":
        return _tesseract_readability(image, language)
    if backend == "rapidocr":
        return _rapid_readability(image)
    tesseract = settings.find_tesseract()
    if tesseract is None:
        return _rapid_readability(image)
    langs = [part for part in language.split("+") if part] or ["deu"]
    if not all((settings.TESSDATA_DIR / f"{lang}.traineddata").is_file() for lang in langs):
        return _rapid_readability(image)
    return _tesseract_readability(image, language)


def readability_not_worse(
    before: Readability, after: Readability, min_retention: float = 0.95
) -> bool:
    retained = len(before.tokens & after.tokens) / max(len(before.tokens), 1)
    return bool(
        after.confidence >= before.confidence - 1.5
        and after.characters >= before.characters * min_retention
        and retained >= min_retention
    )


@dataclass
class SmartDewarpResult:
    image: np.ndarray
    status: str
    reason: str
    metrics: dict = field(default_factory=dict)


def smart_dewarp_page(
    image: np.ndarray,
    language: str = "deu",
    scorer: Callable[[np.ndarray, str], Readability | None] | None = None,
) -> SmartDewarpResult:
    """Try a smooth baseline warp; accept only regular, measurable, readable results."""
    sample = analysis_image(image)
    before_lines = text_lines(sample)
    before_score = curl_score(before_lines)
    metrics = {
        "analysis_long_edge": max(sample.shape[:2]),
        "lines_before": len(before_lines),
        "curl_before": round(before_score, 4),
    }
    if len(before_lines) < 12:
        return SmartDewarpResult(
            image, "skipped", "insufficient_text_baselines", metrics
        )
    if before_score < 1.2:
        return SmartDewarpResult(image, "flat", "no_meaningful_curl", metrics)
    curved = [line for line in before_lines if line.curvature >= 1.2]
    if len(curved) < 6 or np.ptp([line.middle_y for line in before_lines]) < 0.30:
        return SmartDewarpResult(image, "review", "curl_evidence_too_local", metrics)
    mesh = baseline_mesh(before_lines, sample.shape[:2])
    if mesh is None:
        return SmartDewarpResult(image, "review", "no_restrained_mesh", metrics)
    scorer = scorer or readability_score
    before_readability = None
    approved = []
    trials = []
    for strength in (1.0, 0.75, 0.5, 0.4):
        trial = {"strength": strength}
        scaled = mesh * strength
        if not mesh_is_safe(scaled):
            trial["rejected"] = "unsafe_geometry"
            trials.append(trial)
            continue
        candidate = warp_with_mesh(sample, mesh, strength)
        after_lines = text_lines(candidate)
        after_score = curl_score(after_lines)
        trial.update(curl_after=round(after_score, 4), lines_after=len(after_lines))
        if (
            len(after_lines) < len(before_lines) * 0.85
            or after_score > before_score * 0.80
            or before_score - after_score < 0.5
        ):
            trial["rejected"] = "no_stable_straightness_improvement"
            trials.append(trial)
            continue
        if before_readability is None:
            before_readability = scorer(sample, language)
        if before_readability is None:
            trial["rejected"] = "readability_guard_unavailable"
            trials.append(trial)
            break
        after_readability = (
            readability_score(candidate, language, backend=before_readability.backend)
            if scorer is readability_score
            else scorer(candidate, language)
        )
        if after_readability is None or not readability_not_worse(
            before_readability, after_readability
        ):
            trial["rejected"] = "readability_or_word_coverage_worse"
            trials.append(trial)
            continue
        trial.update(
            confidence_before=round(before_readability.confidence, 3),
            confidence_after=round(after_readability.confidence, 3),
            retained_tokens=round(
                len(before_readability.tokens & after_readability.tokens)
                / len(before_readability.tokens),
                4,
            ),
        )
        trials.append(trial)
        approved.append((after_score, strength))
    metrics["trials"] = trials
    if not approved:
        return SmartDewarpResult(image, "review", "no_candidate_passed_checks", metrics)
    native_trials = []
    native_before = None
    if image.shape != sample.shape:
        native_before = (
            readability_score(image, language, backend=before_readability.backend)
            if scorer is readability_score
            else scorer(image, language)
        )
        if native_before is None:
            metrics["native_trials"] = [
                {"rejected": "full_resolution_reference_unavailable"}
            ]
            return SmartDewarpResult(
                image, "review", "full_resolution_guard_rejected_candidates", metrics
            )
    for after_score, strength in sorted(approved):
        corrected = warp_with_mesh(image, mesh, strength)
        if native_before is not None:
            native_after = (
                readability_score(
                    corrected, language, backend=native_before.backend
                )
                if scorer is readability_score
                else scorer(corrected, language)
            )
            if native_after is None or not readability_not_worse(
                native_before, native_after, min_retention=0.98
            ):
                native_trials.append(
                    {"strength": strength, "rejected": "full_resolution_readability"}
                )
                continue
            native_trials.append(
                {
                    "strength": strength,
                    "confidence_before": round(native_before.confidence, 3),
                    "confidence_after": round(native_after.confidence, 3),
                    "retained_tokens": round(
                        len(native_before.tokens & native_after.tokens)
                        / len(native_before.tokens),
                        4,
                    ),
                    "backend": native_before.backend,
                }
            )
        metrics.update(
            strength=strength,
            curl_after=round(after_score, 4),
            curl_reduction=round(1 - after_score / before_score, 4),
            max_displacement_fraction=round(
                float(np.abs(mesh[..., 1]).max()) / sample.shape[0] * strength, 5
            ),
            native_trials=native_trials,
        )
        return SmartDewarpResult(
            corrected, "accepted", "straightness_improved_readability_retained", metrics
        )
    metrics["native_trials"] = native_trials
    return SmartDewarpResult(
        image, "review", "full_resolution_guard_rejected_candidates", metrics
    )
