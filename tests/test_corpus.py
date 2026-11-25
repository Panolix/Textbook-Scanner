"""A clean clone can test real OCR on original, redistributable layout fixtures."""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader
from textbook_scanner import db, settings
from textbook_scanner.jobs import JobContext
from textbook_scanner.main import run_full_pipeline
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.qa import phrase_check


@unittest.skipUnless(
    os.environ.get("TEXTBOOK_SCANNER_CORPUS") == "1", "Opt-in synthetic OCR corpus"
)
class CorpusTests(unittest.TestCase):
    def test_original_layout_corpus_has_searchable_ground_truth(self):
        spec = importlib.util.spec_from_file_location(
            "make_corpus",
            Path(__file__).resolve().parents[1] / "scripts/make_corpus.py",
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pages = module.create_corpus(root / "camera")
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                db.init_db()
                pid = db.create_project(
                    "Synthetic corpus", "CC0", str(root / "camera"), page_size="a4"
                )
                db.update_project(
                    pid,
                    auto_rotate=0,
                    smart_crop=0,
                    smart_dewarp=0,
                    ocr_engine="rapidocr",
                )
                book = Path(db.get_project(pid)["root_dir"])
                job = db.create_job(pid, "process", str(book / "logs/corpus.log"))
                ctx = JobContext(job, book / "logs/corpus.log")
                import_images(pid, ctx)
                run_full_pipeline(pid, ctx)
                reader = PdfReader(book / "out/book.pdf")
                self.assertEqual(len(reader.pages), 3)
                by_name = {page["name"] + ".png": page for page in pages}
                for record, output in zip(db.list_pages(pid), reader.pages):
                    text = output.extract_text() or ""
                    check = phrase_check(
                        text, by_name[record["source_name"]]["phrases"]
                    )
                    self.assertEqual(check["missing_phrases"], [])
