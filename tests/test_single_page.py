"""Single-photo page geometry through the real import/preprocess/PDF pipeline."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image
from pypdf import PdfReader

from textbook_scanner import db, settings
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.calibration import (
    geometry_path,
    page_reference,
    store_reference,
)
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.orientation import apply_rotation
from textbook_scanner.pipeline.page_geometry import find_page_quad
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.pipeline.spread import quad_aspect, warp_spread_page


class QuietContext:
    def log(self, message):
        pass

    def progress(self, percent, message=None):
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


class SinglePageTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="textbook-single-")
        )
        self.root = Path(self.temp)
        self.enterContext(
            patch.multiple(
                settings,
                APP_ROOT=self.root,
                DATA_DIR=self.root / "data",
                PROJECTS_DIR=self.root / "projects",
                DB_PATH=self.root / "data" / "app.db",
                LOG_DIR=self.root / "data" / "logs",
            )
        )
        db.init_db()
        self.camera = self.root / "camera"
        self.camera.mkdir()
        self.photo = single_photo()
        Image.fromarray(cv2.cvtColor(self.photo, cv2.COLOR_BGR2RGB)).save(
            self.camera / "single.png"
        )

    def make_book(self, size="custom", width=195, height=260):
        pid = db.create_project("Single page", "", str(self.camera), page_size=size)
        db.update_project(
            pid,
            page_width_mm=width if size == "custom" else None,
            page_height_mm=height if size == "custom" else None,
            auto_rotate=0,
            smart_crop=1,
            split_spreads=0,
        )
        return pid

    def output_size(self, pid):
        import_images(pid, QuietContext())
        preprocess_project(pid, QuietContext())
        build_pdf(pid, QuietContext())
        book = Path(db.get_project(pid)["root_dir"])
        reader = PdfReader(book / "out" / "book_raw.pdf")
        self.assertEqual(len(reader.pages), 1)
        page = reader.pages[0]
        return float(page.mediabox.width) * 25.4 / 72, float(
            page.mediabox.height
        ) * 25.4 / 72

    def test_custom_single_page_pdf_has_requested_dimensions(self):
        width, height = self.output_size(self.make_book())
        self.assertAlmostEqual(width, 195, delta=0.6)
        self.assertAlmostEqual(height, 260, delta=0.6)

    def test_custom_square_landscape_and_narrow_formats(self):
        for expected_width, expected_height in (
            (210, 210),
            (260, 195),
            (100, 500),
            (500, 100),
        ):
            with self.subTest(size=(expected_width, expected_height)):
                width, height = self.output_size(
                    self.make_book(width=expected_width, height=expected_height)
                )
                self.assertAlmostEqual(width, expected_width, delta=0.6)
                self.assertAlmostEqual(height, expected_height, delta=0.6)

    def test_auto_uses_measured_single_quad_proportions(self):
        measured = quad_aspect(find_page_quad(self.photo))
        width, height = self.output_size(self.make_book(size="auto"))
        self.assertAlmostEqual(height / width, measured, delta=0.002)
        self.assertAlmostEqual(max(width, height), 297, delta=0.001)

    def test_named_size_keeps_landscape_orientation(self):
        rotated = apply_rotation(self.photo, 90)
        Image.fromarray(cv2.cvtColor(rotated, cv2.COLOR_BGR2RGB)).save(
            self.camera / "single.png"
        )
        width, height = self.output_size(self.make_book(size="a4"))
        self.assertAlmostEqual(width, 297, delta=0.6)
        self.assertAlmostEqual(height, 210, delta=0.6)

    def test_rectified_pages_keep_edge_content_and_skip_second_geometry_pass(self):
        pid = self.make_book()
        db.update_project(pid, dewarp=1)
        import_images(pid, QuietContext())
        page = db.list_pages(pid)[0]
        self.assertIn("page_rectified", page["flags"])
        self.assertTrue(geometry_path(Path(page["source_path"])).exists())
        with (
            patch("textbook_scanner.pipeline.preprocess.dewarp_page") as dewarp,
            patch("textbook_scanner.pipeline.preprocess.deskew") as deskew,
        ):
            preprocess_project(pid, QuietContext())
            first = Path(db.list_pages(pid)[0]["work_path"]).read_bytes()
            preprocess_project(pid, QuietContext())
            self.assertEqual(
                first, Path(db.list_pages(pid)[0]["work_path"]).read_bytes()
            )
            dewarp.assert_not_called()
            deskew.assert_not_called()
        with Image.open(db.list_pages(pid)[0]["work_path"]) as result:
            pixels = np.asarray(result)
        red = (pixels[..., 0] > 150) & (pixels[..., 1] < 100) & (pixels[..., 2] < 100)
        blue = (pixels[..., 2] > 150) & (pixels[..., 0] < 100) & (pixels[..., 1] < 100)
        self.assertGreater(int(red.sum()), 100)
        self.assertGreater(int(blue.sum()), 100)

    def test_rotations_and_reference_use_the_original_camera_coordinates(self):
        for angle in (0, 90, 180, 270):
            with self.subTest(angle=angle):
                captured = apply_rotation(self.photo, (360 - angle) % 360)
                Image.fromarray(cv2.cvtColor(captured, cv2.COLOR_BGR2RGB)).save(
                    self.camera / "single.png"
                )
                pid = self.make_book()
                db.update_project(pid, auto_rotate=1)
                with patch(
                    "textbook_scanner.pipeline.import_images.detect_rotation",
                    return_value=angle,
                ):
                    import_images(pid, QuietContext())
                page = db.list_pages(pid)[0]
                metadata = json.loads(
                    geometry_path(Path(page["source_path"])).read_text()
                )
                self.assertEqual(
                    metadata["frame_size"], [captured.shape[1], captured.shape[0]]
                )
                self.assertEqual(metadata["rotation"], angle)
                h, w = captured.shape[:2]
                reference = np.broadcast_to(
                    np.linspace(170, 230, w, dtype=np.uint8)[None, :, None], (h, w, 3)
                ).copy()
                mapped = page_reference(reference, Path(page["source_path"]), True)
                expected = warp_spread_page(
                    apply_rotation(reference, angle),
                    np.asarray(metadata["quad"], np.float32),
                    metadata["aspect"],
                )
                np.testing.assert_array_equal(mapped, expected)
                stream = io.BytesIO()
                Image.fromarray(reference).save(stream, "PNG")
                reference_path = store_reference(
                    Path(db.get_project(pid)["root_dir"]), stream.getvalue()
                )
                db.update_project(pid, flatfield_path=str(reference_path))
                with patch(
                    "textbook_scanner.pipeline.preprocess.detect_rotation"
                ) as rotation_check:
                    preprocess_project(pid, QuietContext())
                    rotation_check.assert_not_called()
                flags = db.list_pages(pid)[0]["flags"]
                self.assertIn("reference_wb", flags)
                self.assertIn("page_rectified", flags)
                self.assertNotIn("error", flags)

    def test_crop_disabled_keeps_full_frame_and_does_not_detect_page(self):
        pid = self.make_book()
        db.update_project(pid, smart_crop=0)
        with (
            patch(
                "textbook_scanner.pipeline.import_images.find_page_quad"
            ) as import_quad,
            patch(
                "textbook_scanner.pipeline.preprocess.find_page_quad"
            ) as process_quad,
            patch("textbook_scanner.pipeline.preprocess.deskew") as deskew,
        ):
            import_images(pid, QuietContext())
            preprocess_project(pid, QuietContext())
            import_quad.assert_not_called()
            process_quad.assert_not_called()
            deskew.assert_not_called()
        page = db.list_pages(pid)[0]
        self.assertEqual((page["width"], page["height"]), (1200, 1100))
        self.assertNotIn("page_rectified", page["flags"])

    def test_uncertain_edge_keeps_full_frame_even_after_another_page(self):
        # A dark frame with a circular bright object is deliberately not paper.
        uncertain = np.full((1100, 1200, 3), 25, np.uint8)
        cv2.circle(uncertain, (600, 550), 250, (240, 240, 240), -1)
        Image.fromarray(uncertain).save(self.camera / "z_uncertain.png")
        pid = self.make_book()
        import_images(pid, QuietContext())
        preprocess_project(pid, QuietContext())
        second = db.list_pages(pid)[1]
        self.assertEqual((second["width"], second["height"]), (1200, 1100))
        self.assertIn("low_edge_confidence", second["flags"])
        self.assertNotIn("fixed_template", second["flags"])

    def test_original_jpeg_passthrough_records_upright_dimensions_and_normalises_exif(self):
        (self.camera / "single.png").unlink()
        photo = self.camera / "single.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (800, 600), "white").save(photo, exif=exif)
        pid = self.make_book(size="auto")
        db.update_project(pid, smart_crop=0)
        import_images(pid, QuietContext())
        page = db.list_pages(pid)[0]
        db.update_page(
            page["id"], width=800, height=600
        )  # Previously imported dimensions.
        import_images(pid, QuietContext())
        page = db.list_pages(pid)[0]
        self.assertEqual((page["width"], page["height"]), (600, 800))
        source_path = Path(page["source_path"])
        with Image.open(source_path) as stored:
            # Transposed pixels are written upright with no stale orientation tag.
            self.assertEqual(stored.size, (600, 800))
            self.assertEqual(stored.getexif().get(0x0112, 1), 1)

    def test_legacy_raw_single_page_is_reprocessed_without_reimport(self):
        pid = self.make_book()
        import_images(pid, QuietContext())
        page = db.list_pages(pid)[0]
        # Emulate a source copied by the old single-page importer.
        Image.fromarray(cv2.cvtColor(self.photo, cv2.COLOR_BGR2RGB)).save(
            page["source_path"], "JPEG", quality=95
        )
        geometry_path(Path(page["source_path"])).unlink()
        db.update_page(page["id"], flags="rotated:180", width=1200, height=1100)
        # Legacy imports also predate the import-settings snapshot. Do not leave
        # a modern revision attached to a deliberately emulated old source.
        db.update_project(pid, auto_rotate=1, dewarp=1, import_config="")
        with (
            patch(
                "textbook_scanner.pipeline.preprocess.detect_rotation", return_value=0
            ) as rotation,
            patch("textbook_scanner.pipeline.preprocess.dewarp_page") as dewarp,
        ):
            preprocess_project(pid, QuietContext())
            first = Path(db.list_pages(pid)[0]["work_path"]).read_bytes()
            preprocess_project(pid, QuietContext())
            self.assertEqual(
                first, Path(db.list_pages(pid)[0]["work_path"]).read_bytes()
            )
            self.assertEqual(rotation.call_count, 2)
            dewarp.assert_not_called()
        build_pdf(pid, QuietContext())
        reader = PdfReader(
            Path(db.get_project(pid)["root_dir"]) / "out" / "book_raw.pdf"
        )
        self.assertAlmostEqual(
            float(reader.pages[0].mediabox.width) * 25.4 / 72, 195, delta=0.6
        )

    def test_a4_single_page_pdf_has_requested_dimensions(self):
        width, height = self.output_size(self.make_book(size="a4"))
        self.assertAlmostEqual(width, 210, delta=0.6)
        self.assertAlmostEqual(height, 297, delta=0.6)

    def test_a5_single_page_pdf_has_requested_dimensions_at_low_resolution(self):
        width, height = self.output_size(self.make_book(size="a5"))
        self.assertAlmostEqual(width, 148, delta=0.2)
        self.assertAlmostEqual(height, 210, delta=0.001)


if __name__ == "__main__":
    unittest.main()
