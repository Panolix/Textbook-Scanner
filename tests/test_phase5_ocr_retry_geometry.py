"""Regression test for phase 5: OCR retry preserves the existing page canvas."""

from __future__ import annotations

import json
import math
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fpdf import FPDF
from PIL import Image
from pypdf import PdfReader

from textbook_scanner import db, settings
from textbook_scanner.pipeline.build_pdf import build_pdf, write_image_pdf
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.ocr import run_ocr
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.provenance import dewarp_paths, file_hash, write_json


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


def content_matrix(page) -> tuple[float, float, float, float]:
    data = page.get_contents().get_data()
    match = re.search(rb"([0-9.]+) 0 0 ([0-9.]+) ([0-9.]+) ([0-9.]+) cm", data)
    if not match:
        raise AssertionError(f"image matrix not found in {data!r}")
    return tuple(float(value) for value in match.groups())


class Phase5Tests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-phase5-")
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
        Image.new("RGB", (600, 800), (245, 245, 245)).save(self.camera / "01.jpg")
        self.ctx = QuietCtx()

    def prepare_book(self) -> tuple[int, Path]:
        pid = db.create_project(
            "Retry geometry", "", str(self.camera), page_size="custom"
        )
        db.update_project(
            pid,
            page_width_mm=195,
            page_height_mm=260,
            auto_rotate=0,
            auto_wb=0,
            smart_crop=0,
            split_spreads=0,
            dewarp=0,
            smart_dewarp=0,
            level_lighting=0,
            glare_reduction=0,
            dpi=150,
            first_printed_page=10,
        )
        import_images(pid, self.ctx)
        preprocess_project(pid, self.ctx)
        build_pdf(pid, self.ctx)
        book = Path(db.get_project(pid)["root_dir"])
        return pid, book

    def preserving_engine(
        self,
        main_texts: list[str],
        retry_texts: list[str],
        calls: list,
        *,
        wrong_retry_box: bool = False,
    ):
        def engine(source, destination, sidecar, *_args, **_kwargs):
            source_path = Path(source)
            source_reader = PdfReader(source_path)
            boxes = [
                (float(page.mediabox.width), float(page.mediabox.height))
                for page in source_reader.pages
            ]
            is_retry = source_path.parent.name == "retry"
            calls.append((is_retry, boxes, source_reader, source_path))
            texts = retry_texts if is_retry else main_texts
            pdf = FPDF(unit="pt")
            for index, (width, height) in enumerate(boxes):
                if is_retry and wrong_retry_box:
                    width += 40
                pdf.add_page(format=(width, height))
                pdf.set_font("Helvetica", size=12)
                text = texts[index] if index < len(texts) else ""
                if text:
                    pdf.text(20, 20, text)
            pdf.output(str(destination))
            output_reader = PdfReader(destination)
            calls_out = [
                (float(page.mediabox.width), float(page.mediabox.height))
                for page in output_reader.pages
            ]
            calls[-1] = (*calls[-1], calls_out)
            Path(sidecar).write_text("\f".join(texts[: len(boxes)]), encoding="utf-8")

        return engine

    def add_before_fixture(
        self, book: Path, page, *, size: tuple[int, int] = (560, 800)
    ) -> Path:
        before, report = dewarp_paths(book, page)
        Image.new("RGB", size, (240, 240, 240)).save(before, "JPEG")
        write_json(
            report,
            {
                "status": "accepted",
                "reason": "syntheticdoc_unwarp_accepted",
                "metrics": {"margin": 0.06},
                "before_hash": file_hash(before),
            },
        )
        return before

    def test_syntheticdoc_aspect_mismatch_retry_keeps_mediabox_and_fits_image(self):
        pid, book = self.prepare_book()
        page = db.list_pages(pid)[0]
        raw_pdf = book / "out/book_raw.pdf"
        raw_box = tuple(float(v) for v in PdfReader(raw_pdf).pages[0].mediabox)
        self.add_before_fixture(book, page, size=(560, 800))
        db.update_page(
            page["id"],
            flags="single_page,smart_dewarped",
            expected_phrases='["search phrase"]',
        )

        calls: list = []
        engine = self.preserving_engine(["wrong phrase"], ["search phrase"], calls)
        with patch("textbook_scanner.pipeline.ocr.ocr_document", side_effect=engine):
            run_ocr(pid, self.ctx)
        self.assertEqual([call[0] for call in calls], [False, True])
        target_box = calls[0][4][0]
        retry_box = calls[1][1][0]
        self.assertEqual(retry_box, target_box)
        self.assertAlmostEqual(retry_box[0], raw_box[2], places=2)
        self.assertAlmostEqual(retry_box[1], raw_box[3], places=2)
        # The retry image is placed aspect-preservingly inside the exact target box.
        retry_page = calls[1][2].pages[0]
        image_width, image_height, x_offset, y_offset = content_matrix(retry_page)
        box_width = retry_box[0]
        box_height = retry_box[1]
        self.assertAlmostEqual(image_height, box_height, places=2)
        self.assertAlmostEqual(image_width / image_height, 560 / 800, places=2)
        self.assertLessEqual(image_width, box_width + 1e-3)
        self.assertAlmostEqual(x_offset, (box_width - image_width) / 2, places=2)
        self.assertAlmostEqual(y_offset, 0.0, places=2)

        final = PdfReader(book / "out/book.pdf")
        self.assertEqual(len(final.pages), 1)
        self.assertEqual(
            tuple(float(v) for v in final.pages[0].mediabox),
            (0.0, 0.0, retry_box[0], retry_box[1]),
        )
        self.assertIn("search phrase", final.pages[0].extract_text())
        self.assertEqual(final.page_labels, ["10"])
        report = json.loads((book / "out/report.json").read_text(encoding="utf-8"))
        self.assertTrue(report["pages"][0]["used_before_curl"])

    def test_identical_dimensions_path_fills_page_without_padding(self):
        pid, book = self.prepare_book()
        page = db.list_pages(pid)[0]
        with Image.open(page["work_path"]) as image:
            work_size = image.size
        self.add_before_fixture(book, page, size=work_size)
        db.update_page(
            page["id"],
            flags="single_page,smart_dewarped",
            expected_phrases='["search phrase"]',
        )
        calls: list = []
        engine = self.preserving_engine(["wrong phrase"], ["search phrase"], calls)
        with patch("textbook_scanner.pipeline.ocr.ocr_document", side_effect=engine):
            run_ocr(pid, self.ctx)
        retry_box = calls[1][1][0]
        retry_page = calls[1][2].pages[0]
        image_width, image_height, x_offset, y_offset = content_matrix(retry_page)
        self.assertAlmostEqual(image_width, retry_box[0], delta=0.01)
        self.assertAlmostEqual(image_height, retry_box[1], delta=0.01)
        self.assertAlmostEqual(x_offset, 0.0, delta=0.01)
        self.assertAlmostEqual(y_offset, 0.0, delta=0.01)

    def test_retry_failure_and_wrong_geometry_keep_previous_pdf(self):
        pid, book = self.prepare_book()
        page = db.list_pages(pid)[0]
        self.add_before_fixture(book, page)
        db.update_page(
            page["id"],
            flags="single_page,smart_dewarped",
            expected_phrases='["search phrase"]',
        )
        output_pdf = book / "out/book.pdf"
        output_pdf.write_bytes(b"previous good PDF")

        # Retry returns text but still misses the expected phrase.
        with patch(
            "textbook_scanner.pipeline.ocr.ocr_document",
            side_effect=self.preserving_engine(["wrong phrase"], ["still wrong"], []),
        ):
            with self.assertRaisesRegex(RuntimeError, "Expected phrases are missing"):
                run_ocr(pid, QuietCtx(cache=False))
        self.assertEqual(output_pdf.read_bytes(), b"previous good PDF")

        # Retry page geometry changes despite the request: publication stays blocked.
        with patch(
            "textbook_scanner.pipeline.ocr.ocr_document",
            side_effect=self.preserving_engine(
                ["wrong phrase"], ["search phrase"], [], wrong_retry_box=True
            ),
        ):
            with self.assertRaisesRegex(
                RuntimeError, "OCR retry changed page dimensions"
            ):
                run_ocr(pid, QuietCtx(cache=False))
        self.assertEqual(output_pdf.read_bytes(), b"previous good PDF")

    def test_write_image_pdf_target_boxes_for_portrait_and_landscape(self):
        pid, _ = self.prepare_book()
        project = db.get_project(pid)
        portrait = self.root / "portrait.jpg"
        landscape = self.root / "landscape.jpg"
        Image.new("RGB", (500, 900), (250, 250, 250)).save(portrait)
        Image.new("RGB", (1100, 500), (250, 250, 250)).save(landscape)
        boxes = [(600.0, 800.0), (800.0, 600.0)]
        destination = self.root / "layout.pdf"
        write_image_pdf(destination, project, [portrait, landscape], page_boxes=boxes)
        reader = PdfReader(destination)
        self.assertEqual(
            [tuple(float(v) for v in page.mediabox) for page in reader.pages],
            [(0.0, 0.0, 600.0, 800.0), (0.0, 0.0, 800.0, 600.0)],
        )
        for page, (width_px, height_px), (box_w, box_h) in zip(
            reader.pages, [(500, 900), (1100, 500)], boxes, strict=True
        ):
            image_width, image_height, x_offset, y_offset = content_matrix(page)
            self.assertAlmostEqual(
                image_width / image_height, width_px / height_px, places=3
            )
            self.assertLessEqual(image_width, box_w + 1e-3)
            self.assertLessEqual(image_height, box_h + 1e-3)
            self.assertTrue(
                math.isclose(image_width, box_w, abs_tol=1e-2)
                or math.isclose(image_height, box_h, abs_tol=1e-2)
            )
            self.assertAlmostEqual(x_offset, (box_w - image_width) / 2, places=3)
            self.assertAlmostEqual(y_offset, (box_h - image_height) / 2, places=3)


if __name__ == "__main__":
    unittest.main()
