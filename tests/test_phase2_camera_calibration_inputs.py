"""Regression tests for phase 2: camera preview, TIFF inputs and calibration pages."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from textbook_scanner import db, settings
from textbook_scanner.main import app
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.provenance import file_hash, output_pages
from textbook_scanner.routes import camera as camera_routes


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


class Phase2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-phase2-")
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
        self.ctx = QuietCtx()

    def make_book(self, *names: str, split: int = 0) -> int:
        pid = db.create_project("Phase2 book", "", str(self.camera), page_size="a4")
        db.update_project(
            pid,
            auto_rotate=0,
            smart_crop=0,
            smart_dewarp=0,
            split_spreads=split,
        )
        return pid

    def test_capture_preview_and_config_requests_do_not_force_split_spreads(self):
        pid = db.create_project("Single page book", "", str(self.camera))
        db.update_project(pid, split_spreads=0)
        html = self.client.get(f"/capture?project={pid}").text
        self.assertNotIn("split_spreads: true", html)
        new_book_html = self.client.get("/capture").text
        self.assertIn(
            'name="split_spreads" id="new-book-spreads" value="1"', new_book_html
        )
        calls = []

        class FakeManager:
            def status(self):
                return {"active": False, "streaming": False}

            def configure_analysis(self, **kwargs):
                calls.append(("analysis", dict(kwargs)))

            def set_capture_format(self, fmt):
                return fmt

            def start_streaming(self, **kwargs):
                calls.append(("start", dict(kwargs)))
                return {"streaming": True}

        with patch.object(
            camera_routes, "_get_manager", return_value=(FakeManager(), RuntimeError)
        ):
            for endpoint, body in (
                ("/api/capture/start", {"project_id": pid, "source": "usb_only"}),
                ("/api/capture/config", {"project_id": pid, "capture_format": "jpg"}),
            ):
                response = self.client.post(endpoint, json=body)
                self.assertEqual(response.status_code, 200)
        self.assertEqual(db.get_project(pid)["split_spreads"], 0)
        analysis = [call[1] for call in calls if call[0] == "analysis"]
        self.assertTrue(analysis)
        for entry in analysis:
            self.assertIn(entry["split_spreads"], (None, False))

    def test_single_page_color_and_grayscale_tiffs_import_unchanged(self):
        Image.new("RGB", (120, 160), (20, 40, 60)).save(
            self.camera / "01_color.tif", format="TIFF"
        )
        Image.new("L", (120, 160), 180).save(
            self.camera / "02_gray.tiff", format="TIFF"
        )
        pid = self.make_book()
        import_images(pid, self.ctx)
        pages = db.list_pages(pid)
        self.assertEqual(len(pages), 2)
        self.assertEqual(
            [p["original_hash"] for p in pages],
            [
                file_hash(self.camera / "01_color.tif"),
                file_hash(self.camera / "02_gray.tiff"),
            ],
        )

    def _write_multipage_tiff(self, path: Path, frames: int) -> None:
        images = [
            Image.new("RGB", (120, 160), (index * 7 % 255, 30, 60))
            for index in range(frames)
        ]
        images[0].save(
            path,
            format="TIFF",
            save_all=True,
            append_images=images[1:],
        )

    def test_multi_page_tiff_stops_import_and_preserves_existing_book(self):
        for frames in (2, 10):
            with self.subTest(frames=frames):
                folder = self.root / f"tiff-{frames}"
                folder.mkdir()
                Image.new("RGB", (120, 160), (10, 20, 30)).save(folder / "01.jpg")
                pid = db.create_project("Tiff book", "", str(folder), page_size="a4")
                db.update_project(pid, auto_rotate=0, smart_crop=0, split_spreads=0)
                import_images(pid, self.ctx)
                before = [
                    (p["original_hash"], p["source_path"]) for p in db.list_pages(pid)
                ]
                self._write_multipage_tiff(folder / "02_multi.tiff", frames)
                with self.assertRaisesRegex(RuntimeError, "multi-page TIFF|frames"):
                    import_images(pid, self.ctx)
                after = [
                    (p["original_hash"], p["source_path"]) for p in db.list_pages(pid)
                ]
                self.assertEqual(after, before)
                self.assertTrue(all(Path(path).is_file() for _, path in after))

    def test_legacy_archived_multiframe_tiff_rejected_offline_and_on_merge(self):
        pid = db.create_project("Legacy", "", str(self.camera))
        db.update_project(pid, auto_rotate=0, smart_crop=0)
        photo = self.camera / "old.tiff"
        self._write_multipage_tiff(photo, 2)
        with patch("textbook_scanner.pipeline.import_images.tiff_frame_count", return_value=1):
            import_images(pid, self.ctx)
        old = db.list_pages(pid)[0]
        photo.unlink()
        Image.new("RGB", (120, 160)).save(self.camera / "new.jpg")
        for offline in (False, True):
            if offline:
                self.camera.rename(self.root / "offline")
            with self.assertRaisesRegex(RuntimeError, "multi-page TIFF"):
                import_images(pid, self.ctx)
            self.assertEqual(db.list_pages(pid)[0]["id"], old["id"])

    def test_mpo_phone_photograph_imports_primary_photograph_only(self):
        primary = Image.new("RGB", (120, 160), (15, 25, 35))
        gain = Image.new("RGB", (120, 160), (200, 200, 200))
        path = self.camera / "phone.jpg"
        primary.save(path, format="MPO", save_all=True, append_images=[gain])
        pid = self.make_book()
        import_images(pid, self.ctx)
        self.assertEqual(len(db.list_pages(pid)), 1)

    def test_white_sheet_imported_before_calibration_is_excluded_from_output(self):
        white = Image.new("RGB", (160, 120), (235, 235, 235))
        book_a = Image.new("RGB", (120, 160), (100, 40, 40))
        white_path = self.camera / "01_white.jpg"
        white.save(white_path)
        book_a.save(self.camera / "02_a.jpg")
        pid = self.make_book()
        import_images(pid, self.ctx)
        self.assertEqual(len(db.list_pages(pid)), 2)

        contents = white_path.read_bytes()
        upload = self.client.post(
            f"/projects/{pid}/calibration",
            files={
                "white_sheet": ("white-sheet.jpg", io.BytesIO(contents), "image/jpeg")
            },
            follow_redirects=False,
        )
        self.assertEqual(upload.status_code, 303)
        project = db.get_project(pid)
        white_hash = file_hash(white_path)
        self.assertEqual(project["flatfield_hash"], white_hash)
        pages = db.list_pages(pid)
        self.assertEqual([p["page_no"] for p in pages], [1, 2])

        preprocess_project(pid, self.ctx)
        pages = db.list_pages(pid)
        reference = next(p for p in pages if p["original_hash"] == white_hash)
        self.assertEqual(reference["status"], "reference")
        self.assertIn("flatfield_reference", reference["flags"])
        project = db.get_project(pid)
        included = output_pages(project, pages)
        self.assertEqual(
            [p["original_hash"] for p in included],
            [file_hash(self.camera / "02_a.jpg")],
        )

        build_pdf(pid, self.ctx)
        from pypdf import PdfReader

        raw_pdf = PdfReader(Path(project["root_dir"]) / "out/book_raw.pdf")
        self.assertEqual(len(raw_pdf.pages), 1)
        detail = self.client.get(f"/projects/{pid}").text
        self.assertIn("Reference page", detail)
        metadata = self.client.get(f"/api/projects/{pid}/pages/1").json()
        self.assertTrue(metadata["reference"])

        removed = self.client.post(
            f"/projects/{pid}/calibration/remove", follow_redirects=False
        )
        self.assertEqual(removed.status_code, 303)
        preprocess_project(pid, self.ctx)
        build_pdf(pid, self.ctx)
        raw_pdf = PdfReader(Path(project["root_dir"]) / "out/book_raw.pdf")
        self.assertEqual(len(raw_pdf.pages), 2)

    def test_duplicate_white_sheet_photographs_are_all_excluded(self):
        white = Image.new("RGB", (160, 120), (230, 230, 230))
        white.save(self.camera / "01_white.jpg")
        white.save(self.camera / "02_duplicate.jpg")
        Image.new("RGB", (120, 160), (40, 100, 40)).save(self.camera / "03_page.jpg")
        pid = self.make_book()
        import_images(pid, self.ctx)
        contents = (self.camera / "01_white.jpg").read_bytes()
        self.client.post(
            f"/projects/{pid}/calibration",
            files={"white_sheet": ("renamed.jpg", io.BytesIO(contents), "image/jpeg")},
        )
        project = db.get_project(pid)
        included = output_pages(project, db.list_pages(pid))
        self.assertEqual(len(included), 1)
        self.assertEqual(included[0]["source_name"], "03_page.jpg")


if __name__ == "__main__":
    unittest.main()
