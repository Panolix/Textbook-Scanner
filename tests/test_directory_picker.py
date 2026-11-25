import tempfile
import unittest
from unittest.mock import Mock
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
        window.create_file_dialog.assert_not_called()
