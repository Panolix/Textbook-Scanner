"""Desktop window for Textbook Scanner.

Uses the native webview on each platform (WebView2 on Windows, WKWebView on
macOS, WebKitGTK/Qt on Linux when installed). When no native webview backend is
available on macOS/Linux, or TEXTBOOK_SCANNER_BROWSER=1 is set, the local
server opens in the system default browser instead.
"""

from __future__ import annotations

import os
import sqlite3
import sys

# macOS frozen helper entry: fuji-tether's raw USB ImageCaptureCore worker
# relaunches a copy of this executable to run its camera loop on the process
# main thread (PyInstaller apps cannot be started with ``-m``). Must run before
# the GUI/web stack is imported.
if os.environ.get("FUJI_TETHER_RAW_USB_WORKER") == "1":
    from fuji_tether.raw_usb_worker import main as _raw_usb_worker_main

    raise SystemExit(_raw_usb_worker_main())

from datetime import datetime, timezone
import ctypes
import logging
from logging.handlers import RotatingFileHandler
import multiprocessing
import shutil
import socket
import subprocess
import threading
import time
import traceback
import webbrowser
from pathlib import Path

from textbook_scanner import db, settings
from textbook_scanner.app_lock import AppLock
from textbook_scanner.desktop_bridge import DesktopAPI
from textbook_scanner.jobs import manager

_LOG_MAX_BYTES = 5 * 1024 * 1024
_LOG_BACKUPS = 2
_SERVER_STOP_TIMEOUT = 10.0
_STREAM = None


def _log_path() -> Path:
    return settings.DATA_DIR / "desktop.log"


def _rotate_log_if_oversized() -> None:
    """Rotate oversized desktop.log before pythonw opens it as stdout/stderr."""
    log_path = _log_path()
    try:
        if log_path.is_file() and log_path.stat().st_size >= _LOG_MAX_BYTES:
            oldest = log_path.with_name(f"{log_path.name}.{_LOG_BACKUPS}")
            oldest.unlink(missing_ok=True)
            for idx in range(_LOG_BACKUPS - 1, 0, -1):
                src = log_path.with_name(f"{log_path.name}.{idx}")
                if src.is_file():
                    src.replace(log_path.with_name(f"{log_path.name}.{idx + 1}"))
            log_path.replace(log_path.with_name(f"{log_path.name}.1"))
    except OSError:
        pass


def _ensure_streams() -> None:
    """pythonw has no stdout/stderr; give it a sink that never locks desktop.log.

    The rotating log handler is the only owner of desktop.log. Holding a second
    append stream here (the old behaviour) made Windows log rollover fail with
    PermissionError because the file could not be renamed while still open.
    """
    global _STREAM
    if sys.stdout is None or sys.stderr is None:
        if _STREAM is None or _STREAM.closed:
            _STREAM = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = _STREAM
        if sys.stderr is None:
            sys.stderr = _STREAM


def _configure_logging() -> None:
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        _log_path(),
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
    with _log_path().open("a", encoding="utf-8") as fh:
        fh.write(
            f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message.rstrip()}\n"
        )


_CLOSE_PROMPT = (
    "A book job is still running. Cancel it safely and close?\n\n"
    "Completed pages and the previous PDF will be kept."
)


def _message_box(message: str) -> None:
    """Show a blocking startup error using the platform's native dialog."""
    try:
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(0, message, "Textbook Scanner", 0x10)
            return
        if sys.platform == "darwin":
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    "on run argv",
                    "-e",
                    'display alert "Textbook Scanner" message (item 1 of argv) as critical',
                    "-e",
                    "end run",
                    message,
                ],
                capture_output=True,
                timeout=30,
                check=False,
            )
            return
        for command in (
            ["zenity", "--error", "--title=Textbook Scanner", f"--text={message}"],
            ["kdialog", "--title", "Textbook Scanner", "--error", message],
        ):
            if shutil.which(command[0]):
                subprocess.run(command, capture_output=True, timeout=30, check=False)
                return
    except Exception:
        pass


