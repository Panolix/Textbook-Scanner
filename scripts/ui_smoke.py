"""Exercise the HTTP UI and job endpoints against the running server."""

from __future__ import annotations

import os
import time
from pathlib import Path

import requests

BASE = os.environ.get("UI_BASE", "http://127.0.0.1:8011")
ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "sample_pages"


def wait_for_server() -> None:
    for _ in range(30):
        try:
            requests.get(BASE + "/", timeout=2).raise_for_status()
            return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("server not reachable")


def wait_job(job_id: str, timeout: int = 600) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = requests.get(f"{BASE}/api/jobs/{job_id}", timeout=5).json()
        print(
            f"  {data['kind']}: {data['status']} {data['progress']}% {data['message'][:90]}"
        )
        if data["status"] in ("done", "error"):
            if data["status"] == "error":
                print(data.get("log", "")[-3000:])
            return data
        time.sleep(1)
    raise TimeoutError(job_id)


def start(kind: str, project_id: int) -> dict:
    response = requests.post(f"{BASE}/projects/{project_id}/jobs/{kind}", timeout=10)
    response.raise_for_status()
    return wait_job(response.json()["job_id"])


def main() -> None:
    wait_for_server()
    response = requests.post(
        BASE + "/projects",
        data={
            "title": "UI Smoke – Geschichte",
            "author": "Test",
            "source_dir": str(SAMPLE),
            "language": "de-DE",
            "page_size": "a4",
        },
        allow_redirects=False,
        timeout=10,
    )
    print("create:", response.status_code, response.headers.get("location"))
    project_id = int(
        response.headers["location"].split("?")[0].rstrip("/").split("/")[-1]
    )

    settings_response = requests.post(
        f"{BASE}/projects/{project_id}/settings",
        data={
            "source_dir": str(SAMPLE),
            "flatfield_page": "1",
            "page_size": "a4",
            "dpi": "300",
            "ocr_engine": "rapidocr",
        },
        allow_redirects=False,
        timeout=10,
    )
    print("settings:", settings_response.status_code)

    print("import")
    print("  ->", start("import", project_id)["status"])
    print("preprocess")
    print("  ->", start("preprocess", project_id)["status"])
    print("pdf")
    print("  ->", start("pdf", project_id)["status"])
    print("ocr")
    print("  ->", start("ocr", project_id)["status"])

    page = requests.get(f"{BASE}/projects/{project_id}", timeout=10)
    print("project page:", page.status_code, "bytes", len(page.content))
    print("has book.pdf:", "book.pdf" in page.text)
    print("has page 2:", "Page 2" in page.text or "page 2" in page.text)
    pdf = requests.get(f"{BASE}/projects/{project_id}/output/book.pdf", timeout=30)
    print(
        "pdf download:",
        pdf.status_code,
        "bytes",
        len(pdf.content),
        pdf.headers.get("content-type"),
    )


if __name__ == "__main__":
    main()
