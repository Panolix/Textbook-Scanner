"""Regression tests for phase 8: packaged OCR smoke and release metadata."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import desktop  # noqa: E402
import packaged_ocr_smoke as smoke  # noqa: E402


class Phase8Tests(unittest.TestCase):
    def test_browser_mode_shutdown_file_exits_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutdown = Path(tmp) / "shutdown.request"
            with (
                patch.object(desktop, "_wait_for_server"),
                patch.dict(
                    os.environ,
                    {
                        "TEXTBOOK_SCANNER_NO_BROWSER": "1",
                        "TEXTBOOK_SCANNER_AUTOCLOSE": "",
                        "TEXTBOOK_SCANNER_SHUTDOWN_FILE": str(shutdown),
                    },
                ),
            ):
                thread = threading.Thread(
                    target=desktop._serve_in_browser,
                    args=("http://127.0.0.1:9", threading.Event(), []),
                    daemon=True,
                )
                thread.start()
                time.sleep(0.1)
                self.assertTrue(thread.is_alive())
                shutdown.write_text("stop", encoding="utf-8")
                thread.join(3)
            self.assertFalse(thread.is_alive())

    def test_packaged_ocr_smoke_fixture_and_workflow_wiring(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = smoke.make_fixture(Path(tmp))
            self.assertTrue(fixture.is_file())
            self.assertIn("TEXTBOOK SCANNER", smoke.EXPECTED_PHRASES)
        script = (ROOT / "scripts/packaged_ocr_smoke.py").read_text(encoding="utf-8")
        for needle in (
            "TEXTBOOK_SCANNER_BROWSER",
            "TEXTBOOK_SCANNER_HOME",
            "TEXTBOOK_SCANNER_SHUTDOWN_FILE",
            "Model integrity",
            "All pinned models verified",
            "expected_phrases",
            "missing_phrases",
            "PdfReader",
            "shutdown.request",
        ):
            self.assertIn(needle, script)

        windows = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
        self.assertIn("scripts\\packaged_ocr_smoke.py", windows)
        self.assertLess(
            windows.index("scripts\\packaged_ocr_smoke.py"),
            windows.index("scripts\\build_installer.py"),
        )
        unix = (ROOT / ".github/workflows/release-unix.yml").read_text(encoding="utf-8")
        self.assertGreaterEqual(unix.count("scripts/packaged_ocr_smoke.py"), 2)
        self.assertLess(
            unix.index("bash scripts/build_linux.sh"),
            unix.index("dist/linux-stage/TextbookScanner/textbook-scanner"),
        )
        self.assertLess(
            unix.index("dist/linux-stage/TextbookScanner/textbook-scanner"),
            unix.index("Publish Linux packages to release"),
        )
        self.assertLess(
            unix.index("bash scripts/build_macos.sh"),
            unix.index("dist/Textbook Scanner.app/Contents/MacOS/Textbook Scanner"),
        )
        self.assertLess(
            unix.index("dist/Textbook Scanner.app/Contents/MacOS/Textbook Scanner"),
            unix.index("Upload arm64 app artifact"),
        )
        docs = (ROOT / "docs/INSTALLER.md").read_text(encoding="utf-8")
        self.assertIn("packaged ocr smoke", docs.lower())
        self.assertIn("frozen browser-mode ocr smoke", docs.lower())

    def test_fuji_tether_wheel_lock_and_notices_agree(self):
        wheels = sorted((ROOT / "packaging/tether").glob("fuji_tether-*.whl"))
        self.assertEqual(len(wheels), 1)
        wheel = wheels[0]
        match = re.fullmatch(
            r"fuji_tether-(\d+\.\d+\.\d+)-py3-none-any\.whl", wheel.name
        )
        self.assertIsNotNone(match, wheel.name)
        version = match.group(1)
        with zipfile.ZipFile(wheel) as archive:
            metadata_name = next(
                name
                for name in archive.namelist()
                if name.endswith(".dist-info/METADATA")
            )
            metadata = archive.read(metadata_name).decode("utf-8")
        self.assertIn(f"Version: {version}", metadata)
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        package = next(p for p in lock["package"] if p["name"] == "fuji-tether")
        self.assertEqual(package["version"], version)
        self.assertEqual(package["source"]["path"], f"packaging/tether/{wheel.name}")
        self.assertEqual(package["wheels"][0]["filename"], wheel.name)
        self.assertEqual(package["wheels"][0]["hash"], "sha256:" + hashlib.sha256(wheel.read_bytes()).hexdigest())
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn(
            f"fuji-tether>={version}",
            pyproject["project"]["dependencies"],
        )
        self.assertEqual(
            pyproject["tool"]["uv"]["sources"]["fuji-tether"]["path"],
            f"packaging/tether/{wheel.name}",
        )
        notices = (ROOT / "packaging/THIRD-PARTY-NOTICES.txt").read_text(
            encoding="utf-8"
        )
        self.assertIn(wheel.name, notices)
        licenses = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
        fuji_line = next(
            line
            for line in licenses.splitlines()
            if "fuji-tether" in line and "|" in line
        )
        self.assertIn(version, fuji_line)
        self.assertNotIn("1.0.2", fuji_line)

    def test_release_manifest_distinguishes_historical_and_verified_payloads(self):
        manifest = json.loads(
            (ROOT / "packaging/release-manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["payload_status"], "historical-local-build")
        # Historical metadata keeps its original version/checksum pair.
        self.assertEqual(manifest["version"], "1.1.8")
        self.assertEqual(len(manifest["app_sha256"]), 64)
        refresh = (ROOT / "scripts/refresh_release_manifest.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"verified-release-payload"', refresh)
        installer = (ROOT / "scripts/build_installer.py").read_text(encoding="utf-8")
        self.assertIn("verified-release-payload", installer)


if __name__ == "__main__":
    unittest.main()
