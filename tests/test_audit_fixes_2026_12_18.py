"""Regression tests for the December 2026 deep audit fixes."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from textbook_scanner import db, settings
from textbook_scanner.jobs import JobContext, StageContext
from textbook_scanner.main import app
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.ocr import _build_structured_markdown
from textbook_scanner.pipeline.prepare import ensure_import
from textbook_scanner.pipeline.smart_dewarp import mesh_is_safe


class QuietCtx:
    cache = True

    def __init__(self) -> None:
        self.logs: list[str] = []

    def log(self, message):
        self.logs.append(str(message))

    def progress(self, percent, message=None):
        pass


class AuditDecember2026Tests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-audit-dec-")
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
        Image.new("RGB", (300, 400), "white").save(self.camera / "1.jpg")
        self.pid = db.create_project("Audit book", "Test", str(self.camera))
        db.update_project(
            self.pid, auto_rotate=0, smart_crop=0, smart_dewarp=0, page_size="a4"
        )
        self.book = Path(db.get_project(self.pid)["root_dir"])
        self.ctx = QuietCtx()

    def test_page_edit_does_not_downgrade_needs_import(self):
        import_images(self.pid, self.ctx)
        db.update_project(self.pid, status="needs_import")
        response = self.client.post(
            f"/api/projects/{self.pid}/pages/1",
            json={"expected_phrases": ["hello"]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(db.get_project(self.pid)["status"], "needs_import")

    def test_source_dir_change_with_same_filename_triggers_import(self):
        import_images(self.pid, self.ctx)
        other = self.root / "other-camera"
        other.mkdir()
        Image.new("RGB", (300, 400), "white").save(other / "1.jpg")
        db.update_project(self.pid, source_dir=str(other))
        with patch(
            "textbook_scanner.pipeline.prepare.import_images"
        ) as mocked_import:
            fake_ctx = SimpleNamespace(
                job_id="job-1",
                log_path=self.root / "job.log",
                project=None,
                cache=True,
                metrics={"cache_hits": 0, "timings": {}},
                log=lambda _msg: None,
                progress=lambda *_args, **_kwargs: None,
                check_cancelled=lambda: None,
            )
            ensure_import(self.pid, fake_ctx)
        self.assertTrue(mocked_import.called)

    def test_security_headers_and_health_endpoint(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})
        self.assertEqual(response.headers.get("x-frame-options"), "DENY")
        self.assertIn("frame-ancestors 'none'", response.headers.get("content-security-policy", ""))
        self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")

    def test_output_route_rejects_arbitrary_html_files(self):
        out = self.book / "out"
        out.mkdir(parents=True, exist_ok=True)
        (out / "evil.html").write_text("<script>alert(1)</script>", encoding="utf-8")
        response = self.client.get(f"/projects/{self.pid}/output/evil.html")
        self.assertEqual(response.status_code, 404)

    def test_restore_rejects_extra_html_file(self):
        import_images(self.pid, self.ctx)
        exported = self.client.post(f"/projects/{self.pid}/backup")
        self.assertEqual(exported.status_code, 200)
        source = self.root / "backup.zip"
        source.write_bytes(exported.content)
        crafted = self.root / "crafted.zip"
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(
            crafted, "w", compression=zipfile.ZIP_STORED
        ) as target:
            for entry in original.infolist():
                data = original.read(entry.filename)
                if entry.filename == "project.json":
                    import hashlib
                    import json

                    manifest = json.loads(data)
                    evil = b"<script>alert(1)</script>"
                    manifest["files"]["out/evil.html"] = hashlib.sha256(evil).hexdigest()
                    data = json.dumps(manifest).encode()
                    target.writestr(entry, data)
                    target.writestr("out/evil.html", evil)
                else:
                    target.writestr(entry, data)
        response = self.client.post(
            "/projects/restore",
            files={"backup": ("crafted.zip", crafted.read_bytes(), "application/zip")},
            follow_redirects=False,
        )
        self.assertEqual(response.status_code, 400)

    def test_malformed_backup_manifest_returns_400(self):
        for payload in (
            {"schema_version": 1, "project": [], "pages": [], "files": {}},
            {"schema_version": 1, "project": {}, "pages": [1], "files": {}},
            {
                "schema_version": 1,
                "project": {"split_overrides": "[]"},
                "pages": [],
                "files": {},
            },
        ):
            import io
            import json

            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("project.json", json.dumps(payload))
            response = self.client.post(
                "/projects/restore",
                files={"backup": ("bad.zip", buffer.getvalue(), "application/zip")},
                follow_redirects=False,
            )
            self.assertEqual(response.status_code, 400)

    def test_figure_title_markdown_collapses_whitespace(self):
        markdown = _build_structured_markdown(
            "Book",
            [[{"label": "figure_title", "text": "Figure   one\n   two"}]],
            ["Figure   one\n   two"],
            [{"page_no": 1}],
            None,
        )
        self.assertIn("*Figure one two*", markdown)

    def test_nested_stage_progress_composes_through_parent(self):
        seen: list[int] = []
        base = JobContext("job", self.root / "job.log")
        with patch.object(
            JobContext,
            "progress",
            lambda _self, percent, message=None: seen.append(percent),
        ):
            outer = StageContext(base, 68, 100)
            inner = StageContext(outer, 90, 98)
            inner.progress(100)
        self.assertEqual(seen[-1], 99)

    def test_safe_filename_strips_url_and_reserved_components(self):
        self.assertEqual(db.safe_filename("C# Guide in 2024"), "C Guide in 2024.pdf")
        self.assertEqual(db.safe_filename("100% Pure"), "100 Pure.pdf")
        self.assertEqual(db.safe_filename("CON.txt"), "book.pdf")

    def test_mesh_is_safe_checks_all_frame_edges(self):
        mesh = np.zeros((20, 30, 2), dtype=np.float32)
        self.assertTrue(mesh_is_safe(mesh))
        top_shift = mesh.copy()
        top_shift[0, 10, 0] = 1.0
        self.assertFalse(mesh_is_safe(top_shift))
        side_shift = mesh.copy()
        side_shift[10, 0, 1] = 1.0
        self.assertFalse(mesh_is_safe(side_shift))


if __name__ == "__main__":
    unittest.main()
