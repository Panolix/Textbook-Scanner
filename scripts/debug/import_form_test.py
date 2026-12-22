import os
import re
import time
from pathlib import Path

import requests


def main() -> None:
    base = os.environ.get("UI_BASE", "http://127.0.0.1:8013")
    sample = Path(__file__).resolve().parents[2] / "sample_pages"

    for _ in range(20):
        try:
            requests.get(base + "/", timeout=2)
            break
        except Exception:
            time.sleep(0.5)

    r = requests.post(
        base + "/projects",
        data={
            "title": "Import form test",
            "author": "Test",
            "source_dir": str(sample),
            "language": "de-DE",
            "page_size": "a4",
        },
        allow_redirects=False,
        timeout=10,
    )
    print("create", r.status_code, r.headers.get("location"))
    pid = int(r.headers["location"].split("?")[0].rstrip("/").split("/")[-1])

    r = requests.post(
        f"{base}/projects/{pid}/settings",
        data={
            "source_dir": str(sample),
            "flatfield_page": "1",
            "page_size": "a4",
            "dpi": "300",
            "ocr_engine": "rapidocr",
            "start_import": "1",
        },
        allow_redirects=False,
        timeout=10,
    )
    print("settings+import", r.status_code, r.headers.get("location"))
    page = requests.get(f"{base}/projects/{pid}", timeout=10)
    print("project page", page.status_code)
    match = re.search(r'id="job-panel"[^>]*data-job-id="([^"]+)"', page.text)
    print("job id in page:", match.group(1) if match else None)
    if match:
        for _ in range(120):
            data = requests.get(f"{base}/api/jobs/{match.group(1)}", timeout=5).json()
            print(data["status"], data["progress"], data["message"][:80])
            if data["status"] in ("done", "error"):
                break
            time.sleep(0.5)


if __name__ == "__main__":
    main()
