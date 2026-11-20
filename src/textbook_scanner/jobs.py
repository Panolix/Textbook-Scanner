"""Very small single-worker job runner for a local app."""

from __future__ import annotations

import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import db, settings


class JobContext:
    def __init__(self, job_id: str, log_path: Path):
        self.job_id = job_id
        self.log_path = log_path

    def log(self, message: str) -> None:
        line = str(message).rstrip()
        if not line:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        db.update_job(self.job_id, message=line)

    def progress(self, percent: int, message: str | None = None) -> None:
        db.update_job(self.job_id, progress=percent)
        if message:
            self.log(message)

    def set_message(self, message: str) -> None:
        db.update_job(self.job_id, message=message)


class StageContext(JobContext):
    """Map a stage's own 0-100 progress into a slice of a longer job."""

    def __init__(self, base: JobContext, start: int, end: int):
        super().__init__(base.job_id, base.log_path)
        self._start = start
        self._end = end

    def progress(self, percent: int, message: str | None = None) -> None:
        bounded = max(0, min(100, int(percent)))
        mapped = self._start + (self._end - self._start) * bounded / 100
        super().progress(int(round(mapped)), message)


class JobManager:
    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="scan")
        self._lock = threading.Lock()

    def start(
        self,
        project_id: int,
        kind: str,
        func: Callable[[int, JobContext], None],
    ) -> str:
        project = db.get_project(project_id)
        if project is None:
            raise ValueError("Project not found")
        log_dir = Path(project["root_dir"]) / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        # The job id is needed before the log file name exists; create the row
        # first with a temporary path, then rename the log to the job id.
        job_id = db.create_job(project_id, kind, "")
        log_path = log_dir / f"{job_id}.log"
        with db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET log_path = ? WHERE id = ?", (str(log_path), job_id)
            )
        ctx = JobContext(job_id, log_path)

        def run() -> None:
            db.update_job(
                job_id,
                status="running",
                progress=1,
                message="Starting…",
                started_at=db.now(),
            )
            ctx.log(f"=== {kind} started ===")
            try:
                func(project_id, ctx)
                ctx.log("=== done ===")
                db.update_job(
                    job_id,
                    status="done",
                    progress=100,
                    message="Done",
                    finished_at=db.now(),
                )
            except Exception as exc:  # noqa: BLE001 - show the user the real error
                ctx.log(f"ERROR: {exc}")
                ctx.log(traceback.format_exc())
                db.update_job(
                    job_id,
                    status="error",
                    message=str(exc)[:500],
                    finished_at=db.now(),
                )

        with self._lock:
            self._executor.submit(run)
        return job_id


manager = JobManager()
