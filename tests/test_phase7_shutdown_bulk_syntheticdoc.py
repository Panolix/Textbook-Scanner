"""Regression tests for phase 7: shutdown lock, bulk approvals, SyntheticDoc copy."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

import desktop
from textbook_scanner import db, settings
from textbook_scanner.jobs import manager
from textbook_scanner.pipeline import syntheticdoc


class Phase7Tests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-phase7-")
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
        db.init_db()

    def test_desktop_lock_waits_for_tracked_worker_on_early_desktop_return(self):
        release = threading.Event()
        started = threading.Event()

        def worker(project_id, ctx):
            started.set()
            release.wait(5)

        def fake_run_desktop(_port):
            pid = db.create_project("Locked book", "", "")
            manager.start(pid, "process", worker)
            self.assertTrue(started.wait(5))
            # Simulate stop_server() join timeout returning before the worker ends.
            return

        main_thread = threading.Thread(
            target=desktop.main,
            kwargs={},
            daemon=True,
        )
        with (
            patch.multiple(
                desktop,
                _run_desktop=fake_run_desktop,
                _configure_logging=lambda: None,
                _log=lambda *_: None,
                _message_box=lambda *_: None,
            ),
            patch.dict(desktop.os.environ, {"TEXTBOOK_SCANNER_PORT": ""}),
            patch.object(
                settings,
                "ensure_dirs",
                lambda: settings.DATA_DIR.mkdir(parents=True, exist_ok=True),
            ),
        ):
            # Fake run needs project/root dirs; make standard dirs first.
            for name in ("data", "projects"):
                (self.root / name).mkdir(parents=True, exist_ok=True)
            main_thread.start()
            self.assertTrue(started.wait(5))
            time.sleep(0.1)
            # The main thread is blocked in its finally waiting for the worker.
            self.assertTrue(main_thread.is_alive())
            self.assertIsNone(desktop._acquire_instance_lock())
            release.set()
            main_thread.join(10)
            self.assertFalse(main_thread.is_alive())
        second = desktop._acquire_instance_lock()
        self.assertIsNotNone(second)
        second.__exit__(None, None, None)

    def test_bulk_approval_matches_eligibility_in_one_statement(self):
        pid = db.create_project("Bulk book", "", "")
        pages = []
        for no in range(1, 51):
            status = "preprocessed"
            excluded = 1 if no % 11 == 0 else 0
            approved = 1 if no % 7 == 0 else 0
            if no % 13 == 0:
                status = "error"
            pages.append(
                {
                    "page_no": no,
                    "source_name": f"p{no}.jpg",
                    "source_path": str(self.root / f"p{no}.jpg"),
                    "work_path": "",
                    "thumb_path": "",
                    "width": 10,
                    "height": 10,
                    "status": status,
                    "flags": "",
                    "excluded": excluded,
                    "approved": approved,
                }
            )
        db.replace_pages(pid, pages)
        before = db.list_pages(pid)
        expected = sum(
            1
            for p in before
            if not p["excluded"] and p["status"] == "preprocessed" and not p["approved"]
        )
        calls = []
        real_connect = db.connect

        def counting_connect():
            calls.append(1)
            return real_connect()

        with patch("textbook_scanner.db.connect", side_effect=counting_connect):
            updated = db.approve_all_pages(pid)
        self.assertEqual(updated, expected)
        self.assertEqual(len(calls), 1)
        after = db.list_pages(pid)
        for old, new in zip(before, after, strict=True):
            eligible = (
                not old["excluded"]
                and old["status"] == "preprocessed"
                and not old["approved"]
            )
            self.assertEqual(new["approved"], 1 if (old["approved"] or eligible) else 0)
        # Repeating the update changes nothing.
        self.assertEqual(db.approve_all_pages(pid), 0)

    def test_bulk_approval_route_uses_single_batched_update(self):
        from fastapi.testclient import TestClient
        from textbook_scanner.main import app

        pid = db.create_project("Bulk route", "", "")
        db.replace_pages(
            pid,
            [
                {
                    "page_no": no,
                    "source_name": f"p{no}.jpg",
                    "source_path": str(self.root / f"p{no}.jpg"),
                    "work_path": "",
                    "thumb_path": "",
                    "width": 10,
                    "height": 10,
                    "status": "preprocessed",
                    "flags": "",
                    "excluded": 0,
                    "approved": 0,
                }
                for no in range(1, 31)
            ],
        )
        with TestClient(app) as client:
            with patch(
                "textbook_scanner.db.update_page",
                side_effect=AssertionError(
                    "bulk approval must not update page by page"
                ),
            ):
                response = client.post(f"/api/projects/{pid}/pages/approve-all")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["approved_count"], 30)

    def test_unwarp_padded_uses_copy_false_and_bit_identical_rasters(self):
        height, width = 24, 32
        rows = np.linspace(-1, 1, 12, dtype=np.float32)
        cols = np.linspace(-1, 1, 16, dtype=np.float32)
        gx, gy = np.meshgrid(cols, rows)
        grid = np.stack([gx, gy], axis=-1).astype(np.float32)
        image = (
            np.arange(height * width * 3, dtype=np.uint8)
            .reshape(height, width, 3)
            .copy()
        )

        interpolation = syntheticdoc._interpolate_grid(grid, width, height)
        self.assertEqual(interpolation.dtype, np.float32)
        self.assertTrue(np.shares_memory(interpolation, interpolation))  # sanity

        seen = []

        class TrackingArray(np.ndarray):
            def astype(self, dtype, copy=True, **kwargs):
                seen.append(copy)
                return super().astype(dtype, copy=copy, **kwargs)

        tracked = interpolation.view(TrackingArray)
        with patch.object(syntheticdoc, "_interpolate_grid", return_value=tracked):
            output = syntheticdoc.unwarp_padded(image, grid)
        self.assertEqual(seen, [False])

        # Manual reference using the old conversion semantics.
        map_x = ((interpolation[..., 0] + 1.0) * 0.5) * (width - 1)
        map_y = ((interpolation[..., 1] + 1.0) * 0.5) * (height - 1)
        expected = cv2.remap(
            image,
            map_x,
            map_y,
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        np.testing.assert_array_equal(output, expected)

        # Float64 grids still convert correctly and identically to the old path.
        grid64 = grid.astype(np.float64) * 0.75
        reference_interp = syntheticdoc._interpolate_grid(grid64, width, height)
        reference_cast = reference_interp.astype(np.float32)
        with patch.object(
            syntheticdoc, "_interpolate_grid", return_value=reference_interp
        ):
            output64 = syntheticdoc.unwarp_padded(image, grid64)
        map_x = ((reference_cast[..., 0] + 1.0) * 0.5) * (width - 1)
        map_y = ((reference_cast[..., 1] + 1.0) * 0.5) * (height - 1)
        expected64 = cv2.remap(
            image,
            map_x,
            map_y,
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        np.testing.assert_array_equal(output64, expected64)


if __name__ == "__main__":
    unittest.main()
