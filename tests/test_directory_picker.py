import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from textbook_scanner import settings
from textbook_scanner.desktop_bridge import DesktopAPI


class DirectoryPickerTests(unittest.TestCase):
    def test_native_selection_returns_a_path_and_cancel_keeps_it_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            window = Mock()
            window.get_current_url.return_value = "http://127.0.0.1:8141/projects/1"
            window.create_file_dialog.return_value = (directory,)
            api = DesktopAPI("http://127.0.0.1:8141", window)
            self.assertEqual(api.choose_directory(directory), directory)
            window.create_file_dialog.return_value = None
            self.assertIsNone(api.choose_directory(directory))

    def test_other_origins_cannot_invoke_native_directory_selection(self):
        window = Mock()
        window.get_current_url.return_value = "https://example.invalid/"
        api = DesktopAPI("http://127.0.0.1:8141", window)
        with self.assertRaises(RuntimeError):
            api.choose_directory()
        with self.assertRaises(RuntimeError):
            api.open_folder("C:\\Windows")
        window.create_file_dialog.assert_not_called()

    def test_open_folder_only_allows_directories_inside_projects_dir(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            projects = root / "projects"
            out = projects / "book-1" / "out"
            outside = root / "other"
            out.mkdir(parents=True)
            outside.mkdir(parents=True)
            window = Mock()
            window.get_current_url.return_value = "http://127.0.0.1:8141/projects/1"
            api = DesktopAPI("http://127.0.0.1:8141", window)
            with patch.object(settings, "PROJECTS_DIR", projects):
                self.assertFalse(api.open_folder(str(outside)))
                with (
                    patch("textbook_scanner.desktop_bridge.os.startfile", create=True),
                    patch("textbook_scanner.desktop_bridge.subprocess.Popen") as popen,
                ):
                    self.assertTrue(api.open_folder(str(out)))
                    if sys.platform != "win32":
                        popen.assert_called_once()
