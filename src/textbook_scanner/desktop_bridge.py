"""Small native bridge; no filesystem access is exposed to other origins."""

import os
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import db, settings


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

    def save_pdf(self, project_id: int) -> str | None:
        """Prompt with a native Save As dialog and copy the book PDF there."""
        if self._window is None:
            return None
        self._ensure_same_origin()
        project = db.get_project(int(project_id))
        if project is None:
            return None
        try:
            projects_root = settings.PROJECTS_DIR.resolve()
            source = (Path(project["root_dir"]).resolve() / "out" / "book.pdf").resolve()
        except OSError:
            return None
        if not source.is_relative_to(projects_root) or not source.is_file():
            return None

        suggested = db.pdf_filename_for(project["title"])
        configured_dir = db.get_setting("default_output_dir", "").strip()
        start_dir = str(Path.home())
        for candidate in (configured_dir, str(Path.home() / "Documents")):
            if not candidate:
                continue
            try:
                p = Path(candidate)
                if p.is_dir():
                    start_dir = str(p)
                    break
            except OSError:
                continue

        import webview

        selected = self._window.create_file_dialog(
            webview.FileDialog.SAVE,
            directory=start_dir,
            save_filename=suggested,
            file_types=("PDF files (*.pdf)",),
        )
        if not selected:
            return None
        raw_dest = selected[0] if isinstance(selected, (list, tuple)) else str(selected)
        if not raw_dest:
            return None
        dest = Path(raw_dest)
        if dest.suffix.lower() != ".pdf":
            # Append rather than replace: "Physics.Vol2" must become
            # "Physics.Vol2.pdf", not "Physics.pdf".
            dest = dest.with_name(dest.name + ".pdf")
        temp = dest.with_name(f".{dest.name}-{uuid.uuid4().hex[:8]}.tmp")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, temp)
            temp.replace(dest)
        except OSError:
            return None
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        return str(dest)

    def open_folder(self, directory: str = "") -> bool:
        """Open a local book output folder or export folder in the system file manager."""
        if not directory:
            return False
        self._ensure_same_origin()
        try:
            target = Path(directory).resolve()
            allowed_roots = [settings.PROJECTS_DIR.resolve()]
            configured_dir = db.get_setting("default_output_dir", "").strip()
            if configured_dir:
                allowed_roots.append(Path(configured_dir).resolve())
        except OSError:
            return False
        if not target.is_dir() or not any(
            target == root or target.is_relative_to(root) for root in allowed_roots
        ):
            return False
        try:
            if sys.platform == "win32":
                os.startfile(str(target))
            else:
                command = (
                    ["open", str(target)]
                    if sys.platform == "darwin"
                    else ["xdg-open", str(target)]
                )
                child = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                # Reap the short-lived launcher so it does not stay a zombie until exit.
                threading.Thread(
                    target=child.wait, name="open-folder-wait", daemon=True
                ).start()
        except OSError:
            return False
        return True
