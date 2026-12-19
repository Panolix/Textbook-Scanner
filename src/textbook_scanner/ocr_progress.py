"""OCRmyPDF plugin: deliver real completion events to the parent desktop process."""

import os
import threading
from pathlib import Path
from ocrmypdf import hookimpl
from .provenance import write_json


class FileProgress:
    def __init__(self, *, total=None, desc=None, unit=None, disable=False, **kwargs):
        self.total, self.desc, self.unit, self.current = total, desc, unit, 0
        self.disable = bool(disable)
        self._lock = threading.Lock()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def update(self, n=1, *, completed=None):
        if self.disable:
            return
        # Parallel OCR sub-tasks can complete out of order; keep the displayed
        # counter monotonic and the written snapshot ordered so the UI never
        # jumps backwards.
        with self._lock:
            value = completed if completed is not None else self.current + n
            self.current = max(self.current, value)
            target = os.environ.get("TEXTBOOK_SCANNER_OCR_PROGRESS")
            if not target:
                return
            try:
                write_json(
                    Path(target),
                    {
                        "phase": self.desc,
                        "current": self.current,
                        "total": self.total,
                        "unit": self.unit,
                    },
                )
            except OSError:
                # Windows readers may briefly prevent atomic replacement. Progress
                # is best-effort telemetry; it must never abort valid page processing.
                pass


@hookimpl
def get_progressbar_class():
    return FileProgress
