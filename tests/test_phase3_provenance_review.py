"""Regression tests for phase 3: preprocessing provenance, warnings and approvals."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from textbook_scanner import db, provenance, settings
from textbook_scanner.main import app
from textbook_scanner.pipeline.calibration import geometry_path
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.pipeline.smart_dewarp import SmartDewarpResult


class QuietCtx:
    project = None
    job_id = "test-job"
    log_path = Path("test-job.log")

    def __init__(self, cache: bool = True) -> None:
        self.cache = cache
        self.logs: list[str] = []
        self.metrics = {"cache_hits": 0, "timings": {}}

    def log(self, message):
        self.logs.append(str(message))

    def progress(self, percent, message=None):
        pass

    def check_cancelled(self):
        pass


def single_photo() -> np.ndarray:
    page = np.full((800, 600, 3), 240, np.uint8)
    for y in range(150, 700, 50):
        cv2.line(page, (70, y), (530, y), (30, 30, 30), 5)
    cv2.rectangle(page, (12, 12), (35, 35), (20, 30, 210), -1)
    cv2.rectangle(page, (560, 750), (583, 773), (210, 30, 20), -1)
    source = np.array([[0, 0], [599, 0], [599, 799], [0, 799]], np.float32)
    quad = np.array([[190, 70], [980, 210], [940, 980], [150, 940]], np.float32)
    return cv2.warpPerspective(
        page,
        cv2.getPerspectiveTransform(source, quad),
        (1200, 1100),
        borderValue=(25, 25, 25),
    )


class Phase3Tests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-phase3-")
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
        self.client = self.enterContext(TestClient(app))
        self.camera = self.root / "camera"
        self.camera.mkdir()
        self.photo = single_photo()
        Image.fromarray(cv2.cvtColor(self.photo, cv2.COLOR_BGR2RGB)).save(
            self.camera / "single.png"
        )
        self.ctx = QuietCtx()

    def make_book(self, name: str = "Phase3", camera: Path | None = None) -> int:
        pid = db.create_project(
            name, "", str(camera or self.camera), page_size="custom"
        )
        db.update_project(
            pid,
            page_width_mm=195,
            page_height_mm=260,
            auto_rotate=0,
            auto_wb=0,
            smart_crop=1,
            split_spreads=0,
            dewarp=0,
            smart_dewarp=0,
            level_lighting=0,
            glare_reduction=0,
            dpi=150,
        )
        return pid

    def work_hash(self, pid: int) -> str:
        from textbook_scanner.provenance import file_hash

        return file_hash(Path(db.list_pages(pid)[0]["work_path"]))

    def test_failed_preprocessing_keeps_import_geometry_and_retry_matches_clean_run(
        self,
    ):
        pid = self.make_book()
        import_images(pid, self.ctx)
        imported = db.list_pages(pid)[0]
        self.assertIn("page_rectified", imported["flags"])
        self.assertTrue(geometry_path(Path(imported["source_path"])).is_file())
        preprocess_project(pid, self.ctx)
        clean_hash = self.work_hash(pid)

        with patch(
            "textbook_scanner.pipeline.preprocess.read_bgr",
            side_effect=RuntimeError("injected failure"),
        ):
            with self.assertRaisesRegex(RuntimeError, "failed preprocessing"):
                preprocess_project(pid, QuietCtx(cache=False))
        failed = db.list_pages(pid)[0]
        self.assertEqual(failed["status"], "error")
        failed_flags = failed["flags"].split(",")
        self.assertIn("single_page", failed_flags)
        self.assertIn("page_rectified", failed_flags)
        self.assertIn("error", failed_flags)
        self.assertEqual(failed["approved"], 0)

        preprocess_project(pid, self.ctx)
        retried = db.list_pages(pid)[0]
        self.assertEqual(retried["status"], "preprocessed")
        self.assertEqual(retried["work_hash"], clean_hash)
        self.assertEqual(self.work_hash(pid), clean_hash)

    def test_resetting_manual_corners_and_rotation_keeps_import_rectification(self):
        pid = self.make_book()
        import_images(pid, self.ctx)
        preprocess_project(pid, self.ctx)
        clean_hash = self.work_hash(pid)

        quad = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
        response = self.client.post(f"/api/projects/{pid}/pages/1", json={"quad": quad})
        self.assertEqual(response.status_code, 200)
        preprocess_project(pid, self.ctx)
        page = db.list_pages(pid)[0]
        self.assertIn("manual_quad", page["flags"])
        self.assertIn("page_rectified", page["flags"])

        response = self.client.post(f"/api/projects/{pid}/pages/1", json={"quad": None})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("manual_quad", response.json()["flags"])
        self.assertIn("page_rectified", response.json()["flags"])
        preprocess_project(pid, self.ctx)
        page = db.list_pages(pid)[0]
        self.assertNotIn("manual_quad", page["flags"])
        self.assertIn("page_rectified", page["flags"])
        self.assertEqual(page["work_hash"], clean_hash)

        response = self.client.post(
            f"/api/projects/{pid}/pages/1", json={"reset": True}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("page_rectified", response.json()["flags"])
        preprocess_project(pid, self.ctx)
        page = db.list_pages(pid)[0]
        self.assertIn("page_rectified", page["flags"])
        self.assertEqual(page["work_hash"], clean_hash)

    def test_failed_edge_guard_keeps_image_but_adds_visible_review_warning(self):
        pid = self.make_book("Edge warning")
        db.update_project(pid, smart_dewarp=1)
        import_images(pid, self.ctx)
        edge_metrics = {
            "engine": "syntheticdoc_highres_121x177",
            "margin": 0.06,
            "edge_guard": {
                "triggered": True,
                "applied": False,
                "sides": ["L", "R"],
                "clipped_lines": {"L": 2, "R": 1},
                "note": "retry did not cover the raw page; kept first pass",
            },
        }

        with patch(
            "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page",
            side_effect=lambda image, *a, **kw: SmartDewarpResult(
                image.copy(), "accepted", "syntheticdoc_unwarp_accepted", edge_metrics
            ),
        ):
            preprocess_project(pid, self.ctx)
        page = db.list_pages(pid)[0]
        self.assertIn("edge_clip_review", page["flags"])
        self.assertEqual(page["status"], "preprocessed")
        self.assertTrue(
            any(
                "estimated 2 clipped text line(s) on L, R" in line
                for line in self.ctx.logs
            )
        )
        report = json.loads(
            Path(page["work_path"])
            .with_suffix(".dewarp.json")
            .read_text(encoding="utf-8")
        )
        self.assertTrue(report["metrics"]["edge_guard"]["triggered"])
        self.assertFalse(report["metrics"]["edge_guard"]["applied"])
        before = Path(page["work_path"]).with_name(
            Path(page["work_path"]).stem + "_before_dewarp.jpg"
        )
        self.assertTrue(before.is_file())
        metadata = self.client.get(f"/api/projects/{pid}/pages/1").json()
        self.assertTrue(metadata["dewarp"]["metrics"]["edge_guard"]["triggered"])
        self.assertIsNotNone(metadata["images"]["before"])
        grid = self.client.get(f"/projects/{pid}/pages").text
        self.assertIn("Check clipped text", grid)

        # The kept image bytes equal a normal accepted SyntheticDoc pass.
        baseline = self.make_book("Edge baseline", self.camera)
        db.update_project(baseline, smart_dewarp=1)
        import_images(baseline, self.ctx)
        with patch(
            "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page",
            side_effect=lambda image, *a, **kw: SmartDewarpResult(
                image.copy(),
                "accepted",
                "syntheticdoc_unwarp_accepted",
                {"edge_guard": {"triggered": False, "applied": False}},
            ),
        ):
            preprocess_project(baseline, self.ctx)
        self.assertEqual(self.work_hash(pid), self.work_hash(baseline))

    def test_skip_curl_override_disables_uvdoc_and_preserves_baseline_processing(self):
        plain_camera = self.root / "plain-camera"
        plain_camera.mkdir()
        Image.new("RGB", (240, 320), (245, 245, 245)).save(plain_camera / "page.jpg")
        pid = self.make_book("Curl override", plain_camera)
        db.update_project(pid, smart_crop=0, smart_dewarp=0, dewarp=1)
        import_images(pid, self.ctx)
        imported = db.list_pages(pid)[0]
        self.assertNotIn("page_rectified", imported["flags"])
        db.update_page(imported["id"], curl_override="off")
        calls = []
        transformed = np.full((320, 240, 3), 120, np.uint8)

        def fake_uvdoc(*args, **kwargs):
            calls.append("uvdoc")
            return transformed

        def fake_synth(*args, **kwargs):
            calls.append("syntheticdoc")
            return SmartDewarpResult(transformed, "accepted", "x", {})

        def fake_smart(*args, **kwargs):
            calls.append("smart")
            return SmartDewarpResult(transformed, "accepted", "x", {})

        def fake_neural(*args, **kwargs):
            calls.append("neural")
            return SmartDewarpResult(transformed, "accepted", "x", {})

        with (
            patch(
                "textbook_scanner.pipeline.preprocess.dewarp_page",
                side_effect=fake_uvdoc,
            ),
            patch(
                "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page",
                side_effect=fake_synth,
            ),
            patch(
                "textbook_scanner.pipeline.preprocess.smart_dewarp_page",
                side_effect=fake_smart,
            ),
            patch(
                "textbook_scanner.pipeline.preprocess.neural_dewarp_page",
                side_effect=fake_neural,
            ),
        ):
            preprocess_project(pid, self.ctx)
        self.assertEqual(calls, [])
        page = db.list_pages(pid)[0]
        self.assertEqual(page["status"], "preprocessed")
        self.assertNotIn("dewarped", page["flags"])
        self.assertEqual(self.work_hash(pid), page["work_hash"])

        # Baseline with dewarp disabled must produce the same raster.
        baseline = self.make_book("Curl baseline", plain_camera)
        db.update_project(baseline, smart_crop=0, smart_dewarp=0, dewarp=0)
        import_images(baseline, self.ctx)
        preprocess_project(baseline, self.ctx)
        self.assertEqual(self.work_hash(baseline), self.work_hash(pid))

        # Inherit with the global neural mode on still invokes UVDoc once.
        calls.clear()
        db.update_page(page["id"], curl_override="inherit")
        db.update_page(page["id"], status="imported", prep_revision="")
        with (
            patch(
                "textbook_scanner.pipeline.preprocess.dewarp_page",
                side_effect=fake_uvdoc,
            ),
            patch(
                "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page",
                side_effect=fake_synth,
            ),
            patch(
                "textbook_scanner.pipeline.preprocess.smart_dewarp_page",
                side_effect=fake_smart,
            ),
            patch(
                "textbook_scanner.pipeline.preprocess.neural_dewarp_page",
                side_effect=fake_neural,
            ),
        ):
            preprocess_project(pid, self.ctx)
        self.assertEqual(calls, ["uvdoc"])
        self.assertIn("dewarped", db.list_pages(pid)[0]["flags"])

        # Simulate upgrading a cached page transformed despite its opt-out.
        db.update_page(page["id"], curl_override="off")
        def legacy_key(payload):
            payload["settings"]["uvdoc_renderer"] = 1
            return fingerprint(payload)

        fingerprint = provenance.fingerprint
        with patch.object(provenance, "fingerprint", side_effect=legacy_key):
            revision = provenance.prep_key(db.get_project(pid), db.list_pages(pid)[0])
        db.update_page(page["id"], prep_revision=revision)
        preprocess_project(pid, self.ctx)
        self.assertEqual(self.work_hash(baseline), self.work_hash(pid))
        self.assertNotIn("dewarped", db.list_pages(pid)[0]["flags"])

    def test_approval_preserved_for_identical_output_and_cleared_for_changes_or_failure(
        self,
    ):
        pid = self.make_book("Approval")
        import_images(pid, self.ctx)
        preprocess_project(pid, self.ctx)
        page = db.list_pages(pid)[0]
        db.update_page(page["id"], approved=1)

        # Cache hit preserves approval.
        preprocess_project(pid, self.ctx)
        self.assertEqual(db.list_pages(pid)[0]["approved"], 1)

        # Forced but byte-identical processing preserves approval.
        preprocess_project(pid, QuietCtx(cache=False))
        updated = db.list_pages(pid)[0]
        self.assertEqual(updated["work_hash"], page["work_hash"])
        self.assertEqual(updated["approved"], 1)

        # Metadata-only update keeps cached approval.
        db.update_project(pid, title="Renamed", author="Someone")
        preprocess_project(pid, self.ctx)
        self.assertEqual(db.list_pages(pid)[0]["approved"], 1)

        # Changed image processing invalidates approval.
        db.update_project(pid, level_lighting=1, lighting_strength=100)
        preprocess_project(pid, QuietCtx(cache=False))
        changed = db.list_pages(pid)[0]
        self.assertNotEqual(changed["work_hash"], page["work_hash"])
        self.assertEqual(changed["approved"], 0)

        # A previously successful approved page that fails is cleared and flagged.
        db.update_page(changed["id"], approved=1)
        with patch(
            "textbook_scanner.pipeline.preprocess.read_bgr",
            side_effect=RuntimeError("injected failure"),
        ):
            with self.assertRaisesRegex(RuntimeError, "failed preprocessing"):
                preprocess_project(pid, QuietCtx(cache=False))
        failed = db.list_pages(pid)[0]
        self.assertEqual(failed["status"], "error")
        self.assertEqual(failed["approved"], 0)
        detail = self.client.get(f"/projects/{pid}").text
        self.assertIn("data-count-flagged>1<", detail)

    def test_new_unresolved_warning_clears_approval_even_when_bytes_match(self):
        pid = self.make_book("Approval warning")
        db.update_project(pid, smart_dewarp=1)
        import_images(pid, self.ctx)
        shared_metrics = {"edge_guard": {"triggered": False, "applied": False}}
        with patch(
            "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page",
            side_effect=lambda image, *a, **kw: SmartDewarpResult(
                image.copy(), "accepted", "syntheticdoc_unwarp_accepted", shared_metrics
            ),
        ):
            preprocess_project(pid, self.ctx)
        page = db.list_pages(pid)[0]
        original_hash = page["work_hash"]
        db.update_page(
            page["id"],
            approved=1,
            flags="single_page,page_rectified,neural_dewarped",
        )
        new_metrics = {
            "edge_guard": {
                "triggered": True,
                "applied": False,
                "sides": ["L"],
                "clipped_lines": {"L": 2},
            }
        }
        with patch(
            "textbook_scanner.pipeline.preprocess.syntheticdoc_dewarp_page",
            side_effect=lambda image, *a, **kw: SmartDewarpResult(
                image.copy(), "accepted", "syntheticdoc_unwarp_accepted", new_metrics
            ),
        ):
            preprocess_project(pid, QuietCtx(cache=False))
        updated = db.list_pages(pid)[0]
        self.assertEqual(updated["work_hash"], original_hash)
        self.assertIn("edge_clip_review", updated["flags"])
        self.assertEqual(updated["approved"], 0)


if __name__ == "__main__":
    unittest.main()
