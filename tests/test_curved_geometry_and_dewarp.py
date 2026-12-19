"""Curved page geometry, guarded large/neural dewarp and manual corner crops."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from textbook_scanner import db, settings
from textbook_scanner.main import app
from textbook_scanner.pipeline.calibration import page_reference
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.page_boundary import (
    BoundaryCurves,
    detect_single_boundary,
    detect_spread_boundaries,
    warp_boundary_image,
)
from textbook_scanner.pipeline.page_geometry import normalize_quad_fraction
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.pipeline.smart_dewarp import (
    Readability,
    _column_geometry,
    _derive_columns,
    _geometry_rejection,
    _geometry_report,
    _line_chord_stats,
    _relaxed_text_lines,
    analysis_image,
    curl_score,
    inclusive_text_lines,
    neural_dewarp_page,
    neural_mesh_is_safe,
    smart_dewarp_page,
    text_lines,
    warp_with_mesh,
)
from textbook_scanner.pipeline.spread import quad_aspect, warp_spread_page

PROFILE = Readability(
    95, 1500, frozenset(f"word{index}" for index in range(100)), "test"
)


def _count_color(image: np.ndarray, color: tuple[int, int, int], tol: int = 55) -> int:
    diff = np.abs(image.astype(np.int16) - np.array(color, np.int16)).sum(axis=2)
    return int((diff < tol).sum())


def curved_spread_scene() -> np.ndarray:
    h, w = 900, 1400
    scene = np.full((h, w, 3), (102, 130, 168), np.uint8)
    rng = np.random.default_rng(4)
    scene = np.clip(
        scene.astype(np.int16) + rng.integers(-5, 6, scene.shape), 0, 255
    ).astype(np.uint8)
    xs = np.arange(120, 1281)
    u = (xs - 120) / 1160.0
    top = 74 - 20 * np.sin(np.pi * u)
    bottom = 828 + 18 * np.sin(np.pi * u)
    top_pts = np.stack([xs, top], axis=1).astype(np.int32)
    bot_pts = np.stack([xs, bottom], axis=1).astype(np.int32)[::-1]
    cv2.fillPoly(
        scene,
        [np.concatenate([top_pts, bot_pts], axis=0)],
        (242, 240, 236),
    )
    cv2.rectangle(scene, (145, 105), (185, 145), (20, 20, 220), -1)
    cv2.rectangle(scene, (666, 440), (686, 470), (220, 40, 20), -1)
    cv2.rectangle(scene, (738, 300), (758, 330), (20, 190, 30), -1)
    cv2.rectangle(scene, (1215, 700), (1250, 730), (20, 200, 220), -1)
    for x in (698, 699, 700, 701, 702):
        y0 = int(74 - 20 * np.sin(np.pi * (x - 120) / 1160))
        y1 = int(828 + 18 * np.sin(np.pi * (x - 120) / 1160))
        cv2.line(scene, (x, y0 + 2), (x, y1 - 2), (178, 176, 174), 1)
    return scene


def flat_text_page(h: int = 1400, w: int = 1000) -> np.ndarray:
    image = np.full((h, w, 3), 245, np.uint8)
    for index, y in enumerate(range(100, h - 100, 28)):
        cv2.putText(
            image,
            f"A complete printed text line number {index:02d} for testing",
            (70, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (25, 25, 25),
            1,
            cv2.LINE_AA,
        )
    return image


def rotated_note_page(
    h: int = 1400,
    w: int = 1000,
    angles: tuple[float, float] = (4.5, -4.5),
    heading: bool = False,
) -> np.ndarray:
    """Flat page with two colored notes intentionally rotated by ``angles``."""
    page = np.full((h, w, 3), 245, np.uint8)
    if heading:
        cv2.putText(
            page,
            "Gewusst wie: Methode anwenden",
            (60, 78),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.85,
            (25, 25, 25),
            2,
            cv2.LINE_AA,
        )

    def note(angle: float, label: str) -> np.ndarray:
        patch = np.full((380, 400, 3), 245, np.uint8)
        cv2.rectangle(patch, (6, 6), (393, 373), (180, 225, 250), -1)
        cv2.rectangle(patch, (6, 6), (393, 373), (190, 150, 240), 3)
        for index in range(8):
            cv2.putText(
                patch,
                f"{label} printed note line {index:02d} content",
                (16, 45 + index * 42),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.52,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
        rotation = cv2.getRotationMatrix2D((200, 190), angle, 1.0)
        return cv2.warpAffine(
            patch,
            rotation,
            (400, 380),
            flags=cv2.INTER_LINEAR,
            borderValue=(245, 245, 245),
        )

    page[150:530, 60:460] = note(angles[0], "First")
    page[700:1080, 520:920] = note(angles[1], "Second")
    return page


def _neural_field(shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    h, w = shape[:2]
    x = np.linspace(-1, 1, w)
    y = np.linspace(-1, 1, h)
    xx, yy = np.meshgrid(x, y)
    edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)[:, None]
    dy = 18.0 * (xx**2 - 1.0) * (1.0 + 0.5 * yy) * edge
    dx = 8.0 * np.sin(np.pi * yy) * (1.0 - xx**2) * edge
    return dx.astype(np.float32), dy.astype(np.float32)


def warped_page_and_grid(
    page: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    h, w = page.shape[:2]
    fx, fy = _neural_field(page.shape)
    yy, xx = np.indices((h, w), dtype=np.float32)
    warped = cv2.remap(
        page, xx + fx, yy + fy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
    )
    rows, cols = 45, 31
    grid = np.zeros((rows, cols, 2), np.float32)
    for iy, yn in enumerate(np.linspace(-1.0, 1.0, rows)):
        for ix, xn in enumerate(np.linspace(-1.0, 1.0, cols)):
            px = (xn + 1.0) * 0.5 * (w - 1)
            py = (yn + 1.0) * 0.5 * (h - 1)
            gx, gy = px, py
            for _ in range(20):
                gxn = gx / (w - 1) * 2.0 - 1.0
                gyn = gy / (h - 1) * 2.0 - 1.0
                edge_y = np.clip(min(gy, h - 1 - gy) / 100.0, 0.0, 1.0)
                dxv = 8.0 * np.sin(np.pi * gyn) * (1.0 - gxn**2) * edge_y
                dyv = 18.0 * (gxn**2 - 1.0) * (1.0 + 0.5 * gyn) * edge_y
                gx = 0.5 * gx + 0.5 * (px - dxv)
                gy = 0.5 * gy + 0.5 * (py - dyv)
            grid[iy, ix, 0] = gx / (w - 1) * 2.0 - 1.0
            grid[iy, ix, 1] = gy / (h - 1) * 2.0 - 1.0
    return warped, grid


class CurvedBoundaryTests(unittest.TestCase):
    def test_normalize_quad_fraction_orders_and_validates(self):
        ordered = normalize_quad_fraction(
            [[0.8, 0.8], [0.2, 0.2], [0.8, 0.2], [0.2, 0.8]]
        )
        self.assertEqual(ordered, [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]])
        with self.assertRaises(ValueError):
            normalize_quad_fraction([[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.5, 0.5]])

    def test_curved_spread_reconstructs_pages_without_neighbour_strips(self):
        scene = curved_spread_scene()
        boundaries = detect_spread_boundaries(scene)
        self.assertIsNotNone(boundaries)
        left, right = boundaries
        # Curved outer and gutter edges are tracked within a few pixels.
        self.assertLess(np.abs(left.left[:, 0] - 120).max(), 8)
        self.assertLess(np.abs(right.right[:, 0] - 1280).max(), 8)
        self.assertLess(float(np.abs(left.right[:, 0] - right.left[:, 0]).max()), 1.0)
        self.assertLess(np.abs(left.right[:, 0].mean() - 700), 8)
        self.assertLess(np.abs(left.quad[0, 1] - 74).max(), 8)
        self.assertLess(np.abs(left.quad[1, 1] - 54).max(), 8)

        left_image = warp_boundary_image(scene, left, None)
        right_image = warp_boundary_image(scene, right, None)
        for image in (left_image, right_image):
            self.assertGreater(image.shape[1], 400)
        self.assertGreater(_count_color(left_image, (20, 20, 220)), 300)
        self.assertGreater(_count_color(left_image, (220, 40, 20)), 100)
        self.assertEqual(_count_color(left_image, (20, 190, 30)), 0)
        self.assertEqual(_count_color(left_image, (20, 200, 220)), 0)
        self.assertGreater(_count_color(right_image, (20, 190, 30)), 100)
        self.assertGreater(_count_color(right_image, (20, 200, 220)), 300)
        self.assertEqual(_count_color(right_image, (20, 20, 220)), 0)
        self.assertEqual(_count_color(right_image, (220, 40, 20)), 0)

    def test_curved_single_page_handles_portrait_landscape_and_square(self):
        for width, height in ((700, 980), (1000, 700), (800, 800)):
            with self.subTest(size=(width, height)):
                canvas = np.full((height + 280, width + 280, 3), 28, np.uint8)
                x0, y0 = 140, 140
                xs = np.arange(0, width)
                u = xs / (width - 1)
                top = 16 * np.sin(np.pi * u)
                bottom = height - 18 * np.sin(np.pi * u)
                top_pts = np.stack([x0 + xs, y0 + top], axis=1).astype(np.int32)
                bot_pts = np.stack([x0 + xs, y0 + bottom], axis=1).astype(np.int32)[
                    ::-1
                ]
                cv2.fillPoly(
                    canvas,
                    [np.concatenate([top_pts, bot_pts], axis=0)],
                    (242, 240, 236),
                )
                cv2.rectangle(
                    canvas, (x0 + 18, y0 + 30), (x0 + 58, y0 + 70), (20, 20, 220), -1
                )
                cv2.rectangle(
                    canvas,
                    (x0 + width - 58, y0 + height - 70),
                    (x0 + width - 18, y0 + height - 30),
                    (220, 40, 20),
                    -1,
                )
                boundary = detect_single_boundary(canvas)
                self.assertIsNotNone(boundary)
                rectified = warp_boundary_image(canvas, boundary, None)
                self.assertGreater(_count_color(rectified, (20, 20, 220)), 300)
                self.assertGreater(_count_color(rectified, (220, 40, 20)), 300)
                self.assertAlmostEqual(
                    rectified.shape[0] / rectified.shape[1],
                    quad_aspect(boundary.quad),
                    delta=0.01,
                )

    def test_boundary_curves_roundtrip_and_straight_homography_equivalence(self):
        quad = np.array([[180, 110], [980, 150], [940, 1050], [150, 990]], np.float32)
        boundary = BoundaryCurves.straight(quad)
        restored = BoundaryCurves.from_dict(boundary.to_dict())
        self.assertIsNotNone(restored)
        np.testing.assert_allclose(restored.quad, quad, atol=0.02)
        self.assertIsNone(BoundaryCurves.from_dict({"quad": [[0, 0]]}))
        image = np.zeros((1200, 1100, 3), np.uint8)
        rng = np.random.default_rng(2)
        image[:] = rng.integers(0, 255, (1, 1, 3), dtype=np.uint8)
        warped = warp_boundary_image(image, boundary, 1.4)
        expected = warp_spread_page(image, quad, 1.4)
        np.testing.assert_array_equal(warped, expected)


class StrongerDewarpTests(unittest.TestCase):
    def test_smart_dewarp_handles_cubic_top_middle_bottom_warp(self):
        h, w = 1400, 1000
        x = np.linspace(-1, 1, w)
        y = np.linspace(-1, 1, h)
        xx, yy = np.meshgrid(x, y)
        field = np.zeros((h, w, 2), np.float32)
        field[..., 1] = 16.0 * (xx**2 - 1.0) * (1.0 + 0.9 * yy - 0.6 * yy**3)
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)
        field[..., 1] *= edge[:, None]
        curved = warp_with_mesh(flat_text_page(h, w), field)
        before = curl_score(text_lines(curved))
        result = smart_dewarp_page(curved, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "accepted", result.metrics)
        after = curl_score(text_lines(result.image))
        self.assertLess(after, before * 0.5)
        self.assertLess(after, 1.2)

    def test_smart_dewarp_handles_large_warp_in_two_guarded_passes(self):
        h, w = 1400, 1000
        x = np.linspace(-1, 1, w)
        y = np.linspace(-1, 1, h)
        xx, yy = np.meshgrid(x, y)
        field = np.zeros((h, w, 2), np.float32)
        field[..., 1] = 90.0 * (xx**2 - 1.0) * (1.0 + 0.25 * yy)
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)
        field[..., 1] *= edge[:, None]
        self.assertGreater(float(np.abs(field[..., 1]).max()), h * 0.07)
        curved = warp_with_mesh(flat_text_page(h, w), field)
        before = curl_score(text_lines(curved))
        self.assertGreater(before, 8.0)
        result = smart_dewarp_page(curved, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "accepted", result.metrics)
        self.assertEqual(result.metrics.get("passes"), 2)
        after = curl_score(text_lines(result.image))
        # Full-baseline flattening spreads the residual differently from the
        # old chord-only objective; verify via both pixel bow and angle metrics.
        self.assertLess(after, 2.0)
        self.assertLess(after, before * 0.2)
        after_geom = _geometry_report(
            inclusive_text_lines(analysis_image(result.image)), w, h
        )
        self.assertLess(after_geom["dev_mean"], 0.25)
        # Font rasterization / detector differences across platforms give
        # ~0.57 deg here on Windows and ~0.93 deg on macOS for this synthetic
        # page; keep a cross-platform bound that still catches real misalignment.
        self.assertLess(after_geom["tilt_p90"], 1.05)

    def test_smart_dewarp_flattens_columns_without_tilting_baselines(self):
        # Localized spline mesh with full-baseline flattening: a multi-column
        # curled page is straightened per column, lowering both global and
        # worst-column baseline deviation and tilt without losing lines.
        h, w = 1400, 1000
        page = np.full((h, w, 3), 245, np.uint8)
        for index, y in enumerate(range(95, 1320, 28)):
            cv2.putText(
                page,
                f"Spine column wording paragraph line {index:02d}",
                (28, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.60,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
            cv2.putText(
                page,
                f"Outer flat wording paragraph line {index:02d}",
                (518, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.60,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
        x = np.linspace(-1, 1, w)
        y = np.linspace(-1, 1, h)
        xx, yy = np.meshgrid(x, y)
        field = np.zeros((h, w, 2), np.float32)
        field[..., 1] = 20.0 * (xx**2 - 1.0) * (1.0 + 0.25 * yy) + 12.0 * np.exp(
            -((xx + 0.50) ** 2) / 0.16
        ) * (xx**2 - 1.0) * (0.7 + 0.3 * yy)
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)
        field[..., 1] *= edge[:, None]
        curved = warp_with_mesh(page, field)

        sample = analysis_image(curved)
        lines_before = inclusive_text_lines(sample)
        before = _line_chord_stats(lines_before, sample.shape[1])
        before_geom = _geometry_report(lines_before, sample.shape[1], sample.shape[0])
        before_curl = curl_score(lines_before)
        self.assertGreater(before_curl, 2.0)
        self.assertGreaterEqual(len(lines_before), 40)

        result = smart_dewarp_page(curved, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "accepted", result.metrics)
        after_sample = analysis_image(result.image)
        lines_after = inclusive_text_lines(after_sample)
        after = _line_chord_stats(lines_after, after_sample.shape[1])
        after_geom = _geometry_report(
            lines_after, after_sample.shape[1], after_sample.shape[0]
        )
        after_curl = curl_score(lines_after)
        # Flattening collapses full-baseline deviation and tilt; pixel bow is
        # kept in check without demanding the old chord-only reduction ratio.
        self.assertLess(after_geom["dev_mean"], before_geom["dev_mean"] * 0.35)
        self.assertLess(
            after_geom["worst_col_dev"], before_geom["worst_col_dev"] * 0.45
        )
        self.assertLess(after_curl, before_curl + 0.35)
        self.assertGreaterEqual(len(lines_after), len(lines_before) * 0.9)
        self.assertLessEqual(after["tilt_p90"], before["tilt_p90"] * 0.5 + 0.5)
        self.assertLessEqual(after["tilt_med"], before["tilt_med"] + 0.55)
        self.assertIn("tilt_before_p90", result.metrics)
        self.assertIn("tilt_after_p90", result.metrics)
        self.assertIn("dev_before_mean", result.metrics)
        self.assertIn("dev_after_mean", result.metrics)

    def test_relaxed_detector_handles_narrow_three_column_page(self):
        # Narrow three-column text defeats the default full-width line detector
        # on its own; inclusive_text_lines combines strict and relaxed lines so
        # every column is measured and flattened. A flat page is recognized as
        # flat (not resampled) instead of being mistaken for a blank page.
        h, w = 1400, 1000
        page = np.full((h, w, 3), 245, np.uint8)
        for label, x in (("First", 26), ("Second", 352), ("Third", 678)):
            for index, y in enumerate(range(95, 1320, 28)):
                cv2.putText(
                    page,
                    f"{label} column wording line {index:02d}",
                    (x, y),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.44,
                    (25, 25, 25),
                    1,
                    cv2.LINE_AA,
                )
        self.assertEqual(len(text_lines(page)), 0)
        self.assertGreaterEqual(len(_relaxed_text_lines(page)), 12)
        self.assertGreaterEqual(len(inclusive_text_lines(page)), 12)

        x = np.linspace(-1, 1, w)
        y = np.linspace(-1, 1, h)
        xx, yy = np.meshgrid(x, y)
        field = np.zeros((h, w, 2), np.float32)
        field[..., 1] = 8.0 * (xx**2 - 1.0) * (1.0 + 0.25 * yy)
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)
        field[..., 1] *= edge[:, None]
        curved = warp_with_mesh(page, field)
        sample = analysis_image(curved)
        self.assertEqual(len(text_lines(sample)), 0)
        before_lines = inclusive_text_lines(sample)
        before_geom = _geometry_report(before_lines, w, h)
        before_tilt = _line_chord_stats(before_lines, w)

        result = smart_dewarp_page(curved, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "accepted", result.metrics)
        self.assertGreaterEqual(result.metrics["lines_before"], 12)
        after_sample = analysis_image(result.image)
        after_lines = inclusive_text_lines(after_sample)
        after_geom = _geometry_report(after_lines, w, h)
        after_tilt = _line_chord_stats(after_lines, w)
        self.assertGreaterEqual(len(after_lines), len(before_lines) * 0.9)
        self.assertLess(after_geom["dev_mean"], before_geom["dev_mean"] * 0.7)
        self.assertLess(after_geom["worst_col_dev"], before_geom["worst_col_dev"] * 0.8)
        self.assertLessEqual(
            after_tilt["tilt_p90"], before_tilt["tilt_p90"] * 0.75 + 0.2
        )

        flat = smart_dewarp_page(page, scorer=lambda *_: PROFILE)
        self.assertEqual(flat.status, "flat")
        self.assertEqual(flat.reason, "no_meaningful_curl")
        self.assertIs(flat.image, page)
        self.assertGreaterEqual(flat.metrics["lines_before"], 12)

    def test_narrow_middle_column_is_detected_fitted_and_guarded(self):
        # Regression guard for the three-column textbook case where the middle
        # column is too narrow for the strict detector: the strict detector sees
        # only outer columns, while inclusive_text_lines sees all three. The
        # middle column must be present before/after and every column must
        # improve or stay intact after flattening.
        h, w = 1400, 1000
        page = np.full((h, w, 3), 245, np.uint8)
        for index, y0 in enumerate(range(95, 1320, 28)):
            cv2.putText(
                page,
                f"Outer left column paragraph wording line {index:02d}",
                (14, y0),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.46,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
            cv2.putText(
                page,
                f"Middle column wording {index:02d}",
                (360, y0),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.46,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
            cv2.putText(
                page,
                f"Outer right column paragraph wording line {index:02d}",
                (610, y0),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.46,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
        x = np.linspace(-1, 1, w)
        y = np.linspace(-1, 1, h)
        xx, yy = np.meshgrid(x, y)
        field = np.zeros((h, w, 2), np.float32)
        field[..., 1] = 10.0 * (xx**2 - 1.0) * (1.0 + 0.25 * yy)
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)
        field[..., 1] *= edge[:, None]
        curved = warp_with_mesh(page, field)
        sample = analysis_image(curved)
        strict_lines = text_lines(sample)
        inclusive_lines = inclusive_text_lines(sample)
        self.assertLess(len(strict_lines), len(inclusive_lines) * 0.7)
        strict_geom = _geometry_report(strict_lines, w, h)
        before_geom = _geometry_report(inclusive_lines, w, h)
        self.assertEqual(len(strict_geom["columns"]), 2)
        self.assertEqual(len(before_geom["columns"]), 3)
        result = smart_dewarp_page(curved, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "accepted", result.metrics)
        after_sample = analysis_image(result.image)
        after_lines = inclusive_text_lines(after_sample)
        after_geom = _geometry_report(after_lines, w, h)
        self.assertEqual(len(after_geom["columns"]), 3)
        self.assertLess(after_geom["worst_col_dev"], before_geom["worst_col_dev"] * 0.8)
        for before_col, after_col in zip(
            before_geom["col_stats"], after_geom["col_stats"]
        ):
            self.assertGreaterEqual(after_col["n"], max(2, int(before_col["n"] * 0.55)))
            self.assertLessEqual(after_col["dev_p90"], before_col["dev_p90"] + 0.05)
            self.assertLessEqual(after_col["abs_med"], before_col["abs_med"] + 0.05)

    def test_smart_dewarp_supports_sparse_letter_page_with_loo_validation(self):
        from textbook_scanner.pipeline import smart_dewarp as sd

        h, w = 1400, 1000
        page = np.full((h, w, 3), 245, np.uint8)
        for index, y in enumerate(range(260, 1000, 105)):
            cv2.putText(
                page,
                f"Dear reader this is sparse letter line {index}",
                (120, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.85,
                (25, 25, 25),
                2,
                cv2.LINE_AA,
            )
        flat_lines = inclusive_text_lines(page)
        self.assertGreaterEqual(len(flat_lines), sd.SPARSE_MIN_LINES)
        self.assertLess(len(flat_lines), 12)

        x = np.linspace(-1, 1, w)
        y = np.linspace(-1, 1, h)
        xx, yy = np.meshgrid(x, y)
        field = np.zeros((h, w, 2), np.float32)
        field[..., 1] = 14.0 * (xx**2 - 1.0) * (1.0 + 0.2 * yy)
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)
        field[..., 1] *= edge[:, None]
        curved = warp_with_mesh(page, field)
        sample = analysis_image(curved)
        lines = inclusive_text_lines(sample)
        self.assertGreaterEqual(len(lines), sd.SPARSE_MIN_LINES)
        self.assertLess(len(lines), 12)
        before = _geometry_report(lines, w, h)

        result = smart_dewarp_page(curved, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "accepted", result.metrics)
        self.assertLess(result.metrics["lines_before"], 12)
        self.assertIn("sparse_loo_median_ratio", result.metrics)
        after_sample = analysis_image(result.image)
        after = _geometry_report(inclusive_text_lines(after_sample), w, h)
        self.assertLess(after["dev_mean"], before["dev_mean"] * 0.6)
        self.assertLess(after["tilt_p90"], before["tilt_p90"] * 0.7 + 0.1)

        flat = smart_dewarp_page(page, scorer=lambda *_: PROFILE)
        self.assertIn(flat.status, ("flat", "skipped"))
        self.assertIs(flat.image, page)

    def test_smart_dewarp_preserves_intentionally_rotated_sticky_notes(self):
        from textbook_scanner.pipeline.smart_dewarp import (
            _intentionally_rotated_layout,
        )

        page = rotated_note_page()
        report = _geometry_report(
            inclusive_text_lines(page), page.shape[1], page.shape[0]
        )
        # The two notes produce opposing, multi-line orientation clusters.
        angles = sorted(row["ang"] for row in report["rows"])
        self.assertGreaterEqual(len(angles), 8)
        self.assertLess(min(angles), -3.0)
        self.assertGreater(max(angles), 3.0)
        self.assertTrue(_intentionally_rotated_layout(report))

        result = smart_dewarp_page(page, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "flat", result.metrics)
        self.assertEqual(result.reason, "intentional_rotated_layout")
        self.assertIs(result.image, page)

        # When straight-edge evidence is supplied, opposing orientations need
        # straight-chain corroboration so a smooth bowl curl is not mislabeled.
        from textbook_scanner.pipeline.layout_guard import detect_straight_chains

        chains = detect_straight_chains(page)
        self.assertGreaterEqual(len(chains), 2)
        self.assertFalse(_intentionally_rotated_layout(report, []))
        self.assertFalse(_intentionally_rotated_layout(report, chains[:1]))
        self.assertTrue(_intentionally_rotated_layout(report, chains))

        # The neural fallback must also refuse to reinterpret designed block
        # rotations as page curl.
        neural = neural_dewarp_page(page, "deu", scorer=lambda *_: PROFILE, force=True)
        self.assertEqual(neural.status, "flat")
        self.assertEqual(neural.reason, "intentional_rotated_layout")
        self.assertIs(neural.image, page)

    def test_smart_dewarp_preserves_same_direction_and_single_tilted_boxes(self):
        # Designed workbook layouts can tilt all notes the same way, or tilt
        # only one callout. Flattening every baseline would rotate/warp the
        # rigid boxes; the boxed rotated-text guard must leave them untouched.
        for angles in ((4.0, 4.0), (4.0, 0.0)):
            with self.subTest(angles=angles):
                page = rotated_note_page(angles=angles, heading=True)
                result = smart_dewarp_page(page, scorer=lambda *_: PROFILE)
                self.assertEqual(result.status, "flat", result.metrics)
                self.assertEqual(result.reason, "intentional_rotated_layout")
                self.assertIs(result.image, page)
        page = rotated_note_page(angles=(4.0, 4.0), heading=True)
        neural = neural_dewarp_page(page, "deu", scorer=lambda *_: PROFILE, force=True)
        self.assertEqual(neural.status, "flat")
        self.assertEqual(neural.reason, "intentional_rotated_layout")
        self.assertIs(neural.image, page)

    def test_strong_bowl_curl_is_not_mistaken_for_rotated_layout(self):
        # A pronounced bowl curl makes left/right columns lean in opposite
        # directions. That smooth curl field must be flattened, not rejected as
        # an intentionally rotated sticky-note layout.
        from textbook_scanner.pipeline.smart_dewarp import _intentionally_rotated_layout

        h, w = 1400, 1000
        page = np.full((h, w, 3), 245, np.uint8)
        for index, y in enumerate(range(90, 1320, 34)):
            cv2.putText(
                page,
                f"Left column wording line {index:02d} content",
                (38, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.54,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
            cv2.putText(
                page,
                f"Right column wording line {index:02d} content",
                (540, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.54,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
        x = np.linspace(-1, 1, w)
        y = np.linspace(-1, 1, h)
        xx, yy = np.meshgrid(x, y)
        field = np.zeros((h, w, 2), np.float32)
        field[..., 1] = 30.0 * (xx**2 - 1.0) * (1.0 + 0.25 * yy)
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)
        field[..., 1] *= edge[:, None]
        curved = warp_with_mesh(page, field)
        sample = analysis_image(curved)
        lines = inclusive_text_lines(sample)
        report = _geometry_report(lines, sample.shape[1], sample.shape[0])
        angles = sorted(row["ang"] for row in report["rows"])
        # The angle distribution really has opposing +/-2 degree sides.
        self.assertLess(float(np.median(angles[: len(angles) // 2])), -2.0)
        self.assertGreater(float(np.median(angles[len(angles) // 2 :])), 2.0)
        self.assertFalse(_intentionally_rotated_layout(report))
        result = smart_dewarp_page(curved, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "accepted", result.metrics)
        self.assertLess(
            result.metrics["dev_after_mean"], result.metrics["dev_before_mean"] * 0.6
        )

    def test_straight_graphic_edges_are_protected_from_mesh_bow(self):
        from textbook_scanner.pipeline.layout_guard import (
            chain_after_distortion,
            detect_straight_chains,
            graphic_integrity_violation,
        )

        # A perfectly straight printed rule is detected as a straight chain.
        image = np.full((700, 1000, 3), 245, np.uint8)
        cv2.line(image, (120, 260), (880, 260), (60, 60, 60), 3)
        chains = detect_straight_chains(image)
        self.assertTrue(chains)
        self.assertTrue(any(abs(c["angle"]) < 1.0 for c in chains))
        # Linear tilt/translation keeps it straight; a quadratic bow violates.
        yy, xx = np.indices(image.shape[:2], dtype=np.float32)
        linear = np.zeros((700, 1000, 2), np.float32)
        linear[..., 1] = 0.05 * xx
        self.assertIsNone(graphic_integrity_violation(chains, linear, 1.0))
        bowed = np.zeros((700, 1000, 2), np.float32)
        bowed[..., 1] = 0.00025 * (xx - 500.0) ** 2
        violation = graphic_integrity_violation(chains, bowed, 1.0)
        self.assertIsNotNone(violation)
        rms_after, _ = chain_after_distortion(chains[0], bowed, 1.0)
        self.assertGreater(rms_after, violation["rms_after"] - 0.01)

    def test_geometry_guard_rejects_candidate_that_worsens_one_column(self):
        def report(cols):
            rows = []
            for x_mid, n, ang, dev in cols:
                for i in range(n):
                    rows.append(
                        {
                            "x_mid": x_mid,
                            "w": 0.2,
                            "ang": ang,
                            "dev": dev,
                            "curv": 1.0,
                            "curv_deg": 0.1,
                            "mean_y": 0.1 + 0.01 * i,
                        }
                    )
            columns = _derive_columns(rows)
            col_stats = _column_geometry(rows, columns)
            angs = np.asarray([r["ang"] for r in rows])
            devs = np.asarray([r["dev"] for r in rows])
            curvs = np.asarray([r["curv"] for r in rows])
            return {
                "n": len(rows),
                "rows": rows,
                "columns": columns,
                "col_stats": col_stats,
                "dev_mean": float(np.mean(devs)),
                "dev_p90": float(np.percentile(devs, 90)),
                "curv_p90": float(np.percentile(curvs, 90)),
                "curv_deg_p90": 0.1,
                "tilt_p90": float(np.percentile(np.abs(angs), 90)),
                "signed_med": float(np.median(angs)),
            }

        before = report(
            [(0.1, 10, 1.0, 0.5), (0.5, 10, 1.0, 0.5), (0.85, 10, 1.0, 0.5)]
        )
        good = report([(0.1, 10, 0.0, 0.1), (0.5, 10, 0.0, 0.1), (0.85, 10, 0.0, 0.1)])
        self.assertIsNone(_geometry_rejection(before, good))
        aligned_worse = report(
            [(0.1, 10, 0.0, 0.1), (0.5, 10, 1.33, 0.1), (0.85, 10, 0.0, 0.1)]
        )
        self.assertEqual(
            _geometry_rejection(before, aligned_worse), "column_alignment_worse"
        )
        lines_lost = report(
            [(0.1, 14, 0.0, 0.1), (0.5, 4, 0.0, 0.1), (0.85, 12, 0.0, 0.1)]
        )
        self.assertEqual(_geometry_rejection(before, lines_lost), "column_lines_lost")

    def test_neural_dewarp_accepts_improving_grid_and_keeps_guards(self):
        page = flat_text_page()
        warped, grid = warped_page_and_grid(page)
        before = curl_score(text_lines(warped))
        self.assertGreater(before, 2.5)
        result = neural_dewarp_page(warped, "deu", scorer=lambda *_: PROFILE, grid=grid)
        self.assertEqual(result.status, "accepted", result.metrics)
        self.assertEqual(
            result.reason, "neural_straightness_improved_readability_retained"
        )
        after = curl_score(text_lines(analysis_image(result.image)))
        self.assertLess(after, before * 0.5)
        # Guard unavailable or worse readability keeps the original image.
        unavailable = neural_dewarp_page(
            warped, "deu", scorer=lambda *_: None, grid=grid
        )
        self.assertEqual(unavailable.status, "review")
        self.assertIs(unavailable.image, warped)
        calls = 0

        def worse(candidate, *_):
            nonlocal calls
            calls += 1
            return (
                PROFILE
                if calls == 1
                else Readability(99, 1500, frozenset(["other"]), "test")
            )

        rejected = neural_dewarp_page(warped, "deu", scorer=worse, grid=grid)
        self.assertEqual(rejected.status, "review")
        self.assertIs(rejected.image, warped)

    def test_neural_dewarp_rejects_rotation_that_tilts_level_text(self):
        # Forced neural candidates that rotate an already-level text block must
        # be rejected by the line-alignment guard at every strength, while an
        # identity grid on the same page is still accepted.
        page = flat_text_page()
        rows, cols = 45, 31

        def rotation_grid(degrees: float) -> np.ndarray:
            grid = np.zeros((rows, cols, 2), np.float32)
            angle = np.radians(degrees)
            cos_a, sin_a = np.cos(angle), np.sin(angle)
            for iy, yn in enumerate(np.linspace(-1.0, 1.0, rows)):
                for ix, xn in enumerate(np.linspace(-1.0, 1.0, cols)):
                    grid[iy, ix, 0] = np.clip(cos_a * xn - sin_a * yn, -1.0, 1.0)
                    grid[iy, ix, 1] = np.clip(sin_a * xn + cos_a * yn, -1.0, 1.0)
            return grid

        result = neural_dewarp_page(
            page,
            "deu",
            scorer=lambda *_: PROFILE,
            grid=rotation_grid(2.0),
            force=True,
        )
        self.assertEqual(result.status, "review")
        self.assertEqual(result.reason, "no_candidate_passed_checks")
        self.assertIs(result.image, page)
        trials = result.metrics["trials"]
        self.assertEqual(len(trials), 4)
        self.assertTrue(
            all(trial.get("rejected") == "line_alignment_worse" for trial in trials),
            trials,
        )
        self.assertTrue(
            all(
                trial["tilt_after_p90"] > result.metrics["tilt_before_p90"] + 0.35
                for trial in trials
            )
        )
        accepted = neural_dewarp_page(
            page,
            "deu",
            scorer=lambda *_: PROFILE,
            grid=rotation_grid(0.0),
            force=True,
        )
        self.assertEqual(accepted.status, "accepted", accepted.metrics)

    def test_neural_dewarp_native_resolution_guard_and_geometry_checks(self):
        page = flat_text_page()
        warped, grid = warped_page_and_grid(page)
        native = cv2.resize(warped, (2000, 2800), interpolation=cv2.INTER_CUBIC)
        native_calls = 0

        def score(candidate, *_):
            nonlocal native_calls
            if max(candidate.shape[:2]) <= 1600:
                return PROFILE
            native_calls += 1
            return (
                PROFILE
                if native_calls == 1
                else Readability(
                    99,
                    1500,
                    frozenset(f"word{index}" for index in range(70)),
                    "test",
                )
            )

        result = neural_dewarp_page(native, "deu", scorer=score, grid=grid)
        self.assertEqual(result.status, "review")
        self.assertEqual(result.reason, "full_resolution_guard_rejected_candidates")
        self.assertIs(result.image, native)
        self.assertGreaterEqual(native_calls, 2)

        # Fold-over / moving frame edges / excessive stretch are rejected.
        dx = np.zeros((100, 100), np.float32)
        dy = np.zeros((100, 100), np.float32)
        dy[49, 20:80] = 3
        dy[50, 20:80] = -3
        self.assertFalse(neural_mesh_is_safe(dx, dy))
        dx2 = np.zeros((100, 100), np.float32)
        dx2[:, -1] = 2.0
        self.assertFalse(neural_mesh_is_safe(dx2, np.zeros_like(dx2)))
        self.assertTrue(neural_mesh_is_safe(dx, np.zeros_like(dx)))


class DewarpPipelineWiringTests(unittest.TestCase):
    def test_neural_fallback_and_per_page_curl_override_wiring(self):
        from textbook_scanner.pipeline.smart_dewarp import SmartDewarpResult

        with tempfile.TemporaryDirectory(prefix="scanner-neural-wire-") as temp:
            root = Path(temp)
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                db.init_db()
                camera = root / "camera"
                camera.mkdir()
                scene = np.full((900, 700, 3), (110, 140, 175), np.uint8)
                cv2.rectangle(scene, (90, 60), (610, 840), (242, 240, 236), -1)
                Image.fromarray(cv2.cvtColor(scene, cv2.COLOR_BGR2RGB)).save(
                    camera / "page.jpg"
                )
                pid = db.create_project("Neural wiring", "", str(camera))
                db.update_project(
                    pid,
                    auto_rotate=0,
                    auto_wb=0,
                    smart_crop=1,
                    smart_dewarp=1,
                    dewarp=0,
                    level_lighting=0,
                    glare_reduction=0,
                )
                ctx = _QuietContext()
                import_images(pid, ctx)

                with (
                    patch(
                        "textbook_scanner.pipeline.preprocess.smart_dewarp_page",
                        return_value=SmartDewarpResult(
                            np.zeros((1, 1, 3), np.uint8),
                            "review",
                            "no_candidate_passed_checks",
                            {"curl_before": 3.2, "lines_before": 9},
                        ),
                    ),
                    patch(
                        "textbook_scanner.pipeline.preprocess.neural_dewarp_page",
                        side_effect=lambda image, *a, **kw: SmartDewarpResult(
                            image.copy(),
                            "accepted",
                            "neural_straightness_improved_readability_retained",
                            {"curl_before": 3.2, "curl_after": 2.9},
                        ),
                    ) as neural,
                ):
                    preprocess_project(pid, ctx)
                page = db.list_pages(pid)[0]
                self.assertEqual(neural.call_count, 1)
                self.assertIn("neural_dewarped", page["flags"])
                self.assertNotIn("dewarp_review", page["flags"])
                report_path = Path(page["work_path"]).with_suffix(".dewarp.json")
                report = __import__("json").loads(report_path.read_text("utf-8"))
                self.assertEqual(report["status"], "accepted")
                self.assertIn("neural_straightness_improved", report["reason"])
                before = Path(page["work_path"]).with_name(
                    Path(page["work_path"]).stem + "_before_dewarp.jpg"
                )
                self.assertTrue(before.is_file())

                # Turning curl correction off for the page skips both engines.
                with TestClient(app) as client:
                    response = client.post(
                        f"/api/projects/{pid}/pages/1", json={"curl": "off"}
                    )
                self.assertEqual(response.status_code, 200)
                with (
                    patch(
                        "textbook_scanner.pipeline.preprocess.smart_dewarp_page"
                    ) as smart,
                    patch(
                        "textbook_scanner.pipeline.preprocess.neural_dewarp_page"
                    ) as neural,
                ):
                    preprocess_project(pid, ctx)
                    smart.assert_not_called()
                    neural.assert_not_called()
                page = db.list_pages(pid)[0]
                self.assertNotIn("neural_dewarped", page["flags"])
                new_before = Path(page["work_path"]).with_name(
                    Path(page["work_path"]).stem + "_before_dewarp.jpg"
                )
                self.assertFalse(new_before.is_file())

                # Explicit per-page neural override forces the neural candidate
                # even when the line-based pass reports a flat page.
                with TestClient(app) as client:
                    response = client.post(
                        f"/api/projects/{pid}/pages/1", json={"curl": "neural"}
                    )
                self.assertEqual(response.status_code, 200)
                with (
                    patch(
                        "textbook_scanner.pipeline.preprocess.smart_dewarp_page",
                        return_value=SmartDewarpResult(
                            np.zeros((1, 1, 3), np.uint8),
                            "flat",
                            "no_meaningful_curl",
                            {"curl_before": 0.4, "lines_before": 30},
                        ),
                    ),
                    patch(
                        "textbook_scanner.pipeline.preprocess.neural_dewarp_page",
                        side_effect=lambda image, *a, **kw: SmartDewarpResult(
                            image.copy(),
                            "accepted",
                            "neural_geometry_regular_readability_retained",
                            {"curl_before": 0.4, "curl_after": 0.4},
                        ),
                    ) as neural,
                ):
                    preprocess_project(pid, ctx)
                page = db.list_pages(pid)[0]
                self.assertEqual(neural.call_count, 1)
                self.assertIn("neural_dewarped", page["flags"])


class ManualQuadOverrideTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-manual-quad-")
        )
        self.root = Path(self.temp)
        self.enterContext(
            patch.multiple(
                settings,
                APP_ROOT=self.root,
                DATA_DIR=self.root / "data",
                PROJECTS_DIR=self.root / "projects",
                DB_PATH=self.root / "data/app.db",
                LOG_DIR=self.root / "data/logs",
            )
        )
        db.init_db()
        self.camera = self.root / "camera"
        self.camera.mkdir()
        self.photo = np.full((800, 1200, 3), (102, 130, 168), np.uint8)
        cv2.rectangle(self.photo, (80, 60), (560, 740), (242, 240, 236), -1)
        cv2.rectangle(self.photo, (640, 60), (1120, 740), (242, 240, 236), -1)
        cv2.rectangle(self.photo, (110, 100), (170, 160), (20, 20, 220), -1)
        cv2.rectangle(self.photo, (1000, 620), (1060, 680), (220, 40, 20), -1)
        Image.fromarray(cv2.cvtColor(self.photo, cv2.COLOR_BGR2RGB)).save(
            self.camera / "spread.png"
        )
        self.pid = db.create_project(
            "Manual quad", "", str(self.camera), page_size="custom"
        )
        db.update_project(
            self.pid,
            page_width_mm=200,
            page_height_mm=280,
            split_spreads=0,
            auto_rotate=0,
            auto_wb=0,
            smart_crop=0,
            smart_dewarp=0,
            dewarp=0,
            level_lighting=0,
            glare_reduction=0,
            dpi=150,
        )
        self.ctx = _QuietContext()
        import_images(self.pid, self.ctx)
        self.client = self.enterContext(TestClient(app))

    def edit(self, payload: dict):
        return self.client.post(f"/api/projects/{self.pid}/pages/1", json=payload)

    def test_manual_corners_rebuild_from_camera_and_clear_old_trim(self):
        left_quad = [
            [80 / 1200, 60 / 800],
            [560 / 1200, 60 / 800],
            [560 / 1200, 740 / 800],
            [80 / 1200, 740 / 800],
        ]
        right_quad = [
            [640 / 1200, 60 / 800],
            [1120 / 1200, 60 / 800],
            [1120 / 1200, 740 / 800],
            [640 / 1200, 740 / 800],
        ]
        self.assertEqual(self.edit({"crop": [0.1, 0.1, 0.9, 0.9]}).status_code, 200)
        response = self.edit({"quad": left_quad})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["crop"], [0, 0, 1, 1])
        self.assertEqual(len(data["quad"]), 4)
        self.assertEqual(len(data["quad_auto"]), 4)
        preprocess_project(self.pid, self.ctx)
        page = db.list_pages(self.pid)[0]
        self.assertIn("manual_quad", page["flags"])
        self.assertNotIn("manual_crop", page["flags"])
        with Image.open(page["work_path"]) as result:
            pixels = np.asarray(result)[:, :, ::-1]
            height_ratio = result.height / result.width
        self.assertGreater(_count_color(pixels, (20, 20, 220)), 400)
        self.assertEqual(_count_color(pixels, (220, 40, 20)), 0)
        self.assertAlmostEqual(height_ratio, 280 / 200, delta=0.02)

        response = self.edit({"quad": right_quad})
        self.assertEqual(response.status_code, 200, response.text)
        preprocess_project(self.pid, self.ctx)
        page = db.list_pages(self.pid)[0]
        with Image.open(page["work_path"]) as result:
            pixels = np.asarray(result)[:, :, ::-1]
        self.assertGreater(_count_color(pixels, (220, 40, 20)), 400)
        self.assertEqual(_count_color(pixels, (20, 20, 220)), 0)
        np.testing.assert_allclose(response.json()["quad"], right_quad, atol=2e-6)

        # Reset removes the manual corners and returns to the full camera frame.
        response = self.edit({"quad": None})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["quad"])
        preprocess_project(self.pid, self.ctx)
        page = db.list_pages(self.pid)[0]
        self.assertNotIn("manual_quad", page["flags"])

    def test_invalid_corners_and_legacy_imports_are_rejected_cleanly(self):
        for bad in (
            [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
            [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.5, 0.5]],
            [[0.4, 0.4], [0.45, 0.4], [0.45, 0.41], [0.4, 0.41]],
            [[-0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
        ):
            response = self.edit({"quad": bad})
            self.assertEqual(response.status_code, 400, bad)
        page = db.list_pages(self.pid)[0]
        db.update_page(page["id"], original_path="")
        response = self.edit(
            {
                "quad": [
                    [0.1, 0.1],
                    [0.5, 0.1],
                    [0.5, 0.9],
                    [0.1, 0.9],
                ]
            }
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Re-import", response.json()["detail"])

    def test_review_ui_exposes_corner_recrop_and_neural_override(self):
        view = self.client.get(f"/projects/{self.pid}").text
        self.assertIn("Re-crop page from camera photo", view)
        self.assertIn("quad-details", view)
        self.assertIn("Deep neural unwarp for this page", view)
        self.assertIn('value="neural"', view)

    def test_reference_mapping_accepts_explicit_override_geometry(self):
        reference = np.full((800, 1200, 3), 235, np.uint8)
        quad = np.array([[120, 80], [540, 82], [536, 730], [118, 728]], np.float32)
        geometry = {
            "frame_size": [1200, 800],
            "rotation": 0,
            "quad": quad.tolist(),
            "aspect": 1.4,
        }
        mapped = page_reference(
            reference,
            self.root / "unused.jpg",
            False,
            geometry_override=geometry,
        )
        expected = warp_spread_page(reference, quad, 1.4)
        np.testing.assert_array_equal(mapped, expected)


class _QuietContext:
    cache = False

    def log(self, message):
        pass

    def progress(self, percent, message=None):
        pass


if __name__ == "__main__":
    unittest.main()
