import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from textbook_scanner.ocr_progress import FileProgress


class ProgressTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows file-sharing regression")
    def test_a_ui_read_lock_cannot_abort_ocr_progress_reporting(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "progress.json"
            path.write_text("{}", encoding="utf-8")
            with patch.dict(os.environ, {"TEXTBOOK_SCANNER_OCR_PROGRESS": str(path)}):
                progress = FileProgress(total=100, desc="OCR", unit="page")
                with path.open("rb"):
                    progress.update(1)
                progress.update(1)
                self.assertIn('"current": 2', path.read_text(encoding="utf-8"))

    def test_disabled_progress_does_not_write_snapshots(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "progress.json"
            with patch.dict(os.environ, {"TEXTBOOK_SCANNER_OCR_PROGRESS": str(path)}):
                progress = FileProgress(
                    total=100, desc="OCR", unit="page", disable=True
                )
                progress.update(1)
                progress.update(completed=50)
            self.assertFalse(path.exists())

    def test_out_of_order_completed_counts_stay_monotonic(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "progress.json"
            with patch.dict(os.environ, {"TEXTBOOK_SCANNER_OCR_PROGRESS": str(path)}):
                progress = FileProgress(total=260, desc="OCR", unit="page")
                progress.update(completed=253)
                progress.update(completed=246)
                self.assertIn('"current": 253', path.read_text(encoding="utf-8"))
                progress.update(completed=260)
                self.assertIn('"current": 260', path.read_text(encoding="utf-8"))
