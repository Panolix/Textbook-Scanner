"""Single-instance startup: duplicate launches focus the running window."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from fastapi.testclient import TestClient

import desktop
from textbook_scanner import app_lock, settings
from textbook_scanner.main import app


def _isolate(root: Path):
    return patch.multiple(
        settings,
        APP_ROOT=root,
        DATA_DIR=root / "data",
        PROJECTS_DIR=root / "projects",
        DB_PATH=root / "data/app.db",
        LOG_DIR=root / "data/logs",
    )


class SingleInstanceTests(unittest.TestCase):
    def test_acquire_instance_lock_reports_busy_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with _isolate(root):
                first = desktop._acquire_instance_lock()
                self.assertIsNotNone(first)
                try:
                    self.assertIsNone(desktop._acquire_instance_lock())
                finally:
                    first.__exit__(None, None, None)
                # Released lock can be acquired again.
                again = desktop._acquire_instance_lock()
                self.assertIsNotNone(again)
                again.__exit__(None, None, None)

    def test_duplicate_desktop_launch_focuses_existing_and_skips_startup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                _isolate(root),
                patch.dict(desktop.os.environ, {"TEXTBOOK_SCANNER_PORT": ""}),
                patch.object(desktop, "_configure_logging"),
                patch.object(desktop, "_log") as log,
                patch.object(desktop, "_message_box") as box,
                patch.object(
                    desktop, "_focus_existing_window", return_value=True
                ) as focus,
                patch.object(desktop, "_run_desktop") as run_desktop,
            ):
                holder = app_lock.AppLock(settings.DATA_DIR)
                holder.__enter__()
                try:
                    desktop.main()
                finally:
                    holder.__exit__(None, None, None)
                box.assert_not_called()
                run_desktop.assert_not_called()
                focus.assert_called_once_with()
                logged = [str(call.args[0]) for call in log.call_args_list]
                self.assertTrue(
                    any("already starting or running" in item for item in logged)
                )
                self.assertTrue(any("focused the existing" in item for item in logged))

    def test_focus_existing_window_uses_win32_window_handle(self):
        user32 = Mock()
        user32.FindWindowW.return_value = 4242
        windll = Mock(user32=user32)
        with (
            patch.object(desktop.sys, "platform", "win32"),
            patch.object(desktop.ctypes, "windll", windll, create=True),
        ):
            self.assertTrue(desktop._focus_existing_window(retries=1, delay=0))
        user32.FindWindowW.assert_called_once_with(None, "Textbook Scanner")
        user32.ShowWindow.assert_called_once_with(4242, 9)
        user32.SetForegroundWindow.assert_called_once_with(4242)

    def test_focus_existing_window_is_noop_off_windows(self):
        with patch.object(desktop.sys, "platform", "linux"):
            self.assertFalse(desktop._focus_existing_window(retries=1, delay=0))

    def test_focus_existing_window_macos_activates_lock_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with _isolate(root), patch.object(desktop.sys, "platform", "darwin"):
                settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
                desktop._write_pid_file()
                pid_file = root / "data" / "desktop.pid"
                self.assertEqual(pid_file.read_text(encoding="utf-8"), str(os.getpid()))
                completed = Mock(returncode=0, stdout="true\n")
                with patch.object(
                    desktop.subprocess, "run", return_value=completed
                ) as run:
                    self.assertTrue(desktop._focus_existing_window(retries=1, delay=0))
                args = run.call_args.args[0]
                self.assertEqual(args[:3], ["/usr/bin/osascript", "-l", "JavaScript"])
                self.assertIn(
                    f"runningApplicationWithProcessIdentifier({os.getpid()})",
                    args[4],
                )
                desktop._clear_pid_file()
                self.assertFalse(pid_file.exists())

    def test_focus_existing_window_macos_missing_pid_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                _isolate(Path(tmp)),
                patch.object(desktop.sys, "platform", "darwin"),
                patch.object(desktop.subprocess, "run") as run,
            ):
                self.assertFalse(desktop._focus_existing_window(retries=1, delay=0))
                run.assert_not_called()

    def test_native_window_is_created_before_server_app_imports(self):
        calls: list[str] = []
        window = MagicMock()
        server_started = threading.Event()

        class FakeServer:
            def __init__(self, config):
                self.config = config
                self.should_exit = False

            def run(self, sockets=None):
                server_started.set()
                while not self.should_exit:
                    time.sleep(0.005)

        def fake_load_app():
            calls.append("server_app")
            return MagicMock(
                state=types.SimpleNamespace(lock_preacquired=False),
            )

        def fake_create_window(*args, **kwargs):
            calls.append("window")
            return window

        fake_webview = types.ModuleType("webview")
        fake_webview.create_window = fake_create_window
        fake_webview.start = lambda func=None, icon=None: func()
        fake_uvicorn = types.ModuleType("uvicorn")
        fake_uvicorn.Server = FakeServer
        fake_uvicorn.Config = lambda *args, **kwargs: types.SimpleNamespace(
            args=args, kwargs=kwargs
        )

        with (
            tempfile.TemporaryDirectory() as tmp,
            _isolate(Path(tmp)),
            patch.dict(
                desktop.os.environ,
                {"TEXTBOOK_SCANNER_AUTOCLOSE": "", "TEXTBOOK_SCANNER_BROWSER": ""},
            ),
            patch.dict(sys.modules, {"webview": fake_webview, "uvicorn": fake_uvicorn}),
            patch.object(desktop, "_configure_logging"),
            patch.object(desktop, "_load_server_app", side_effect=fake_load_app),
            patch.object(desktop, "_wait_for_server"),
        ):
            desktop._run_desktop(None)
            self.assertEqual(calls, ["window", "server_app"])
            self.assertTrue(server_started.is_set())
            self.assertEqual(window.load_url.call_count, 1)
            url = window.load_url.call_args.args[0]
            self.assertTrue(url.startswith("http://127.0.0.1:"))

    def test_lifespan_respects_desktop_preacquired_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with _isolate(root):
                settings.ensure_dirs()
                held = app_lock.AppLock(settings.DATA_DIR)
                held.__enter__()
                original = getattr(app.state, "lock_preacquired", False)
                app.state.lock_preacquired = True
                try:
                    with TestClient(app) as client:
                        self.assertEqual(client.get("/healthz").status_code, 200)
                finally:
                    app.state.lock_preacquired = original
                    held.__exit__(None, None, None)


if __name__ == "__main__":
    unittest.main()
