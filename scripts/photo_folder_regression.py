"""Real-photo regression in isolated state. Never edits the camera folder or app DB."""

from __future__ import annotations

import argparse
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from pypdf import PdfReader

from textbook_scanner import db, settings
from textbook_scanner.backups import export_project, restore_project
from textbook_scanner.jobs import JobContext
from textbook_scanner.main import app, run_full_pipeline
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.compare import compare_ocr
from textbook_scanner.provenance import file_hash, write_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument(
        "--reference", help="Optional white-sheet filename in the source folder"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--known-phone-book",
        action="store_true",
        help="Check the 13 previously inspected words on IMG_6583/IMG_6585",
    )
    args = parser.parse_args()
    source = args.source.resolve()
    originals = {p.name: file_hash(p) for p in source.iterdir() if p.is_file()}
    reference = source / args.reference if args.reference else None
    if reference is not None and not reference.is_file():
        raise SystemExit("White-sheet reference is missing")
    output = (
        args.output.resolve()
        if args.output
        else Path(
            tempfile.mkdtemp(
                prefix="scanner-photos-",
                dir=Path.home() / "AppData/Local/Temp/opencode",
            )
        )
    )
    if args.output:
        output.mkdir(parents=True, exist_ok=False)
    result = {"source_hashes": originals, "output": str(output), "checks": {}}
    with patch.multiple(
        settings,
        APP_ROOT=output,
        DATA_DIR=output / "data",
        PROJECTS_DIR=output / "projects",
        DB_PATH=output / "data/app.db",
        LOG_DIR=output / "data/logs",
    ):
        with TestClient(app) as client:
            response = client.post(
                "/projects",
                data={
                    "title": "Book photo validation",
                    "source_dir": str(source),
                    "page_size": "auto",
                },
                follow_redirects=False,
            )
            pid = int(response.headers["location"].split("?")[0].split("/")[-1])
            response = client.post(
                f"/projects/{pid}/settings",
                data={
                    "source_dir": str(source),
                    "page_size": "auto",
                    "dpi": 400,
                    "split_spreads": "on",
                    "smart_crop": "on",
                    "auto_rotate": "on",
                    "level_lighting": "on",
                    "smart_dewarp": "on",
                    "ocr_engine": "tesseract",
                    "ocr_language": "deu",
                },
                follow_redirects=False,
            )
            assert response.status_code == 303
            if reference is not None:
                response = client.post(
                    f"/projects/{pid}/calibration",
                    files={
                        "white_sheet": (
                            reference.name,
                            reference.read_bytes(),
                            "image/jpeg",
                        )
                    },
                    follow_redirects=False,
                )
                assert (
                    response.status_code == 303
                    and "level=error" not in response.headers["location"]
                )

            def run(func, kind):
                project = db.get_project(pid)
                log = Path(project["root_dir"]) / "logs" / f"{kind}.log"
                job = db.create_job(pid, kind, str(log))
                db.update_job(job, status="running", started_at=db.now())
                context = JobContext(job, log, project)
                started = time.monotonic()
                try:
                    func(pid, context)
                    db.update_job(
                        job, status="done", progress=100, finished_at=db.now()
                    )
                except Exception as exc:
                    db.update_job(
                        job, status="error", message=str(exc), finished_at=db.now()
                    )
                    raise
                return {
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    **context.metrics,
                }

            result["import"] = run(import_images, "import")
            pages = db.list_pages(pid)
            expected_pages = 2 * (
                len(
                    [
                        p
                        for p in source.iterdir()
                        if p.suffix.lower() in settings.IMAGE_EXTS
                    ]
                )
                - bool(reference)
            )
            assert len(pages) == expected_pages
            assert reference is None or not any(
                p["source_name"] == reference.name for p in pages
            )
            assert [p["side"] for p in pages] == ["left", "right"] * (
                expected_pages // 2
            )
            assert all(Path(p["original_path"]).is_file() for p in pages)
            if args.known_phone_book:
                expectations = {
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
                }
                assert (
                    pages[4]["source_name"] == "IMG_6583.JPG"
                    and pages[8]["source_name"] == "IMG_6585.JPG"
                )
                for number, phrases in expectations.items():
                    assert (
                        client.post(
                            f"/api/projects/{pid}/pages/{number}",
                            json={"expected_phrases": phrases},
                        ).status_code
                        == 200
                    )
            result["first_process"] = run(run_full_pipeline, "process")
            book = Path(db.get_project(pid)["root_dir"])
            pdf = book / "out/book.pdf"
            baseline_hash = file_hash(pdf)
            reader = PdfReader(pdf)
            assert len(reader.pages) == expected_pages
            result["text_characters"] = [
                len(p.extract_text() or "") for p in reader.pages
            ]
            result["quality"] = json.loads(
                (book / "out/report.json").read_text(encoding="utf-8")
            )
            result["flags"] = [p["flags"] for p in db.list_pages(pid)]
            result["checks"]["white_sheet_excluded"] = True if reference else None
            result["checks"]["left_right_order"] = True
            result["checks"]["expected_phrases_retained"] = all(
                not p["missing_phrases"] for p in result["quality"]["pages"]
            )
            stamps = [
                Path(p["work_path"]).stat().st_mtime_ns for p in db.list_pages(pid)
            ]
            result["cached_process"] = run(run_full_pipeline, "cached-process")
            assert [
                Path(p["work_path"]).stat().st_mtime_ns for p in db.list_pages(pid)
            ] == stamps
            assert file_hash(pdf) == baseline_hash
            result["checks"]["cache_does_not_resample"] = True
            result["compare"] = run(
                lambda project_id, ctx: compare_ocr(
                    project_id, ctx, [1, 5, 9] if args.known_phone_book else None
                ),
                "compare",
            )
            result["comparison"] = json.loads(
                (book / "out/ocr-comparison.json").read_text(encoding="utf-8")
            )
            assert file_hash(pdf) == baseline_hash
            result["checks"]["comparison_keeps_published_pdf"] = True
            rapid = result["comparison"]["engines"]["rapidocr"]
            if args.known_phone_book and rapid.get("phrase_recall", 1) < 1:
                assert (
                    client.post(
                        f"/api/projects/{pid}/engine", json={"engine": "rapidocr"}
                    ).status_code
                    == 200
                )
                try:
                    run(run_full_pipeline, "coverage-veto")
                except RuntimeError as exc:
                    assert "Expected phrases" in str(exc)
                else:
                    raise AssertionError(
                        "Missing expected phrases did not veto publication"
                    )
                assert file_hash(pdf) == baseline_hash
                result["checks"]["ocr_omissions_veto_publication"] = True
                assert (
                    client.post(
                        f"/api/projects/{pid}/engine", json={"engine": "tesseract"}
                    ).status_code
                    == 200
                )
                run(run_full_pipeline, "restore-good-engine")
            backup = export_project(pid)
            with backup.open("rb") as stream:
                restored = restore_project(stream)
            restored_book = Path(db.get_project(restored)["root_dir"])
            assert len(db.list_pages(restored)) == expected_pages
            assert file_hash(restored_book / "out/book.pdf") == baseline_hash
            for page in db.list_pages(restored):
                assert (
                    file_hash(Path(page["original_path"]))
                    == originals[page["source_name"]]
                )
            result["checks"]["backup_restore_verified"] = True
            result.update(
                project_id=pid,
                restored_project_id=restored,
                book=str(book),
                pdf=str(pdf),
                pdf_sha256=baseline_hash,
            )
    assert {p.name: file_hash(p) for p in source.iterdir() if p.is_file()} == originals
    result["checks"]["original_files_untouched"] = True
    write_json(output / "result.json", result)
    print(
        json.dumps(
            {
                "output": str(output),
                "pdf": result["pdf"],
                "checks": result["checks"],
                "first_seconds": result["first_process"]["elapsed_seconds"],
                "cached_seconds": result["cached_process"]["elapsed_seconds"],
                "comparison": result["comparison"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
