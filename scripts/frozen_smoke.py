import os
import re
import time
from pathlib import Path

import requests

base = os.environ.get("UI_BASE", "http://127.0.0.1:8124")
sample = Path(
    os.environ.get(
        "SOURCE_DIR",
        str(Path(__file__).resolve().parent.parent / "testdata" / "spread"),
    )
)

for _ in range(40):
    try:
        requests.get(base + "/", timeout=2)
        break
    except Exception:
        time.sleep(0.5)
else:
    raise SystemExit("server never started")

r = requests.post(
    base + "/projects",
    data={
        "title": os.environ.get("TITLE", "Frozen exe test"),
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
        "flatfield_page": "",
        "page_size": "a4",
        "dpi": "300",
        "ocr_engine": "rapidocr",
        "ocr_language": "deu",
        "split_spreads": "on",
        "auto_rotate": "on",
        "smart_crop": "on",
        "auto_wb": "on",
        "dewarp": "on",
        "start_import": "1",
    },
    allow_redirects=False,
    timeout=10,
)
print("settings+import", r.status_code)

page = requests.get(f"{base}/projects/{pid}", timeout=10)
match = re.search(r'id="job-panel"[^>]*data-job-id="([^"]+)"', page.text)
if not match:
    raise SystemExit("no import job id")
job = match.group(1)
data: dict = {}
for _ in range(240):
    data = requests.get(f"{base}/api/jobs/{job}", timeout=5).json()
    print("import", data["status"], data["progress"], data["message"][:80])
    if data["status"] in ("done", "error"):
        break
    time.sleep(0.5)
if data["status"] == "error":
    print(data.get("log", ""))
    raise SystemExit(1)

for kind in ("preprocess", "pdf", "ocr"):
    r = requests.post(f"{base}/projects/{pid}/jobs/{kind}", timeout=10)
    print(kind, "start", r.status_code)
    job = r.json()["job_id"]
    for _ in range(300):
        data = requests.get(f"{base}/api/jobs/{job}", timeout=5).json()
        print(kind, data["status"], data["progress"], data["message"][:90])
        if data["status"] in ("done", "error"):
            break
        time.sleep(1)
    if data["status"] == "error":
        print(data.get("log", ""))
        raise SystemExit(1)

page = requests.get(f"{base}/projects/{pid}", timeout=10)
print("page", page.status_code, "pdf link", "book.pdf" in page.text)
found = re.findall(r"cradle_rectified", page.text)
print("flag shown", len(found))
pdf = requests.get(f"{base}/projects/{pid}/output/book.pdf", timeout=60)
print("pdf", pdf.status_code, len(pdf.content))
print("PROJECT_ID", pid)
