"""Tests for optional Fujifilm tether capture routes and UI."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from textbook_scanner import settings
from textbook_scanner.main import app
from textbook_scanner.routes import camera as camera_routes


def _isolate_settings(root: Path):
    return patch.multiple(
        settings,
        APP_ROOT=root,
        DATA_DIR=root / "data",
        PROJECTS_DIR=root / "projects",
        DB_PATH=root / "data/app.db",
        LOG_DIR=root / "data/logs",
    )


class CaptureUITests(unittest.TestCase):
    def test_capture_page_and_status_with_tether_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolate_settings(Path(tmp)):
                with TestClient(app) as client:
                    res = client.get("/capture")
                    self.assertEqual(res.status_code, 200)
                    self.assertIn("Camera Capture", res.text)

                    st = client.get("/api/capture/status")
                    self.assertEqual(st.status_code, 200)
                    data = st.json()
                    self.assertTrue(data["tether_available"])
                    self.assertFalse(data["streaming"])
                    self.assertIn("Create new book", res.text)
                    self.assertIn("Add to existing book", res.text)

    def test_capture_new_book_and_existing_book_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _isolate_settings(Path(tmp)):
                with TestClient(app) as client:
                    # Empty library: Add to existing book is present but disabled.
                    empty_res = client.get("/capture")
                    self.assertEqual(empty_res.status_code, 200)
                    self.assertIn('id="btn-mode-new"', empty_res.text)
                    self.assertIn('id="btn-mode-existing"', empty_res.text)
                    self.assertIn("Your library has no books yet", empty_res.text)

                    # Creating a book with split_spreads=1 preserves spread mode.
                    created = client.post(
                        "/capture/new-book",
                        data={"title": "Algebra", "source_dir": "", "split_spreads": "1"},
                        follow_redirects=False,
                    )
                    self.assertEqual(created.status_code, 303)
                    self.assertIn("/capture?project=1", created.headers["location"])

                    # With a book in library, /capture offers choosing it in Add to existing book.
                    with_books = client.get("/capture")
                    self.assertEqual(with_books.status_code, 200)
                    self.assertIn('id="cap-project-pick"', with_books.text)
                    self.assertIn("Algebra", with_books.text)
                    self.assertNotIn("Your library has no books yet", with_books.text)

                    # Selected project preserves split_spreads=1 and offers Change book.
                    selected = client.get("/capture?project=1")
                    self.assertEqual(selected.status_code, 200)
                    self.assertIn("Change book", selected.text)
                    self.assertIn('id="chk-spreads" checked', selected.text)

    def test_capture_new_book_split_spreads_parsing(self):
        from textbook_scanner import db

        with tempfile.TemporaryDirectory() as tmp:
            with _isolate_settings(Path(tmp)):
                with TestClient(app) as client:
                    for title, raw in [
                        ("Single", ""),
                        ("UpperFalse", "False"),
                        ("UpperOff", " OFF "),
                        ("Flat", "0"),
                        ("Spread", "1"),
                    ]:
                        res = client.post(
                            "/capture/new-book",
                            data={"title": title, "source_dir": "", "split_spreads": raw},
                            follow_redirects=False,
                        )
                        self.assertEqual(res.status_code, 303)
                    by_title = {p["title"]: p for p in db.list_projects()}
                    self.assertEqual(by_title["Single"]["split_spreads"], 0)
                    self.assertEqual(by_title["UpperFalse"]["split_spreads"], 0)
                    self.assertEqual(by_title["UpperOff"]["split_spreads"], 0)
                    self.assertEqual(by_title["Flat"]["split_spreads"], 0)
                    self.assertEqual(by_title["Spread"]["split_spreads"], 1)

    def test_capture_page_graceful_when_tether_not_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                _isolate_settings(Path(tmp)),
                patch.object(camera_routes, "_import_tether", return_value=(None, RuntimeError)),
            ):
                with TestClient(app) as client:
                    res = client.get("/capture")
                    self.assertEqual(res.status_code, 200)
                    self.assertIn("Tether mode not installed", res.text)

                    st = client.get("/api/capture/status")
                    self.assertEqual(st.status_code, 200)
                    self.assertFalse(st.json()["tether_available"])

    def test_capture_start_and_config_pass_valid_manager_kwargs(self):
        from fuji_tether.manager import CameraManager

        with tempfile.TemporaryDirectory() as tmp:
            mgr = CameraManager()
            with (
                _isolate_settings(Path(tmp)),
                patch.object(mgr, "start_streaming", return_value={"streaming": False}),
                patch.object(camera_routes, "_get_manager", return_value=(mgr, RuntimeError)),
            ):
                with TestClient(app) as client:
                    res = client.post(
                        "/api/capture/start",
                        json={
                            "source": "auto",
                            "capture_format": "jpg",
                            "split_spreads": True,
                            "auto_capture": False,
                        },
                    )
                    self.assertEqual(res.status_code, 200)
                    cfg = client.post(
                        "/api/capture/config",
                        json={
                            "capture_format": "jpg",
                            "split_spreads": False,
                            "auto_capture": True,
                        },
                    )
                    self.assertEqual(cfg.status_code, 200)


if __name__ == "__main__":
    unittest.main()
