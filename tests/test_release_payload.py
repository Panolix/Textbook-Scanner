"""Release payload identity and Windows one-folder packaging checks."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from release_payload import (  # noqa: E402
    payload_file_count,
    payload_files,
    payload_sha256,
    validate_payload_dir,
)


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


class ReleasePayloadTests(unittest.TestCase):
    def test_payload_digest_detects_content_and_path_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "Textbook Scanner.exe", b"exe")
            _write(root / "_internal" / "python314.dll", b"runtime")
            first = payload_sha256(root)
            self.assertEqual(first, payload_sha256(root))
            self.assertEqual(payload_file_count(root), 2)

            _write(root / "_internal" / "python314.dll", b"tampered")
            second = payload_sha256(root)
            self.assertNotEqual(first, second)

            _write(root / "_internal" / "python314.dll", b"runtime")
            _write(root / "_internal" / "python314-copy.dll", b"runtime")
            self.assertNotEqual(first, payload_sha256(root))

    def test_payload_digest_ignores_user_data_docs_and_uninstaller(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "Textbook Scanner.exe", b"exe")
            _write(root / "_internal" / "models" / "m.onnx", b"model")
            baseline = payload_sha256(root)

            _write(root / "data" / "app.db", b"user books")
            _write(root / "projects" / "book" / "page.jpg", b"photo")
            _write(root / "docs" / "LICENSE", b"license")
            _write(root / "INSTALLATION.txt", b"installer readme")
            _write(root / "unins000.exe", b"uninstaller")
            _write(root / "unins000.dat", b"uninstaller data")
            self.assertEqual(payload_sha256(root), baseline)
            self.assertEqual(
                [rel for rel, _ in payload_files(root)],
                ["Textbook Scanner.exe", "_internal/models/m.onnx"],
            )

    def test_validate_payload_dir_requires_onedir_layout_without_extras(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                validate_payload_dir(root)
            _write(root / "Textbook Scanner.exe", b"exe")
            with self.assertRaises(ValueError):
                validate_payload_dir(root)
            _write(root / "_internal" / "base_library.zip", b"lib")
            self.assertEqual(validate_payload_dir(root), root / "Textbook Scanner.exe")
            _write(root / "notes.txt", b"stray")
            with self.assertRaises(ValueError):
                validate_payload_dir(root)

    def test_windows_release_pipeline_ships_one_folder_payload(self):
        workflow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
        self.assertIn("pyinstaller --noconfirm --clean TextbookScanner.spec", workflow)
        self.assertNotIn("TextbookScannerOneFile.spec", workflow)
        self.assertIn(
            'refresh_release_manifest.py --dir "dist\\Textbook Scanner"', workflow
        )
        self.assertIn('--dir "dist\\Textbook Scanner"', workflow)
        iss = (ROOT / "packaging/windows.iss").read_text(encoding="utf-8")
        self.assertIn('Source: "{#AppDir}\\*"; DestDir: "{app}"', iss)
        self.assertNotIn("{#AppExe}", iss)


if __name__ == "__main__":
    unittest.main()
