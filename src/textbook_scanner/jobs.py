"""Very small single-worker job runner for a local app."""

from __future__ import annotations

import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from . import db


class JobCancelled(RuntimeError):
    pass


class ProjectBusy(RuntimeError):
    pass


class JobContext:
    def __init__(self, job_id: str, log_path: Path, project=None):
        self.job_id = job_id
        self.log_path = log_path
        self.project = dict(project) if project is not None else None
        self.cache = True
        self.metrics = {"cache_hits": 0, "timings": {}}

    def check_cancelled(self) -> None:
        job = db.get_job(self.job_id)
        if job is not None and job["cancel_requested"]:
            raise JobCancelled(
                "Cancelled. Completed pages and the previous PDF have been kept"
            )

    def log(self, message: str) -> None:
        line = str(message).rstrip()
        if not line:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        db.update_job(self.job_id, message=line)

    def progress(self, percent: int, message: str | None = None) -> None:
        line = str(message).rstrip() if message else ""
        if line:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            db.update_job(self.job_id, progress=percent, message=line)
        else:
            db.update_job(self.job_id, progress=percent)

    def set_message(self, message: str) -> None:
        db.update_job(self.job_id, message=message)


class StageContext(JobContext):
    """Map a stage's own 0-100 progress into a slice of a longer job."""

    def __init__(self, base: JobContext, start: int, end: int):
        super().__init__(base.job_id, base.log_path, base.project)
        self.base = base
        self.cache = base.cache
        self.metrics = base.metrics
        self._start = start
        self._end = end

    def check_cancelled(self) -> None:
        self.base.check_cancelled()

    def progress(self, percent: int, message: str | None = None) -> None:
        bounded = max(0, min(100, int(percent)))
        mapped = self._start + (self._end - self._start) * bounded / 100
        super().progress(int(round(mapped)), message)


class JobManager:
    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="scan")
        self._lock = threading.RLock()

    @contextmanager
    def edit(self, project_id: int):
        with self._lock:
            if db.has_active_job(project_id):
                raise ProjectBusy("Wait for the current job before changing this book")
            yield

    def cancel(self, job_id: str) -> None:
        with db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET cancel_requested = 1 WHERE id = ? AND status IN ('queued', 'running')",
                (job_id,),
            )

    def cancel_all(self) -> None:
        with db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET cancel_requested = 1 WHERE status IN ('queued', 'running')"
            )

    def wait_idle(self, timeout: float = 5.0, poll_interval: float = 0.1) -> bool:
        """Wait briefly for queued/running jobs to observe cancellation and exit cleanly."""
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            with db.connect() as conn:
                active = conn.execute(
                    "SELECT 1 FROM jobs WHERE status IN ('queued', 'running') LIMIT 1"
                ).fetchone()
            if not active:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(poll_interval)

    def start(
        self,
        project_id: int,
        kind: str,
        func: Callable[[int, JobContext], None],
    ) -> str:
        with self._lock:
            with db.connect() as conn:
                active = conn.execute(
                    "SELECT id, kind, cancel_requested FROM jobs "
                    "WHERE project_id = ? AND status IN ('queued', 'running')",
                    (project_id,),
                ).fetchone()
            if active:
                if active["cancel_requested"]:
                    raise ProjectBusy(
                        "This book's previous job is still cancelling; try again once it stops"
                    )
                if active["kind"] == kind:
                    return active["id"]
                raise ProjectBusy("This book already has an active job")
            return self._start(project_id, kind, func)

    def _start(self, project_id, kind, func):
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
            conn.execute(
                "UPDATE jobs SET config_snapshot = ? WHERE id = ?",
                (json.dumps(dict(project)), job_id),
            )
        ctx = JobContext(job_id, log_path, project)

        def run() -> None:
            def safe_log(message: str) -> None:
                try:
                    ctx.log(message)
                except Exception:  # noqa: BLE001 - logging must not mask job state
                    pass

            try:
                db.update_job(
                    job_id,
                    status="running",
                    progress=1,
                    message="Starting…",
                    started_at=db.now(),
                )
                ctx.log(f"=== {kind} started ===")
                ctx.check_cancelled()
                func(project_id, ctx)
                ctx.log("=== done ===")
                db.update_job(
                    job_id,
                    status="done",
                    progress=100,
                    message="Done",
                    finished_at=db.now(),
                )
            except JobCancelled as exc:
                safe_log(str(exc))
                current = db.get_project(project_id)
                if current is not None and current["status"] == "preprocessing":
                    db.update_project(project_id, status="needs_preprocess")
                db.update_job(
                    job_id, status="cancelled", message=str(exc), finished_at=db.now()
                )
            except Exception as exc:  # noqa: BLE001 - show the user the real error
                safe_log(f"ERROR: {exc}")
                safe_log(traceback.format_exc())
                current = db.get_project(project_id)
                if current is not None and current["status"] == "preprocessing":
                    db.update_project(project_id, status="needs_preprocess")
                db.update_job(
                    job_id,
                    status="error",
                    message=str(exc)[:500],
                    finished_at=db.now(),
                )
            finally:
                from .provenance import save_manifest_safe

                def log_file(message):
                    try:
                        with ctx.log_path.open("a", encoding="utf-8") as fh:
                            fh.write(str(message).rstrip() + "\n")
                    except OSError:
                        pass

                if not save_manifest_safe(project_id, log_file):
                    job = db.get_job(job_id)
                    if job is not None:
                        message = job["message"] or "Job finished"
                        db.update_job(
                            job_id,
                            message=message + " (project metadata was not updated)",
                        )

        with self._lock:
            self._executor.submit(run)
        return job_id


manager = JobManager()
