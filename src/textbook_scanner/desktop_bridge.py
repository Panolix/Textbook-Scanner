"""Small native bridge; no filesystem access is exposed to other origins."""

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from . import settings


class DesktopAPI:
    def __init__(self, origin: str, window=None):
        self._origin = urlsplit(origin)
        self._window = window

    def _ensure_same_origin(self) -> None:
        if self._window is None:
            return
        current = urlsplit(self._window.get_current_url() or "")
        if (current.scheme, current.netloc) != (
            self._origin.scheme,
            self._origin.netloc,
        ):
            raise RuntimeError(
                "Native filesystem actions are only available inside the local scanner app"
            )

    def choose_directory(self, initial: str = "") -> str | None:
        if self._window is None:
            return None
        self._ensure_same_origin()
        import webview

        try:
            directory = (
                str(Path(initial))
                if initial and Path(initial).is_dir()
                else str(Path.home())
            )
        except OSError:
            directory = str(Path.home())
        selected = self._window.create_file_dialog(
            webview.FileDialog.FOLDER, directory=directory
        )
        return str(selected[0]) if selected else None

    def open_folder(self, directory: str = "") -> bool:
        """Open a local book output folder inside the OS file manager."""
        if not directory:
            return False
        self._ensure_same_origin()
        try:
            target = Path(directory).resolve()
            allowed_root = settings.PROJECTS_DIR.resolve()
        except OSError:
            return False
        if not target.is_dir() or not target.is_relative_to(allowed_root):
            return False
        if sys.platform == "win32":
            os.startfile(str(target))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return True
