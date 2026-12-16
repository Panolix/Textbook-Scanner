"""Behavioral safety tests at the pipeline and HTTP boundaries, using disposable books."""

import tempfile
import threading
import time
import unittest
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from textbook_scanner import db, settings
from textbook_scanner.main import app
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.ocr import run_ocr


class Quiet:
    def log(self, message):
        pass

    def progress(self, percent, message=None):
        pass


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-safety-")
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
        for n in (1, 2):
            Image.new("RGB", (600, 800), "white").save(self.camera / f"{n}.jpg")
        self.pid = db.create_project(
            "Safety book", "Test", str(self.camera), page_size="a4"
        )
        db.update_project(self.pid, auto_rotate=0, smart_crop=0, smart_dewarp=0)
        self.book = Path(db.get_project(self.pid)["root_dir"])
        self.ctx = Quiet()

    def tearDown(self):
        # Never let a background job from one test outlive its isolated DB;
        # slower CI disks can otherwise keep the temp app.db locked.
        from textbook_scanner.jobs import manager

        manager.cancel_all()
        manager.wait_idle(timeout=30.0)

    def test_failed_page_blocks_finalization_and_preserves_previous_pdf(self):
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        previous = self.book / "out/book.pdf"
        previous.write_bytes(b"last successful PDF")
        Path(db.list_pages(self.pid)[1]["source_path"]).unlink()
        with self.assertRaisesRegex(RuntimeError, "page|Page"):
            preprocess_project(self.pid, self.ctx)
        with self.assertRaises(RuntimeError):
            build_pdf(self.pid, self.ctx)
        self.assertEqual(previous.read_bytes(), b"last successful PDF")

    def test_camera_originals_and_project_manifest_survive_a_missing_camera_folder(
        self,
    ):
        original = (self.camera / "1.jpg").read_bytes()
        import_images(self.pid, self.ctx)
        page = db.list_pages(self.pid)[0]
        self.assertEqual(Path(page["original_path"]).read_bytes(), original)
        self.assertTrue((self.book / "project.json").is_file())
        self.camera.rename(self.root / "card_removed")
        import_images(self.pid, self.ctx)
        self.assertEqual(len(db.list_pages(self.pid)), 2)
        self.assertEqual(
            Path(db.list_pages(self.pid)[0]["original_path"]).read_bytes(), original
        )

    def test_failed_reimport_keeps_the_current_pages_and_output(self):
        import_images(self.pid, self.ctx)
        before = [Path(p["source_path"]) for p in db.list_pages(self.pid)]
        previous = self.book / "out/book.pdf"
        previous.write_bytes(b"last successful PDF")
        (self.camera / "broken.jpg").write_bytes(b"not a JPEG")
        with self.assertRaises(Exception):
            import_images(self.pid, self.ctx)
        self.assertEqual(
            [Path(p["source_path"]) for p in db.list_pages(self.pid)], before
        )
        self.assertTrue(all(p.is_file() for p in before))
        self.assertEqual(previous.read_bytes(), b"last successful PDF")

    def test_settings_are_rejected_while_a_job_is_queued(self):
        db.create_job(self.pid, "process", "")
        response = self.client.post(
            f"/projects/{self.pid}/settings",
            data={"source_dir": str(self.camera), "dpi": 600},
            follow_redirects=False,
        )
        self.assertIn("level=error", response.headers["location"])
        self.assertEqual(db.get_project(self.pid)["dpi"], 300)

    def test_changed_shape_cannot_silently_use_old_geometry(self):
        import_images(self.pid, self.ctx)
        db.update_project(
            self.pid, page_size="custom", page_width_mm=195, page_height_mm=260
        )
        with self.assertRaisesRegex(RuntimeError, "import|Import"):
            preprocess_project(self.pid, self.ctx)

    def test_queued_job_can_be_cancelled_through_the_public_api(self):
        job = db.create_job(self.pid, "process", "")
        response = self.client.post(f"/api/jobs/{job}/cancel")
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            self.client.get(f"/api/jobs/{job}").json()["status"],
            ("cancelled", "queued"),
        )
        self.assertTrue(self.client.get(f"/api/jobs/{job}").json()["cancel_requested"])

    def test_running_preprocess_job_can_be_cancelled_cleanly(self):
        from textbook_scanner.pipeline import preprocess as preprocess_mod

        import_images(self.pid, self.ctx)
        started = threading.Event()

        def slow_preprocess(*args, **kwargs):
            started.set()
            ctx = args[-1]
            for _ in range(300):
                ctx.check_cancelled()
                time.sleep(0.01)
            raise AssertionError("job was not cancelled in time")

        with patch.object(
            preprocess_mod, "_preprocess_one_page", side_effect=slow_preprocess
        ):
            response = self.client.post(f"/projects/{self.pid}/jobs/preprocess")
            self.assertEqual(response.status_code, 200)
            job_id = response.json()["job_id"]
            self.assertTrue(started.wait(20))
            cancel = self.client.post(f"/api/jobs/{job_id}/cancel")
            self.assertEqual(cancel.status_code, 200)
            self.assertTrue(cancel.json()["cancel_requested"])
            deadline = time.monotonic() + 20
            data = {}
            while time.monotonic() < deadline:
                data = self.client.get(f"/api/jobs/{job_id}").json()
                if data["status"] in ("cancelled", "error", "done"):
                    break
                time.sleep(0.05)
            self.assertEqual(data.get("status"), "cancelled", data)
            self.assertTrue(data.get("cancel_requested"))
        self.assertEqual(db.get_project(self.pid)["status"], "needs_preprocess")
        self.assertFalse(db.has_active_job(self.pid))

    def test_unchanged_pages_are_reused_but_resolution_changes_are_reprocessed(self):
        self.ctx.cache = True
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        work = Path(db.list_pages(self.pid)[0]["work_path"])
        stamp = work.stat().st_mtime_ns
        preprocess_project(self.pid, self.ctx)
        self.assertEqual(work.stat().st_mtime_ns, stamp)
        db.update_project(self.pid, dpi=600)
        preprocess_project(self.pid, self.ctx)
        self.assertNotEqual(Path(db.list_pages(self.pid)[0]["work_path"]), work)
        self.assertEqual(
            work.stat().st_mtime_ns, stamp
        )  # Earlier preview remains immutable.

    def test_failed_ocr_does_not_replace_the_last_good_pdf(self):
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        build_pdf(self.pid, self.ctx)
        previous = self.book / "out/book.pdf"
        previous.write_bytes(b"last successful PDF")

        def failing_engine(source, destination, **options):
            Path(destination).write_bytes(b"partial new PDF")
            raise RuntimeError("engine failed")

        with patch("ocrmypdf.ocr", side_effect=failing_engine):
            with self.assertRaises(RuntimeError):
                run_ocr(self.pid, self.ctx)
        self.assertEqual(previous.read_bytes(), b"last successful PDF")

    def test_project_backup_restores_into_a_new_book_with_originals(self):
        original = (self.camera / "1.jpg").read_bytes()
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        build_pdf(self.pid, self.ctx)
        exported = self.client.post(f"/projects/{self.pid}/backup")
        self.assertEqual(exported.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            self.assertIn("project.json", archive.namelist())
        restored = self.client.post(
            "/projects/restore",
            files={"backup": ("book.zip", exported.content, "application/zip")},
            follow_redirects=False,
        )
        self.assertEqual(restored.status_code, 303)
        new_id = int(restored.headers["location"].split("?")[0].split("/")[-1])
        self.assertNotEqual(new_id, self.pid)
        self.assertEqual(
            self.client.get(f"/projects/{new_id}/page/1/original").content, original
        )
        self.assertEqual(len(db.list_pages(self.pid)), 2)

    def test_ocr_retries_only_the_affected_page_and_keeps_printed_labels(self):
        from fpdf import FPDF
        from pypdf import PdfReader
        from textbook_scanner.provenance import dewarp_paths, file_hash, write_json

        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        first, second = db.list_pages(self.pid)
        db.update_project(self.pid, first_printed_page=10)
        db.reorder_pages(self.pid, [second["id"], first["id"]])
        before, report = dewarp_paths(self.book, second)
        before.write_bytes(Path(second["work_path"]).read_bytes())
        write_json(report, {"status": "accepted", "before_hash": file_hash(before)})
        db.update_page(
            second["id"], flags="smart_dewarped", expected_phrases='["search phrase"]'
        )
        build_pdf(self.pid, self.ctx)
        calls = []

        def engine(source, destination, sidecar, *_):
            count = len(PdfReader(source).pages)
            calls.append(count)
            pdf = FPDF()
            pdf.set_font("Helvetica", size=12)
            for index in range(count):
                pdf.add_page()
                if count == 1:
                    pdf.text(20, 20, "search phrase")
                elif index == 0:
                    pdf.text(20, 20, "wrong phrase")
            pdf.output(destination)

        with patch("textbook_scanner.pipeline.ocr.ocr_document", side_effect=engine):
            run_ocr(self.pid, self.ctx)
        self.assertEqual(calls, [2, 1])
        searchable = PdfReader(self.book / "out/book.pdf")
        self.assertEqual(searchable.page_labels, ["11", "10"])
        self.assertIn("search phrase", searchable.pages[0].extract_text())
        self.assertEqual(searchable.pages[1].extract_text(), "")
        report = json.loads((self.book / "out/report.json").read_text(encoding="utf-8"))
        self.assertTrue(report["pages"][0]["used_before_curl"])
        self.assertEqual(report["pages"][1]["warning"], "no_text")
        self.assertIn(
            "No searchable text", self.client.get(f"/projects/{self.pid}").text
        )

    def test_legacy_flatfield_reference_is_part_of_the_work_revision(self):
        db.update_project(self.pid, flatfield_page=1)
        self.ctx.cache = True
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        old_page = db.get_page(self.pid, 2)
        Image.new("RGB", (600, 800), (220, 220, 220)).save(self.camera / "1.jpg")
        import_images(self.pid, self.ctx)
        with self.assertRaisesRegex(RuntimeError, "Reprocess page"):
            build_pdf(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        self.assertNotEqual(
            db.get_page(self.pid, 2)["prep_revision"], old_page["prep_revision"]
        )

    def test_portable_install_reports_unavailable_orientation_instead_of_checked(self):
        db.update_project(self.pid, auto_rotate=1, split_spreads=1)
        with (
            patch("textbook_scanner.settings.find_tesseract", return_value=None),
            patch(
                "textbook_scanner.settings.RAPIDOCR_DIR", self.root / "missing-rapidocr"
            ),
        ):
            import_images(self.pid, self.ctx)
        self.assertTrue(
            all(
                "orientation_unavailable" in p["flags"] for p in db.list_pages(self.pid)
            )
        )

    def test_manual_review_is_non_destructive_and_exclusions_are_explicit(self):
        original = (self.camera / "1.jpg").read_bytes()
        import_images(self.pid, self.ctx)
        response = self.client.post(
            f"/api/projects/{self.pid}/pages/1",
            json={"rotation": 90, "crop": [0.05, 0.05, 0.95, 0.95]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/page/1/original").content, original
        )
        self.assertEqual(
            self.client.post(
                f"/api/projects/{self.pid}/pages/2", json={"excluded": True}
            ).status_code,
            200,
        )
        preprocess_project(self.pid, self.ctx)
        build_pdf(self.pid, self.ctx)
        from pypdf import PdfReader

        self.assertEqual(len(PdfReader(self.book / "out/book_raw.pdf").pages), 1)
        self.assertEqual(
            self.client.post(
                f"/api/projects/{self.pid}/pages/1", json={"crop": [0.9, 0, 0.1, 1]}
            ).status_code,
            400,
        )

    def test_review_and_backup_controls_are_visible_with_a_stale_pdf_warning(self):
        import_images(self.pid, self.ctx)
        (self.book / "out/book.pdf").write_bytes(b"previous output")
        view = self.client.get(f"/projects/{self.pid}").text
        for text in (
            "Review pages",
            "Next flagged",
            "Export backup",
            "previous run",
            "Compare OCR",
        ):
            self.assertIn(text, view)

    def test_doctor_reports_model_integrity_not_just_installed_packages(self):
        view = self.client.get("/").text
        self.assertIn("Model integrity", view)

    @unittest.skipUnless(__import__("os").name == "nt", "Windows sharing rules")
    def test_a_locked_sidecar_cannot_partially_publish_a_new_book(self):
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        build_pdf(self.pid, self.ctx)
        previous = self.book / "out/book.pdf"
        sidecar = self.book / "out/book.txt"
        previous.write_bytes(b"last successful PDF")
        sidecar.write_text("old text", encoding="utf-8")

        def engine(source, destination, **options):
            from fpdf import FPDF

            pdf = FPDF()
            pdf.set_font("Helvetica", size=12)
            for _ in range(2):
                pdf.add_page()
                pdf.text(20, 20, "A readable test page")
            pdf.output(destination)
            Path(options["sidecar"]).write_text("new text", encoding="utf-8")
            return 0

        with sidecar.open("rb"), patch("ocrmypdf.ocr", side_effect=engine):
            with self.assertRaises(OSError):
                run_ocr(self.pid, self.ctx)
        self.assertEqual(previous.read_bytes(), b"last successful PDF")
        self.assertEqual(sidecar.read_text(encoding="utf-8"), "old text")

    def test_another_server_cannot_interrupt_jobs_in_the_same_data_folder(self):
        job = db.create_job(self.pid, "process", "")
        with self.assertRaises(RuntimeError):
            with TestClient(app):
                pass
        self.assertEqual(self.client.get(f"/api/jobs/{job}").json()["status"], "queued")

    def test_cross_origin_forms_cannot_change_book_settings(self):
        response = self.client.post(
            f"/projects/{self.pid}/settings",
            data={"dpi": 600},
            headers={"Origin": "https://example.invalid"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(db.get_project(self.pid)["dpi"], 300)

    def test_restore_rejects_unsafe_metadata_before_creating_a_book(self):
        import_images(self.pid, self.ctx)
        exported = self.client.post(f"/projects/{self.pid}/backup")
        output = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(exported.content)) as source,
            zipfile.ZipFile(output, "w") as target,
        ):
            for entry in source.infolist():
                contents = source.read(entry.filename)
                if entry.filename == "project.json":
                    manifest = json.loads(contents)
                    manifest["pages"][0]["original_hash"] = "../../unsafe"
                    contents = json.dumps(manifest).encode()
                target.writestr(entry.filename, contents)
        response = self.client.post(
            "/projects/restore",
            files={"backup": ("bad.zip", output.getvalue(), "application/zip")},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(db.list_projects()), 1)

    def test_new_book_defaults_use_spread_and_cleanup_settings(self):
        response = self.client.post(
            "/projects",
            data={
                "title": "Default options book",
                "source_dir": str(self.camera),
                "page_size": "auto",
            },
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)
        new_id = int(response.headers["location"].split("?")[0].split("/")[-1])
        project = db.get_project(new_id)
        self.assertEqual(project["split_spreads"], 1)
        self.assertEqual(project["page_size"], "auto")
        self.assertEqual(project["dpi"], 300)
        self.assertEqual(project["ocr_engine"], "auto")
        self.assertEqual(project["auto_rotate"], 1)
        self.assertEqual(project["smart_crop"], 1)
        self.assertEqual(project["smart_dewarp"], 1)
        self.assertEqual(project["level_lighting"], 1)
        self.assertEqual(project["lighting_strength"], 75)
        # Deep neural unwarp stays opt-in; guarded fallback is automatic.
        self.assertEqual(project["dewarp"], 0)
        self.assertEqual(project["auto_wb"], 0)
        self.assertEqual(project["glare_reduction"], 0)

    def test_create_project_route_sets_split_spreads_and_ocr_language(self):
        response = self.client.post(
            "/projects",
            data={
                "title": "Spread book",
                "source_dir": str(self.camera),
                "language": "de-DE+en-US",
                "page_size": "auto",
                "split_spreads": "on",
            },
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)
        new_id = int(response.headers["location"].split("?")[0].split("/")[-1])
        project = db.get_project(new_id)
        self.assertEqual(project["split_spreads"], 1)
        self.assertEqual(project["ocr_language"], "deu+eng")

    def test_ajax_settings_save_updates_split_spreads_and_validates(self):
        import_images(self.pid, self.ctx)
        ok = self.client.post(
            f"/projects/{self.pid}/settings?ajax=1",
            data={
                "source_dir": str(self.camera),
                "page_size": "auto",
                "dpi": "300",
                "split_spreads": "on",
                "auto_rotate": "on",
                "smart_crop": "on",
                "smart_dewarp": "on",
            },
        )
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json()["ok"])
        self.assertEqual(db.get_project(self.pid)["split_spreads"], 1)
        self.assertEqual(db.get_project(self.pid)["status"], "needs_import")

        bad = self.client.post(
            f"/projects/{self.pid}/settings?ajax=1",
            data={"source_dir": str(self.camera), "page_size": "custom"},
        )
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Custom size", bad.json()["detail"])

    def test_approve_all_approves_preprocessed_pages_only(self):
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        pages = db.list_pages(self.pid)
        db.update_page(pages[0]["id"], flags="orientation_review,dewarp_review")
        db.update_page(pages[1]["id"], status="error", flags="error")
        response = self.client.post(f"/api/projects/{self.pid}/pages/approve-all")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["approved_count"], 1)
        updated = db.list_pages(self.pid)
        self.assertEqual(updated[0]["approved"], 1)
        self.assertEqual(updated[1]["approved"], 0)

    def test_preprocess_progress_counter_is_monotonic(self):
        import_images(self.pid, self.ctx)
        events = []

        class Recorder(Quiet):
            cache = False

            def check_cancelled(self):
                pass

            def progress(self, percent, message=None):
                events.append((percent, message))

        preprocess_project(self.pid, Recorder())
        page_messages = [
            message
            for _, message in events
            if message and message.startswith("Processed ")
        ]
        self.assertEqual(page_messages, ["Processed 1/2 pages", "Processed 2/2 pages"])
        percents = [percent for percent, _ in events]
        self.assertEqual(percents, sorted(percents))

    def test_low_text_flag_clears_after_approval(self):
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        for page in db.list_pages(self.pid):
            db.update_page(page["id"], flags="single_page,leveled_lighting")
        book = Path(db.get_project(self.pid)["root_dir"])
        (book / "out").mkdir(parents=True, exist_ok=True)
        (book / "out" / "report.json").write_text(
            json.dumps(
                {
                    "ocr_revision": "rev-low",
                    "pages": [
                        {"page_no": 1, "characters": 10, "warning": "low_text"},
                        {"page_no": 2, "characters": 500, "warning": None},
                    ],
                }
            ),
            encoding="utf-8",
        )
        db.update_project(self.pid, status="done", ocr_revision="rev-low")
        detail = self.client.get(f"/projects/{self.pid}").text
        self.assertIn("Little searchable text", detail)
        self.assertIn("data-count-flagged>1<", detail)
        self.assertIn(
            'data-page-no="1" data-excluded="false" data-attention="true"', detail
        )

        # Approving a single low-text page resolves its flagged state
        approved = self.client.post(
            f"/api/projects/{self.pid}/pages/1", json={"approved": True}
        )
        self.assertEqual(approved.status_code, 200)
        detail = self.client.get(f"/projects/{self.pid}").text
        self.assertIn("Little searchable text", detail)
        self.assertIn("data-count-flagged>0<", detail)
        self.assertIn(
            'data-page-no="1" data-excluded="false" data-attention="false"', detail
        )

        # Approve all flagged also resolves low-text warnings
        pages = db.list_pages(self.pid)
        db.update_page(pages[0]["id"], approved=0)
        self.assertIn(
            "data-count-flagged>1<", self.client.get(f"/projects/{self.pid}").text
        )
        response = self.client.post(f"/api/projects/{self.pid}/pages/approve-all")
        self.assertEqual(response.status_code, 200)
        detail = self.client.get(f"/projects/{self.pid}").text
        self.assertIn("data-count-flagged>0<", detail)
        self.assertIn(
            'data-page-no="1" data-excluded="false" data-attention="false"', detail
        )

    def test_create_project_route_derives_title_and_hides_routine_flags(self):
        response = self.client.post(
            "/projects",
            data={
                "title": "",
                "source_dir": str(self.camera),
                "language": "de-DE",
                "page_size": "auto",
                "start_process": "1",
            },
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 303)
        new_id = int(response.headers["location"].split("?")[0].split("/")[-1])
        project = db.get_project(new_id)
        self.assertEqual(project["title"], self.camera.name)
        from textbook_scanner.jobs import manager

        manager.cancel_all()
        manager.wait_idle(timeout=30.0)

        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        pages = db.list_pages(self.pid)
        db.update_page(
            pages[0]["id"],
            flags="split_spread,orientation_checked,leveled_lighting,low_edge_confidence",
        )
        grid = self.client.get(f"/projects/{self.pid}/pages").text
        self.assertIn("Check edges", grid)
        self.assertNotIn(">split spread<", grid)
        self.assertNotIn(">orientation checked<", grid)

        detail = self.client.get(f"/api/projects/{self.pid}/pages/1").json()
        self.assertIn("ocr_text", detail)


if __name__ == "__main__":
    unittest.main()
