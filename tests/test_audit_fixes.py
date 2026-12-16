"""Regressions for the lifecycle/robustness fixes in the 2026-11 audit."""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from textbook_scanner import db, doctor, maintenance, provenance, settings
from textbook_scanner.main import app
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.preprocess import preprocess_project


class Quiet:
    cache = True

    def log(self, message):
        pass

    def progress(self, percent, message=None):
        pass


class AuditFixTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-audit-")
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
                TESSDATA_DIR=self.root / "data/tessdata",
                RAPIDOCR_DIR=self.root / "data/rapidocr",
                UVDOC_DIR=self.root / "data/uvdoc",
                LAYOUT_DIR=self.root / "data/layout",
            )
        )
        self.client = self.enterContext(TestClient(app))
        self.camera = self.root / "camera"
        self.camera.mkdir()
        for n in (1, 2):
            Image.new("RGB", (600, 800), "white").save(self.camera / f"{n}.jpg")
        self.pid = db.create_project(
            "Audit book", "Test", str(self.camera), page_size="a4"
        )
        db.update_project(self.pid, auto_rotate=0, smart_crop=0, smart_dewarp=0)
        self.book = Path(db.get_project(self.pid)["root_dir"])
        self.ctx = Quiet()

    def prepare(self):
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)

    def test_manifest_cache_does_not_rehash_unchanged_files(self):
        import_images(self.pid, self.ctx)
        provenance.save_manifest(self.pid)

        original_hash = provenance.file_hash
        calls = []

        def counting_hash(path):
            calls.append(Path(path).name)
            return original_hash(path)

        with patch.object(provenance, "file_hash", side_effect=counting_hash):
            provenance.save_manifest(self.pid)
        self.assertEqual(calls, [])

    def test_manifest_cache_invalidates_same_size_source_change(self):
        import_images(self.pid, self.ctx)
        page = db.list_pages(self.pid)[0]
        source = Path(page["source_path"])
        before = source.stat()
        old_revision = provenance.prep_key(db.get_project(self.pid), page)

        contents = bytearray(source.read_bytes())
        contents[len(contents) // 2] ^= 0xFF
        source.write_bytes(contents)
        os.utime(
            source,
            ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000),
        )

        page = db.list_pages(self.pid)[0]
        new_revision = provenance.prep_key(db.get_project(self.pid), page)
        self.assertNotEqual(old_revision, new_revision)

        original_hash = provenance.file_hash
        calls = []

        def counting_hash(path):
            calls.append(Path(path).name)
            return original_hash(path)

        with patch.object(provenance, "file_hash", side_effect=counting_hash):
            provenance.save_manifest(self.pid)
        self.assertIn(source.name, calls)

    def test_manifest_save_serializes_with_a_newer_edit(self):
        import_images(self.pid, self.ctx)
        (self.book / ".manifest-cache.json").unlink(missing_ok=True)
        original_hash = provenance.file_hash
        started = threading.Event()
        release = threading.Event()
        job_thread = None

        def blocking_hash(path):
            if threading.current_thread() is job_thread:
                started.set()
                release.wait(10)
            return original_hash(path)

        provenance.file_hash = blocking_hash
        try:
            first = threading.Thread(
                target=provenance.save_manifest, args=(self.pid,), name="first-save"
            )
            job_thread = first
            first.start()
            self.assertTrue(started.wait(10))
            page = db.list_pages(self.pid)[0]
            db.update_page(page["id"], approved=1)
            second = threading.Thread(
                target=provenance.save_manifest, args=(self.pid,), name="second-save"
            )
            second.start()
            second.join(0.2)
            self.assertTrue(second.is_alive())
            release.set()
            first.join(10)
            second.join(10)
        finally:
            release.set()
            provenance.file_hash = original_hash
        manifest = json.loads((self.book / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["pages"][0]["approved"], 1)

    def test_manifest_failure_after_page_approval_is_a_warning(self):
        self.prepare()
        with patch(
            "textbook_scanner.main.save_manifest",
            side_effect=PermissionError("project.json is locked"),
        ):
            response = self.client.post(
                f"/api/projects/{self.pid}/pages/1", json={"approved": True}
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("warning", response.json())
        self.assertTrue(db.get_page(self.pid, 1)["approved"])

    def test_manifest_failure_does_not_fail_completed_preprocess(self):
        import_images(self.pid, self.ctx)
        with patch(
            "textbook_scanner.provenance.save_manifest",
            side_effect=PermissionError("project.json is locked"),
        ):
            preprocess_project(self.pid, self.ctx)
        self.assertEqual(db.list_pages(self.pid)[0]["status"], "preprocessed")

    def test_corrupt_comparison_sidecar_does_not_500(self):
        import_images(self.pid, self.ctx)
        out = self.book / "out"
        out.mkdir(exist_ok=True)
        (out / "ocr-comparison.json").write_text("{not json", encoding="utf-8")

        self.assertEqual(self.client.get(f"/projects/{self.pid}").status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/projects/{self.pid}/comparison").status_code,
            422,
        )

    def test_corrupt_dewarp_report_is_reported_not_500(self):
        self.prepare()
        page = db.list_pages(self.pid)[0]
        _before, report = provenance.dewarp_paths(self.book, page)
        report.write_text("{not json", encoding="utf-8")

        response = self.client.get(f"/api/projects/{self.pid}/pages/1")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["dewarp"])
        self.assertEqual(
            self.client.get(f"/api/projects/{self.pid}/pages/1/dewarp").status_code,
            422,
        )

    def test_output_file_containment(self):
        import_images(self.pid, self.ctx)
        out = self.book / "out"
        out.mkdir(exist_ok=True)
        (out / "book.pdf").write_bytes(b"%PDF")
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/output/book.pdf").status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/projects/{self.pid}/output/..%5Cproject.json"
            ).status_code,
            404,
        )

    def test_malformed_flatfield_page_redirects_without_changing_settings(self):
        before = db.get_project(self.pid)["flatfield_page"]
        for value in ("abc", "0", "-2"):
            response = self.client.post(
                f"/projects/{self.pid}/settings",
                data={"source_dir": str(self.camera), "flatfield_page": value},
                follow_redirects=False,
            )
            self.assertEqual(response.status_code, 303)
            self.assertIn("level=error", response.headers["location"])
        self.assertEqual(db.get_project(self.pid)["flatfield_page"], before)

    def test_export_refuses_missing_source_and_leaves_no_zip(self):
        import_images(self.pid, self.ctx)
        Path(db.list_pages(self.pid)[0]["source_path"]).unlink()
        response = self.client.post(
            f"/projects/{self.pid}/backup", follow_redirects=False
        )
        self.assertEqual(response.status_code, 303)
        self.assertIn("level=error", response.headers["location"])
        self.assertEqual(list((self.book / "backups").glob("*.zip")), [])

    def test_export_refuses_missing_original(self):
        import_images(self.pid, self.ctx)
        Path(db.list_pages(self.pid)[0]["original_path"]).unlink()
        response = self.client.post(
            f"/projects/{self.pid}/backup", follow_redirects=False
        )
        self.assertEqual(response.status_code, 303)
        self.assertIn("level=error", response.headers["location"])

    def test_cleanup_reimport_uses_new_thumbnail_and_removes_old_generation(self):
        import_images(self.pid, self.ctx)
        old_generation = Path(db.list_pages(self.pid)[0]["thumb_path"]).parent.parent
        import_images(self.pid, self.ctx)
        page = db.list_pages(self.pid)[0]
        new_thumb = Path(page["thumb_path"])
        self.assertEqual(new_thumb.parent.parent.parent, old_generation.parent)
        self.assertNotEqual(new_thumb.parent.parent, old_generation)
        self.assertTrue(new_thumb.is_file())
        self.assertTrue(Path(page["source_path"]).is_file())

        maintenance.cleanup_intermediates(self.pid, grace_seconds=0, ctx=self.ctx)
        self.assertFalse(old_generation.exists())
        self.assertTrue(new_thumb.is_file())
        self.assertTrue(Path(page["source_path"]).is_file())

    def test_cleanup_keeps_referenced_files_and_user_history(self):
        self.prepare()
        page = db.list_pages(self.pid)[0]
        current_work = Path(page["work_path"])
        current_thumb = Path(page["thumb_path"])
        current_source = Path(page["source_path"])

        old_work = self.book / "work" / "unused.jpg"
        old_work.write_bytes(b"old")
        old_stamp = time.time() - 7200
        os.utime(old_work, (old_stamp, old_stamp))

        protected = []
        for folder in ("originals", "history/pdf", "backups"):
            directory = self.book / folder
            directory.mkdir(parents=True, exist_ok=True)
            marker = directory / "keep.txt"
            marker.write_text("keep", encoding="utf-8")
            protected.append(marker)

        maintenance.cleanup_intermediates(self.pid, grace_seconds=0, ctx=self.ctx)
        self.assertFalse(old_work.exists())
        for path in (current_work, current_thumb, current_source, *protected):
            self.assertTrue(path.exists(), path)

    def test_backup_with_missing_original_in_catalog_is_rejected(self):
        import_images(self.pid, self.ctx)
        project = db.get_project(self.pid)
        catalog = json.loads(project["original_catalog"])
        extra = self.book / "originals" / "extra.jpg"
        extra.parent.mkdir(parents=True, exist_ok=True)
        extra.write_bytes(b"extra")
        catalog.append(
            {
                "name": "extra.jpg",
                "path": extra.relative_to(self.book).as_posix(),
                "sha256": provenance.file_hash(extra),
            }
        )
        db.update_project(self.pid, original_catalog=json.dumps(catalog))
        extra.unlink()
        response = self.client.post(
            f"/projects/{self.pid}/backup", follow_redirects=False
        )
        self.assertEqual(response.status_code, 303)
        self.assertIn("level=error", response.headers["location"])

    def test_restore_rejects_backup_with_a_missing_original_catalog_file(self):
        import_images(self.pid, self.ctx)
        project = db.get_project(self.pid)
        catalog = json.loads(project["original_catalog"])
        extra = self.book / "originals" / "extra.jpg"
        extra.parent.mkdir(parents=True, exist_ok=True)
        extra.write_bytes(b"extra camera bytes")
        extra_name = extra.relative_to(self.book).as_posix()
        catalog.append(
            {
                "name": "extra.jpg",
                "path": extra_name,
                "sha256": provenance.file_hash(extra),
            }
        )
        db.update_project(self.pid, original_catalog=json.dumps(catalog))
        exported = self.client.post(f"/projects/{self.pid}/backup")
        self.assertEqual(exported.status_code, 200)

        output = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(exported.content)) as source,
            zipfile.ZipFile(output, "w") as target,
        ):
            manifest = json.loads(source.read("project.json"))
            manifest["files"].pop(extra_name, None)
            for entry in source.infolist():
                if entry.filename == extra_name:
                    continue
                contents = source.read(entry.filename)
                if entry.filename == "project.json":
                    contents = json.dumps(manifest).encode()
                target.writestr(entry.filename, contents)

        response = self.client.post(
            "/projects/restore",
            files={"backup": ("book.zip", output.getvalue(), "application/zip")},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("original camera file", response.json()["detail"])


class DoctorCacheTests(unittest.TestCase):
    def test_tesseract_version_is_cached_for_the_process(self):
        doctor._tesseract_version.cache_clear()
        self.addCleanup(doctor._tesseract_version.cache_clear)
        with tempfile.TemporaryDirectory(prefix="scanner-doctor-") as directory:
            root = Path(directory)
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
                TESSDATA_DIR=root / "data/tessdata",
                RAPIDOCR_DIR=root / "data/rapidocr",
                UVDOC_DIR=root / "data/uvdoc",
                LAYOUT_DIR=root / "data/layout",
            ):
                settings.ensure_dirs()
                with patch.object(
                    settings, "tesseract_version", return_value="Tesseract 5"
                ) as version:
                    doctor.doctor_status()
                    doctor.doctor_status()
        self.assertEqual(version.call_count, 1)


if __name__ == "__main__":
    unittest.main()
