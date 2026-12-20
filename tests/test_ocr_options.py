"""OCR parallelism options are conservative and output-neutral by design."""

from __future__ import annotations

import unittest
from pathlib import Path

from textbook_scanner.pipeline.ocr import ocr_options, ocr_worker_count


class OcrOptionsTests(unittest.TestCase):
    def test_tesseract_uses_a_capped_thread_pool(self):
        self.assertEqual(ocr_worker_count("tesseract", cpu_count=16), 4)
        self.assertEqual(ocr_worker_count("tesseract", cpu_count=2), 2)
        self.assertEqual(ocr_worker_count("tesseract", cpu_count=1), 1)

    def test_rapidocr_uses_a_smaller_cap_for_model_memory(self):
        self.assertEqual(
            ocr_worker_count("rapidocr", cpu_count=16, platform="win32"), 2
        )
        self.assertEqual(
            ocr_worker_count("rapidocr", cpu_count=16, platform="linux"), 2
        )
        self.assertEqual(
            ocr_worker_count("rapidocr", cpu_count=1, platform="win32"), 1
        )

    def test_macos_rapidocr_uses_process_workers_with_a_safe_cap(self):
        # macOS CoreML: threaded OCRmyPDF workers serialize behind one shared
        # engine lock, so worker processes run in parallel instead. Three
        # workers is the safe default for 16 GB Apple Silicon (~2.5-3 GB each).
        self.assertEqual(
            ocr_worker_count("rapidocr", cpu_count=16, platform="darwin"), 3
        )
        self.assertEqual(
            ocr_worker_count("rapidocr", cpu_count=2, platform="darwin"), 2
        )
        self.assertEqual(
            ocr_worker_count("rapidocr", cpu_count=1, platform="darwin"), 1
        )
        # Tesseract keeps its existing thread pool on macOS.
        self.assertEqual(
            ocr_worker_count("tesseract", cpu_count=16, platform="darwin"), 4
        )

    def test_tesseract_options_are_lossless_and_threaded(self):
        options = ocr_options(
            "tesseract", ["deu"], Path("book.txt"), cpu_count=16, platform="darwin"
        )
        self.assertEqual(options["output_type"], "pdf")
        self.assertEqual(options["optimize"], 1)
        self.assertIs(options["use_threads"], True)
        self.assertEqual(options["jobs"], 4)
        self.assertEqual(options["language"], ["deu"])
        self.assertEqual(options["sidecar"], "book.txt")
        self.assertNotIn("ocr_engine", options)

    def test_rapidocr_options_select_the_bundled_engine(self):
        options = ocr_options(
            "rapidocr",
            ["deu", "eng"],
            Path("book.txt"),
            cpu_count=16,
            platform="win32",
        )
        self.assertEqual(options["optimize"], 1)
        self.assertIs(options["use_threads"], True)
        self.assertEqual(options["jobs"], 2)
        self.assertEqual(options["ocr_engine"], "rapidocr")
        self.assertIn("rapidocr_model_dir", options)

    def test_macos_rapidocr_options_use_process_workers(self):
        options = ocr_options(
            "rapidocr", ["deu"], Path("book.txt"), cpu_count=10, platform="darwin"
        )
        self.assertEqual(options["optimize"], 1)
        self.assertIs(options["use_threads"], False)
        self.assertEqual(options["jobs"], 3)
        self.assertEqual(options["ocr_engine"], "rapidocr")
        self.assertIn("rapidocr_model_dir", options)


if __name__ == "__main__":
    unittest.main()
