"""Regression tests for the post-1.1.1 audit fixes."""

from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from textbook_scanner import db, settings, versions
from textbook_scanner.main import app
from textbook_scanner.pipeline import dewarp
from textbook_scanner.pipeline.import_images import import_images


class Quiet:
    cache = True

    def log(self, message):
        pass

    def progress(self, percent, message=None):
        pass


class PostReleaseAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-post-audit-")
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
        for n in (1, 2, 3):
            Image.new("RGB", (600, 800), "white").save(self.camera / f"{n}.jpg")
        self.pid = db.create_project(
            "Post audit book", "Test", str(self.camera), page_size="a4"
        )
        db.update_project(self.pid, auto_rotate=0, smart_crop=0, smart_dewarp=0)
        self.book = Path(db.get_project(self.pid)["root_dir"])
        self.ctx = Quiet()

    def import_pages(self):
        import_images(self.pid, self.ctx)
        return db.list_pages(self.pid)

    def test_dewarp_serializes_inference_with_shared_gpu_lock(self):
        class TrackingLock:
            def __init__(self):
                self.depth = 0
                self.entries = 0

            def __enter__(self):
                self.depth += 1
                self.entries += 1
                return self

            def __exit__(self, *exc):
                self.depth -= 1

        tracker = TrackingLock()

        class FakeSession:
            def __init__(self):
                self.lock_depth = None
                self.input_name = None

            def get_inputs(self):
                return [SimpleNamespace(name="image")]

            def run(self, _outputs, feeds):
                self.lock_depth = tracker.depth
                self.input_name = next(iter(feeds))
                return [np.zeros((1, 2, 45, 31), dtype=np.float32)]

        session = FakeSession()
        with (
            patch.object(dewarp, "_SESSION_LOCK", tracker),
            patch.object(dewarp, "_SESSION", session),
        ):
            result = dewarp.dewarp_page(np.zeros((32, 24, 3), dtype=np.uint8))
        self.assertEqual(result.shape, (32, 24, 3))
        self.assertGreaterEqual(tracker.entries, 1)
        self.assertEqual(session.lock_depth, 1)
        self.assertEqual(session.input_name, "image")
        self.assertFalse(hasattr(dewarp, "MODEL_DIR"))
        self.assertFalse(hasattr(dewarp, "MODEL_FILES"))

    def test_runtime_versions_reports_onnxruntime_gpu_fallback(self):
        self.addCleanup(versions.runtime_versions.cache_clear)

        def fake_version(available):
            def resolve(distribution):
                if distribution.startswith("onnxruntime"):
                    if distribution in available:
                        return available[distribution]
                    raise versions.importlib.metadata.PackageNotFoundError(distribution)
                return "1.0.0"

            return resolve

        cases = [
            ({"onnxruntime": "1.32.0"}, "1.32.0"),
            ({"onnxruntime-directml": "1.24.4"}, "directml-1.24.4"),
            ({"onnxruntime-gpu": "1.23.0"}, "gpu-1.23.0"),
            (
                {"onnxruntime-directml": "1.24.4", "onnxruntime-gpu": "1.23.0"},
                "directml-1.24.4",
            ),
            ({}, "unavailable"),
        ]
        try:
            for available, expected in cases:
                with self.subTest(available=available):
                    versions.runtime_versions.cache_clear()
                    with patch.object(
                        versions.importlib.metadata,
                        "version",
                        side_effect=fake_version(available),
                    ):
                        self.assertEqual(
                            versions.runtime_versions()["onnxruntime"], expected
                        )
        finally:
            versions.runtime_versions.cache_clear()

    def test_page_metadata_prefers_book_txt_and_maps_output_pages(self):
        pages = self.import_pages()
        out = self.book / "out"
        out.mkdir(exist_ok=True)
        (out / "book.pdf").write_bytes(b"%PDF-1.4\n")
        db.update_project(self.pid, status="done", flatfield_page=1)
        db.update_page(pages[1]["id"], excluded=1)
        (out / "book.txt").write_text("Third page OCR text", encoding="utf-8")

        with patch(
            "textbook_scanner.routes.pages.PdfReader",
            side_effect=AssertionError("PDF should not be parsed"),
        ):
            third = self.client.get(f"/api/projects/{self.pid}/pages/3").json()
            flatfield = self.client.get(f"/api/projects/{self.pid}/pages/1").json()
            excluded = self.client.get(f"/api/projects/{self.pid}/pages/2").json()
        self.assertEqual(third["ocr_text"], "Third page OCR text")
        self.assertEqual(flatfield["ocr_text"], "")
        self.assertEqual(excluded["ocr_text"], "")

    def test_page_metadata_falls_back_to_pdf_when_book_txt_count_mismatches(self):
        self.import_pages()
        out = self.book / "out"
        out.mkdir(exist_ok=True)
        (out / "book.pdf").write_bytes(b"%PDF-1.4\n")
        (out / "book.txt").write_text("stale single chunk", encoding="utf-8")
        db.update_project(self.pid, status="done")

        class FakePage:
            def __init__(self, text):
                self.text = text

            def extract_text(self):
                return self.text

        fake_reader = SimpleNamespace(
            pages=[
                FakePage("first PDF page"),
                FakePage("second PDF page"),
                FakePage("third PDF page"),
            ]
        )
        with patch(
            "textbook_scanner.routes.pages.PdfReader", return_value=fake_reader
        ) as reader_cls:
            second = self.client.get(f"/api/projects/{self.pid}/pages/2").json()
        self.assertEqual(second["ocr_text"], "second PDF page")
        reader_cls.assert_called_once()
        self.assertEqual(Path(reader_cls.call_args.args[0]).name, "book.pdf")

    def test_edit_page_deduplicates_manual_pending_flag(self):
        self.import_pages()
        payloads = (
            {"rotation": 90},
            {"rotation": 180},
            {"crop": [0.1, 0.1, 0.9, 0.9]},
        )
        response = None
        for payload in payloads:
            response = self.client.post(
                f"/api/projects/{self.pid}/pages/1", json=payload
            )
            self.assertEqual(response.status_code, 200)
        flags = response.json()["flags"]
        self.assertEqual(flags.count("manual_pending"), 1)
        self.assertNotIn("", flags)
        stored = db.get_page(self.pid, 1)["flags"].split(",")
        self.assertEqual(stored.count("manual_pending"), 1)

    def test_page_image_rejects_paths_outside_project_root(self):
        pages = self.import_pages()
        outside = self.root / "outside.jpg"
        Image.new("RGB", (60, 80), "white").save(outside)
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/page/1/source").status_code, 200
        )
        db.update_page(pages[0]["id"], source_path=str(outside))
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/page/1/source").status_code, 404
        )
        db.update_page(pages[0]["id"], original_path=str(outside))
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/page/1/original").status_code, 404
        )
        db.update_page(pages[1]["id"], work_path=str(outside))
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/page/2/work").status_code, 404
        )
        db.update_page(pages[2]["id"], thumb_path=str(outside))
        self.assertEqual(
            self.client.get(f"/projects/{self.pid}/page/3/thumb").status_code, 404
        )

    def test_compare_route_rejects_non_positive_pages(self):
        for pages in ([0], [-1], [1, 0]):
            response = self.client.post(
                f"/api/projects/{self.pid}/compare", json={"pages": pages}
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn("positive", response.json()["detail"])
        with patch(
            "textbook_scanner.routes.jobs.manager.start", return_value="job-1"
        ) as start:
            ok = self.client.post(
                f"/api/projects/{self.pid}/compare", json={"pages": [1, 3]}
            )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json(), {"job_id": "job-1"})
        start.assert_called_once()

    def test_job_log_guards_empty_and_missing_path(self):
        empty_job = db.create_job(self.pid, "process", "")
        response = self.client.get(f"/projects/{self.pid}/logs/{empty_job}")
        self.assertEqual(response.status_code, 404)

        missing_job = db.create_job(
            self.pid, "process", str(self.book / "logs" / "missing.log")
        )
        response = self.client.get(f"/projects/{self.pid}/logs/{missing_job}")
        self.assertEqual(response.status_code, 404)

        log = self.book / "logs" / "ok.log"
        log.write_text("job output", encoding="utf-8")
        real_job = db.create_job(self.pid, "process", str(log))
        response = self.client.get(f"/projects/{self.pid}/logs/{real_job}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "job output")

    def test_flash_level_is_allowlisted(self):
        ok = self.client.get("/", params={"msg": "Saved", "level": "ok"})
        self.assertEqual(ok.status_code, 200)
        self.assertIn('class="flash ok"', ok.text)
        err = self.client.get("/", params={"msg": "Failed", "level": "error"})
        self.assertEqual(err.status_code, 200)
        self.assertIn('class="flash error"', err.text)
        injected = self.client.get(
            "/", params={"msg": "Saved", "level": "evil extra-class"}
        )
        self.assertEqual(injected.status_code, 200)
        self.assertIn('class="flash ok"', injected.text)
        self.assertNotIn("evil extra-class", injected.text)


class ReleaseConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1]

    def test_license_notice_and_font_files_match_canonical_metadata(self):
        for name in (
            "LICENSE",
            "NOTICE",
            "COMMERCIAL.md",
            "CLA.md",
            "THIRD_PARTY_LICENSES.md",
        ):
            self.assertTrue((self.root / name).is_file(), name)
        notice = (self.root / "NOTICE").read_text(encoding="utf-8")
        license_text = (self.root / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("© 2025-2026 Panagiotis Smponias", notice)
        self.assertIn("Textbook Scanner", license_text)
        self.assertIn("SPDX-License-Identifier: CC-BY-NC-SA-4.0", license_text)
        font_license = (
            self.root / "src/textbook_scanner/static/fonts/LICENSE.txt"
        ).read_text(encoding="utf-8")
        self.assertIn("SIL OPEN FONT LICENSE Version 1.1", font_license)
        self.assertIn("Inter Project Authors", font_license)

        project = tomllib.loads(
            (self.root / "pyproject.toml").read_text(encoding="utf-8")
        )["project"]
        self.assertEqual(project["license"], "CC-BY-NC-SA-4.0")
        self.assertEqual(project["authors"][0]["name"], "Panagiotis Smponias")
        self.assertIn("Local-first desktop app", project["description"])
        self.assertIn("macOS", project["description"])
        self.assertIn("Repository", project["urls"])

    def test_installer_and_release_scripts_use_canonical_names_and_licenses(self):
        iss = (self.root / "packaging/windows.iss").read_text(encoding="utf-8")
        for needle in (
            "AppPublisher=Panagiotis Smponias",
            "AppCopyright=Copyright © 2025-2026 Panagiotis Smponias. Licensed under CC BY-NC-SA 4.0.",
            "AppUpdatesURL=https://github.com/Panolix/Textbook-Scanner/releases",
            "LicenseFile=..\\LICENSE",
            "OutputBaseFilename=TextbookScanner-{#AppVersion}-windows-x64-setup",
            'Name: "{group}\\Uninstall Textbook Scanner"; Filename: "{uninstallexe}"',
            'Source: "..\\LICENSE"; DestDir: "{app}\\docs"',
            'Source: "..\\THIRD_PARTY_LICENSES.md"; DestDir: "{app}\\docs"',
        ):
            self.assertIn(needle, iss)
        self.assertIn("Result := 'Panolix.TextbookScanner'", iss)
        self.assertIn('AppUserModelID: "Panolix.TextbookScanner"', iss)

        build_installer = (self.root / "scripts/build_installer.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            'installer = output / f"TextbookScanner-{version}-windows-x64-setup.exe"',
            build_installer,
        )
        self.assertIn('"THIRD_PARTY_LICENSES.md"', build_installer)
        self.assertIn("Inter-LICENSE.txt", build_installer)

        bundle_inputs = (self.root / "scripts/bundle_inputs.py").read_text(
            encoding="utf-8"
        )
        for name in (
            "LICENSE",
            "NOTICE",
            "COMMERCIAL.md",
            "CLA.md",
            "THIRD_PARTY_LICENSES.md",
        ):
            self.assertIn(f'"{name}"', bundle_inputs)

        workflow = (self.root / ".github/workflows/release.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("TextbookScanner-$env:VERSION-windows-x64-setup.exe", workflow)
        self.assertIn('--title "Textbook Scanner v$env:VERSION"', workflow)
        self.assertNotIn("TextbookScanner-$env:VERSION-Setup.exe", workflow)

    def test_process_ui_uses_explicit_full_rebuild_action(self):
        template = (
            self.root / "src/textbook_scanner/templates/project.html"
        ).read_text(encoding="utf-8")
        self.assertNotIn('id="force-process"', template)
        self.assertIn('data-force="true"', template)
        self.assertIn(">Reprocess all pages from scratch</button>", template)
        self.assertIn("<strong>Single stages</strong>", template)
        self.assertIn("<strong>Full rebuild</strong>", template)
        self.assertIn('id="process-tools"', template)
        self.assertIn("Reprocess, rebuild &amp; OCR tools", template)
        self.assertIn(">Reprocess pages only</button>", template)
        self.assertIn(">Rebuild PDF only</button>", template)
        self.assertLess(
            template.index('id="process-tools"'), template.index('id="pages"')
        )
        app_js = (self.root / "src/textbook_scanner/static/app.js").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("force-process", app_js)
        self.assertIn("job.dataset.force === 'true'", app_js)
        self.assertIn("if (force) url += '?force=true';", app_js)
        self.assertIn("['done', 'cancelled'].includes(data.status)", app_js)

    def test_dialogs_lock_background_scroll(self):
        app_js = (self.root / "src/textbook_scanner/static/app.js").read_text(
            encoding="utf-8"
        )
        css = (self.root / "src/textbook_scanner/static/style.css").read_text(
            encoding="utf-8"
        )
        self.assertIn("function syncModalScrollLock()", app_js)
        self.assertIn("document.documentElement.classList.toggle('modal-open'", app_js)
        self.assertIn("syncModalScrollLock();", app_js)
        self.assertIn("html.modal-open { overflow: hidden; }", css)
        self.assertIn("overscroll-behavior: contain", css)

    def test_readme_and_docs_match_current_release_and_installation_notes(self):
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        version = tomllib.loads(
            (self.root / "pyproject.toml").read_text(encoding="utf-8")
        )["project"]["version"]
        self.assertIn("## Installation", readme)
        self.assertIn("Windows\nSmartScreen", readme)
        self.assertIn(f"docs/RELEASE_{version}.md", readme)
        self.assertNotIn("docs/RELEASE_0.2.1.md", readme)
        self.assertNotIn("currently required for\nautomatic orientation", readme)
        self.assertIn("CC BY-NC-SA 4.0", readme)


if __name__ == "__main__":
    unittest.main()
