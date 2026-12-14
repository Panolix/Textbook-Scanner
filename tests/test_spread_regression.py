"""Opt-in full OCR regression on the local, gitignored camera fixture."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageOps
from pypdf import PdfReader

from textbook_scanner import db, settings
from textbook_scanner.jobs import JobContext
from textbook_scanner.main import run_full_pipeline
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.spread import spread_page_quads

FIXTURE = Path(__file__).resolve().parents[1] / "testdata" / "spread" / "DSCF3529.JPG"


@unittest.skipUnless(
    os.environ.get("TEXTBOOK_SCANNER_REGRESSION") == "1" and FIXTURE.is_file(),
    "Set TEXTBOOK_SCANNER_REGRESSION=1 with the local spread fixture present",
)
class SpreadRegressionTests(unittest.TestCase):
    def test_full_fixture_pipeline_retains_geometry_and_searchable_text(self):
        # Retain the installed model directories; isolate only writable state.
        with tempfile.TemporaryDirectory(prefix="textbook-fixture-") as directory:
            root = Path(directory)
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data" / "app.db",
                LOG_DIR=root / "data" / "logs",
            ):
                db.init_db()
                pid = db.create_project(
                    "Fixture regression", "Test", str(FIXTURE.parent), page_size="auto"
                )
                db.update_project(
                    pid,
                    split_spreads=1,
                    auto_rotate=1,
                    auto_wb=1,
                    smart_crop=1,
                    dewarp=0,
                    ocr_engine="rapidocr",
                    dpi=300,
                )
                book = Path(db.get_project(pid)["root_dir"])
                log = book / "logs" / "regression.log"
                job = db.create_job(pid, "process", str(log))
                ctx = JobContext(job, log)
                import_images(pid, ctx)
                run_full_pipeline(pid, ctx)
                pages = db.list_pages(pid)
                self.assertEqual(len(pages), 2)
                self.assertTrue(
                    all("page_rectified" in page["flags"] for page in pages)
                )
                reader = PdfReader(book / "out" / "book.pdf")
                self.assertEqual(len(reader.pages), 2)
                text = [page.extract_text() or "" for page in reader.pages]
                self.assertGreater(sum(map(len, text)), 4000)
                self.assertRegex(text[0], r"\b18\b")
                self.assertRegex(text[1], r"\b19\b")
                for page in reader.pages:
                    # Curved-boundary rectification preserves the real outer
                    # paper margins (measured fixture ratio ~1.399); the older
                    # straight-edge fit clipped a few millimetres off the side.
                    self.assertAlmostEqual(
                        float(page.mediabox.width) * 25.4 / 72, 212.3, delta=1.0
                    )
                    self.assertAlmostEqual(
                        float(page.mediabox.height) * 25.4 / 72, 297.0, delta=1.0
                    )

    def test_single_photographic_page_has_custom_shape_and_searchable_text(self):
        # Isolate one actual photographed page from the spread. This is not a
        # substitute for a new standalone capture, but exercises real content.
        with Image.open(FIXTURE) as photo:
            bgr = cv2.cvtColor(
                np.asarray(ImageOps.exif_transpose(photo).convert("RGB")),
                cv2.COLOR_RGB2BGR,
            )
        bgr = cv2.rotate(bgr, cv2.ROTATE_180)
        left = spread_page_quads(bgr)[0]
        gutter = int(round((left[1, 0] + left[2, 0]) / 2))
        with tempfile.TemporaryDirectory(
            prefix="textbook-single-fixture-"
        ) as directory:
            root = Path(directory)
            camera = root / "camera"
            camera.mkdir()
            Image.fromarray(cv2.cvtColor(bgr[:, :gutter], cv2.COLOR_BGR2RGB)).save(
                camera / "single.jpg", "JPEG", quality=95
            )
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data" / "app.db",
                LOG_DIR=root / "data" / "logs",
            ):
                db.init_db()
                pid = db.create_project(
                    "Photographic single-page regression",
                    "Test",
                    str(camera),
                    page_size="custom",
                )
                db.update_project(
                    pid,
                    page_width_mm=195,
                    page_height_mm=260,
                    split_spreads=0,
                    auto_rotate=0,
                    smart_crop=1,
                    dewarp=1,
                    ocr_engine="rapidocr",
                    auto_wb=1,
                    dpi=300,
                )
                book = Path(db.get_project(pid)["root_dir"])
                log = book / "logs" / "regression.log"
                ctx = JobContext(db.create_job(pid, "process", str(log)), log)
                import_images(pid, ctx)
                run_full_pipeline(pid, ctx)
                pages = db.list_pages(pid)
                self.assertEqual(len(pages), 1)
                flags = pages[0]["flags"].split(",")
                self.assertIn("page_rectified", flags)
                self.assertNotIn("dewarped", flags)
                reader = PdfReader(book / "out" / "book.pdf")
                self.assertEqual(len(reader.pages), 1)
                text = reader.pages[0].extract_text() or ""
                self.assertGreater(len(text), 1500)
                self.assertRegex(text, r"\b18\b")
                self.assertAlmostEqual(
                    float(reader.pages[0].mediabox.width) * 25.4 / 72, 195, delta=0.2
                )
                self.assertAlmostEqual(
                    float(reader.pages[0].mediabox.height) * 25.4 / 72, 260, delta=0.001
                )


if __name__ == "__main__":
    unittest.main()
