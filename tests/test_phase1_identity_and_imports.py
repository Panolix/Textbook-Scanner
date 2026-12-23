"""Regression tests for phase 1: import identity, ordering and stale stages."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from textbook_scanner import db, settings
from textbook_scanner.main import run_full_pipeline
from textbook_scanner.pipeline.build_pdf import build_pdf
from textbook_scanner.pipeline.import_images import (
    import_images,
    reconcile_page_order,
)
from textbook_scanner.pipeline.prepare import ensure_import
from textbook_scanner.pipeline.preprocess import preprocess_project
from textbook_scanner.provenance import file_hash, require_current_import


class QuietCtx:
    cache = True
    project = None
    job_id = "test-job"
    log_path = Path("test-job.log")

    def __init__(self) -> None:
        self.logs: list[str] = []
        self.metrics = {"cache_hits": 0, "timings": {}}

    def log(self, message):
        self.logs.append(str(message))

    def progress(self, percent, message=None):
        pass

    def check_cancelled(self):
        pass


def make_image(path: Path, red: int) -> None:
    Image.new("RGB", (120, 160), (red, 40, 80)).save(path)


class Phase1ImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-phase1-")
        )
        self.root = Path(self.temp)
        self.enterContext(
            patch.multiple(
                settings,
                APP_ROOT=self.root,
                DATA_DIR=self.root / "data",
                PROJECTS_DIR=self.root / "projects",
                DB_PATH=self.root / "data/app.db",
                LOG_DIR=self.root / "data/logs",
            )
        )
        db.init_db()
        self.camera = self.root / "camera"
        self.camera.mkdir()
        self.pid = db.create_project(
            "Ordering book", "", str(self.camera), page_size="a4"
        )
        db.update_project(
            self.pid,
            auto_rotate=0,
            smart_crop=0,
            smart_dewarp=0,
            split_spreads=0,
        )
        self.book = Path(db.get_project(self.pid)["root_dir"])
        self.ctx = QuietCtx()

    def add(self, name: str, red: int, folder: Path | None = None) -> Path:
        path = (folder or self.camera) / name
        make_image(path, red)
        return path

    def hashes(self) -> list[str]:
        return [page["original_hash"] for page in db.list_pages(self.pid)]

    def test_inserting_spread_between_existing_spreads_keeps_natural_order(self):
        a = self.add("01_a.jpg", 10)
        c = self.add("03_c.jpg", 30)
        import_images(self.pid, self.ctx)
        self.assertEqual(self.hashes(), [file_hash(a), file_hash(c)])
        b = self.add("02_b.jpg", 20)
        import_images(self.pid, self.ctx)
        pages = db.list_pages(self.pid)
        self.assertEqual(
            [p["original_hash"] for p in pages],
            [file_hash(a), file_hash(b), file_hash(c)],
        )
        self.assertEqual([p["sort_order"] for p in pages], [1, 2, 3])
        self.assertEqual([p["page_no"] for p in pages], [1, 2, 3])

    def test_cover_inserted_at_beginning_is_first(self):
        a = self.add("02_a.jpg", 20)
        b = self.add("03_b.jpg", 30)
        import_images(self.pid, self.ctx)
        cover = self.add("01_cover.jpg", 10)
        import_images(self.pid, self.ctx)
        self.assertEqual(self.hashes(), [file_hash(cover), file_hash(a), file_hash(b)])

    def test_manual_order_is_preserved_on_unchanged_and_appended_reimport(self):
        a = self.add("01.jpg", 10)
        b = self.add("02.jpg", 20)
        c = self.add("03.jpg", 30)
        import_images(self.pid, self.ctx)
        pages = {p["original_hash"]: p["id"] for p in db.list_pages(self.pid)}
        # Manual order: C, A, B
        db.reorder_pages(
            self.pid,
            [pages[file_hash(c)], pages[file_hash(a)], pages[file_hash(b)]],
        )
        import_images(self.pid, self.ctx)
        self.assertEqual(self.hashes(), [file_hash(c), file_hash(a), file_hash(b)])
        # Appending D must keep the existing relative order and place D after
        # its filename neighbour C.
        d = self.add("04.jpg", 40)
        import_images(self.pid, self.ctx)
        pages = db.list_pages(self.pid)
        self.assertEqual(
            [p["original_hash"] for p in pages],
            [file_hash(c), file_hash(d), file_hash(a), file_hash(b)],
        )
        self.assertEqual([p["sort_order"] for p in pages], [1, 2, 3, 4])

    def test_reconcile_keeps_left_right_pairs_together(self):
        def record(hash_, side, order):
            return {
                "original_hash": hash_,
                "source_name": "img.jpg",
                "side": side,
                "page_no": order,
                "sort_order": order,
            }

        old = [
            record("c", "left", 3),
            record("c", "right", 4),
            record("a", "left", 1),
            record("a", "right", 2),
        ]
        # Previous display order is a manual C-left, C-right, A-left, A-right.
        old_ordered = [old[0], old[1], old[2], old[3]]
        records = [
            record("a", "left", 1),
            record("a", "right", 2),
            record("b", "left", 3),
            record("b", "right", 4),
            record("c", "left", 5),
            record("c", "right", 6),
        ]
        reconcile_page_order(records, old_ordered)
        ordered = sorted(records, key=lambda item: item["sort_order"])
        self.assertEqual(
            [(item["original_hash"], item["side"]) for item in ordered],
            [
                ("c", "left"),
                ("c", "right"),
                ("a", "left"),
                ("a", "right"),
                ("b", "left"),
                ("b", "right"),
            ],
        )

    def test_incomplete_source_plus_new_captures_preserves_archived_pages(self):
        a = self.add("01.jpg", 10)
        b = self.add("02.jpg", 20)
        c = self.add("03.jpg", 30)
        d = self.add("04.jpg", 40)
        import_images(self.pid, self.ctx)
        old_hashes = [file_hash(p) for p in (a, b, c, d)]
        archived_b = self.book / "originals" / old_hashes[1] / "02.jpg"
        archived_c = self.book / "originals" / old_hashes[2] / "03.jpg"
        self.assertTrue(archived_b.is_file() and archived_c.is_file())
        b.unlink()
        c.unlink()
        e = self.add("05.jpg", 50)
        ensure_import(self.pid, self.ctx)
        pages = db.list_pages(self.pid)
        self.assertEqual(
            [p["original_hash"] for p in pages],
            [*old_hashes, file_hash(e)],
        )
        self.assertEqual(len(pages), 5)
        catalog = json.loads(db.get_project(self.pid)["original_catalog"])
        self.assertEqual(
            [item["name"] for item in catalog],
            ["01.jpg", "02.jpg", "03.jpg", "04.jpg", "05.jpg"],
        )
        self.assertTrue(archived_b.is_file() and archived_c.is_file())

        # Disconnected and reconnected source keeps the full active book.
        moved = self.root / "camera-moved"
        self.camera.rename(moved)
        import_images(self.pid, self.ctx)
        self.assertEqual(len(db.list_pages(self.pid)), 5)
        moved.rename(self.camera)
        ensure_import(self.pid, self.ctx)
        self.assertEqual(len(db.list_pages(self.pid)), 5)

        # Explicit replacement removes the absent archived files only from the
        # active book; archived original bytes stay in the project.
        import_images(self.pid, self.ctx, replace_source=True)
        active = db.list_pages(self.pid)
        self.assertEqual(
            [p["original_hash"] for p in active],
            [old_hashes[0], old_hashes[3], file_hash(e)],
        )
        self.assertTrue(archived_b.is_file() and archived_c.is_file())
        self.assertTrue(
            any("Archived originals remain" in line for line in self.ctx.logs)
        )

    def test_same_filename_with_different_content_replaces_page_but_keeps_archive(self):
        a = self.add("01.jpg", 10)
        b = self.add("02.jpg", 20)
        import_images(self.pid, self.ctx)
        old_a_hash = file_hash(a)
        old_a_bytes = a.read_bytes()
        old_original = self.book / "originals" / old_a_hash / "01.jpg"
        make_image(a, 200)
        import_images(self.pid, self.ctx)
        self.assertEqual(self.hashes(), [file_hash(a), file_hash(b)])
        self.assertNotEqual(self.hashes()[0], old_a_hash)
        self.assertTrue(old_original.is_file())
        self.assertEqual(old_original.read_bytes(), old_a_bytes)
        self.assertTrue(any("content changed" in line for line in self.ctx.logs))

    def test_renamed_spread_keeps_edits_and_separate_live_copies(self):
        db.update_project(self.pid, split_spreads=1)
        a = self.add("a.jpg", 40)
        import_images(self.pid, self.ctx)
        first, second = db.list_pages(self.pid)
        db.update_page(first["id"], rotation_override=90, expected_phrases='["First"]')
        db.reorder_pages(self.pid, [second["id"], first["id"]])
        new = a.rename(self.camera / "renamed.jpg")
        ensure_import(self.pid, self.ctx)
        right, left = db.list_pages(self.pid)
        self.assertEqual([right["side"], left["side"]], ["right", "left"])
        self.assertEqual(left["source_name"], new.name)
        self.assertEqual(left["rotation_override"], 90)
        self.assertEqual(left["expected_phrases"], '["First"]')
        self.assertTrue(Path(first["original_path"]).is_file())
        (self.camera / "copy.jpg").write_bytes(new.read_bytes())
        ensure_import(self.pid, self.ctx)
        self.assertEqual(self.hashes(), [file_hash(new)] * 4)

    def test_direct_import_rejects_missing_replacement_even_with_archive(self):
        self.add("a.jpg", 40)
        import_images(self.pid, self.ctx)
        snapshot = db.get_project(self.pid)
        db.update_project(self.pid, source_dir=str(self.root / "missing"), status="needs_import")
        with self.assertRaisesRegex(RuntimeError, "source folder"):
            import_images(self.pid, self.ctx)
        current = db.get_project(self.pid)
        for key in ("original_catalog", "import_source_dir"):
            self.assertEqual(snapshot[key], current[key])
        self.assertEqual(current["status"], "needs_import")

    def test_changing_source_folder_is_explicit_replacement(self):
        a = self.add("01.jpg", 10)
        import_images(self.pid, self.ctx)
        old_original = self.book / "originals" / file_hash(a) / "01.jpg"
        other = self.root / "other-camera"
        other.mkdir()
        new = self.add("01.jpg", 99, other)
        db.update_project(self.pid, source_dir=str(other))
        import_images(self.pid, self.ctx)
        self.assertEqual(self.hashes(), [file_hash(new)])
        self.assertTrue(old_original.is_file())


class Phase1StaleStageTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(
            tempfile.TemporaryDirectory(prefix="scanner-phase1-stale-")
        )
        self.root = Path(self.temp)
        self.enterContext(
            patch.multiple(
                settings,
                APP_ROOT=self.root,
                DATA_DIR=self.root / "data",
                PROJECTS_DIR=self.root / "projects",
                DB_PATH=self.root / "data/app.db",
                LOG_DIR=self.root / "data/logs",
            )
        )
        db.init_db()
        self.camera = self.root / "camera"
        self.camera.mkdir()
        make_image(self.camera / "01.jpg", 10)
        make_image(self.camera / "02.jpg", 20)
        self.pid = db.create_project(
            "Stage guard", "", str(self.camera), page_size="a4"
        )
        db.update_project(
            self.pid,
            auto_rotate=0,
            smart_crop=0,
            smart_dewarp=0,
            split_spreads=0,
        )
        self.book = Path(db.get_project(self.pid)["root_dir"])
        self.ctx = QuietCtx()

    def test_all_single_stage_jobs_reject_source_change_and_pending_import(self):
        import_images(self.pid, self.ctx)
        preprocess_project(self.pid, self.ctx)
        build_pdf(self.pid, self.ctx)
        raw_pdf = self.book / "out/book_raw.pdf"
        raw_bytes = raw_pdf.read_bytes()
        from textbook_scanner.pipeline.ocr import run_ocr

        other = self.root / "other"
        other.mkdir()
        make_image(other / "09.jpg", 90)
        db.update_project(self.pid, source_dir=str(other))
        for stage in (preprocess_project, build_pdf, run_ocr):
            with self.assertRaisesRegex(RuntimeError, "source folder|changed"):
                stage(self.pid, self.ctx)
        self.assertEqual(raw_pdf.read_bytes(), raw_bytes)

        db.update_project(self.pid, source_dir=str(self.camera))
        make_image(self.camera / "03.jpg", 30)
        for stage in (preprocess_project, build_pdf, run_ocr):
            with self.assertRaisesRegex(RuntimeError, "New camera files|re-import"):
                stage(self.pid, self.ctx)

        (self.camera / "03.jpg").unlink()
        db.update_project(self.pid, status="needs_import")
        for stage in (preprocess_project, build_pdf, run_ocr):
            with self.assertRaisesRegex(RuntimeError, "changed|re-import"):
                stage(self.pid, self.ctx)

    def test_disconnected_unchanged_camera_folder_still_allows_offline_processing(self):
        import_images(self.pid, self.ctx)
        self.camera.rename(self.root / "camera-away")
        require_current_import(db.get_project(self.pid))
        preprocess_project(self.pid, self.ctx)
        self.assertTrue(
            all(p["status"] == "preprocessed" for p in db.list_pages(self.pid))
        )

    def test_full_pipeline_imports_new_capture_before_stages_check_guard(self):
        import_images(self.pid, self.ctx)
        make_image(self.camera / "03.jpg", 30)
        seen = []
        original = {
            "preprocess": preprocess_project,
            "pdf": build_pdf,
        }

        def check_stage(name, real):
            def run(pid, ctx):
                project = db.get_project(pid)
                require_current_import(project)
                seen.append((name, project["status"]))
                if name == "preprocess":
                    real(pid, ctx)
                return None

            return run

        with (
            patch(
                "textbook_scanner.main.preprocess_project",
                check_stage("preprocess", original["preprocess"]),
            ),
            patch(
                "textbook_scanner.main.build_pdf", check_stage("pdf", original["pdf"])
            ),
            patch("textbook_scanner.main.run_ocr", check_stage("ocr", None)),
        ):
            run_full_pipeline(self.pid, self.ctx)
        self.assertEqual([name for name, _ in seen], ["preprocess", "pdf", "ocr"])
        self.assertEqual(len(db.list_pages(self.pid)), 3)


if __name__ == "__main__":
    unittest.main()
