"""SyntheticDoc high-resolution unwarping engine and pipeline wiring."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from textbook_scanner import db, settings
from textbook_scanner.main import app
from textbook_scanner.pipeline import syntheticdoc
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.pipeline.smart_dewarp import SmartDewarpResult


class QuietContext:
    cache = False

    def log(self, message):
        pass

    def progress(self, percent, message=None):
        pass

    def check_cancelled(self):
        return None


def identity_grid(rows: int = 45, cols: int = 31) -> np.ndarray:
    xs = np.linspace(-1.0, 1.0, cols, dtype=np.float32)
    ys = np.linspace(-1.0, 1.0, rows, dtype=np.float32)
    grid = np.empty((rows, cols, 2), dtype=np.float32)
    grid[..., 0] = xs[None, :]
    grid[..., 1] = ys[:, None]
    return grid


def raw_span_grid(
    raw_h: int,
    raw_w: int,
    *,
    margin: float,
    border: int,
    x0: float,
    x1: float,
    y0: float,
    y1: float,
    rows: int = 45,
    cols: int = 31,
) -> np.ndarray:
    """Build a safe grid whose boundary maps to the given raw pixel bounds."""
    pad = int(round(min(raw_h, raw_w) * margin))
    offset = pad + border
    pw = raw_w + 2 * offset
    ph = raw_h + 2 * offset

    def nx(x):
        return 2.0 * (x + offset) / (pw - 1) - 1.0

    def ny(y):
        return 2.0 * (y + offset) / (ph - 1) - 1.0

    grid = np.empty((rows, cols, 2), dtype=np.float32)
    grid[..., 0] = np.linspace(nx(x0), nx(x1), cols, dtype=np.float32)[None, :]
    grid[..., 1] = np.linspace(ny(y0), ny(y1), rows, dtype=np.float32)[:, None]
    return grid


class SyntheticDocEngineTests(unittest.TestCase):
    def test_model_manifest_pins_syntheticdoc_asset(self):
        from textbook_scanner import settings
        from textbook_scanner.models import manifest, model_path

        entries = [
            entry for entry in manifest()["files"] if entry["folder"] == "syntheticdoc"
        ]
        self.assertEqual(
            [entry["name"] for entry in entries], [syntheticdoc.MODEL_NAME]
        )
        entry = entries[0]
        self.assertEqual(entry["sha256"], syntheticdoc.MODEL_SHA256)
        self.assertTrue(entry["url"].startswith("https://"))
        self.assertEqual(
            model_path("syntheticdoc", syntheticdoc.MODEL_NAME),
            settings.SYNTHETICDOC_DIR / syntheticdoc.MODEL_NAME,
        )

    def test_pad_image_uses_neutral_bgr_margin(self):
        image = np.zeros((100, 140, 3), np.uint8)
        padded = syntheticdoc.pad_image(image, margin=0.06)
        self.assertEqual(padded.shape, (112, 152, 3))
        self.assertEqual(tuple(int(v) for v in padded[0, 0]), (122, 118, 118))
        self.assertTrue(np.all(padded[6:106, 6:146] == 0))

    def test_unwarp_page_pads_and_remaps_full_canvas(self):
        image = np.full((100, 140, 3), 220, np.uint8)
        cv2.rectangle(image, (30, 25), (90, 75), (20, 30, 200), -1)
        output, metrics = syntheticdoc.unwarp_page(
            image, margin=0.06, grid=identity_grid()
        )
        self.assertEqual(output.shape, (112, 152, 3))
        self.assertEqual(metrics["pad_px"], 6)
        self.assertEqual(metrics["margin"], 0.06)
        self.assertEqual(metrics["engine"], "syntheticdoc_highres_121x177")

    def test_grid_guard_rejects_folds_nan_and_wild_values(self):
        self.assertTrue(syntheticdoc.grid_is_safe(identity_grid()))
        folded = identity_grid().copy()
        folded[..., 0] = folded[:, ::-1, 0]
        self.assertFalse(syntheticdoc.grid_is_safe(folded))
        broken = identity_grid().copy()
        broken[3, 4, 0] = np.nan
        self.assertFalse(syntheticdoc.grid_is_safe(broken))
        wild = identity_grid().copy()
        wild[0, 0, 0] = 1.5
        self.assertFalse(syntheticdoc.grid_is_safe(wild))

    def test_model_grid_preprocessing_and_fake_session(self):
        captured = {}

        class FakeSession:
            def get_inputs(self):
                return [SimpleNamespace(name="image")]

            def run(self, _outputs, feeds):
                captured["blob"] = feeds["image"]
                return [np.zeros((1, 2, 121, 177), np.float32)]

        padded = np.full((80, 60, 3), 255, np.uint8)
        with patch.object(syntheticdoc, "_session", return_value=FakeSession()):
            grid = syntheticdoc.model_grid(padded)
        self.assertEqual(grid.shape, (121, 177, 2))
        blob = captured["blob"]
        self.assertEqual(blob.shape, (1, 3, 1440, 1024))
        self.assertAlmostEqual(float(blob.max()), 1.0, places=5)
        self.assertEqual(blob.dtype, np.float32)

    def test_dewarp_page_accepts_valid_grid_and_uses_padded_shape(self):
        image = np.full((100, 140, 3), 235, np.uint8)
        cv2.putText(
            image,
            "Hello page",
            (20, 55),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (20, 20, 20),
            1,
            cv2.LINE_AA,
        )
        with patch.object(
            syntheticdoc, "_intentional_layout", return_value=(False, 12)
        ):
            result = syntheticdoc.syntheticdoc_dewarp_page(image, grid=identity_grid())
        self.assertEqual(result.status, "accepted")
        self.assertEqual(result.reason, "syntheticdoc_unwarp_accepted")
        self.assertEqual(result.image.shape, (112, 152, 3))
        self.assertEqual(result.metrics["pad_px"], 6)
        self.assertEqual(result.metrics["engine"], "syntheticdoc_highres_121x177")

    def test_intentional_rotated_layout_is_left_untouched(self):
        image = np.full((100, 140, 3), 240, np.uint8)
        with patch.object(syntheticdoc, "_intentional_layout", return_value=(True, 9)):
            result = syntheticdoc.syntheticdoc_dewarp_page(image, grid=identity_grid())
        self.assertEqual(result.status, "flat")
        self.assertEqual(result.reason, "intentional_rotated_layout")
        self.assertIs(result.image, image)

    def test_edge_guard_detects_only_multiple_clipped_text_lines(self):
        raw_h, raw_w = 200, 280
        margin = syntheticdoc.DEFAULT_MARGIN
        image = np.full((raw_h, raw_w, 3), 240, np.uint8)
        clip_grid = raw_span_grid(
            raw_h,
            raw_w,
            margin=margin,
            border=0,
            x0=0,
            x1=raw_w - 1 - 10,
            y0=0,
            y1=raw_h - 1,
        )
        pad = int(round(min(raw_h, raw_w) * margin))
        padded_shape = (raw_h + 2 * pad, raw_w + 2 * pad)

        def line(x_max, y):
            return SimpleNamespace(
                x=np.array([20.0, x_max]),
                y=np.array([y, y]),
                x_min=20.0,
                x_max=x_max,
                y_min=y - 10.0,
                y_max=y + 10.0,
            )

        clipped_lines = [line(raw_w - 5.0, y) for y in (40.0, 80.0, 120.0, 160.0)]
        with patch.object(
            syntheticdoc, "inclusive_text_lines", return_value=clipped_lines
        ):
            clipped = syntheticdoc._detect_clipped_text(
                image, clip_grid, padded_shape, pad
            )
        self.assertEqual(clipped["sides"], ["R"])
        self.assertEqual(clipped["clipped_lines"]["R"], 4)
        self.assertGreater(clipped["max_text_overlap_px"]["R"], 1.0)

        # Graphics / photo pages without text lines are never guarded.
        with patch.object(syntheticdoc, "inclusive_text_lines", return_value=[]):
            no_lines = syntheticdoc._detect_clipped_text(
                image, clip_grid, padded_shape, pad
            )
        self.assertEqual(no_lines["sides"], [])

        # A single poster/caption line or a short 3-line snippet is below the
        # multi-line threshold and is left alone.
        for sample_lines in (clipped_lines[:1], clipped_lines[:3]):
            with patch.object(
                syntheticdoc, "inclusive_text_lines", return_value=sample_lines
            ):
                isolated = syntheticdoc._detect_clipped_text(
                    image, clip_grid, padded_shape, pad
                )
            self.assertEqual(isolated["sides"], [])

        # Text inside the page that does not cross the grid cut line is not
        # guarded even when there are many lines.
        interior_lines = [line(250.0, y) for y in (40.0, 80.0, 120.0, 160.0)]
        with patch.object(
            syntheticdoc, "inclusive_text_lines", return_value=interior_lines
        ):
            interior = syntheticdoc._detect_clipped_text(
                image, clip_grid, padded_shape, pad
            )
        self.assertEqual(interior["sides"], [])

    def test_unwarp_page_retries_with_paper_border_only_when_triggered(self):
        raw_h, raw_w = 200, 280
        margin = syntheticdoc.DEFAULT_MARGIN
        image = np.full((raw_h, raw_w, 3), 240, np.uint8)
        clip_grid = raw_span_grid(
            raw_h,
            raw_w,
            margin=margin,
            border=0,
            x0=0,
            x1=raw_w - 1 - 10,
            y0=0,
            y1=raw_h - 1,
        )
        border = 8
        cover_grid = raw_span_grid(
            raw_h,
            raw_w,
            margin=margin,
            border=border,
            x0=0,
            x1=raw_w - 1,
            y0=0,
            y1=raw_h - 1,
        )
        clipped_lines = [
            SimpleNamespace(
                x=np.array([20.0, raw_w - 5.0]),
                y=np.array([y, y]),
                x_min=20.0,
                x_max=raw_w - 5.0,
                y_min=y - 10.0,
                y_max=y + 10.0,
            )
            for y in (40.0, 80.0, 120.0, 160.0)
        ]
        with (
            patch.object(
                syntheticdoc, "model_grid", side_effect=[clip_grid, cover_grid]
            ) as grid_mock,
            patch.object(
                syntheticdoc, "inclusive_text_lines", return_value=clipped_lines
            ),
        ):
            output, info = syntheticdoc.unwarp_page(image)
        self.assertEqual(grid_mock.call_count, 2)
        guard = info["edge_guard"]
        self.assertTrue(guard["triggered"])
        self.assertTrue(guard["applied"])
        self.assertEqual(guard["sides"], ["R"])
        self.assertEqual(guard["clipped_lines"]["R"], 4)
        self.assertEqual(guard["retry"]["border_px"], border)
        self.assertEqual(output.shape, (240, 320, 3))
        self.assertEqual(info["padded_shape"], [240, 320])
        self.assertEqual(info["grid_shape"], [45, 31])
        self.assertEqual(info["pad_px"], 12)

        # No text lines (graphics/photo page) -> single pass, no border.
        with (
            patch.object(syntheticdoc, "model_grid", return_value=clip_grid) as one,
            patch.object(syntheticdoc, "inclusive_text_lines", return_value=[]),
        ):
            output, info = syntheticdoc.unwarp_page(image)
        self.assertEqual(one.call_count, 1)
        self.assertFalse(info["edge_guard"]["triggered"])
        self.assertFalse(info["edge_guard"]["applied"])
        self.assertEqual(output.shape, (224, 304, 3))
        self.assertEqual(info["padded_shape"], [224, 304])
        self.assertEqual(info["grid_shape"], [45, 31])

    def test_unwarp_page_keeps_first_pass_when_retry_does_not_cover_page(self):
        raw_h, raw_w = 200, 280
        margin = syntheticdoc.DEFAULT_MARGIN
        image = np.full((raw_h, raw_w, 3), 240, np.uint8)
        image[20:180, 270:280] = 20
        clip_grid = raw_span_grid(
            raw_h,
            raw_w,
            margin=margin,
            border=0,
            x0=0,
            x1=raw_w - 1 - 10,
            y0=0,
            y1=raw_h - 1,
        )
        still_clipped = raw_span_grid(
            raw_h,
            raw_w,
            margin=margin,
            border=8,
            x0=0,
            x1=raw_w - 1 - 80,
            y0=0,
            y1=raw_h - 1,
        )
        clipped_lines = [
            SimpleNamespace(
                x=np.array([20.0, raw_w - 5.0]),
                y=np.array([y, y]),
                x_min=20.0,
                x_max=raw_w - 5.0,
                y_min=y - 10.0,
                y_max=y + 10.0,
            )
            for y in (40.0, 80.0, 120.0, 160.0)
        ]
        with (
            patch.object(
                syntheticdoc,
                "model_grid",
                side_effect=[clip_grid, still_clipped, still_clipped],
            ) as grid_mock,
            patch.object(
                syntheticdoc, "inclusive_text_lines", return_value=clipped_lines
            ),
        ):
            output, info = syntheticdoc.unwarp_page(image)
        self.assertEqual(grid_mock.call_count, 3)
        guard = info["edge_guard"]
        self.assertTrue(guard["triggered"])
        self.assertFalse(guard["applied"])
        self.assertIn("kept first pass", guard["note"])
        self.assertEqual(output.shape, (224, 304, 3))
        self.assertEqual(info["padded_shape"], [224, 304])
        self.assertEqual(info["grid_shape"], [45, 31])

    def test_unavailable_model_and_unsafe_grid_return_review(self):
        image = np.full((80, 60, 3), 240, np.uint8)
        with (
            patch.object(syntheticdoc, "model_path", return_value=None),
            patch.object(syntheticdoc, "_intentional_layout", return_value=(False, 0)),
        ):
            missing = syntheticdoc.syntheticdoc_dewarp_page(image, check_layout=False)
        self.assertEqual(missing.status, "review")
        self.assertEqual(missing.reason, "syntheticdoc_model_unavailable")
        self.assertIs(missing.image, image)

        bad = identity_grid().copy()
        bad[..., 0] = -bad[..., 0]
        with patch.object(syntheticdoc, "_intentional_layout", return_value=(False, 4)):
            failed = syntheticdoc.syntheticdoc_dewarp_page(image, grid=bad)
        self.assertEqual(failed.status, "review")
        self.assertEqual(failed.reason, "syntheticdoc_unwarp_failed")
        self.assertIs(failed.image, image)


class SyntheticDocWiringTests(unittest.TestCase):
    def _make_project(self, root: Path) -> int:
        camera = root / "camera"
        camera.mkdir()
        scene = np.full((900, 700, 3), (110, 140, 175), np.uint8)
        cv2.rectangle(scene, (90, 60), (610, 840), (242, 240, 236), -1)
        Image.fromarray(cv2.cvtColor(scene, cv2.COLOR_BGR2RGB)).save(
            camera / "page.jpg"
        )
        pid = db.create_project("SyntheticDoc wiring", "", str(camera))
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
        return pid

    def test_primary_syntheticdoc_accept_skips_smart_and_uvdoc(self):
        with tempfile.TemporaryDirectory(prefix="scanner-synthdoc-wire-") as temp:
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
                pid = self._make_project(root)
                ctx = QuietContext()
                import_images(pid, ctx)

                def fake_synth(image, *args, **kwargs):
                    return SmartDewarpResult(
                        image.copy(),
                        "accepted",
                        "syntheticdoc_unwarp_accepted",
                        {"engine": "syntheticdoc_highres_121x177", "margin": 0.06},
                    )

                with (
                    patch(
                        "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page",
                        side_effect=fake_synth,
                    ) as synth,
                    patch(
                        "textbook_scanner.pipeline.preprocess.smart_dewarp_page"
                    ) as smart,
                    patch(
                        "textbook_scanner.pipeline.preprocess.neural_dewarp_page"
                    ) as neural,
                ):
                    preprocess_project(pid, ctx)
                page = db.list_pages(pid)[0]
                self.assertEqual(synth.call_count, 1)
                smart.assert_not_called()
                neural.assert_not_called()
                self.assertIn("neural_dewarped", page["flags"])
                self.assertIn("clarity_restored", page["flags"])
                report = json.loads(
                    Path(page["work_path"])
                    .with_suffix(".dewarp.json")
                    .read_text("utf-8")
                )
                self.assertEqual(report["status"], "accepted")
                self.assertEqual(report["reason"], "syntheticdoc_unwarp_accepted")
                before = Path(page["work_path"]).with_name(
                    Path(page["work_path"]).stem + "_before_dewarp.jpg"
                )
                self.assertTrue(before.is_file())

                # Turning curl correction off skips the primary engine too.
                with TestClient(app) as client:
                    response = client.post(
                        f"/api/projects/{pid}/pages/1", json={"curl": "off"}
                    )
                self.assertEqual(response.status_code, 200)
                with (
                    patch(
                        "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page"
                    ) as synth_off,
                    patch(
                        "textbook_scanner.pipeline.preprocess.smart_dewarp_page"
                    ) as smart_off,
                    patch(
                        "textbook_scanner.pipeline.preprocess.neural_dewarp_page"
                    ) as neural_off,
                ):
                    preprocess_project(pid, ctx)
                synth_off.assert_not_called()
                smart_off.assert_not_called()
                neural_off.assert_not_called()

    def test_syntheticdoc_flat_and_unavailable_fallbacks(self):
        with tempfile.TemporaryDirectory(prefix="scanner-synthdoc-fallback-") as temp:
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
                pid = self._make_project(root)
                ctx = QuietContext()
                import_images(pid, ctx)

                # Unavailable primary engine falls back to the old guarded path.
                with (
                    patch(
                        "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page",
                        return_value=SmartDewarpResult(
                            np.zeros((1, 1, 3), np.uint8),
                            "review",
                            "syntheticdoc_model_unavailable",
                            {},
                        ),
                    ),
                    patch(
                        "textbook_scanner.pipeline.preprocess.smart_dewarp_page",
                        return_value=SmartDewarpResult(
                            np.zeros((1, 1, 3), np.uint8),
                            "flat",
                            "no_meaningful_curl",
                            {"curl_before": 0.3, "lines_before": 9},
                        ),
                    ) as smart,
                    patch(
                        "textbook_scanner.pipeline.preprocess.neural_dewarp_page"
                    ) as neural,
                ):
                    preprocess_project(pid, ctx)
                self.assertEqual(smart.call_count, 1)
                neural.assert_not_called()
                page = db.list_pages(pid)[0]
                self.assertNotIn("neural_dewarped", page["flags"])

                # Intentional rotated layout from SyntheticDoc keeps page flat
                # and does not run the legacy engines.
                with (
                    patch(
                        "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page",
                        return_value=SmartDewarpResult(
                            np.zeros((1, 1, 3), np.uint8),
                            "flat",
                            "intentional_rotated_layout",
                            {"lines_before": 9},
                        ),
                    ),
                    patch(
                        "textbook_scanner.pipeline.preprocess.smart_dewarp_page"
                    ) as smart2,
                    patch(
                        "textbook_scanner.pipeline.preprocess.neural_dewarp_page"
                    ) as neural2,
                ):
                    # Force a cache miss so the engine is exercised again.
                    db.update_page(page["id"], expected_phrases="[]")
                    db.update_project(pid, level_lighting=1)
                    preprocess_project(pid, ctx)
                smart2.assert_not_called()
                neural2.assert_not_called()
                report = json.loads(
                    Path(db.list_pages(pid)[0]["work_path"])
                    .with_suffix(".dewarp.json")
                    .read_text("utf-8")
                )
                self.assertEqual(report["status"], "flat")
                self.assertEqual(report["reason"], "intentional_rotated_layout")


if __name__ == "__main__":
    unittest.main()
