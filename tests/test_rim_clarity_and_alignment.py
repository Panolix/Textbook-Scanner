"""Tests for outer-rim text clarity, span-based chord tilt statistics and warp clarity consolidation."""

from __future__ import annotations

import math
import unittest
from types import SimpleNamespace

import cv2
import numpy as np

from textbook_scanner.pipeline.preprocess import restore_text_crispness
from textbook_scanner.pipeline.smart_dewarp import (
    _line_chord_stats,
    _remap_displacement,
    warp_with_mesh,
)


def _blurred_text_canvas() -> np.ndarray:
    h, w = 1300, 1300
    canvas = np.full((h, w, 3), 240, np.uint8)
    for x0 in (30, 890):
        for row in range(5):
            cv2.putText(
                canvas,
                "Outer rim text",
                (x0, 500 + row * 64),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.15,
                (25, 25, 25),
                3,
                cv2.LINE_AA,
            )
    rng = np.random.default_rng(5)
    canvas[60:300, 60:420] = np.clip(
        canvas[60:300, 60:420].astype(np.int16) + rng.integers(-1, 2, (240, 360, 3)),
        0,
        255,
    ).astype(np.uint8)
    return cv2.GaussianBlur(canvas, (0, 0), sigmaX=0.9, sigmaY=0.9)


def _lap_var(image: np.ndarray, region: tuple[slice, slice]) -> float:
    return float(cv2.Laplacian(image[region], cv2.CV_64F).var())


class RimClarityTests(unittest.TestCase):
    def test_rim_gain_boosts_only_the_outer_side(self):
        canvas = _blurred_text_canvas()
        outer_left = (slice(470, 800), slice(20, 420))
        outer_right = (slice(470, 800), slice(880, 1280))
        left_page = restore_text_crispness(
            canvas, amount=0.08, side="left", rim_gain=0.55
        )
        right_page = restore_text_crispness(
            canvas, amount=0.08, side="right", rim_gain=0.55
        )
        plain = restore_text_crispness(canvas, amount=0.08)
        # Rim gain measurably sharpens the camera-facing outer rim.
        self.assertGreater(
            _lap_var(left_page, outer_left), _lap_var(canvas, outer_left) * 1.02
        )
        self.assertGreater(
            _lap_var(right_page, outer_right), _lap_var(canvas, outer_right) * 1.02
        )
        # The other side of each page is untouched and identical to plain clarity.
        np.testing.assert_array_equal(left_page[:, 650:], plain[:, 650:])
        np.testing.assert_array_equal(right_page[:, :650], plain[:, :650])
        # The inner text of the opposite side did not receive the rim gain.
        self.assertEqual(_lap_var(left_page, outer_right), _lap_var(plain, outer_right))
        self.assertEqual(_lap_var(right_page, outer_left), _lap_var(plain, outer_left))
        # Default call (rim_gain=0) is unchanged by side.
        np.testing.assert_array_equal(
            plain,
            restore_text_crispness(canvas, amount=0.08, side="left", rim_gain=0.0),
        )
        # Smooth low-amplitude grain near the rim stays unamplified.
        grain = (slice(60, 300), slice(60, 420))
        self.assertAlmostEqual(
            float(left_page[grain].std()), float(canvas[grain].std()), delta=0.25
        )


def _line(poly, x0, x1, page_w=1000.0, width=None):
    x = np.linspace(x0, x1, 14) if x1 > x0 else np.array([x0, x1], dtype=float)
    return SimpleNamespace(
        polynomial=np.asarray(poly, dtype=np.float64),
        width=float((x1 - x0) / page_w if width is None else width),
        x=x,
    )


class LineChordStatsTests(unittest.TestCase):
    def test_chord_stats_use_actual_line_span_not_full_page_extrapolation(self):
        page_w = 1000  # gx = x / (page_w - 1) * 2 - 1
        denom = page_w - 1

        def gx(x: float) -> float:
            return x / denom * 2.0 - 1.0

        # Quadratic fitted over x in [500, 1000]: extrapolating to [-1, 1]
        # would give a flat chord (0 deg), but the true chord over the sampled
        # span drops 30 px over 500 px.
        short = _line([30.0, 0.0, 100.0], 500.0, 1000.0, page_w=page_w, width=0.8)
        stats = _line_chord_stats([short, short, short], page_w)
        dy = 30.0 * (gx(1000.0) ** 2 - gx(500.0) ** 2)
        expected = math.degrees(math.atan2(dy, 500.0))
        self.assertAlmostEqual(stats["tilt_med"], expected, places=2)
        self.assertAlmostEqual(stats["tilt_p90"], expected, places=2)
        self.assertGreater(expected, 3.0)

        # A straight tilted line has the same chord angle on any span.
        tilted = _line([0.0, 20.0, 100.0], 0.0, 500.0, page_w=page_w, width=0.8)
        stats2 = _line_chord_stats([tilted, tilted, tilted], page_w)
        dy2 = 20.0 * (gx(500.0) - gx(0.0))
        self.assertAlmostEqual(
            stats2["tilt_med"], math.degrees(math.atan2(dy2, 500.0)), places=2
        )

        # Level lines report zero tilt; short label lines are de-emphasized when
        # enough long lines exist.
        level = _line([0.0, 0.0, 400.0], 100.0, 900.0, page_w=page_w, width=0.8)
        noisy_short = _line([0.0, 120.0, 100.0], 100.0, 200.0, page_w=page_w, width=0.1)
        mixed = _line_chord_stats([level, level, level, noisy_short], page_w)
        self.assertEqual(mixed["tilt_med"], 0.0)
        self.assertLess(mixed["tilt_p90"], 5.0)


class NoInWarpSharpeningTests(unittest.TestCase):
    def test_warp_helpers_do_not_apply_hidden_unsharp_masks(self):
        rng = np.random.default_rng(11)
        image = rng.integers(20, 235, (1400, 1000, 3), dtype=np.uint8)
        h, w = image.shape[:2]
        yy, xx = np.indices((h, w), dtype=np.float32)
        expected = cv2.remap(
            image, xx, yy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
        zeros = np.zeros((h, w, 2), np.float32)
        # Identity displacements must equal the plain cubic remap: clarity is
        # consolidated in restore_text_crispness, not duplicated inside warps.
        np.testing.assert_array_equal(warp_with_mesh(image, zeros, 1.0), expected)
        dx = np.zeros((h, w), np.float32)
        dy = np.zeros((h, w), np.float32)
        np.testing.assert_array_equal(_remap_displacement(image, dx, dy), expected)


if __name__ == "__main__":
    unittest.main()
