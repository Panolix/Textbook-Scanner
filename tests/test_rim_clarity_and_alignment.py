"""Tests for outer-rim text clarity and text-line alignment statistics."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

import cv2
import numpy as np

from textbook_scanner.pipeline.preprocess import restore_text_crispness
from textbook_scanner.pipeline.smart_dewarp import _line_chord_stats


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


class LineChordStatsTests(unittest.TestCase):
    def test_chord_stats_measure_baseline_tilt(self):
        width = 1601  # dy over gx in [-1, 1] of 28 px -> atan(28 / 1600) deg
        slope = 14.0  # poly [quad, linear, const]: dy = 2 * slope
        straight = SimpleNamespace(polynomial=np.array([0.0, 0.0, 400.0]), width=0.8)
        tilted = SimpleNamespace(polynomial=np.array([0.0, slope, 400.0]), width=0.8)
        short_noise = SimpleNamespace(
            polynomial=np.array([0.0, 200.0, 100.0]), width=0.10
        )
        tilted_block = _line_chord_stats([straight, tilted, tilted], width)
        expected = float(np.degrees(np.arctan2(28.0, 1600.0)))
        self.assertAlmostEqual(tilted_block["tilt_med"], expected, places=2)
        self.assertAlmostEqual(tilted_block["tilt_p90"], expected, places=2)
        # Short label lines are de-emphasized when enough long lines exist.
        with_short = _line_chord_stats(
            [straight, straight, straight, tilted, short_noise], width
        )
        self.assertLess(with_short["tilt_p90"], expected * 1.25)
        # A level block reports (near) zero tilt.
        level = _line_chord_stats([straight, straight, straight], width)
        self.assertEqual(level["tilt_med"], 0.0)
        self.assertEqual(level["tilt_p90"], 0.0)


if __name__ == "__main__":
    unittest.main()