def _confirm_close() -> bool:
    """Ask before cancelling active jobs; a missing dialog allows closing."""
    # Zenity/kdialog or the Qt fallback below cover normal Linux desktops.
    if sys.platform == "win32":
        try:
            answer = ctypes.windll.user32.MessageBoxW(
                0, _CLOSE_PROMPT, "Textbook Scanner", 0x34
            )
            return answer == 6
        except Exception:
            return True
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                [
                    "osascript",
                    "-e",
                    "on run argv",
                    "-e",
                    'display alert "Textbook Scanner" message (item 1 of argv) '
                    'buttons {"Cancel", "Close"} default button "Close" '
                    'cancel button "Cancel"',
                    "-e",
                    "end run",
                    _CLOSE_PROMPT,
                ],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if result.returncode == 0:
                # osascript prints AppleScript records as "button returned:Close".
                output = (result.stdout or "").strip()
                return output == "Close" or output.endswith("button returned:Close")
            stderr = result.stderr or ""
            # Pressing the Cancel button raises AppleScript error -128.
            if "(-128)" in stderr or "User canceled" in stderr:
                return False
            return True
        except Exception:
            return True
    for command in (
        [
            "zenity",
            "--question",
            "--title=Textbook Scanner",
            f"--text={_CLOSE_PROMPT}",
            "--ok-label=Close",
            "--cancel-label=Cancel",
        ],
        [
            "kdialog",
            "--title",
            "Textbook Scanner",
            "--warningyesno",
            _CLOSE_PROMPT,
            "--yes-label",
            "Close",
            "--no-label",
            "Cancel",
        ],
    ):
        if shutil.which(command[0]):
            try:
                return subprocess.run(command, timeout=120, check=False).returncode == 0
            except Exception:
                return True
    # No zenity/kdialog: when the Qt window is running, use its native message box.
    try:
        from qtpy.QtWidgets import QApplication, QMessageBox

        if QApplication.instance() is not None:
            answer = QMessageBox.warning(
                None,
                "Textbook Scanner",
                _CLOSE_PROMPT,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            return answer == QMessageBox.StandardButton.Yes
    except Exception:
        pass
    return True


def _browser_mode_requested() -> bool:
    return os.environ.get("TEXTBOOK_SCANNER_BROWSER", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def _focus_existing_window(retries: int = 12, delay: float = 0.25) -> bool:
    """Bring an already starting/running desktop app window to the front.

    A duplicate launch while the first instance is still starting or running
    exits after activating the existing window. Windows locates the app by its
    window title; macOS activates the process that holds the app lock, which
    works while its splash window is still appearing.
    """
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            for attempt in range(max(1, retries)):
                hwnd = user32.FindWindowW(None, "Textbook Scanner")
                if hwnd:
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    user32.SetForegroundWindow(hwnd)
                    return True
                if attempt + 1 < retries:
                    time.sleep(delay)
        except Exception:  # noqa: BLE001
            return False
        return False
    if sys.platform == "darwin":
        return _activate_macos_window(retries=retries, delay=delay)
    return False


def _pid_file_path() -> Path:
    return settings.DATA_DIR / "desktop.pid"


def _write_pid_file() -> None:
    try:
        _pid_file_path().write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass


def _clear_pid_file() -> None:
    try:
        path = _pid_file_path()
        if path.read_text(encoding="utf-8").strip() == str(os.getpid()):
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _macos_activate_script(pid: int) -> str:
    # AppKit's NSRunningApplication activates the exact lock-holding process
    # without Apple Events or Accessibility permissions. Options value 3 is
    # NSApplicationActivateAllWindows | NSApplicationActivateIgnoringOtherApps.
    return (
        "ObjC.import('AppKit');"
        f"const app = $.NSRunningApplication.runningApplicationWithProcessIdentifier({pid});"
        "if (!app || app.isNil()) { 'false' } "
        "else { app.activateWithOptions(3) ? 'true' : 'false' }"
    )


def _activate_macos_window(retries: int, delay: float) -> bool:
    for attempt in range(max(1, retries)):
        try:
            pid = int(_pid_file_path().read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pid = None
        if pid is not None:
            try:
                result = subprocess.run(
                    [
                        "/usr/bin/osascript",
                        "-l",
                        "JavaScript",
                        "-e",
                        _macos_activate_script(pid),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                if result.returncode == 0 and result.stdout.strip() == "true":
                    return True
            except (OSError, subprocess.TimeoutExpired):
                pass
        if attempt + 1 < retries:
            time.sleep(delay)
    return False


def _load_server_app():
    """Import the FastAPI app lazily so the splash window paints first."""
    from textbook_scanner.main import app

    # desktop.main() already holds the process-wide data-folder lock; keep it
    # for the whole server lifetime instead of re-acquiring it in lifespan().
    app.state.lock_preacquired = True
    return app


def _acquire_instance_lock() -> AppLock | None:
    """Acquire the app lock early, or return None when another instance holds it."""
    lock = AppLock(settings.DATA_DIR)
    try:
        lock.__enter__()
    except RuntimeError:
        return None
    return lock


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _configured_port() -> int:
    raw = os.environ.get("TEXTBOOK_SCANNER_PORT", "").strip()
    if not raw:
        return _free_port()
    try:
        port = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"TEXTBOOK_SCANNER_PORT must be a number between 1 and 65535 (got {raw!r})"
        ) from exc
    if not 1 <= port <= 65535:
        raise ValueError(
            f"TEXTBOOK_SCANNER_PORT must be between 1 and 65535 (got {port})"
        )
    return port


def _wait_for_server(
    url: str,
    server_done: threading.Event,
    server_errors: list[BaseException],
    timeout: float = 30.0,
) -> None:
    import requests

    deadline = time.time() + timeout
    probe = url.rstrip("/") + "/healthz"
    while time.time() < deadline:
        if server_errors:
            raise RuntimeError(str(server_errors[0])) from server_errors[0]
        if server_done.is_set():
            raise RuntimeError("The local server exited before becoming ready.")
        try:
            response = requests.get(probe, timeout=1)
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
      <svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
        <path d="M6.5 3h7L19 8.5V19a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 5 19V4.5A1.5 1.5 0 0 1 6.5 3z" fill="currentColor" fill-opacity=".16"/>
        <path d="M13.5 3v5.5H19"/>
        <path class="scan-beam" d="M2.5 13h19" stroke="#7dd3fc" stroke-width="1.8"/>
      </svg>
    </div>
    <h1>Textbook Scanner</h1>
    <p>Starting local OCR engine…</p>
    <div class="spin"></div>
  </div>
</body>
</html>"""


def _app_icon_path() -> str | None:
    if sys.platform == "win32":
        filename = "TextbookScanner.ico"
    elif sys.platform == "darwin":
        filename = "TextbookScanner.icns"
    else:
        filename = "TextbookScanner.png"
    candidates = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "assets" / filename)
    candidates.append(Path(__file__).resolve().parent / "assets" / filename)
    candidates.append(settings.APP_ROOT / "assets" / filename)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _autoclose_seconds() -> float | None:
    raw = os.environ.get("TEXTBOOK_SCANNER_AUTOCLOSE")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if not (value >= 0.0) or value != value or value == float("inf"):
        return None
    return value


def _serve_in_browser(
    url: str,
    server_done: threading.Event,
    server_errors: list[BaseException],
) -> None:
    """Serve the UI in the system default browser until interrupted."""
    _wait_for_server(url, server_done, server_errors)
    if not os.environ.get("TEXTBOOK_SCANNER_NO_BROWSER"):
        try:
            webbrowser.open(url, new=1)
        except Exception:  # noqa: BLE001
            pass
    try:
        print(f"Textbook Scanner is running at {url} (Ctrl+C to stop)", flush=True)
    except Exception:  # noqa: BLE001
        pass
    shutdown_raw = os.environ.get("TEXTBOOK_SCANNER_SHUTDOWN_FILE", "").strip()
    shutdown_file = Path(shutdown_raw) if shutdown_raw else None

    def shutdown_requested() -> bool:
        return shutdown_file is not None and shutdown_file.exists()

    autoclose = _autoclose_seconds()
    if autoclose is not None:
        deadline = time.time() + autoclose
        while (
            time.time() < deadline
            and not server_done.is_set()
            and not shutdown_requested()
        ):
            time.sleep(0.2)
        return
    try:
        while not server_done.wait(0.25):
            if shutdown_requested():
                break
    except KeyboardInterrupt:
        pass


def _wait_for_scanner_workers() -> None:
    """Keep the application lock until tracked scanner workers really stop."""
    manager.cancel_all()
    while not manager.wait_workers(timeout=1.0):
        pass


def main() -> None:
    requested_port: int | None = None
    try:
        _ensure_streams()
        settings.ensure_dirs()
        _configure_logging()
        if os.environ.get("TEXTBOOK_SCANNER_PORT", "").strip():
            requested_port = _configured_port()
        app_lock = _acquire_instance_lock()
    except (OSError, RuntimeError, ValueError) as exc:
        _message_box(
            f"Textbook Scanner could not start.\n\n{exc}\n\nUse a writable app folder, and close any other instance first."
        )
        return
    if app_lock is None:
        # Another launch is already starting or running. Activate the existing
        # window instead of failing later with a misleading startup error.
        _log("another Textbook Scanner instance is already starting or running")
        if _focus_existing_window():
            _log("focused the existing Textbook Scanner window")
        else:
            _log("existing window not ready yet; duplicate launch exits")
        return
    if sys.platform == "darwin":
        _write_pid_file()
    try:
        _run_desktop(requested_port)
    finally:
        if sys.platform == "darwin":
            _clear_pid_file()
        _wait_for_scanner_workers()
        app_lock.__exit__(None, None, None)


def _run_desktop(requested_port: int | None) -> None:
    server_socket: socket.socket | None = None
    try:
        # Bind once up front so the port chosen/resolved here is the exact
        # socket uvicorn serves on (no bind/close/re-bind race window).
        server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server_socket.bind(
            ("127.0.0.1", requested_port if requested_port is not None else 0)
        )
        port = int(server_socket.getsockname()[1])
    except OSError as exc:
        if server_socket is not None:
            try:
                server_socket.close()
            except OSError:
                pass
        _message_box(
            f"Textbook Scanner could not start.\n\n{exc}\n\nUse a writable app folder, and close any other instance first."
        )
        return
    url = f"http://127.0.0.1:{port}"

    server_done = threading.Event()
    server_errors: list[BaseException] = []
    server_lock = threading.Lock()
    server = None
    server_thread: threading.Thread | None = None

    def serve() -> None:
        try:
            assert server is not None
            server.run(sockets=[server_socket])
        except BaseException as exc:  # noqa: BLE001
            server_errors.append(exc)
            _log("server crashed:\n" + traceback.format_exc())
        finally:
            if server_socket is not None:
                try:
                    server_socket.close()
                except OSError:
                    pass
            server_done.set()

    def start_server() -> None:
        """Import the server app and start uvicorn, after the splash is visible."""
        nonlocal server, server_thread
        with server_lock:
            if server is not None:
                return
            app = _load_server_app()
            import uvicorn

            _log(f"starting local server on {url}")
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=port,
                    log_level="warning",
                    access_log=False,
                    log_config=None,
                    timeout_graceful_shutdown=2.0,
                )
            )
            server_thread = threading.Thread(
                target=serve, name="textbook-server", daemon=True
            )
            server_thread.start()

    def stop_camera() -> None:
        """Stop camera preview / restore camera props before tearing down the server."""
        try:
            from textbook_scanner.routes import camera as camera_routes

            camera_routes.shutdown_camera()
        except Exception:  # noqa: BLE001
            _log("camera shutdown failed:\n" + traceback.format_exc())

    def stop_server(timeout: float | None = None) -> None:
        """Ask uvicorn to exit so FastAPI lifespan cleanup runs, then wait briefly."""
        active_server = server
        if active_server is None:
            return
        active_server.should_exit = True
        active_thread = server_thread
        wait_seconds = _SERVER_STOP_TIMEOUT if timeout is None else timeout
        if (
            active_thread is not None
            and active_thread.is_alive()
            and threading.current_thread() is not active_thread
        ):
            active_thread.join(wait_seconds)
            if active_thread.is_alive():
                # The outer finally keeps the application lock until the worker
                # tracker confirms every scanner job has actually terminated.
                _log(
                    f"server thread still running after {wait_seconds:.1f}s; "
                    "holding application lock until workers stop"
                )

    autoclose = _autoclose_seconds()
    use_browser = _browser_mode_requested()
    window = None
    loaded = threading.Event()

    def closing():
        active = None
        try:
            with db.connect() as connection:
                active = connection.execute(
                    "SELECT 1 FROM jobs WHERE status IN ('queued', 'running') LIMIT 1"
                ).fetchone()
        except sqlite3.OperationalError:
            # Closed during splash/startup before lifespan initialised the DB.
            active = None
        if active:
            if not _confirm_close():
                return False
            manager.cancel_all()
            while not manager.wait_workers(timeout=1.0):
                pass
        stop_camera()
        stop_server()
        return True

    def boot_ui() -> None:
        try:
            start_server()
            _wait_for_server(url, server_done, server_errors)
            window.load_url(url)
            loaded.set()
        except Exception as exc:  # noqa: BLE001
            _log("desktop server wait failed:\n" + traceback.format_exc())
            _message_box(
                "Textbook Scanner could not start its local service.\n\n"
                f"{exc}\n\nDetails: {_log_path()}"
            )
            stop_server()
            try:
                window.destroy()
            except Exception:
                pass
            return
        if autoclose is not None:
            time.sleep(autoclose)
            try:
                window.destroy()
            except Exception:
                pass

    if not use_browser:
        try:
            if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
                # The bundled Qt WebEngine has no system SUID sandbox helper; it only
                # renders this local, same-origin UI. Source runs keep Qt's sandbox.
                os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
                os.environ.setdefault("PYWEBVIEW_GUI", "qt")
            import webview

            api = DesktopAPI(url)
            window = webview.create_window(
                "Textbook Scanner",
                html=_SPLASH_HTML,
                width=1440,
                height=1000,
                min_size=(1000, 700),
                confirm_close=False,
                background_color="#0a0d12",
                js_api=api,
            )
            api._window = window
            window.events.closing += closing
            webview.start(func=boot_ui, icon=_app_icon_path())
            stop_camera()
            stop_server()
            return
        except Exception as exc:  # noqa: BLE001
            if sys.platform == "win32" and not use_browser:
                _log("desktop startup failed:\n" + traceback.format_exc())
                _message_box(
                    "Textbook Scanner could not open its window.\n\n"
                    f"{exc}\n\nDetails: {_log_path()}"
                )
                stop_server()
                raise
            _log(
                f"native window unavailable ({type(exc).__name__}: {exc}); "
                "falling back to the default browser\n" + traceback.format_exc()
            )
            if loaded.is_set():
                stop_server()
                return
    else:
        _log("browser mode requested via TEXTBOOK_SCANNER_BROWSER")

    try:
        start_server()
        _serve_in_browser(url, server_done, server_errors)
    except Exception as exc:  # noqa: BLE001
        _log("browser fallback failed:\n" + traceback.format_exc())
        _message_box(
            "Textbook Scanner could not start its local service.\n\n"
            f"{exc}\n\nDetails: {_log_path()}"
        )
        raise
    finally:
        stop_camera()
        stop_server()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "--ocr-worker":
        if len(sys.argv) < 3:
            print("Usage: desktop.py --ocr-worker <request.json>", file=sys.stderr)
            raise SystemExit(2)
        from textbook_scanner.ocr_worker import main as ocr_worker

        raise SystemExit(ocr_worker(sys.argv[2]))
    if len(sys.argv) > 1 and sys.argv[1] == "--ocrmypdf":
        from ocrmypdf.__main__ import run as ocrmypdf_cli

        raise SystemExit(ocrmypdf_cli(sys.argv[2:]))
    main()
