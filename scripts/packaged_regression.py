"""Launch a copied Windows release in disposable state and verify its public workflow."""

import argparse
import ctypes
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

import requests
from pypdf import PdfReader
from textbook_scanner.provenance import file_hash, write_json


def owned_windows(exe: Path, close=False):
    found = []
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _):
        if not ctypes.windll.user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, pid.value)
        if handle:
            try:
                name = ctypes.create_unicode_buffer(32768)
                size = wintypes.DWORD(len(name))
                if (
                    kernel.QueryFullProcessImageNameW(
                        handle, 0, name, ctypes.byref(size)
                    )
                    and name.value.casefold() == str(exe).casefold()
                ):
                    title = ctypes.create_unicode_buffer(512)
                    ctypes.windll.user32.GetWindowTextW(hwnd, title, 512)
                    if title.value == "Textbook Scanner":
                        found.append(pid.value)
                        if close:
                            ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
            finally:
                kernel.CloseHandle(handle)
        return True

    ctypes.windll.user32.EnumWindows(callback(visit), 0)
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "testdata/spread",
    )
    parser.add_argument("--reference")
    parser.add_argument(
        "--engine", choices=("rapidocr", "tesseract"), default="rapidocr"
    )
    parser.add_argument("--check-test-phrases", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    source = args.source.resolve()
    originals = {p.name: file_hash(p) for p in source.iterdir() if p.is_file()}
    root = (
        args.output.resolve()
        if args.output
        else Path(
            tempfile.mkdtemp(
                prefix="scanner-release-",
                dir=Path.home() / "AppData/Local/Temp/opencode",
            )
        )
    )
    if args.output:
        root.mkdir(parents=True, exist_ok=False)
    exe = root / "Textbook Scanner.exe"
    shutil.copy2(args.exe.resolve(), exe)
    if (args.exe.parent / "_internal").is_dir():
        shutil.copytree(args.exe.parent / "_internal", root / "_internal")
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        port = connection.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.update(
        TEXTBOOK_SCANNER_PORT=str(port),
        TEXTBOOK_SCANNER_AUTOCLOSE="900",
        PYTHONUTF8="1",
    )
    process = subprocess.Popen([str(exe)], cwd=root, env=env)
    job = None

    def wait_job(job_id):
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            response = requests.get(f"{base}/api/jobs/{job_id}", timeout=15)
            response.raise_for_status()
            data = response.json()
            if data["status"] == "done":
                return data
            if data["status"] in ("error", "cancelled"):
                raise RuntimeError(data["log"])
            time.sleep(0.5)
        raise RuntimeError("Packaged job did not finish")

    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            try:
                if requests.get(base, timeout=2).status_code == 200:
                    break
            except requests.RequestException:
                pass
            if process.poll() is not None:
                raise RuntimeError("Packaged app exited before startup")
            time.sleep(0.3)
        else:
            raise RuntimeError("Packaged server did not start")
        window_deadline = time.monotonic() + 30
        windows = owned_windows(exe)
        while (
            not windows
            and time.monotonic() < window_deadline
            and process.poll() is None
        ):
            time.sleep(0.2)
            windows = owned_windows(exe)
        assert windows, "The packaged app did not open a visible native window"
        response = requests.post(
            base + "/projects",
            data={
                "title": "Release validation",
                "author": "Test",
                "source_dir": str(source),
                "page_size": "auto",
            },
            allow_redirects=False,
            timeout=15,
        )
        assert response.status_code == 303
        pid = int(response.headers["location"].split("?")[0].split("/")[-1])
        if args.reference:
            path = source / args.reference
            with path.open("rb") as stream:
                response = requests.post(
                    f"{base}/projects/{pid}/calibration",
                    files={"white_sheet": (path.name, stream, "image/jpeg")},
                    allow_redirects=False,
                    timeout=60,
                )
            assert (
                response.status_code == 303
                and "level=error" not in response.headers["location"]
            )
        response = requests.post(
            f"{base}/projects/{pid}/settings",
            data={
                "source_dir": str(source),
                "page_size": "auto",
                "dpi": 400 if args.reference else 300,
                "split_spreads": "on",
                "auto_rotate": "on",
                "smart_crop": "on",
                "level_lighting": "on",
                "smart_dewarp": "on",
                "ocr_engine": args.engine,
                "ocr_language": "deu",
                "start_import": "1",
            },
            allow_redirects=False,
            timeout=15,
        )
        assert response.status_code == 303
        job = requests.get(f"{base}/api/projects/{pid}/status", timeout=15).json()[
            "job"
        ]["id"]
        wait_job(job)
        if args.check_test_phrases:
            for page, phrases in {
                5: [
                    "unterschied",
                    "vielem",
                    "unserer",
                    "heutigen",
                    "zusammen",
                    "Stellung",
                    "Gründe",
                ],
                9: [
                    "rund",
                    "Mittelmeer",
                    "beherrschen",
                    "Erfolgsrezept",
                    "Machtbereich",
                    "Kriege",
                ],
            }.items():
                response = requests.post(
                    f"{base}/api/projects/{pid}/pages/{page}",
                    json={"expected_phrases": phrases},
                    timeout=15,
                )
                assert response.status_code == 200
        job = requests.post(f"{base}/projects/{pid}/jobs/process", timeout=15).json()[
            "job_id"
        ]
        status = wait_job(job)
        response = requests.get(f"{base}/projects/{pid}/output/book.pdf", timeout=60)
        response.raise_for_status()
        pdf = root / "verified-book.pdf"
        pdf.write_bytes(response.content)
        reader = PdfReader(io.BytesIO(response.content))
        expected = (
            len(
                [
                    p
                    for p in source.iterdir()
                    if p.suffix.lower()
                    in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")
                ]
            )
            - bool(args.reference)
        ) * 2
        assert len(reader.pages) == expected
        chars = [len(p.extract_text() or "") for p in reader.pages]
        assert sum(chars) > 4000
        with sqlite3.connect(root / "data/app.db") as connection:
            row = connection.execute(
                "SELECT root_dir FROM projects WHERE id = ?", (pid,)
            ).fetchone()
        assert row is not None, "project row missing from packaged database"
        report = json.loads(
            (Path(row[0]) / "out" / "report.json").read_text(encoding="utf-8")
        )
        assert all(not p["missing_phrases"] for p in report["pages"])
        html = requests.get(f"{base}/projects/{pid}", timeout=15).text
        assert "Choose folder" in html and "Review pages" in html
        assert {
            p.name: file_hash(p) for p in source.iterdir() if p.is_file()
        } == originals
        result = {
            "exe_sha256": file_hash(exe),
            "pages": expected,
            "text_characters": chars,
            "native_window": True,
            "original_files_untouched": True,
            "quality": report,
            "pdf": str(pdf),
            "job": status["status"],
        }
        write_json(root / "result.json", result)
        print(
            json.dumps(
                {key: value for key, value in result.items() if key != "quality"},
                indent=2,
            )
        )
    finally:
        if process.poll() is None:
            if job:
                try:
                    requests.post(f"{base}/api/jobs/{job}/cancel", timeout=3)
                except requests.RequestException:
                    pass
            owned_windows(exe, close=True)
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    check=False,
                )


if __name__ == "__main__":
    main()
