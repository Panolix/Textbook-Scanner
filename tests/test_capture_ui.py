"""Tests for optional Fujifilm tether capture routes and UI."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from textbook_scanner.main import app
from textbook_scanner.routes import camera as camera_routes


class CaptureUITests(unittest.TestCase):
    def test_capture_page_and_status_with_tether_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("textbook_scanner.settings.DATA_DIR", Path(tmp)):
                with TestClient(app) as client:
                    res = client.get("/capture")
                    self.assertEqual(res.status_code, 200)
                    self.assertIn("Camera Capture", res.text)

                    st = client.get("/api/capture/status")
                    self.assertEqual(st.status_code, 200)
                    data = st.json()
                    self.assertTrue(data["tether_available"])
                    self.assertFalse(data["streaming"])

    def test_capture_page_graceful_when_tether_not_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("textbook_scanner.settings.DATA_DIR", Path(tmp)),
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
                patch("textbook_scanner.settings.DATA_DIR", Path(tmp)),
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
