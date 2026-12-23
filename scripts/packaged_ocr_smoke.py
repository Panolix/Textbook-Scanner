"""Frozen-build OCR smoke test using the desktop browser-mode launch path.

Runs an isolated copy-free instance via ``TEXTBOOK_SCANNER_HOME``, verifies the
public health/version page, checks bundled model integrity, imports a generated
tiny book, runs RapidOCR through the frozen OCR worker, validates the published
PDF text, and asks the app to shut down cleanly.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_PHRASES = ("TEXTBOOK SCANNER", "FROZEN SAMPLE PAGE")


def project_version() -> str:
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(metadata["project"]["version"])


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def make_fixture(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (1200, 1500), "white")
    draw = ImageDraw.Draw(image)
    title_font = ImageFont.load_default(size=92)
    small_font = ImageFont.load_default(size=68)
    draw.text((90, 280), EXPECTED_PHRASES[0], font=title_font, fill=(10, 10, 10))
    draw.text((90, 520), EXPECTED_PHRASES[1], font=small_font, fill=(10, 10, 10))
    draw.text(
        (90, 760),
        "Packaged release verification page",
        font=small_font,
        fill=(25, 25, 25),
    )
    path = directory / "page_01.png"
    image.save(path, "PNG")
    return path


def _log_tail(path: Path, limit: int = 4000) -> str:
    try:
        data = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return data[-limit:]


def wait_for_server(
    base: str, process: subprocess.Popen, log_path: Path, timeout: float
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"Packaged app exited early with code {process.returncode}\n"
                + _log_tail(log_path)
            )
        try:
            response = requests.get(base + "/healthz", timeout=2)
            if response.status_code == 200 and response.json().get("ok"):
                return
        except (requests.RequestException, ValueError):
            pass
        time.sleep(0.25)
    raise RuntimeError(
        "Packaged app did not start its local server\n" + _log_tail(log_path)
    )


def wait_for_job(
    base: str,
    job_id: str,
    process: subprocess.Popen,
    log_path: Path,
    timeout: float,
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"Packaged app exited during job {job_id} with code {process.returncode}\n"
                + _log_tail(log_path)
            )
        response = requests.get(f"{base}/api/jobs/{job_id}", timeout=15)
        response.raise_for_status()
        data = response.json()
        if data["status"] == "done":
            return data
        if data["status"] in ("error", "cancelled"):
            raise RuntimeError(
                f"Packaged job {job_id} ended as {data['status']}: {data.get('message')}\n"
                + str(data.get("log") or "")[-4000:]
            )
        time.sleep(0.4)
    raise RuntimeError(f"Packaged job {job_id} did not finish in time")


def create_book_and_run(
    base: str, source: Path, process, log_path: Path, timeout: float
):
    created = requests.post(
        base + "/projects",
        data={
            "title": "Packaged OCR Smoke",
            "author": "Release verification",
            "source_dir": str(source),
            "language": "de-DE",
            "page_size": "a4",
            "split_spreads": "",
        },
        allow_redirects=False,
        timeout=30,
    )
    if created.status_code != 303 or "level=error" in created.headers.get(
        "location", ""
    ):
        raise RuntimeError(f"Could not create smoke book: {created.status_code}")
    pid = int(created.headers["location"].split("?")[0].rstrip("/").split("/")[-1])
    saved = requests.post(
        f"{base}/projects/{pid}/settings",
        data={
            "source_dir": str(source),
            "page_size": "a4",
            "dpi": "150",
            "ocr_engine": "rapidocr",
            "ocr_language": "eng",
            "split_spreads": "",
            "auto_rotate": "",
            "smart_crop": "",
            "auto_wb": "",
            "level_lighting": "",
            "lighting_strength": "75",
            "glare_reduction": "",
            "dewarp": "",
            "smart_dewarp": "",
            "export_markdown": "",
            "first_printed_page": "",
            "flatfield_page": "",
        },
        allow_redirects=False,
        timeout=30,
    )
    if saved.status_code != 303 or "level=error" in saved.headers.get("location", ""):
        raise RuntimeError(
            f"Could not save smoke settings: {saved.status_code} "
            f"{saved.headers.get('location', '')}"
        )
    imported = requests.post(f"{base}/projects/{pid}/jobs/import", timeout=30)
    imported.raise_for_status()
    wait_for_job(base, imported.json()["job_id"], process, log_path, timeout)
    phrases = requests.post(
        f"{base}/api/projects/{pid}/pages/1",
        json={"expected_phrases": list(EXPECTED_PHRASES)},
        timeout=30,
    )
    if phrases.status_code != 200:
        raise RuntimeError(f"Could not set expected phrases: {phrases.text[:500]}")
    processed = requests.post(f"{base}/projects/{pid}/jobs/process", timeout=30)
    processed.raise_for_status()
    status = wait_for_job(base, processed.json()["job_id"], process, log_path, timeout)
    return pid, status


def verify_output(base: str, home: Path, pid: int) -> dict:
    database = home / "data" / "app.db"
    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT root_dir FROM projects WHERE id = ?", (pid,)
        ).fetchone()
    if row is None:
        raise RuntimeError("Smoke project row is missing from the packaged database")
    project_root = Path(row[0])
    report = json.loads(
        (project_root / "out" / "report.json").read_text(encoding="utf-8")
    )
    if report.get("engine") != "rapidocr":
        raise RuntimeError(
            f"Expected RapidOCR publication, got {report.get('engine')!r}"
        )
    pages_report = report.get("pages") or []
    if len(pages_report) != 1:
        raise RuntimeError(f"Expected one report page, got {len(pages_report)}")
    if pages_report[0].get("missing_phrases"):
        raise RuntimeError(
            "Expected phrases missing from OCR report: "
            + repr(pages_report[0].get("missing_phrases"))
        )
    response = requests.get(f"{base}/projects/{pid}/output/book.pdf", timeout=60)
    response.raise_for_status()
    if not response.content.startswith(b"%PDF"):
        raise RuntimeError("Published output is not a PDF")
    reader = PdfReader(io.BytesIO(response.content))
    if len(reader.pages) != 1:
        raise RuntimeError(f"Expected one PDF page, got {len(reader.pages)}")
    extracted = reader.pages[0].extract_text() or ""
    normalized = " ".join(extracted.casefold().split())
    missing = [
        phrase for phrase in EXPECTED_PHRASES if phrase.casefold() not in normalized
    ]
    if missing:
        raise RuntimeError(
            f"Published PDF text lacks known phrase(s) {missing!r}: {extracted[:500]!r}"
        )
    return {
        "page_count": len(reader.pages),
        "engine": report["engine"],
        "text_characters": len(extracted),
        "missing_phrases": pages_report[0].get("missing_phrases", []),
        "expected_phrases": pages_report[0].get("expected_phrases", 0),
        "extracted_phrases": list(EXPECTED_PHRASES),
    }


def run_smoke(exe: Path, root: Path, timeout: float, version: str) -> dict:
    exe = exe.resolve()
    if not exe.is_file():
        raise RuntimeError(f"Packaged executable not found: {exe}")
    root.mkdir(parents=True, exist_ok=True)
    fixture_dir = root / "source"
    make_fixture(fixture_dir)
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    shutdown_file = root / "shutdown.request"
    shutdown_file.unlink(missing_ok=True)
    log_path = root / "app.log"
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.pop("TEXTBOOK_SCANNER_MODELS", None)
    env.pop("TEXTBOOK_SCANNER_SYNTHETICDOC_MODEL", None)
    env.update(
        TEXTBOOK_SCANNER_HOME=str(home),
        TEXTBOOK_SCANNER_BROWSER="1",
        TEXTBOOK_SCANNER_NO_BROWSER="1",
        TEXTBOOK_SCANNER_PORT=str(port),
        TEXTBOOK_SCANNER_AUTOCLOSE="900",
        TEXTBOOK_SCANNER_SHUTDOWN_FILE=str(shutdown_file),
        PYTHONUTF8="1",
    )
    startup_log = None
    try:
        with log_path.open("w", encoding="utf-8") as startup_log:
            process = subprocess.Popen(
                [str(exe)],
                cwd=str(exe.parent),
                env=env,
                stdout=startup_log,
                stderr=subprocess.STDOUT,
            )
        try:
            wait_for_server(base, process, log_path, timeout)
            home_page = requests.get(base + "/", timeout=30)
            home_page.raise_for_status()
            html = home_page.text
            if version not in html or "Textbook Scanner" not in html:
                raise RuntimeError(
                    f"Expected app version {version!r} on packaged home page"
                )
            if (
                "Model integrity" not in html
                or "All pinned models verified" not in html
            ):
                raise RuntimeError(
                    "Bundled model integrity check failed on packaged home page"
                )
            if "RapidOCR" not in html or "Installed" not in html:
                raise RuntimeError("Packaged runtime did not report RapidOCR installed")
            pid, job_status = create_book_and_run(
                base, fixture_dir, process, log_path, timeout
            )
            output = verify_output(base, home, pid)
            shutdown_file.write_text("shutdown\n", encoding="utf-8")
            try:
                exit_code = process.wait(timeout=45)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(
                    "Packaged app did not shut down cleanly after request\n"
                    + _log_tail(log_path)
                ) from exc
            if exit_code != 0:
                raise RuntimeError(
                    f"Packaged app exited with code {exit_code}\n" + _log_tail(log_path)
                )
            return {
                "version": version,
                "exe": str(exe),
                "exe_sha256": file_sha256(exe),
                "job": job_status.get("status"),
                "shutdown_exit_code": exit_code,
                **output,
            }
        finally:
            if process.poll() is None:
                shutdown_file.write_text("shutdown\n", encoding="utf-8")
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
    finally:
        if startup_log is not None:
            startup_log.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--version", default=None)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--timeout", type=float, default=600.0)
    args = parser.parse_args()
    version = args.version or project_version()
    if args.output:
        root = args.output.resolve()
    else:
        root = Path(tempfile.mkdtemp(prefix="scanner-packaged-ocr-smoke-"))
    result = run_smoke(args.exe, root, args.timeout, version)
    result["isolated_root"] = str(root)
    if args.output:
        (root / "result.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8"
        )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"Packaged OCR smoke failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
