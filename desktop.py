"""Native Windows window for Textbook Scanner (WebView2, no terminal/browser tab)."""

from __future__ import annotations

import ctypes
import logging
import multiprocessing
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

import requests
import uvicorn

from textbook_scanner import settings
from textbook_scanner.main import app
from textbook_scanner.desktop_bridge import DesktopAPI
from textbook_scanner.app_lock import AppLock
from textbook_scanner import db
from textbook_scanner.jobs import manager

LOG_PATH = settings.DATA_DIR / "desktop.log"
_STREAM = None


def _ensure_streams() -> None:
    """pythonw has no stdout/stderr; uvicorn's logging would crash on them."""
    global _STREAM
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        _STREAM = LOG_PATH.open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = _STREAM
        if sys.stderr is None:
            sys.stderr = _STREAM


def _log(message: str) -> None:
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(message.rstrip() + "\n")


def _message_box(message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, message, "Textbook Scanner", 0x10)
    except Exception:
        pass


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            response = requests.get(url, timeout=1)
            if response.status_code < 500:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError("The local server did not start in time.")


def main() -> None:
    try:
        _ensure_streams()
        settings.ensure_dirs()
        with AppLock(settings.DATA_DIR):
            pass  # Preflight; the server holds the lock for its full lifetime.
    except (OSError, RuntimeError) as exc:
        _message_box(
            f"Textbook Scanner could not start.\n\n{exc}\n\nUse a writable app folder, and close any other instance first."
        )
        return
    logging.basicConfig(
        filename=str(LOG_PATH),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    configured_port = os.environ.get("TEXTBOOK_SCANNER_PORT")
    port = int(configured_port) if configured_port else _free_port()
    url = f"http://127.0.0.1:{port}"
    _log(f"starting local server on {url}")

    def serve() -> None:
        try:
            uvicorn.run(
                app,
                host="127.0.0.1",
                port=port,
                log_level="warning",
                access_log=False,
                log_config=None,
            )
        except Exception:
            _log("server crashed:\n" + traceback.format_exc())

    threading.Thread(target=serve, name="textbook-server", daemon=True).start()
    try:
        _wait_for_server(url)
        import webview

        api = DesktopAPI(url)
        window = webview.create_window(
            "Textbook Scanner",
            url,
            width=1440,
            height=1000,
            min_size=(1000, 700),
            confirm_close=False,
            js_api=api,
        )
        api._window = window

        def closing():
            with db.connect() as connection:
                active = connection.execute(
                    "SELECT 1 FROM jobs WHERE status IN ('queued', 'running') LIMIT 1"
                ).fetchone()
            if active:
                answer = ctypes.windll.user32.MessageBoxW(
                    0,
                    "A book job is still running. Cancel it safely and close?\n\nCompleted pages and the previous PDF will be kept.",
                    "Textbook Scanner",
                    0x34,
                )
                if answer != 6:
                    return False
                manager.cancel_all()
            return True

        window.events.closing += closing

        autoclose = os.environ.get("TEXTBOOK_SCANNER_AUTOCLOSE")
        if autoclose:

            def close_later() -> None:
                time.sleep(float(autoclose))
                try:
                    webview.windows[0].destroy()
                except Exception:
                    pass

            webview.start(func=close_later)
        else:
            webview.start()
    except Exception as exc:  # noqa: BLE001
        _log("desktop startup failed:\n" + traceback.format_exc())
        _message_box(
            "Textbook Scanner could not open its window.\n\n"
            f"{exc}\n\nDetails: {LOG_PATH}"
        )
        raise


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "--ocr-worker":
        from textbook_scanner.ocr_worker import main as ocr_worker

        raise SystemExit(ocr_worker(sys.argv[2]))
    if len(sys.argv) > 1 and sys.argv[1] == "--ocrmypdf":
        from ocrmypdf.__main__ import run as ocrmypdf_cli

        raise SystemExit(ocrmypdf_cli(sys.argv[2:]))
    main()
