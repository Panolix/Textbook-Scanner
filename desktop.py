"""Native Windows window for Textbook Scanner (WebView2, no terminal/browser tab)."""

from __future__ import annotations

from datetime import datetime, timezone
import ctypes
import logging
from logging.handlers import RotatingFileHandler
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

from textbook_scanner import db, settings
from textbook_scanner.desktop_bridge import DesktopAPI
from textbook_scanner.jobs import manager

LOG_PATH = settings.DATA_DIR / "desktop.log"
_LOG_MAX_BYTES = 5 * 1024 * 1024
_LOG_BACKUPS = 2
_STREAM = None


def _rotate_log_if_oversized() -> None:
    """Rotate oversized desktop.log before pythonw opens it as stdout/stderr."""
    try:
        if LOG_PATH.is_file() and LOG_PATH.stat().st_size >= _LOG_MAX_BYTES:
            oldest = LOG_PATH.with_name(f"{LOG_PATH.name}.{_LOG_BACKUPS}")
            oldest.unlink(missing_ok=True)
            for idx in range(_LOG_BACKUPS - 1, 0, -1):
                src = LOG_PATH.with_name(f"{LOG_PATH.name}.{idx}")
                if src.is_file():
                    src.replace(LOG_PATH.with_name(f"{LOG_PATH.name}.{idx + 1}"))
            LOG_PATH.replace(LOG_PATH.with_name(f"{LOG_PATH.name}.1"))
    except OSError:
        pass


def _ensure_streams() -> None:
    """pythonw has no stdout/stderr; uvicorn's logging would crash on them."""
    global _STREAM
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _rotate_log_if_oversized()
    if sys.stdout is None or sys.stderr is None:
        _STREAM = LOG_PATH.open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = _STREAM
        if sys.stderr is None:
            sys.stderr = _STREAM


def _configure_logging() -> None:
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        LOG_PATH,
        maxBytes=_LOG_MAX_BYTES,
        backupCount=_LOG_BACKUPS,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    for existing in list(root_logger.handlers):
        root_logger.removeHandler(existing)
    root_logger.addHandler(handler)


def _log(message: str) -> None:
    if logging.getLogger().handlers:
        logging.info("%s", message.rstrip())
        return
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _rotate_log_if_oversized()
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message.rstrip()}\n")


def _message_box(message: str) -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.MessageBoxW(0, message, "Textbook Scanner", 0x10)
    except Exception:
        pass


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_server(
    url: str,
    server_done: threading.Event,
    server_errors: list[BaseException],
    timeout: float = 30.0,
) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if server_errors:
            raise RuntimeError(str(server_errors[0])) from server_errors[0]
        if server_done.is_set():
            raise RuntimeError("The local server exited before becoming ready.")
        try:
            response = requests.get(url, timeout=1)
            if response.status_code < 500:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError("The local server did not start in time.")


_SPLASH_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<style>
  html, body { height: 100%; margin: 0; background: #0a0d12; color: #e8edf3; font: 14px/1.5 "Inter", system-ui, -apple-system, "Segoe UI", sans-serif; display: grid; place-items: center; }
  .wrap { text-align: center; }
  .mark { width: 48px; height: 48px; margin: 0 auto 14px; border-radius: 12px; background: #2563eb; color: #fff; display: grid; place-items: center; box-shadow: 0 8px 24px rgba(37, 99, 235, .28); }
  .spin { width: 18px; height: 18px; margin: 14px auto 0; border: 2px solid rgba(106,166,255,.22); border-top-color: #6aa6ff; border-radius: 50%; animation: s .75s linear infinite; }
  h1 { margin: 0 0 4px; font-size: 1.07rem; font-weight: 600; }
  p { margin: 0; color: #94a1b0; font-size: .857rem; }
  @keyframes s { to { transform: rotate(360deg); } }
</style>
</head>
<body>
  <div class="wrap">
    <div class="mark">
      <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M2 5.5A2.5 2.5 0 0 1 4.5 3H11v17H4.5A2.5 2.5 0 0 0 2 22V5.5z"/>
        <path d="M22 5.5A2.5 2.5 0 0 0 19.5 3H13v17h6.5a2.5 2.5 0 0 1 2.5 2V5.5z"/>
      </svg>
    </div>
    <h1>Textbook Scanner</h1>
    <p>Starting local OCR engine…</p>
    <div class="spin"></div>
  </div>
</body>
</html>"""


def _app_icon_path() -> str | None:
    candidates = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "assets" / "TextbookScanner.ico")
    candidates.append(Path(__file__).resolve().parent / "assets" / "TextbookScanner.ico")
    candidates.append(settings.APP_ROOT / "assets" / "TextbookScanner.ico")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def main() -> None:
    try:
        _ensure_streams()
        settings.ensure_dirs()
        _configure_logging()
    except (OSError, RuntimeError) as exc:
        _message_box(
            f"Textbook Scanner could not start.\n\n{exc}\n\nUse a writable app folder, and close any other instance first."
        )
        return
    from textbook_scanner.main import app

    configured_port = os.environ.get("TEXTBOOK_SCANNER_PORT")
    port = int(configured_port) if configured_port else _free_port()
    url = f"http://127.0.0.1:{port}"
    _log(f"starting local server on {url}")

    server_done = threading.Event()
    server_errors: list[BaseException] = []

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
        except BaseException as exc:  # noqa: BLE001
            server_errors.append(exc)
            _log("server crashed:\n" + traceback.format_exc())
        finally:
            server_done.set()

    threading.Thread(target=serve, name="textbook-server", daemon=True).start()
    try:
        import webview

        api = DesktopAPI(url)
        window = webview.create_window(
            "Textbook Scanner",
            html=_SPLASH_HTML,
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
                if sys.platform == "win32":
                    try:
                        answer = ctypes.windll.user32.MessageBoxW(
                            0,
                            "A book job is still running. Cancel it safely and close?\n\nCompleted pages and the previous PDF will be kept.",
                            "Textbook Scanner",
                            0x34,
                        )
                        if answer != 6:
                            return False
                    except Exception:
                        pass
                manager.cancel_all()
                manager.wait_idle(timeout=5.0)
            return True

        window.events.closing += closing

        autoclose = os.environ.get("TEXTBOOK_SCANNER_AUTOCLOSE")

        def boot_ui() -> None:
            try:
                _wait_for_server(url, server_done, server_errors)
                window.load_url(url)
            except Exception as exc:  # noqa: BLE001
                _log("desktop server wait failed:\n" + traceback.format_exc())
                _message_box(
                    "Textbook Scanner could not start its local service.\n\n"
                    f"{exc}\n\nDetails: {LOG_PATH}"
                )
                try:
                    window.destroy()
                except Exception:
                    pass
                return
            if autoclose:
                time.sleep(float(autoclose))
                try:
                    window.destroy()
                except Exception:
                    pass

        icon_path = _app_icon_path()
        webview.start(func=boot_ui, icon=icon_path)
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
