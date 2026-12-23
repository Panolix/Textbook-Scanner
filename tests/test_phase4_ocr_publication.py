"""Regression tests for phase 4: OCR companions, phrase checks, sidecars, compare UX."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from fpdf import FPDF
from PIL import Image
from pypdf import PdfReader

from textbook_scanner import db, settings
from textbook_scanner.main import app
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.compare import compare_ocr
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.ocr import run_ocr
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.provenance import file_hash
from textbook_scanner.qa import dehyphenate_text, phrase_check, split_sidecar_pages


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


def fake_ocr(page_texts: list[str], calls: list | None = None):
    def engine(source, destination, sidecar, *_args, **_kwargs):
        if calls is not None:
            calls.append(Path(source))
        count = len(PdfReader(source).pages)
        pdf = FPDF()
        pdf.set_font("Helvetica", size=12)
        texts = list(page_texts)
        for index in range(count):
            pdf.add_page()
            text = texts[index] if index < len(texts) else ""
            if text:
                pdf.text(20, 20, text)
        pdf.output(str(destination))
        Path(sidecar).write_text("\f".join(texts[:count]), encoding="utf-8")

    return engine


class Phase4Tests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-phase4-")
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
        Image.new("RGB", (160, 200), (240, 240, 240)).save(self.camera / "01.jpg")
        Image.new("RGB", (160, 200), (230, 230, 230)).save(self.camera / "02.jpg")
        self.ctx = QuietCtx()

    def prepare_book(self, name: str = "Phase4") -> int:
        pid = db.create_project(name, "", str(self.camera), page_size="a4")
        db.update_project(
            pid,
            auto_rotate=0,
            smart_crop=0,
            smart_dewarp=0,
            dewarp=0,
            split_spreads=0,
            level_lighting=0,
            glare_reduction=0,
            auto_wb=0,
            export_markdown=1,
            dpi=150,
        )
        import_images(pid, self.ctx)
        preprocess_project(pid, self.ctx)
        build_pdf(pid, self.ctx)
        pages = db.list_pages(pid)
        db.update_page(pages[0]["id"], expected_phrases='["eins"]')
        return pid

    def test_ocr_cache_validates_all_companion_files_and_reruns_when_damaged(self):
        pid = self.prepare_book()
        book = Path(db.get_project(pid)["root_dir"])
        out = book / "out"
        calls: list = []
        texts = ["eins", ""]
        with patch(
            "textbook_scanner.pipeline.ocr.ocr_document",
            side_effect=fake_ocr(texts, calls),
        ):
            run_ocr(pid, self.ctx)
            self.assertEqual(len(calls), 1)
            pages_before = json.loads(
                (out / "report.json").read_text(encoding="utf-8")
            )["pages"]
            self.assertEqual(pages_before[1]["warning"], "no_text")
            self.assertEqual(pages_before[0]["missing_phrases"], [])
            (out / "book.md").read_text(encoding="utf-8")
            healthy = {
                name: (out / name).read_bytes()
                for name in ("book.pdf", "book.txt", "report.json", "book.md")
            }
            self.assertTrue((out / "report.json").is_file())
            self.assertTrue((out / "book.md").is_file())

            # Healthy cache hit performs no additional OCR work.
            run_ocr(pid, self.ctx)
            self.assertEqual(len(calls), 1)

            damage_cases = [
                ("report.json", "delete"),
                ("report.json", "truncate"),
                ("report.json", "alter"),
                ("book.txt", "delete"),
                ("book.txt", "truncate"),
                ("book.txt", "alter"),
                ("book.md", "delete"),
                ("book.md", "truncate"),
                ("book.md", "alter"),
            ]
            for name, mode in damage_cases:
                with self.subTest(file=name, mode=mode):
                    for key, content in healthy.items():
                        (out / key).write_bytes(content)
                    db.update_project(
                        pid,
                        status="done",
                        ocr_revision=db.get_project(pid)["ocr_revision"],
                        output_hash=file_hash(out / "book.pdf"),
                    )
                    path = out / name
                    if mode == "delete":
                        path.unlink()
                    elif mode == "truncate":
                        path.write_bytes(b"{")
                    elif name == "report.json":
                        data = json.loads(path.read_text(encoding="utf-8"))
                        data["pages"][0]["characters"] += 1
                        path.write_text(json.dumps(data), encoding="utf-8")
                    elif name == "book.txt":
                        path.write_text("tampered\ftampered", encoding="utf-8")
                    else:
                        path.write_text("# tampered\n", encoding="utf-8")
                    before_calls = len(calls)
                    run_ocr(pid, self.ctx)
                    self.assertGreater(len(calls), before_calls)
                    self.assertTrue((out / "book.txt").is_file())
                    self.assertTrue((out / "report.json").is_file())
                    self.assertTrue((out / "book.md").is_file())
                    report = json.loads(
                        (out / "report.json").read_text(encoding="utf-8")
                    )
                    self.assertEqual(report["pages"][1]["warning"], "no_text")
                    self.assertEqual(report["pages"][0]["expected_phrases"], 1)
                    self.assertEqual(report["pages"][0]["missing_phrases"], [])
                    # Healthy again: next run is a no-op cache hit.
                    count = len(calls)
                    run_ocr(pid, self.ctx)
                    self.assertEqual(len(calls), count)
                    healthy = {key: (out / key).read_bytes() for key in healthy}

            # A plausible page count cannot prove legacy companion integrity.
            for key, content in healthy.items():
                (out / key).write_bytes(content)
            report = json.loads((out / "report.json").read_text(encoding="utf-8"))
            report.pop("report_digest", None)
            report.pop("companion_files", None)
            report.pop("text_export_revision", None)
            (out / "report.json").write_text(json.dumps(report), encoding="utf-8")
            (out / "book.txt").write_text("wrong\ftext", encoding="utf-8")
            (out / "book.md").write_text("# wrong", encoding="utf-8")
            self.assertIn("refresh older text exports", self.client.get(f"/projects/{pid}").text)
            db.update_project(
                pid, output_hash=file_hash(out / "book.pdf"), status="done"
            )
            count = len(calls)
            run_ocr(pid, self.ctx)
            self.assertEqual(len(calls), count + 1)
            self.assertEqual((out / "book.txt").read_bytes(), healthy["book.txt"])
            self.assertEqual((out / "book.md").read_bytes(), healthy["book.md"])
            run_ocr(pid, self.ctx)
            self.assertEqual(len(calls), count + 1)

            # Damaged companion plus failing OCR keeps the previous good PDF.
            (out / "report.json").unlink()
            previous_pdf = (out / "book.pdf").read_bytes()
            with patch(
                "textbook_scanner.pipeline.ocr.ocr_document",
                side_effect=RuntimeError("engine failed"),
            ):
                with self.assertRaisesRegex(RuntimeError, "engine failed"):
                    run_ocr(pid, self.ctx)
            self.assertEqual((out / "book.pdf").read_bytes(), previous_pdf)

            # Recovery restores a backupable project.
            for key, content in healthy.items():
                (out / key).write_bytes(content)
            (out / "report.json").unlink()
            db.update_project(pid, output_hash=file_hash(out / "book.pdf"))
            run_ocr(pid, self.ctx)
            exported = self.client.post(f"/projects/{pid}/backup")
            self.assertEqual(exported.status_code, 200)
            with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
                names = set(archive.namelist())
                self.assertIn("out/book.txt", names)
                self.assertIn("out/report.json", names)
                self.assertIn("out/book.md", names)

    def test_shared_german_english_phrase_matrix_matches_in_compare_and_publication(
        self,
    ):
        matrix = [
            ("1.März", "1. März"),
            ("well-\nknown", "well-known"),
            ("self-\ncontrol", "self-control"),
            ("Wissen-\nschaft", "Wissenschaft"),
            ("Nord-\nSüd", "Nord-Süd"),
            ("Staats-\nund Regierungschefs", "Staats- und Regierungschefs"),
            ("Soft\u00adware", "Software"),
            ("Ma\u0308rz", "März"),
            ("1914-\n1918", "1914-1918"),
        ]
        for extracted, expected in matrix:
            with self.subTest(extracted=extracted):
                result = phrase_check(extracted, [expected])
                self.assertEqual(result["missing_phrases"], [])
                self.assertEqual(result["phrase_recall"], 1.0)
        self.assertEqual(
            phrase_check("Der Grund ist bekannt.", ["rund"])["missing_phrases"],
            ["rund"],
        )
        self.assertEqual(dehyphenate_text("well-\nknown"), "well-known")
        self.assertEqual(dehyphenate_text("self-\ncontrol"), "self-control")
        self.assertEqual(
            dehyphenate_text("Staats-\nund Regierungschefs"),
            "Staats- und Regierungschefs",
        )
        self.assertEqual(dehyphenate_text("1.März"), "1. März")

        # Publication path accepts the same text the comparison path accepts.
        pid = self.prepare_book("Phrase book")
        db.update_page(db.list_pages(pid)[0]["id"], expected_phrases='["1. März"]')
        db.update_page(db.list_pages(pid)[1]["id"], expected_phrases="[]")
        with patch(
            "textbook_scanner.pipeline.ocr.ocr_document",
            side_effect=fake_ocr(["1.März", "zweite Seite"]),
        ):
            run_ocr(pid, self.ctx)
        report = json.loads(
            (Path(db.get_project(pid)["root_dir"]) / "out/report.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(report["pages"][0]["missing_phrases"], [])
        self.assertEqual(report["pages"][0]["phrase_recall"], 1.0)

        comparison = Path(db.get_project(pid)["root_dir"]) / "out/ocr-comparison.json"
        if comparison.is_file():
            comparison.unlink()
        with patch(
            "textbook_scanner.pipeline.compare.ocr_document",
            side_effect=fake_ocr(["1.März", "zweite Seite"]),
        ):
            compare_ocr(pid, self.ctx, selected=[1, 2])
        report = json.loads(comparison.read_text(encoding="utf-8"))
        for engine in ("rapidocr", "tesseract"):
            page = report["engines"][engine]["pages"][0]
            self.assertEqual(page["missing_phrases"], [])
            self.assertEqual(page["phrase_recall"], 1.0)
        self.assertNotEqual(page["text"], "1.März")  # display text is cleaned
        self.assertIn("1. März", page["text"])

    def test_sidecar_split_handles_form_feeds_windows_and_empty_pages(self):
        self.assertEqual(split_sidecar_pages("one\ftwo"), ["one", "two"])
        self.assertEqual(split_sidecar_pages("one\n\f\ntwo"), ["one", "two"])
        self.assertEqual(split_sidecar_pages("one\r\n\f\r\ntwo\r\n"), ["one", "two"])
        self.assertEqual(split_sidecar_pages("one\f\ftwo"), ["one", "", "two"])

        Image.new("RGB", (160, 200), (220, 220, 220)).save(self.camera / "03.jpg")
        pid = self.prepare_book("Sidecar book")
        book = Path(db.get_project(pid)["root_dir"])
        out = book / "out"
        (out / "book.pdf").write_bytes(b"%PDF-1.4\n")
        pages = db.list_pages(pid)
        db.update_page(pages[1]["id"], excluded=1)
        db.reorder_pages(pid, [pages[2]["id"], pages[0]["id"], pages[1]["id"]])
        db.update_project(pid, status="done", ocr_revision="rev-sidecar")
        (out / "book.txt").write_text(
            "Page three\r\n\f\r\nPage one\r\n", encoding="utf-8"
        )
        with patch(
            "textbook_scanner.routes.pages.PdfReader",
            side_effect=AssertionError("valid sidecar must not parse PDF"),
        ):
            third = self.client.get(f"/api/projects/{pid}/pages/3").json()
            first = self.client.get(f"/api/projects/{pid}/pages/1").json()
            excluded = self.client.get(f"/api/projects/{pid}/pages/2").json()
        self.assertEqual(third["ocr_text"], "Page three")
        self.assertEqual(first["ocr_text"], "Page one")
        self.assertEqual(excluded["ocr_text"], "")

    def test_compare_job_saves_pending_settings_and_calibration_before_start(self):
        source = (
            Path(__file__).resolve().parents[1] / "src/textbook_scanner/static/app.js"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "['process', 'import', 'preprocess', 'pdf', 'ocr', 'compare']",
            source,
        )
        self.assertIn("['process', 'preprocess', 'compare']", source)


if __name__ == "__main__":
    unittest.main()
