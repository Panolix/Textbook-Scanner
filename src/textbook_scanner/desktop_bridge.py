"""Small native bridge; no filesystem access is exposed to other origins."""

from pathlib import Path
from urllib.parse import urlsplit


class DesktopAPI:
    def __init__(self, origin: str, window=None):
        self._origin = urlsplit(origin)
        self._window = window

    def choose_directory(self, initial: str = "") -> str | None:
        if self._window is None:
            return None
        current = urlsplit(self._window.get_current_url() or "")
        if (current.scheme, current.netloc) != (
            self._origin.scheme,
            self._origin.netloc,
        ):
            raise RuntimeError(
                "Native directory selection is only available inside the local scanner app"
            )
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
