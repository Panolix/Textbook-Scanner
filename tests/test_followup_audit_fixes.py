"""Regression tests for the follow-up audit fixes (2026-12)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

import desktop
from textbook_scanner import db, gpu, settings
from textbook_scanner.desktop_bridge import DesktopAPI
from textbook_scanner.main import app
from textbook_scanner.qa import phrase_check
from textbook_scanner.routes import camera as camera_routes


def _isolate(root: Path):
    return patch.multiple(
        settings,
        APP_ROOT=root,
        DATA_DIR=root / "data",
        PROJECTS_DIR=root / "projects",
        DB_PATH=root / "data/app.db",
        LOG_DIR=root / "data/logs",
    )


class DesktopFollowupTests(unittest.TestCase):
    def test_macos_confirm_close_handles_button_output_and_cancel(self):
        with patch.object(desktop.sys, "platform", "darwin"):
            with patch.object(
                desktop.subprocess,
                "run",
                return_value=Mock(
                    returncode=0, stdout="button returned:Close\n", stderr=""
                ),
            ):
                self.assertTrue(desktop._confirm_close())
            with patch.object(
                desktop.subprocess,
                "run",
                return_value=Mock(
                    returncode=0, stdout="button returned:Cancel\n", stderr=""
                ),
            ):
                self.assertFalse(desktop._confirm_close())
            with patch.object(
                desktop.subprocess,
                "run",
                return_value=Mock(
                    returncode=1,
                    stdout="",
                    stderr="execution error: User canceled. (-128)",
                ),
            ):
                self.assertFalse(desktop._confirm_close())
            with patch.object(
                desktop.subprocess,
                "run",
                return_value=Mock(returncode=1, stdout="", stderr="boom"),
            ):
                self.assertTrue(desktop._confirm_close())

    def test_configured_port_validates_value(self):
        with patch.dict(desktop.os.environ, {"TEXTBOOK_SCANNER_PORT": "not-a-port"}):
            with self.assertRaises(ValueError):
                desktop._configured_port()
        with patch.dict(desktop.os.environ, {"TEXTBOOK_SCANNER_PORT": "70000"}):
            with self.assertRaises(ValueError):
                desktop._configured_port()
        with patch.dict(desktop.os.environ, {"TEXTBOOK_SCANNER_PORT": "8123"}):
            self.assertEqual(desktop._configured_port(), 8123)

    def test_save_pdf_appends_suffix_without_clobbering_dotted_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with _isolate(root):
                settings.ensure_dirs()
                db.init_db()
                pid = db.create_project("Physics Vol 2", "", "")
                book = Path(db.get_project(pid)["root_dir"])
                out_dir = book / "out"
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "book.pdf").write_bytes(b"%PDF-1.4\n%test\n")
                window = Mock()
                window.get_current_url.return_value = "http://127.0.0.1:8141/projects/1"
                chosen = root / "Saved" / "Physics.Vol2"
                window.create_file_dialog.return_value = (str(chosen),)
                api = DesktopAPI("http://127.0.0.1:8141", window)
                saved = api.save_pdf(pid)
                self.assertEqual(Path(saved), chosen.with_name("Physics.Vol2.pdf"))
                self.assertTrue(Path(saved).is_file())


class HardwareAndQAFollowupTests(unittest.TestCase):
    def test_linux_cuda_check_does_not_call_windll(self):
        gpu._cuda_runtime_usable.cache_clear()
        try:
            with (
                patch.object(
                    gpu,
                    "available_onnx_providers",
                    return_value=("CUDAExecutionProvider", "CPUExecutionProvider"),
                ),
                patch.object(gpu, "_preload_cuda_dlls", return_value=True),
                patch.object(gpu.sys, "platform", "linux"),
            ):
                self.assertTrue(gpu._cuda_runtime_usable())
        finally:
            gpu._cuda_runtime_usable.cache_clear()

    def test_blank_phrases_are_ignored_in_phrase_check(self):
        check = phrase_check("Das ist ein Buch.", ["", "   ", "Buch"])
        self.assertEqual(check["expected_phrases"], 1)
        self.assertEqual(check["missing_phrases"], [])
        empty = phrase_check("Das ist ein Buch.", ["", "   "])
        self.assertEqual(empty["expected_phrases"], 0)
        self.assertIsNone(empty["phrase_recall"])


class RouteFollowupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="scanner-followup-")
        self.root = Path(self.temp.name)
        self.enterContext(self.temp)
        self.enterContext(_isolate(self.root))

    def test_cross_site_fetch_metadata_rejects_edits_but_not_navigation(self):
        with TestClient(app) as client:
            blocked = client.post(
                "/settings",
                data={"default_output_dir": ""},
                headers={"Sec-Fetch-Site": "cross-site"},
                follow_redirects=False,
            )
            self.assertEqual(blocked.status_code, 403)
            allowed = client.post(
                "/settings",
                data={"default_output_dir": ""},
                headers={"Sec-Fetch-Site": "same-origin"},
                follow_redirects=False,
            )
            self.assertEqual(allowed.status_code, 303)
            navigation = client.get("/", headers={"Sec-Fetch-Site": "cross-site"})
            self.assertEqual(navigation.status_code, 200)

    def test_backup_endpoint_is_post_only(self):
        settings.ensure_dirs()
        db.init_db()
        pid = db.create_project("Backup method", "", "")
        with TestClient(app) as client:
            self.assertEqual(client.get(f"/projects/{pid}/backup").status_code, 405)
            exported = client.post(f"/projects/{pid}/backup")
            self.assertEqual(exported.status_code, 200)
            self.assertTrue(exported.content.startswith(b"PK"))

    def test_camera_endpoints_reject_invalid_json_and_ids(self):
        fake_manager = Mock()
        with (
            patch.object(
                camera_routes, "_get_manager", return_value=(fake_manager, RuntimeError)
            ),
            TestClient(app) as client,
        ):
            bad = client.post(
                "/api/capture/snap",
                content=b"{bad",
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(bad.status_code, 400)
            bool_id = client.post("/api/capture/snap", json={"project_id": True})
            self.assertEqual(bool_id.status_code, 400)
            missing = client.post("/api/capture/snap", json={})
            self.assertEqual(missing.status_code, 400)
            self.assertEqual(missing.json()["detail"], "Select a book first.")
            relative = client.post(
                "/capture/new-book",
                data={"title": "X", "source_dir": "relative/path"},
                follow_redirects=False,
            )
            self.assertEqual(relative.status_code, 400)
            inside = client.post(
                "/capture/new-book",
                data={"title": "X", "source_dir": str(settings.PROJECTS_DIR / "x")},
                follow_redirects=False,
            )
            self.assertEqual(inside.status_code, 400)

    def test_job_log_outside_projects_dir_is_not_served(self):
        settings.ensure_dirs()
        db.init_db()
        pid = db.create_project("Logs", "", "")
        outside = self.root / "outside.log"
        outside.write_text("secret", encoding="utf-8")
        job = db.create_job(pid, "process", str(outside))
        with TestClient(app) as client:
            response = client.get(f"/projects/{pid}/logs/{job}")
            self.assertEqual(response.status_code, 404)
            status = client.get(f"/api/jobs/{job}")
            self.assertEqual(status.status_code, 200)
            self.assertEqual(status.json()["log"], "")

    def test_page_image_decode_error_is_not_a_500(self):
        settings.ensure_dirs()
        db.init_db()
        pid = db.create_project("Decode", "", "")
        book = Path(db.get_project(pid)["root_dir"])
        original = book / "originals" / "broken.jpg"
        original.parent.mkdir(parents=True, exist_ok=True)
        original.write_bytes(b"not an image")
        db.add_page(pid, 1, "broken.jpg", str(original), 0, 0, "")
        page = db.get_page(pid, 1)
        db.update_page(
            page["id"],
            original_path=str(original),
            original_hash="a" * 64,
        )
        with TestClient(app) as client:
            response = client.get(f"/projects/{pid}/page/1/camera")
            self.assertEqual(response.status_code, 404)

    def test_fail_running_jobs_resets_only_preprocessing_projects(self):
        settings.ensure_dirs()
        db.init_db()
        preprocessing = db.create_project("Preprocessing", "", "")
        db.update_project(preprocessing, status="preprocessing")
        db.create_job(preprocessing, "preprocess", "")
        prepared = db.create_project("Prepared", "", "")
        db.update_project(prepared, status="preprocessed")
        db.create_job(prepared, "ocr", "")
        db.fail_running_jobs()
        self.assertEqual(
            db.get_project(preprocessing)["status"], "needs_preprocess"
        )
        self.assertEqual(db.get_project(prepared)["status"], "preprocessed")


if __name__ == "__main__":
    unittest.main()
