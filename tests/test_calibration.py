"""Calibration regressions use temporary books, never the user's database."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader

from textbook_scanner import db, settings
from textbook_scanner.main import app
from textbook_scanner.pipeline.calibration import (
    geometry_path,
    page_reference,
    reference_covers_page,
    reference_wb_gains,
    save_geometry,
)
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.preprocess import (
    apply_flatfield,
    level_page_lighting,
    preprocess_project,
)
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.spread import warp_spread_page
from textbook_scanner.pipeline.smart_dewarp import SmartDewarpResult


def image_bytes(size=(400, 300), colour=(220, 210, 190)):
    stream = io.BytesIO()
    Image.new("RGB", size, colour).save(stream, "PNG")
    return stream.getvalue()


class QuietContext:
    def log(self, message):
        pass

    def progress(self, percent, message=None):
        pass


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="textbook-calibration-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paths = patch.multiple(
            settings,
            APP_ROOT=self.root,
            DATA_DIR=self.root / "data",
            PROJECTS_DIR=self.root / "projects",
            DB_PATH=self.root / "data" / "app.db",
            LOG_DIR=self.root / "data" / "logs",
            TESSDATA_DIR=self.root / "data" / "tessdata",
            RAPIDOCR_DIR=self.root / "data" / "rapidocr",
        )
        self.paths.start()
        self.addCleanup(self.paths.stop)
        self.client = self.enterContext(TestClient(app))
        self.source = self.root / "camera"
        self.source.mkdir()
        (self.source / "page.jpg").write_bytes(image_bytes(colour=(230, 230, 230)))
        self.pid = db.create_project(
            "Test book", "", str(self.source), page_size="auto"
        )
        db.update_project(self.pid, auto_rotate=0)
        self.book = Path(db.get_project(self.pid)["root_dir"])

    def upload(self, contents=None, name="white-sheet.png"):
        return self.client.post(
            f"/projects/{self.pid}/calibration",
            files={
                "white_sheet": (
                    name,
                    contents if contents is not None else image_bytes(),
                    "image/png",
                )
            },
            follow_redirects=False,
        )

    def test_automatic_curl_setting_defaults_on_and_is_saved(self):
        self.assertEqual(db.get_project(self.pid)["smart_dewarp"], 1)
        self.client.post(
            f"/projects/{self.pid}/settings",
            data={"source_dir": str(self.source), "smart_dewarp": "on"},
        )
        self.assertEqual(db.get_project(self.pid)["smart_dewarp"], 1)
        self.client.post(
            f"/projects/{self.pid}/settings", data={"source_dir": str(self.source)}
        )
        self.assertEqual(db.get_project(self.pid)["smart_dewarp"], 0)

    def test_accepted_curl_correction_has_before_preview_and_report(self):
        import_images(self.pid, QuietContext())
        with patch(
            "textbook_scanner.pipeline.preprocess.smart_dewarp_page",
            side_effect=lambda image, *_: SmartDewarpResult(
                image.copy(), "accepted", "test", {"curl_reduction": 0.4}
            ),
        ):
            preprocess_project(self.pid, QuietContext())
        self.assertIn("smart_dewarped", db.list_pages(self.pid)[0]["flags"])
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/page/1/before_dewarp").status_code,
            200,
        )
        report = self.client.get(f"/api/projects/{self.pid}/pages/1/dewarp")
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json()["status"], "accepted")
        view = self.client.get(f"/projects/{self.pid}").text
        self.assertIn("data-before=", view)
        db.update_project(self.pid, smart_dewarp=0)
        with patch(
            "textbook_scanner.pipeline.preprocess.smart_dewarp_page"
        ) as correction:
            preprocess_project(self.pid, QuietContext())
            correction.assert_not_called()
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/page/1/before_dewarp").status_code,
            404,
        )
        self.assertNotIn("smart_dewarped", db.list_pages(self.pid)[0]["flags"])

    def test_rejected_or_failed_curl_check_never_drops_a_page(self):
        import_images(self.pid, QuietContext())
        with patch(
            "textbook_scanner.pipeline.preprocess.smart_dewarp_page",
            side_effect=lambda image, *_: SmartDewarpResult(
                np.zeros_like(image), "review", "unsafe_test"
            ),
        ):
            preprocess_project(self.pid, QuietContext())
        page = db.list_pages(self.pid)[0]
        self.assertEqual(page["status"], "preprocessed")
        self.assertIn("dewarp_review", page["flags"])
        with Image.open(page["work_path"]) as work:
            self.assertGreater(float(np.asarray(work).mean()), 220)
        with patch(
            "textbook_scanner.pipeline.preprocess.smart_dewarp_page",
            side_effect=RuntimeError("test failure"),
        ):
            preprocess_project(self.pid, QuietContext())
        self.assertEqual(db.list_pages(self.pid)[0]["status"], "preprocessed")
        self.assertEqual(
            self.client.get(f"/api/projects/{self.pid}/pages/1/dewarp").json()[
                "reason"
            ],
            "check_failed",
        )

    def test_upload_is_separate_and_persists_across_reimport(self):
        self.assertEqual(self.upload().status_code, 303)
        project = db.get_project(self.pid)
        reference = Path(project["flatfield_path"])
        self.assertEqual(reference.parent, self.book / "calibration")
        self.assertTrue(reference.is_file())
        self.assertIsNone(project["flatfield_page"])
        self.assertEqual(db.list_pages(self.pid), [])
        import_images(self.pid, QuietContext())
        import_images(self.pid, QuietContext())
        self.assertEqual(len(db.list_pages(self.pid)), 1)
        self.assertTrue(reference.exists())
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/calibration/preview").status_code,
            200,
        )

    def test_remove_does_not_change_book_pages_or_original_photo(self):
        import_images(self.pid, QuietContext())
        original = (self.source / "page.jpg").read_bytes()
        self.upload()
        reference = Path(db.get_project(self.pid)["flatfield_path"])
        response = self.client.post(
            f"/projects/{self.pid}/calibration/remove", follow_redirects=False
        )
        self.assertEqual(response.status_code, 303)
        self.assertFalse(reference.exists())
        self.assertEqual(len(db.list_pages(self.pid)), 1)
        self.assertEqual((self.source / "page.jpg").read_bytes(), original)
        self.assertEqual(db.get_project(self.pid)["flatfield_path"], "")
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/calibration/preview").status_code,
            404,
        )

    def test_reference_in_camera_folder_is_not_imported_even_if_renamed(self):
        contents = image_bytes()
        (self.source / "white-sheet.png").write_bytes(contents)
        (self.source / "renamed-reference.png").write_bytes(contents)
        self.upload(contents)
        import_images(self.pid, QuietContext())
        pages = db.list_pages(self.pid)
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0]["source_name"], "page.jpg")

    def test_invalid_replacement_preserves_previous_reference(self):
        self.upload()
        reference = Path(db.get_project(self.pid)["flatfield_path"])
        original = reference.read_bytes()
        response = self.upload(b"not an image")
        self.assertIn("level=error", response.headers["location"])
        self.assertEqual(reference.read_bytes(), original)

    def test_phone_multi_picture_jpeg_reference_uses_primary_frame(self):
        stream = io.BytesIO()
        primary = Image.new("RGB", (400, 300), (220, 210, 190))
        exif = Image.Exif()
        exif[274] = 6
        primary.save(
            stream,
            "MPO",
            save_all=True,
            append_images=[Image.new("L", (100, 75), 120)],
            exif=exif,
        )
        response = self.upload(stream.getvalue(), name="IMG_phone.JPG")
        self.assertNotIn("level=error", response.headers["location"])
        with Image.open(db.get_project(self.pid)["flatfield_path"]) as stored:
            self.assertEqual(stored.format, "JPEG")
            self.assertEqual(stored.size, (300, 400))
            self.assertEqual(getattr(stored, "n_frames", 1), 1)

    def test_oversize_upload_rejected(self):
        with patch("textbook_scanner.main.MAX_UPLOAD_BYTES", 10):
            response = self.upload()
        # The route rejects the oversized upload before decoding it.
        self.assertIn("level=error", response.headers["location"])
        self.assertEqual(db.get_project(self.pid)["flatfield_path"], "")

    def test_missing_file_and_unknown_book(self):
        response = self.client.post(
            f"/projects/{self.pid}/calibration", follow_redirects=False
        )
        self.assertIn("level=error", response.headers["location"])
        self.assertEqual(self.client.post("/projects/999/calibration").status_code, 404)

    def test_filename_cannot_escape_calibration_folder(self):
        self.upload(name="../../outside.png")
        project = db.get_project(self.pid)
        self.assertEqual(project["flatfield_name"], "outside.png")
        self.assertEqual(
            Path(project["flatfield_path"]),
            self.book / "calibration" / "white-sheet.jpg",
        )
        self.assertFalse((self.root / "outside.png").exists())

    def test_active_job_blocks_reference_changes(self):
        self.upload()
        before = Path(db.get_project(self.pid)["flatfield_path"]).read_bytes()
        db.create_job(self.pid, "process", "")
        for response in (
            self.upload(image_bytes(colour=(180, 180, 180))),
            self.client.post(
                f"/projects/{self.pid}/calibration/remove", follow_redirects=False
            ),
        ):
            self.assertIn("level=error", response.headers["location"])
        self.assertEqual(
            Path(db.get_project(self.pid)["flatfield_path"]).read_bytes(), before
        )

    def test_legacy_reference_is_retained_until_explicitly_replaced(self):
        db.update_project(self.pid, flatfield_page=1)
        self.client.post(
            f"/projects/{self.pid}/settings",
            data={"source_dir": str(self.source)},
        )
        self.assertEqual(db.get_project(self.pid)["flatfield_page"], 1)
        self.upload()
        self.assertIsNone(db.get_project(self.pid)["flatfield_page"])

    def test_external_reference_keeps_every_book_page_in_pdf(self):
        import_images(self.pid, QuietContext())
        self.upload()
        with patch(
            "textbook_scanner.pipeline.preprocess.detect_rotation", return_value=0
        ):
            preprocess_project(self.pid, QuietContext())
        pages = db.list_pages(self.pid)
        self.assertEqual(pages[0]["status"], "preprocessed")
        self.assertIn("reference_wb", pages[0]["flags"])
        self.assertNotIn("auto_wb", pages[0]["flags"])
        build_pdf(self.pid, QuietContext())
        self.assertEqual(len(PdfReader(self.book / "out" / "book_raw.pdf").pages), 1)

    def test_fallback_spreads_store_mapping_and_keep_reference(self):
        self.upload()
        db.update_project(self.pid, split_spreads=1, smart_crop=0)
        import_images(self.pid, QuietContext())
        pages = db.list_pages(self.pid)
        self.assertEqual(len(pages), 2)
        reference = np.full((300, 400, 3), 210, np.uint8)
        for page in pages:
            source = Path(page["source_path"])
            self.assertTrue(geometry_path(source).exists())
            mapped = page_reference(reference, source, True)
            self.assertEqual(mapped.shape[:2], (page["height"], page["width"]))
        preprocess_project(self.pid, QuietContext())
        build_pdf(self.pid, QuietContext())
        self.assertEqual(len(PdfReader(self.book / "out" / "book_raw.pdf").pages), 2)

    def test_different_reference_framing_uses_white_balance_without_blocking(self):
        import_images(self.pid, QuietContext())
        self.upload(image_bytes(size=(300, 400)))
        preprocess_project(self.pid, QuietContext())
        page = db.list_pages(self.pid)[0]
        self.assertEqual(page["status"], "preprocessed")
        self.assertIn("reference_wb_only", page["flags"])
        self.assertNotIn("flatfield", page["flags"])

    def test_old_spread_import_can_use_white_balance_without_geometry(self):
        import_images(self.pid, QuietContext())
        # New single imports now have geometry too; explicitly emulate the
        # older spread source that this backwards-compatibility test covers.
        geometry_path(Path(db.list_pages(self.pid)[0]["source_path"])).unlink()
        db.update_page(
            db.list_pages(self.pid)[0]["id"], flags="split_spread,page_rectified"
        )
        self.upload()
        preprocess_project(self.pid, QuietContext())
        page = db.list_pages(self.pid)[0]
        self.assertEqual(page["status"], "preprocessed")
        self.assertIn("reference_wb_only", page["flags"])
        self.assertNotIn("flatfield", page["flags"])

    def test_small_reference_sheet_does_not_apply_spatial_gains_outside_it(self):
        import_images(self.pid, QuietContext())
        reference = Image.new("RGB", (400, 300), (25, 25, 25))
        white = Image.new("RGB", (140, 160), (220, 210, 190))
        reference.paste(white, (130, 70))
        stream = io.BytesIO()
        reference.save(stream, "PNG")
        self.upload(stream.getvalue())
        preprocess_project(self.pid, QuietContext())
        page = db.list_pages(self.pid)[0]
        self.assertEqual(page["status"], "preprocessed")
        self.assertIn("reference_wb_only", page["flags"])
        self.assertNotIn("flatfield", page["flags"])


class LightCorrectionTests(unittest.TestCase):
    def test_reference_white_point_is_independent_of_framing_and_dark_surroundings(
        self,
    ):
        reference = np.full((500, 300, 3), 25, np.uint8)
        reference[100:400, 70:230] = (180, 210, 240)
        gains = reference_wb_gains(reference)
        corrected = np.rint(np.array([180, 210, 240], np.float32) * gains)
        np.testing.assert_allclose(corrected, [210, 210, 210], atol=1)

    def test_shading_coverage_allows_small_shifts_and_bright_gradients(self):
        reference = np.broadcast_to(
            np.linspace(170, 230, 600, dtype=np.uint8)[None, :, None], (400, 600, 3)
        ).copy()
        reference[:, :20] = 25
        self.assertTrue(reference_covers_page(reference))
        reference[:, :150] = 25
        self.assertFalse(reference_covers_page(reference))

    def test_dark_reference_is_rejected_before_guessing_white_balance(self):
        with self.assertRaisesRegex(ValueError, "too dark"):
            reference_wb_gains(np.full((400, 300, 3), 10, np.uint8))

    def test_reference_reduces_vignetting_and_colour_cast(self):
        x = np.linspace(0.7, 1.0, 600, dtype=np.float32)[None, :, None]
        reference = np.broadcast_to(
            x * np.array([180, 210, 230], np.float32), (400, 600, 3)
        ).astype(np.uint8)
        corrected = apply_flatfield(reference, reference)
        before_cast = np.ptp(reference.mean(axis=(0, 1)))
        after_cast = np.ptp(corrected.mean(axis=(0, 1)))
        self.assertLess(after_cast, before_cast * 0.25)
        self.assertLess(
            corrected[200, 50:550].mean(axis=1).std(),
            reference[200, 50:550].mean(axis=1).std() * 0.25,
        )

    def test_dark_stand_does_not_lower_the_paper_white_point(self):
        reference = np.full((400, 600, 3), 30, np.uint8)
        reference[80:320, 120:480] = (180, 210, 240)
        corrected = apply_flatfield(reference, reference)
        centre = corrected[150:250, 200:400].mean(axis=(0, 1))
        self.assertGreater(float(centre.mean()), 200)
        self.assertLess(float(np.ptp(centre)), 12)

    def test_gain_is_bounded_on_dark_reference(self):
        reference = np.full((200, 300, 3), 220, np.uint8)
        reference[:, :100] = 0
        corrected = apply_flatfield(np.full_like(reference, 50), reference)
        self.assertLessEqual(int(corrected.max()), 93)

    def test_reference_follows_each_rotation_and_page_warp(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "page.jpg"
            reference = (
                np.arange(300 * 400 * 3, dtype=np.uint32)
                .reshape(300, 400, 3)
                .astype(np.uint8)
            )
            for angle, code in (
                (0, None),
                (90, cv2.ROTATE_90_CLOCKWISE),
                (180, cv2.ROTATE_180),
                (270, cv2.ROTATE_90_COUNTERCLOCKWISE),
            ):
                rotated = cv2.rotate(reference, code) if code is not None else reference
                h, w = rotated.shape[:2]
                quad = np.array(
                    [[20, 20], [w - 20, 30], [w - 30, h - 20], [30, h - 30]], np.float32
                )
                save_geometry(
                    source,
                    {
                        "frame_size": [400, 300],
                        "rotation": angle,
                        "quad": quad.tolist(),
                        "aspect": 1.4,
                    },
                )
                mapped = page_reference(reference, source, True)
                np.testing.assert_array_equal(
                    mapped, warp_spread_page(rotated, quad, 1.4)
                )

    def test_reference_follows_fallback_crop(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "page.jpg"
            reference = (
                np.arange(300 * 400 * 3, dtype=np.uint32)
                .reshape(300, 400, 3)
                .astype(np.uint8)
            )
            save_geometry(
                source,
                {"frame_size": [400, 300], "rotation": 180, "crop": [40, 25, 190, 260]},
            )
            np.testing.assert_array_equal(
                page_reference(reference, source, True),
                cv2.rotate(reference, cv2.ROTATE_180)[25:260, 40:190],
            )

    def test_level_page_lighting_reduces_shading_while_preserving_color(self):
        x = np.linspace(0.65, 1.0, 400, dtype=np.float32)[None, :, None]
        page = np.broadcast_to(x * 230.0, (500, 400, 3)).astype(np.uint8).copy()
        page[180:260, 140:260] = (30, 50, 210)
        leveled = level_page_lighting(page)
        self.assertLess(
            float(leveled[50, 20:380].mean(axis=1).std()),
            float(page[50, 20:380].mean(axis=1).std()) * 0.45,
        )
        patch_color = leveled[200:240, 160:240].mean(axis=(0, 1))
        self.assertGreater(float(patch_color[2]), float(patch_color[0]) + 100)
        dark = np.zeros((120, 100, 3), np.uint8)
        np.testing.assert_array_equal(level_page_lighting(dark), dark)

    def test_level_page_lighting_soft_shoulder_prevents_highlight_clipping(self):
        h, w = 500, 400
        x = np.linspace(0.70, 1.0, w, dtype=np.float32)[None, :, None]
        page = np.broadcast_to(x * 250.0, (h, w, 3)).astype(np.uint8).copy()
        page[80:140, 120:220] = (255, 255, 255)
        page[220:280, 120:220] = (20, 25, 30)
        leveled = level_page_lighting(page)
        self.assertLessEqual(int(leveled.max()), 250)
        gray = cv2.cvtColor(leveled, cv2.COLOR_BGR2GRAY)
        self.assertGreaterEqual(float(np.percentile(gray, 85)), 230.0)
        self.assertLess(float(np.mean(gray[220:280, 120:220])), 80.0)


class LevelLightingSettingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="textbook-level-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paths = patch.multiple(
            settings,
            APP_ROOT=self.root,
            DATA_DIR=self.root / "data",
            PROJECTS_DIR=self.root / "projects",
            DB_PATH=self.root / "data" / "app.db",
            LOG_DIR=self.root / "data" / "logs",
        )
        self.paths.start()
        self.addCleanup(self.paths.stop)
        self.client = self.enterContext(TestClient(app))
        self.source = self.root / "camera"
        self.source.mkdir()
        (self.source / "page.jpg").write_bytes(image_bytes(colour=(210, 205, 195)))
        self.pid = db.create_project(
            "Level test", "", str(self.source), page_size="auto"
        )
        db.update_project(self.pid, auto_rotate=0, smart_dewarp=0)

    def test_level_lighting_defaults_on_toggles_and_skips_after_flatfield(self):
        self.assertEqual(db.get_project(self.pid)["level_lighting"], 1)
        import_images(self.pid, QuietContext())
        preprocess_project(self.pid, QuietContext())
        self.assertIn("leveled_lighting", db.list_pages(self.pid)[0]["flags"])

        # Full matching flatfield skips level_page_lighting to avoid double correction.
        self.client.post(
            f"/projects/{self.pid}/calibration",
            files={"white_sheet": ("ws.png", image_bytes(), "image/png")},
            follow_redirects=False,
        )
        preprocess_project(self.pid, QuietContext())
        flags = db.list_pages(self.pid)[0]["flags"]
        self.assertIn("flatfield", flags)
        self.assertNotIn("leveled_lighting", flags)

        # Unchecking disables it.
        self.client.post(
            f"/projects/{self.pid}/settings",
            data={"source_dir": str(self.source)},
        )
        self.assertEqual(db.get_project(self.pid)["level_lighting"], 0)


if __name__ == "__main__":
    unittest.main()
