"""Regression tests for phase 6: backup contract, auto-export, backup concurrency."""

from __future__ import annotations

import io
import json
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from textbook_scanner import backups, db, settings
from textbook_scanner.jobs import ProjectBusy, manager
from textbook_scanner.main import app
from textbook_scanner.pipeline import ocr as ocr_pipeline
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.provenance import file_hash


class QuietCtx:
    cache = True
    project = None
    job_id = "test-job"
    log_path = Path("test-job.log")

    def __init__(self) -> None:
        self.logs: list[str] = []
        self.metrics = {"cache_hits": 0, "timings": {}}

    def log(self, message):
        self.logs.append(str(message))

    def progress(self, percent, message=None):
        pass

    def check_cancelled(self):
        pass


class Phase6Tests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-phase6-")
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
        for index, name in enumerate(("01.jpg", "02.jpg")):
            Image.new("RGB", (240, 320), (230 - index * 10, 230, 230)).save(
                self.camera / name
            )
        self.ctx = QuietCtx()

    def make_book(self, title: str = "Backup book") -> tuple[int, Path]:
        pid = db.create_project(title, "Author", str(self.camera), page_size="a4")
        db.update_project(
            pid,
            auto_rotate=0,
            smart_crop=0,
            smart_dewarp=0,
            dewarp=0,
            split_spreads=0,
            level_lighting=0,
            glare_reduction=0,
            dpi=150,
            export_markdown=1,
        )
        import_images(pid, self.ctx)
        preprocess_project(pid, self.ctx)
        build_pdf(pid, self.ctx)
        book = Path(db.get_project(pid)["root_dir"])
        out = book / "out"
        (out / "book.pdf").write_bytes(b"%PDF-1.4\n%book\n")
        (out / "book.txt").write_text("Seite eins\fSeite zwei", encoding="utf-8")
        (out / "book.md").write_text("# Buch\n\nSeite eins\n", encoding="utf-8")
        (out / "report.json").write_text(
            json.dumps(
                {
                    "ocr_revision": "rev",
                    "page_count": 2,
                    "pages": [{"page_no": 1}, {"page_no": 2}],
                }
            ),
            encoding="utf-8",
        )
        (out / "ocr-comparison.json").write_text("{}", encoding="utf-8")
        (out / "compare-rapidocr.pdf").write_bytes(b"%PDF-1.4\n%compare\n")
        (out / "compare-rapidocr.txt").write_text("compare text", encoding="utf-8")
        db.update_project(
            pid,
            output_pdf=str(out / "book.pdf"),
            output_txt=str(out / "book.txt"),
            output_md=str(out / "book.md"),
            status="done",
            ocr_revision="rev",
            output_hash=file_hash(out / "book.pdf"),
        )
        return pid, book

    def test_supported_backup_exports_and_restores_with_all_artifacts(self):
        pid, book = self.make_book("Geschichte & Prüfung – Band 9")
        try:
            backup = backups.export_project(pid)
            self.assertTrue(backup.is_file())
        finally:
            pass
        exported = self.client.post(f"/projects/{pid}/backup")
        self.assertEqual(exported.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            manifest = json.loads(archive.read("project.json"))
            for name in (
                "out/book.pdf",
                "out/book.txt",
                "out/book.md",
                "out/report.json",
                "out/ocr-comparison.json",
                "out/compare-rapidocr.pdf",
                "out/compare-rapidocr.txt",
            ):
                self.assertIn(name, archive.namelist())
                self.assertIn(name, manifest["files"])
            self.assertTrue(any(n.endswith(".dewarp.json") for n in archive.namelist()))
        restored = self.client.post(
            "/projects/restore",
            files={"backup": ("book.zip", exported.content, "application/zip")},
            follow_redirects=False,
        )
        self.assertEqual(restored.status_code, 303)
        new_id = int(restored.headers["location"].split("?")[0].split("/")[-1])
        new_book = Path(db.get_project(new_id)["root_dir"])
        for rel in ("out/book.pdf", "out/book.txt", "out/report.json", "out/book.md"):
            self.assertEqual((new_book / rel).read_bytes(), (book / rel).read_bytes())

    def test_export_checks_geometry_and_split_settings_before_writing_zip(self):
        pid, book = self.make_book()
        geometry = Path(db.list_pages(pid)[0]["source_path"]).with_suffix(".geometry.json")
        original = geometry.read_bytes()
        for contents in ("{", "{}", '{"rotation":0,"frame_size":[10,10],"crop":[0,0,11,10]}'):
            geometry.write_text(contents, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "geometry for page 1"):
                backups.export_project(pid)
        geometry.write_bytes(original)
        db.update_project(pid, split_overrides=json.dumps({"a" * 64: 1.2}))
        with self.assertRaisesRegex(ValueError, "split overrides"):
            backups.export_project(pid)
        self.assertFalse(list((book / "backups").glob("*.zip")))

    def test_export_rejects_extra_unsupported_file_explicitly(self):
        pid, book = self.make_book()
        extra = book / "out/notes.txt"
        extra.write_text("unexpected", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unsupported file.*out/notes.txt"):
            backups.export_project(pid)
        response = self.client.post(f"/projects/{pid}/backup", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertIn("level=error", response.headers["location"])
        self.assertIn("unsupported", response.headers["location"])

    def test_unicode_and_long_titles_follow_shared_contract(self):
        title = "Ünïcødé " + "文" * 100
        pid = db.create_project(title, "", str(self.camera), page_size="a4")
        self.assertLessEqual(len(title), 240)
        # Create route enforces the same 240-character limit as restore.
        too_long = self.client.post(
            "/projects",
            data={"title": "x" * 241, "source_dir": str(self.camera)},
            follow_redirects=False,
        )
        self.assertEqual(too_long.status_code, 303)
        self.assertIn("level=error", too_long.headers["location"])
        self.assertIn("240", too_long.headers["location"])
        self.assertEqual(len(db.list_projects()), 1)
        settings_resp = self.client.post(
            f"/projects/{pid}/settings",
            data={"source_dir": str(self.camera), "title": "y" * 241},
            follow_redirects=False,
        )
        self.assertEqual(settings_resp.status_code, 303)
        self.assertIn("level=error", settings_resp.headers["location"])
        self.assertEqual(db.get_project(pid)["title"], title)
        # Legacy overlong title is rejected before creating an unrestorable ZIP.
        db.update_project(pid, title="z" * 241)
        with self.assertRaisesRegex(ValueError, "title"):
            backups.export_project(pid)

    def test_export_enforces_same_limits_as_restore(self):
        pid, book = self.make_book()
        with patch.object(backups, "MAX_BACKUP_BYTES", 10):
            with self.assertRaisesRegex(ValueError, "too large"):
                backups.export_project(pid)
        with patch.object(backups, "MAX_MANIFEST_BYTES", 10):
            with self.assertRaisesRegex(ValueError, "manifest is too large"):
                backups.export_project(pid)
        with patch.object(backups, "MAX_BACKUP_PAGES", 1):
            with self.assertRaisesRegex(ValueError, "too many pages|manifest"):
                backups.export_project(pid)
        with self.assertRaisesRegex(ValueError, "checksum|identity"):
            original = next((book / "originals").rglob("*.jpg"))
            original.chmod(0o644)
            original.write_bytes(b"tampered original")
            backups.export_project(pid)

    def test_auto_export_preserves_competing_file_even_without_hardlinks(self):
        pid, book = self.make_book("Race Book")
        export_dir = self.root / "exports"
        export_dir.mkdir()
        db.set_setting("default_output_dir", str(export_dir))
        out_pdf = book / "out/book.pdf"
        ctx = QuietCtx()

        real_copy2 = ocr_pipeline.shutil.copy2
        injected = {"done": False}

        def racing_copy2(source, destination):
            if (
                not injected["done"]
                and Path(source) == out_pdf
                and Path(destination).name.startswith(".Race Book.pdf-")
            ):
                injected["done"] = True
                (export_dir / "Race Book.pdf").write_bytes(b"competing writer")
            return real_copy2(source, destination)

        with (
            patch.object(ocr_pipeline.shutil, "copy2", side_effect=racing_copy2),
            patch.object(ocr_pipeline.os, "link", side_effect=OSError("no hardlinks")),
        ):
            exported = ocr_pipeline._export_finished_pdf(
                db.get_project(pid), out_pdf, ctx
            )
        self.assertEqual(exported, (export_dir / "Race Book (2).pdf").resolve())
        self.assertEqual(
            (export_dir / "Race Book.pdf").read_bytes(), b"competing writer"
        )
        self.assertEqual(
            (export_dir / "Race Book (2).pdf").read_bytes(), out_pdf.read_bytes()
        )
        record = json.loads((book / "out/export.json").read_text(encoding="utf-8"))
        self.assertEqual(record["pdf_sha256"], file_hash(out_pdf))
        self.assertTrue(any("Kept existing export" in line for line in ctx.logs))

    def test_external_pdf_replacement_and_removal_invalidate_notice(self):
        pid, book = self.make_book()
        db.set_setting("default_output_dir", str(self.root / "exports"))
        saved = ocr_pipeline._export_finished_pdf(db.get_project(pid), book / "out/book.pdf", self.ctx)
        with patch("textbook_scanner.routes.projects.file_hash", side_effect=AssertionError):
            self.assertIn("Auto-export copy", self.client.get(f"/projects/{pid}").text)
        replacement = saved.with_suffix(".tmp")
        replacement.write_bytes(b"X" * saved.stat().st_size)
        replacement.replace(saved)
        for removed in (False, True):
            if removed:
                saved.unlink()
            detail = self.client.get(f"/projects/{pid}").text
            self.assertNotIn("Auto-export copy", detail)
            self.assertIn("Auto-export warning", detail)

    def test_stale_or_failed_auto_export_is_not_displayed_as_current(self):
        pid, book = self.make_book("Export Status Book")
        export_dir = self.root / "exports"
        export_dir.mkdir()
        db.set_setting("default_output_dir", str(export_dir))
        out_pdf = book / "out/book.pdf"
        db.update_project(pid, output_hash=file_hash(out_pdf))
        exported = ocr_pipeline._export_finished_pdf(
            db.get_project(pid), out_pdf, QuietCtx()
        )
        self.assertIsNotNone(exported)
        detail = self.client.get(f"/projects/{pid}").text
        self.assertIn("Auto-export copy", detail)
        self.assertNotIn("Auto-export warning", detail)

        # Internal PDF changes without a successful new export: old copy is stale.
        out_pdf.write_bytes(b"%PDF-1.4\n%next revision\n")
        db.update_project(pid, output_hash=file_hash(out_pdf))
        detail = self.client.get(f"/projects/{pid}").text
        self.assertNotIn("Auto-export copy", detail)
        self.assertIn("Auto-export warning", detail)
        self.assertIn("earlier PDF revision", detail)

        # A failed external copy records an explicit warning and hides old copy.
        with patch.object(
            ocr_pipeline,
            "_publish_export_file",
            side_effect=OSError("disk full"),
        ):
            failed = ocr_pipeline._export_finished_pdf(
                db.get_project(pid), out_pdf, QuietCtx()
            )
        self.assertIsNone(failed)
        record = json.loads((book / "out/export.json").read_text(encoding="utf-8"))
        self.assertIn("disk full", record["error"])
        detail = self.client.get(f"/projects/{pid}").text
        self.assertIn("disk full", detail)
        self.assertNotIn("Auto-export copy", detail)

    def test_backup_uses_one_manifest_save_and_does_not_block_other_projects(self):
        pid_a, _ = self.make_book("Backup A")
        pid_b, _ = self.make_book("Backup B")
        from textbook_scanner import provenance

        with patch(
            "textbook_scanner.backups.save_manifest",
            wraps=provenance.save_manifest,
        ) as manifest_mock:
            response = self.client.post(f"/projects/{pid_a}/backup")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(manifest_mock.call_count, 1)

        entered = threading.Event()
        release = threading.Event()
        output = {}

        def slow_export(project_id):
            entered.set()
            release.wait(5)
            return backups.export_project(project_id)

        with patch(
            "textbook_scanner.routes.projects.export_project", side_effect=slow_export
        ):
            thread = threading.Thread(
                target=lambda: output.setdefault(
                    "response", self.client.post(f"/projects/{pid_a}/backup")
                )
            )
            thread.start()
            self.assertTrue(entered.wait(5))
            try:
                # Unrelated project remains editable while the backup is running.
                started = time.monotonic()
                with manager.edit(pid_b):
                    db.update_project(pid_b, author="Still responsive")
                self.assertLess(time.monotonic() - started, 2.0)
                self.assertEqual(db.get_project(pid_b)["author"], "Still responsive")
                # Same-project edits and jobs are excluded during backup.
                with self.assertRaises(ProjectBusy):
                    with manager.edit(pid_a):
                        pass
                with self.assertRaises(ProjectBusy):
                    manager.start(pid_a, "import", lambda *_: None)
            finally:
                release.set()
            thread.join(10)
        self.assertEqual(output["response"].status_code, 200)
        with manager.edit(pid_a):
            pass

    def test_backup_lock_is_released_on_export_error(self):
        pid, _ = self.make_book("Backup Failure")
        with patch(
            "textbook_scanner.routes.projects.export_project",
            side_effect=ValueError("simulated failure"),
        ):
            response = self.client.post(
                f"/projects/{pid}/backup", follow_redirects=False
            )
        self.assertEqual(response.status_code, 303)
        self.assertIn("level=error", response.headers["location"])
        with manager.edit(pid):
            db.update_project(pid, author="Recovered")
        self.assertEqual(db.get_project(pid)["author"], "Recovered")


if __name__ == "__main__":
    unittest.main()
