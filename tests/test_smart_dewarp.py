"""Curl detection, geometry safety and fail-closed acceptance regressions."""

from __future__ import annotations

import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from textbook_scanner.pipeline.smart_dewarp import readability_score
from textbook_scanner import settings

from textbook_scanner.pipeline.smart_dewarp import (
    Readability,
    baseline_mesh,
    curl_score,
    mesh_is_safe,
    readability_not_worse,
    smart_dewarp_page,
    text_lines,
    warp_with_mesh,
)


def page(curved=False):
    image = np.full((1400, 1000, 3), 245, np.uint8)
    for index, y in enumerate(range(100, 1300, 28)):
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
    image[:15, :15] = (10, 20, 220)
    image[-15:, -15:] = (220, 20, 10)
    if curved:
        h, w = image.shape[:2]
        x = np.linspace(-1, 1, w)
        y = np.linspace(-1, 1, h)
        field = np.zeros((h, w, 2), np.float32)
        field[..., 1] = (20 + y[:, None] * 5) * (x[None, :] ** 2 - 1)
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)
        field[..., 1] *= edge[:, None]
        image = warp_with_mesh(image, field)
    return image


PROFILE = Readability(
    95, 1500, frozenset(f"word{index}" for index in range(100)), "test"
)


class SmartDewarpTests(unittest.TestCase):
    def test_flat_page_is_not_resampled(self):
        image = page()
        result = smart_dewarp_page(image, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "flat")
        self.assertIs(result.image, image)

    def test_curved_text_is_improved_without_changing_canvas(self):
        image = page(True)
        result = smart_dewarp_page(image, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "accepted", result.metrics)
        self.assertEqual(result.image.shape, image.shape)
        self.assertLess(
            curl_score(text_lines(result.image)), curl_score(text_lines(image)) * 0.8
        )
        np.testing.assert_array_equal(result.image[:2], image[:2])
        np.testing.assert_array_equal(result.image[-2:], image[-2:])
        np.testing.assert_array_equal(result.image[:, :2], image[:, :2])
        np.testing.assert_array_equal(result.image[:, -2:], image[:, -2:])

    def test_blank_and_picture_only_pages_are_left_untouched(self):
        image = np.full((900, 700, 3), 240, np.uint8)
        cv2.circle(image, (350, 400), 200, (80, 150, 210), -1)
        result = smart_dewarp_page(image, scorer=lambda *_: PROFILE)
        self.assertEqual(result.status, "skipped")
        self.assertIs(result.image, image)

    def test_missing_readability_evidence_cannot_approve_a_warp(self):
        image = page(True)
        result = smart_dewarp_page(image, scorer=lambda *_: None)
        self.assertEqual(result.status, "review")
        self.assertIs(result.image, image)

    def test_worse_word_coverage_keeps_original(self):
        calls = 0

        def score(*_):
            nonlocal calls
            calls += 1
            return (
                PROFILE
                if calls == 1
                else Readability(99, 1500, frozenset(["other"]), "test")
            )

        image = page(True)
        result = smart_dewarp_page(image, scorer=score)
        self.assertEqual(result.status, "review")
        self.assertIs(result.image, image)

    def test_native_resolution_rejection_overrides_thumbnail_approval(self):
        image = cv2.resize(page(True), (2000, 2800), interpolation=cv2.INTER_CUBIC)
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
                    99, 1500, frozenset(f"word{index}" for index in range(90)), "test"
                )
            )

        result = smart_dewarp_page(image, scorer=score)
        self.assertEqual(result.status, "review")
        self.assertIs(result.image, image)
        self.assertGreaterEqual(native_calls, 2)

    def test_no_guard_model_download_when_offline_models_are_missing(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(settings, "RAPIDOCR_DIR", Path(directory)),
            patch.object(settings, "find_tesseract", return_value=None),
            patch("rapidocr.RapidOCR") as engine,
        ):
            self.assertIsNone(readability_score(page()))
            engine.assert_not_called()

    def test_unavailable_native_reference_is_scored_once_before_any_native_warp(self):
        image = cv2.resize(page(True), (2000, 2800), interpolation=cv2.INTER_CUBIC)
        native_calls = []

        def score(candidate, *_):
            if max(candidate.shape[:2]) <= 1600:
                return PROFILE
            native_calls.append(candidate is image)
            return None

        result = smart_dewarp_page(image, scorer=score)
        self.assertIs(result.image, image)
        self.assertEqual(result.reason, "full_resolution_guard_rejected_candidates")
        self.assertEqual(native_calls, [True])

    def test_geometry_rejects_foldovers_even_with_small_displacement(self):
        field = np.zeros((100, 100, 2), np.float32)
        field[49, 20:80, 1] = 3
        field[50, 20:80, 1] = -3
        self.assertFalse(mesh_is_safe(field))

    def test_geometry_rejects_moving_margins_or_nonfinite_values(self):
        field = np.zeros((100, 100, 2), np.float32)
        field[0, :, 1] = 0.5
        self.assertFalse(mesh_is_safe(field))
        field[:] = 0
        field[30, 30, 1] = np.nan
        self.assertFalse(mesh_is_safe(field))

    def test_fitted_mesh_has_regular_geometry(self):
        image = page(True)
        mesh = baseline_mesh(text_lines(image), image.shape[:2])
        self.assertIsNotNone(mesh)
        self.assertTrue(mesh_is_safe(mesh))

    def test_readability_requires_both_confidence_and_word_retention(self):
        self.assertTrue(readability_not_worse(PROFILE, PROFILE))
        self.assertFalse(
            readability_not_worse(PROFILE, Readability(90, 1500, PROFILE.tokens))
        )
        self.assertFalse(
            readability_not_worse(PROFILE, Readability(99, 1000, PROFILE.tokens))
        )
        self.assertFalse(
            readability_not_worse(
                PROFILE, Readability(99, 1500, frozenset(["unknown"]))
            )
        )

    def test_readability_falls_back_to_rapidocr_when_tessdata_missing(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(settings, "TESSDATA_DIR", Path(directory)),
            patch.object(
                settings, "find_tesseract", return_value=Path("tesseract.exe")
            ),
            patch(
                "textbook_scanner.pipeline.smart_dewarp._rapid_readability",
                return_value=PROFILE,
            ) as rapid,
        ):
            self.assertEqual(readability_score(page(), "deu"), PROFILE)
            rapid.assert_called_once()

    def test_tesseract_readability_uses_inline_tsv_flag(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(settings, "DATA_DIR", Path(directory)),
            patch.object(
                settings, "find_tesseract", return_value=Path("tesseract.exe")
            ),
            patch("subprocess.run") as run_proc,
        ):
            run_proc.return_value.returncode = 1
            readability_score(page(), backend="tesseract")
            command = run_proc.call_args[0][0]
            self.assertIn("-c", command)
            self.assertIn("tessedit_create_tsv=1", command)
            self.assertNotIn("tsv", command)

    def test_rapid_guard_caps_ocr_image_and_engine_resolution(self):
        from textbook_scanner.pipeline import smart_dewarp as sd

        captured = {}

        class FakeResult:
            txts = [f"word{i}" for i in range(30)]
            scores = [0.99] * 30

        class FakeEngine:
            def __init__(self, params=None):
                captured["params"] = params

            def __call__(self, image):
                captured["shape"] = image.shape
                return FakeResult()

        big = np.full((4800, 3600, 3), 255, np.uint8)
        with (
            patch.object(sd, "_rapid_models_available", return_value=True),
            patch.object(sd, "bundled_rapidocr_rec_type", return_value="medium"),
            patch.object(sd, "_RAPID_GUARD_ENGINE", None),
            patch.object(sd, "_RAPID_GUARD_KEY", None),
            patch("rapidocr.RapidOCR", FakeEngine),
            patch.object(
                sd.gpu, "onnx_providers", return_value=("CPUExecutionProvider",)
            ),
            patch.object(sd.gpu, "rapidocr_provider_params", return_value={}),
        ):
            result = sd._rapid_readability(big)
        self.assertIsNotNone(result)
        self.assertEqual(max(captured["shape"][:2]), sd.RAPID_GUARD_MAX_SIDE)
        self.assertEqual(
            captured["params"]["Global.max_side_len"], sd.RAPID_GUARD_MAX_SIDE
        )
        small = np.zeros((600, 500, 3), np.uint8)
        self.assertIs(sd._guard_ocr_image(small), small)

    def test_smart_dewarp_locks_backend_between_before_and_after(self):
        rapid_profile = Readability(95, 1500, PROFILE.tokens, "rapidocr")
        backends = []

        def fake_readability(img, language="deu", *, backend=None):
            backends.append(backend)
            return rapid_profile

        with patch(
            "textbook_scanner.pipeline.smart_dewarp.readability_score",
            side_effect=fake_readability,
        ) as mock_score:
            # Because smart_dewarp_page checks `scorer is readability_score`, patch module attribute
            result = smart_dewarp_page(page(True), scorer=mock_score)
        self.assertEqual(result.status, "accepted")
        self.assertEqual(backends[0], None)
        self.assertTrue(all(b == "rapidocr" for b in backends[1:]))

    def test_two_column_localized_spine_curl_does_not_pincushion_flat_column(self):
        image = np.full((1400, 1000, 3), 245, np.uint8)
        for index, y in enumerate(range(100, 1300, 28)):
            cv2.putText(
                image,
                f"Spine column paragraph wording line {index:02d}",
                (30, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.60,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
            cv2.putText(
                image,
                f"Outer flat paragraph wording line {index:02d}",
                (520, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.60,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
        h, w = image.shape[:2]
        u = np.linspace(0.0, 1.0, w)
        field = np.zeros((h, w, 2), np.float32)
        # Localized binding fold along left gutter only; right half stays nearly flat.
        spine_bump = u * ((1.0 - u) ** 3) * (64.0 / 27.0) * 18.0
        field[..., 1] = -spine_bump[None, :]
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 80, 0, 1)
        field[..., 1] *= edge[:, None]
        curved = warp_with_mesh(image, field)

        lines_before = text_lines(curved)
        mesh = baseline_mesh(lines_before, curved.shape[:2], side="right")
        self.assertIsNotNone(mesh)
        self.assertTrue(mesh_is_safe(mesh))
        dy = mesh[..., 1]
        # Must not blow up flat outer column into a centered pincushion arch
        self.assertLess(float(np.abs(dy[:, int(w * 0.65) :]).max()), 8.0)
        result = smart_dewarp_page(curved, scorer=lambda *_: PROFILE, side="right")
        self.assertEqual(result.status, "accepted", result.metrics)
        self.assertLess(
            curl_score(text_lines(result.image)), curl_score(lines_before) * 0.7
        )


if __name__ == "__main__":
    unittest.main()
