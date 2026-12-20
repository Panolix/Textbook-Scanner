"""Regression tests for 2026-12 audit fixes, quality improvements, and GPU helpers."""

from __future__ import annotations

import io
import json
import os
import tempfile
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from textbook_scanner import app_lock, db, gpu, ocr_layout, qa, settings, versions
from textbook_scanner.main import app
from textbook_scanner.pipeline import dewarp, doclayout
from textbook_scanner.pipeline import ocr as ocr_pipeline
from textbook_scanner.pipeline.import_images import import_images
from textbook_scanner.pipeline.orientation import apply_rotation, detect_rotation
from textbook_scanner.pipeline.page_geometry import measure_page_quality
from textbook_scanner.pipeline.preprocess import level_page_lighting
from textbook_scanner.pipeline.spread import spread_page_quads
from textbook_scanner.pipeline.smart_dewarp import (
    Readability,
    baseline_mesh,
    curl_score,
    mesh_is_safe,
    smart_dewarp_page,
    text_lines,
    warp_with_mesh,
)


class AuditHardeningTests(unittest.TestCase):
    def test_app_lock_double_exit_and_unlock_error_close_stream(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = app_lock.AppLock(Path(tmp))
            with lock:
                self.assertIsNotNone(lock.stream)
            self.assertIsNone(lock.stream)
            # Double exit must be a safe no-op
            lock.__exit__(None, None, None)

            lock2 = app_lock.AppLock(Path(tmp))
            lock2.__enter__()
            stream = lock2.stream
            with patch.object(stream, "seek", side_effect=OSError("seek fail")):
                with self.assertRaises(OSError):
                    lock2.__exit__(None, None, None)
            self.assertIsNone(lock2.stream)
            self.assertTrue(stream.closed)

    def test_db_uses_wal_user_version_and_page_column_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                db.init_db()
                with db.connect() as conn:
                    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                    version = conn.execute("PRAGMA user_version").fetchone()[0]
                self.assertEqual(str(mode).lower(), "wal")
                self.assertGreaterEqual(int(version), 1)
                pid = db.create_project("Test", "", "")
                with self.assertRaises(ValueError):
                    db.replace_pages(
                        pid,
                        [
                            {
                                "page_no": 1,
                                "source_name": "a.jpg",
                                "source_path": "a.jpg",
                                "evil_col": 1,
                            }
                        ],
                    )

    def test_backup_export_cleans_up_temp_zip_after_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            Image.new("RGB", (600, 800), "white").save(cam / "1.jpg")
            with (
                patch.multiple(
                    settings,
                    APP_ROOT=root,
                    DATA_DIR=root / "data",
                    PROJECTS_DIR=root / "projects",
                    DB_PATH=root / "data/app.db",
                    LOG_DIR=root / "data/logs",
                ),
                TestClient(app) as client,
            ):
                pid = db.create_project("BackupCleanup", "", str(cam))
                book = Path(db.get_project(pid)["root_dir"])
                import_images(
                    pid, SimpleNamespace(log=lambda *_: None, progress=lambda *_: None)
                )
                resp = client.post(f"/projects/{pid}/backup")
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(list((book / "backups").glob("*.zip")), [])

    def test_restore_rejects_boolean_page_no_and_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            Image.new("RGB", (600, 800), "white").save(cam / "1.jpg")
            with (
                patch.multiple(
                    settings,
                    APP_ROOT=root,
                    DATA_DIR=root / "data",
                    PROJECTS_DIR=root / "projects",
                    DB_PATH=root / "data/app.db",
                    LOG_DIR=root / "data/logs",
                ),
                TestClient(app) as client,
            ):
                pid = db.create_project("BoolReject", "", str(cam))
                import_images(
                    pid, SimpleNamespace(log=lambda *_: None, progress=lambda *_: None)
                )
                exported = client.post(f"/projects/{pid}/backup")
                self.assertEqual(exported.status_code, 200)

                out = io.BytesIO()
                with (
                    zipfile.ZipFile(io.BytesIO(exported.content)) as src,
                    zipfile.ZipFile(out, "w") as dst,
                ):
                    manifest = json.loads(src.read("project.json"))
                    manifest["pages"][0]["page_no"] = True
                    for entry in src.infolist():
                        data = (
                            json.dumps(manifest).encode()
                            if entry.filename == "project.json"
                            else src.read(entry.filename)
                        )
                        dst.writestr(entry.filename, data)

                resp = client.post(
                    "/projects/restore",
                    files={"backup": ("bad.zip", out.getvalue(), "application/zip")},
                )
                self.assertEqual(resp.status_code, 400)

    def test_frozen_settings_fall_back_to_localappdata_when_unwritable(self):
        with tempfile.TemporaryDirectory() as tmp:
            local_app = Path(tmp) / "LocalApp"
            with (
                patch.object(settings, "_is_writable_dir", return_value=False),
                patch("textbook_scanner.settings.sys.platform", "win32"),
                patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}),
            ):
                chosen = settings._frozen_app_root()
                self.assertEqual(chosen, local_app / "Textbook Scanner")

    def test_pdf_history_is_pruned_to_five_newest(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "history/pdf"
            hist.mkdir(parents=True)
            base_t = time.time() - 100
            for idx in range(8):
                f = hist / f"v{idx}.pdf"
                f.write_bytes(b"%PDF")
                os.utime(f, (base_t + idx, base_t + idx))
            ocr_pipeline._prune_pdf_history(hist, keep=5)
            remaining = sorted(p.name for p in hist.glob("*.pdf"))
            self.assertEqual(
                remaining, ["v3.pdf", "v4.pdf", "v5.pdf", "v6.pdf", "v7.pdf"]
            )


class ImprovementTests(unittest.TestCase):
    def test_asymmetric_spine_curl_is_flattened(self):
        image = np.full((1400, 1000, 3), 245, np.uint8)
        for index, y in enumerate(range(100, 1300, 28)):
            cv2.putText(
                image,
                f"Asymmetric spine curl test line number {index:02d} in book",
                (70, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (25, 25, 25),
                1,
                cv2.LINE_AA,
            )
        h, w = image.shape[:2]
        x = np.linspace(-1, 1, w)
        field = np.zeros((h, w, 2), np.float32)
        # Strong asymmetric cubic + quadratic curl toward left spine edge
        field[..., 1] = 14.0 * (x[None, :] ** 2 - 1.0) - 10.0 * (
            x[None, :] ** 3 - x[None, :]
        )
        edge = np.clip(np.minimum(np.arange(h), np.arange(h)[::-1]) / 100, 0, 1)
        field[..., 1] *= edge[:, None]
        curved = warp_with_mesh(image, field)

        lines_before = text_lines(curved)
        mesh = baseline_mesh(lines_before, curved.shape[:2], side="right")
        self.assertIsNotNone(mesh)
        self.assertTrue(mesh_is_safe(mesh))
        profile = Readability(95, 1500, frozenset(f"w{i}" for i in range(60)), "test")
        result = smart_dewarp_page(curved, scorer=lambda *_: profile, side="right")
        self.assertEqual(result.status, "accepted")
        self.assertLess(
            curl_score(text_lines(result.image)), curl_score(lines_before) * 0.6
        )

    def test_lab_lighting_recovers_gutter_shadow_and_protects_artwork(self):
        img = np.full((800, 600, 3), 235, np.uint8)
        # Add vivid blue/orange diagram block
        cv2.rectangle(img, (200, 220), (440, 480), (200, 90, 30), -1)
        cv2.circle(img, (320, 350), 70, (40, 160, 230), -1)
        # Apply sharp dark shadow near left gutter (x < 90)
        x = np.arange(600, dtype=np.float32)
        shadow = 1.0 - 0.38 * np.exp(-x / 35.0)
        shaded = np.clip(img.astype(np.float32) * shadow[None, :, None], 0, 255).astype(
            np.uint8
        )

        leveled = level_page_lighting(shaded, side="right")
        # Gutter paper luminance should lift substantially toward 235+
        self.assertGreater(
            float(leveled[100:200, 15:45].mean()),
            float(shaded[100:200, 15:45].mean()) + 20.0,
        )
        # Diagram hue/color should remain vivid (high saturation difference preserved)
        hsv_orig = cv2.cvtColor(img[240:460, 220:420], cv2.COLOR_BGR2HSV)[..., 1].mean()
        hsv_out = cv2.cvtColor(leveled[240:460, 220:420], cv2.COLOR_BGR2HSV)[
            ..., 1
        ].mean()
        self.assertGreater(hsv_out, hsv_orig * 0.85)

    def test_quality_metrics_detects_low_dpi_and_blur_without_false_positives(self):
        sharp = np.full((1600, 1200, 3), 245, np.uint8)
        for y in range(150, 1450, 40):
            cv2.putText(
                sharp,
                "Crisp printed line",
                (100, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.9,
                (20, 20, 20),
                2,
            )
        q_low_dpi = measure_page_quality(sharp, "a4")  # 1600px on 297mm = 136.8 DPI
        self.assertTrue(q_low_dpi["low_dpi"])
        self.assertFalse(q_low_dpi["blurry"])

        blurred = cv2.GaussianBlur(sharp, (0, 0), 4.0)
        q_blur = measure_page_quality(blurred, "a4")
        self.assertTrue(q_blur["blurry"])

        blank = np.full((600, 800, 3), 255, np.uint8)
        q_blank = measure_page_quality(blank, "a4")
        self.assertFalse(q_blank["low_dpi"])
        self.assertFalse(q_blank["blurry"])

    def test_mixed_layout_does_not_double_ocr_full_page(self):
        img = Image.new("RGB", (1685, 2339), (248, 248, 248))
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default(size=24)
        draw.text(
            (120, 120),
            "Full-width banner title across the page",
            fill=(20, 20, 20),
            font=font,
        )
        for row in range(18):
            y = 320 + row * 48
            draw.text(
                (100, y), "Left column prose line here.", fill=(25, 25, 25), font=font
            )
            draw.text(
                (920, y), "Right column prose line here.", fill=(25, 25, 25), font=font
            )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mixed.png"
            img.save(path, dpi=(300, 300))
            calls: list[tuple[Path, bool, float]] = []

            def fake_run(p, opts, pno, psm, dpi):
                calls.append((Path(p), psm, dpi))
                return ocr_layout.OcrElement(ocr_class=ocr_layout.OcrClass.PAGE), "text"

            ocr_layout._generate_layout_ocr(path, None, 1, fake_run)
            # AUD-17: original full image must NOT be OCR'd alongside cropped blocks
            self.assertNotIn(path, [c[0] for c in calls])
            self.assertGreaterEqual(len(calls), 2)
            # Narrow prose columns get single-block PSM 6 cleanly
            self.assertTrue(any(c[1] == 6 for c in calls))

    def test_dehyphenate_text_preserves_compounds_and_joins_wraps(self):
        raw = "Wissen-\nschaft und Schüler-\nVertretung von 1914-\n1918 sowie Soft\u00ad\nware."
        cleaned = qa.dehyphenate_text(raw)
        self.assertIn("Wissenschaft", cleaned)
        self.assertIn("Schüler-\nVertretung", cleaned)
        self.assertIn("1914-\n1918", cleaned)
        self.assertIn("Software.", cleaned)

    def test_gpu_force_cpu_override_and_summary(self):
        with patch.dict(os.environ, {"TEXTBOOK_SCANNER_FORCE_CPU": "1"}):
            self.assertEqual(gpu.onnx_providers(), ["CPUExecutionProvider"])
            self.assertFalse(gpu.is_gpu_onnx_active())
        summary = gpu.acceleration_summary()
        self.assertIn("active_provider", summary)
        self.assertIn("detail", summary)

    def test_rapidocr_params_always_use_box_thresh_03(self):
        from ocrmypdf.builtin_plugins import rapidocr_ocr

        ocr_layout._configure_rapidocr_gpu()
        config_cls = getattr(rapidocr_ocr, "_EngineConfig", None) or getattr(
            rapidocr_ocr, "EngineConfig", None
        )
        self.assertIsNotNone(config_cls)
        rec = SimpleNamespace(
            ocr_version="PP-OCRv6", model_type="small", lang_type="ch"
        )
        sample = config_cls(max_side_len=2000, rec=rec, model_dir=None)
        fake_rapidocr = SimpleNamespace(
            OCRVersion=lambda v: v, ModelType=lambda v: v, LangRec=lambda v: v
        )
        with patch.dict(os.environ, {"TEXTBOOK_SCANNER_FORCE_CPU": "1"}):
            params_cpu = sample.rapidocr_params(fake_rapidocr)
        self.assertEqual(params_cpu["Det.box_thresh"], 0.3)
        self.assertEqual(params_cpu["Det.model_type"], "small")
        self.assertIn(params_cpu["Rec.model_type"], ("medium", "small"))

    def test_doclayout_reading_order_overlap_split_and_gutter_cleanup(self):
        # Antisymmetric ROOR: roor[i, j] > 0 means i precedes j
        blocks = [
            doclayout.LayoutBlock("text", 0.99, (200, 300, 900, 800), 0),
            doclayout.LayoutBlock("doc_title", 0.98, (200, 120, 900, 340), 1),
            doclayout.LayoutBlock("aside_text", 0.85, (165, 500, 195, 530), 2),
        ]
        cleaned = doclayout._suppress_gutter_line_numbers(blocks, 1600, 2200)
        self.assertEqual([b.label for b in cleaned], ["text", "doc_title"])
        roor = np.zeros((4, 4), dtype=np.float32)
        roor[1, 0] = 25.0
        roor[0, 1] = -25.0
        succ = np.full((4, 4), -20.0, dtype=np.float32)
        succ[1, 0] = 10.0
        ordered = doclayout.decode_reading_order(cleaned, roor, succ)
        self.assertEqual([b.label for b in ordered], ["doc_title", "text"])

        page = np.full((1000, 1000, 3), 250, dtype=np.uint8)
        cv2.rectangle(page, (220, 150), (700, 220), (20, 20, 20), -1)  # title ink
        cv2.rectangle(page, (220, 360), (880, 750), (20, 20, 20), -1)  # body ink
        split = doclayout._split_vertical_overlaps(ordered, page)
        self.assertLess(split[0].bbox[3], split[1].bbox[1])
        self.assertGreaterEqual(split[0].bbox[3], 220)
        self.assertLessEqual(split[1].bbox[1], 360)

    def test_shared_gpu_lock_and_directml_version_reporting(self):
        self.assertIs(dewarp._SESSION_LOCK, gpu.execution_lock())
        self.assertIs(doclayout._SESSION_LOCK, gpu.execution_lock())
        self.assertIs(ocr_layout._GPU_RAPID_LOCK, gpu.execution_lock())
        if os.name == "nt":
            self.assertNotEqual(
                versions.runtime_versions()["onnxruntime"], "unavailable"
            )

    def test_tesseract_skips_pure_image_blocks_while_keeping_charts(self):
        fake_blocks = [
            doclayout.LayoutBlock("doc_title", 0.95, (100, 100, 800, 200), 0),
            doclayout.LayoutBlock("image", 0.99, (100, 250, 800, 900), 1),
            doclayout.LayoutBlock("chart", 0.96, (900, 250, 1500, 900), 2),
        ]
        seen_sizes: list[int] = []
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(doclayout, "detect_layout", return_value=fake_blocks),
        ):
            path = Path(tmp) / "page.png"
            Image.new("RGB", (1600, 2000), "white").save(path, dpi=(300, 300))

            def fake_run(p, opts, pno, psm, dpi):
                with Image.open(p) as im:
                    seen_sizes.append(im.width)
                return ocr_layout.OcrElement(
                    ocr_class=ocr_layout.OcrClass.PAGE
                ), f"psm={psm}"

            _, text = ocr_layout._generate_layout_ocr(
                path, None, 1, fake_run, skip_image_blocks=True
            )
            self.assertEqual(len(seen_sizes), 2)
            self.assertIn("psm=6", text)
            self.assertIn("psm=3", text)

    def test_column_coherent_ordering_keeps_prose_uninterrupted_by_sidebars(self):
        # Left sidebar tasks (x=100..600) must not interrupt Right prose flow (x=700..1500)
        interleaved = [
            doclayout.LayoutBlock("header", 0.95, (100, 80, 1400, 140), 0),
            doclayout.LayoutBlock("aside_text", 0.92, (100, 260, 600, 500), 1),
            doclayout.LayoutBlock("doc_title", 0.98, (700, 260, 1400, 340), 2),
            doclayout.LayoutBlock("aside_text", 0.90, (100, 600, 600, 900), 3),
            doclayout.LayoutBlock("text", 0.99, (700, 360, 1500, 800), 4),
            doclayout.LayoutBlock("paragraph_title", 0.97, (700, 840, 1200, 900), 5),
            doclayout.LayoutBlock("text", 0.99, (700, 920, 1500, 1400), 6),
            doclayout.LayoutBlock("number", 0.95, (100, 1850, 160, 1920), 7),
        ]
        ordered = doclayout._order_blocks_column_coherent(interleaved, 1600, 2000)
        labels = [b.label for b in ordered]
        self.assertEqual(
            labels,
            [
                "header",
                "aside_text",
                "aside_text",
                "doc_title",
                "text",
                "paragraph_title",
                "text",
                "number",
            ],
        )

    def test_table_plus_two_column_prose_and_math_sidebar_layouts(self):
        if not doclayout.is_available():
            self.skipTest("PP-DocLayoutV4 model not installed")
        # Bordered table above two prose columns: table stays intact, then Col 1 -> Col 2
        img = Image.new("RGB", (1650, 2330), (248, 248, 248))
        draw = ImageDraw.Draw(img)
        font_b = ImageFont.load_default(size=24)
        for r in range(4):
            for c in range(3):
                x, y = 120 + c * 450, 220 + r * 75
                draw.rectangle((x, y, x + 450, y + 75), outline=(40, 40, 40), width=3)
                draw.text(
                    (x + 20, y + 22), f"Wert {r},{c}", fill=(20, 20, 20), font=font_b
                )
        for i in range(10):
            y = 740 + i * 46
            draw.text(
                (120, y),
                f"Links Spalte Auswertung Satz {i + 1}.",
                fill=(25, 25, 25),
                font=font_b,
            )
            draw.text(
                (880, y),
                f"Rechts Spalte Analyse Satz {i + 1}.",
                fill=(25, 25, 25),
                font=font_b,
            )
        blocks = doclayout.detect_layout(
            cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
        )
        self.assertIsNotNone(blocks)
        labels = [b.label for b in blocks]
        self.assertIn("table", labels)
        text_blocks = [b for b in blocks if b.label == "text"]
        self.assertGreaterEqual(len(text_blocks), 2)
        self.assertLess(text_blocks[0].bbox[2], text_blocks[-1].bbox[0])

        # L-wrap around left inset figure: PARA1 -> PARA2 (right) -> inset chart/caption -> PARA3
        im_l = Image.new("RGB", (1650, 2330), (248, 248, 248))
        dl = ImageDraw.Draw(im_l)
        for i in range(6):
            dl.text(
                (140, 220 + i * 44),
                f"PARA1_LINE{i + 1}: Einleitender Fliesstext ueber die volle Breite der gesamten Schulbuchseite bis ganz rechts.",
                fill=(25, 25, 25),
                font=font_b,
            )
        dl.rectangle(
            (140, 520, 740, 960), fill=(210, 225, 245), outline=(60, 90, 140), width=4
        )
        dl.ellipse(
            (240, 600, 620, 880), fill=(230, 140, 70), outline=(120, 60, 20), width=3
        )
        dl.text((140, 980), "Abb. 1: Schemazeichnung.", fill=(40, 40, 40), font=font_b)
        for i in range(11):
            dl.text(
                (790, 520 + i * 44),
                f"PARA2_LINE{i + 1}: Fortsetzung neben dem Bild.",
                fill=(25, 25, 25),
                font=font_b,
            )
        for i in range(6):
            dl.text(
                (140, 1080 + i * 44),
                f"PARA3_LINE{i + 1}: Abschliessender Fliesstext ueber die gesamte Breite bis zum rechten Seitenrand.",
                fill=(25, 25, 25),
                font=font_b,
            )
        lwrap = doclayout.detect_layout(
            cv2.cvtColor(np.asarray(im_l), cv2.COLOR_RGB2BGR)
        )
        self.assertIsNotNone(lwrap)
        lwrap_txt = [b for b in lwrap if b.label == "text"]
        lwrap_fig = [i for i, b in enumerate(lwrap) if b.label == "figure_title"]
        if lwrap_fig and len(lwrap_txt) >= 3:
            self.assertLess(lwrap.index(lwrap_txt[1]), lwrap_fig[0])

        # 2x2 exercise cards + bottom Merke box: Merke stays last cleanly
        im_g = Image.new("RGB", (1650, 2330), (248, 248, 248))
        dg = ImageDraw.Draw(im_g)
        for r_idx, (x0, y0, x1, y1, heading) in enumerate(
            [
                (120, 240, 790, 820, "Aufgabe 1"),
                (860, 240, 1530, 820, "Aufgabe 2"),
                (120, 880, 790, 1460, "Aufgabe 3"),
                (860, 880, 1530, 1460, "Aufgabe 4"),
            ]
        ):
            dg.rectangle(
                (x0, y0, x1, y1), fill=(242, 245, 250), outline=(120, 140, 180), width=3
            )
            dg.text((x0 + 24, y0 + 24), heading, fill=(20, 40, 90), font=font_b)
            for rr in range(7):
                dg.text(
                    (x0 + 24, y0 + 90 + rr * 52),
                    f"CARD{r_idx + 1}_LINE{rr + 1}.",
                    fill=(25, 25, 25),
                    font=font_b,
                )
        dg.rectangle(
            (120, 1540, 1530, 1950),
            fill=(252, 244, 215),
            outline=(210, 160, 50),
            width=4,
        )
        for rr in range(4):
            dg.text(
                (150, 1640 + rr * 54),
                f"MERKE_LINE{rr + 1}: Regel.",
                fill=(30, 30, 30),
                font=font_b,
            )
        grid_blocks = doclayout.detect_layout(
            cv2.cvtColor(np.asarray(im_g), cv2.COLOR_RGB2BGR)
        )
        self.assertIsNotNone(grid_blocks)
        self.assertGreater(grid_blocks[-1].bbox[1], 1500)

    def test_detect_rotation_rejects_false_osd_180_and_handles_all_angles(self):
        # Synthesize a crisp horizontal upright multi-line German text page on warm desk
        page = np.full((1200, 1600, 3), (125, 145, 175), np.uint8)
        cv2.rectangle(page, (120, 40), (1480, 1160), (242, 242, 240), -1)
        im = Image.fromarray(cv2.cvtColor(page, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(im)
        font = ImageFont.load_default(size=28)
        lines = [
            "Geschichte und Gegenwart in Deutschland seit 1945",
            "Die Potsdamer Konferenz und die Teilung Europas",
            "Wirtschaft, Gesellschaft und Alltag in Ost und West",
            "Quellenanalyse zur Nachkriegszeit und Verfassung",
        ]
        for idx, text_line in enumerate(lines):
            draw.text((170, 140 + idx * 80), text_line, fill=(20, 20, 20), font=font)
            draw.text((840, 140 + idx * 80), text_line, fill=(20, 20, 20), font=font)
        bgr = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)

        if (settings.RAPIDOCR_DIR / "PP-OCRv6_det_small.onnx").is_file():
            for applied in (0, 90, 180, 270):
                rotated = apply_rotation(bgr, applied)
                expected = (360 - applied) % 360
                dec = detect_rotation(rotated, detailed=True, language="deu")
                self.assertEqual(dec["angle"], expected)
                self.assertEqual(dec["status"], "checked")

        # Also ensure Tesseract OSD fallback refuses false 180 when 0° reads better
        fake_osd = SimpleNamespace(
            stdout="Rotate: 180\nOrientation confidence: 8.5\n", stderr=""
        )
        with (
            patch(
                "textbook_scanner.pipeline.orientation._rapid_detect_rotation",
                return_value=None,
            ),
            patch(
                "textbook_scanner.settings.find_tesseract",
                return_value=Path("tesseract.exe"),
            ),
            patch(
                "textbook_scanner.settings.tesseract_languages",
                return_value={"deu", "eng"},
            ),
            patch("subprocess.run", return_value=fake_osd),
            patch(
                "textbook_scanner.pipeline.orientation._score_rotation",
                side_effect=lambda _im, angle, _td, _lang: (
                    1800.0 if angle == 0 else 250.0
                ),
            ),
        ):
            dec_fb = detect_rotation(bgr, detailed=True, language="deu")
            self.assertEqual(dec_fb["angle"], 0)
            self.assertEqual(dec_fb["status"], "checked")

    def test_split_spreads_keeps_centered_single_cover_unsplit_and_numbers_sequentially(
        self,
    ):
        # Warm textured desk (1200x800) with centered portrait cover (w=520, h=740) -> 1 page
        cover_scene = np.full((800, 1200, 3), (102, 130, 168), np.uint8)
        rng = np.random.default_rng(7)
        cover_scene = np.clip(
            cover_scene.astype(np.int16) + rng.integers(-6, 7, cover_scene.shape),
            0,
            255,
        ).astype(np.uint8)
        cv2.rectangle(cover_scene, (340, 30), (860, 770), (235, 232, 228), -1)
        cv2.rectangle(cover_scene, (365, 180), (835, 650), (60, 115, 70), -1)

        # Open spread on same warm desk -> 2 rectified pages
        spread_scene = np.full((800, 1200, 3), (102, 130, 168), np.uint8)
        spread_scene = np.clip(
            spread_scene.astype(np.int16) + rng.integers(-6, 7, spread_scene.shape),
            0,
            255,
        ).astype(np.uint8)
        cv2.rectangle(spread_scene, (45, 25), (1155, 770), (242, 240, 236), -1)
        # Draw an inward dark edge cutout on bottom-left margin (must still fit spread quad cleanly)
        cv2.rectangle(spread_scene, (45, 520), (130, 720), (35, 35, 35), -1)
        # Gutter shading
        cv2.rectangle(spread_scene, (596, 25), (604, 770), (185, 185, 182), -1)
        quads = spread_page_quads(spread_scene)
        self.assertIsNotNone(quads)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            Image.fromarray(cv2.cvtColor(cover_scene, cv2.COLOR_BGR2RGB)).save(
                cam / "01_cover.png"
            )
            Image.fromarray(cv2.cvtColor(spread_scene, cv2.COLOR_BGR2RGB)).save(
                cam / "02_spread.png"
            )
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                db.init_db()
                pid = db.create_project("Cover+Spread", "", str(cam), page_size="auto")
                db.update_project(pid, split_spreads=1, auto_rotate=0, smart_crop=1)
                ctx = SimpleNamespace(log=lambda *_: None, progress=lambda *_: None)
                import_images(pid, ctx)
                pages = db.list_pages(pid)
                self.assertEqual([p["page_no"] for p in pages], [1, 2, 3])
                self.assertEqual(
                    [p["side"] for p in pages], ["single", "left", "right"]
                )
                self.assertIn("single_page", pages[0]["flags"])
                self.assertIn("page_rectified", pages[0]["flags"])
                self.assertIn("split_spread", pages[1]["flags"])
                self.assertIn("page_rectified", pages[2]["flags"])

    def test_titled_pdf_naming_settings_auto_export_save_and_delete(self):
        from textbook_scanner.desktop_bridge import DesktopAPI

        self.assertEqual(
            db.pdf_filename_for("Geschichte: Band 9/10"), "Geschichte Band 9 10.pdf"
        )
        self.assertEqual(db.pdf_filename_for("CON"), "book.pdf")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            (cam / "01.jpg").write_bytes(b"cam-jpg")
            export_dir = root / "Finished Books"
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                settings.ensure_dirs()
                db.init_db()
                pid = db.create_project("Geschichte 9-10", "Cornelsen", str(cam))
                proj = db.get_project(pid)
                out_dir = Path(proj["root_dir"]) / "out"
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "book.pdf").write_bytes(b"%PDF-1.4\n%test\n")
                client = TestClient(app)

                from urllib.parse import unquote

                # Output serves with book title filename (inline and attachment)
                resp = client.get(f"/projects/{pid}/output/book.pdf")
                self.assertEqual(resp.status_code, 200)
                cd_inline = unquote(resp.headers.get("content-disposition", ""))
                self.assertTrue(cd_inline.startswith("inline;"))
                self.assertIn("Geschichte 9-10.pdf", cd_inline)
                resp_dl = client.get(
                    f"/projects/{pid}/output/Geschichte 9-10.pdf?download=1"
                )
                self.assertEqual(resp_dl.status_code, 200)
                cd_dl = unquote(resp_dl.headers.get("content-disposition", ""))
                self.assertTrue(cd_dl.startswith("attachment;"))
                self.assertIn("Geschichte 9-10.pdf", cd_dl)

                # Settings rejects relative path and stores absolute output dir
                bad = client.post(
                    "/settings",
                    data={"default_output_dir": "relative/folder"},
                    follow_redirects=False,
                )
                self.assertEqual(bad.status_code, 303)
                self.assertIn("level=error", bad.headers["location"])

                good = client.post(
                    "/settings",
                    data={"default_output_dir": str(export_dir)},
                    follow_redirects=False,
                )
                self.assertEqual(good.status_code, 303)
                self.assertEqual(
                    Path(db.get_setting("default_output_dir")).resolve(),
                    export_dir.resolve(),
                )

                # OCR completion helper auto-exports <Title>.pdf into configured directory
                logs = []
                ctx = SimpleNamespace(
                    log=logs.append, progress=lambda *_: None, cancelled=lambda: False
                )
                exported = ocr_pipeline._export_finished_pdf(
                    db.get_project(pid), out_dir / "book.pdf", ctx
                )
                self.assertEqual(exported, export_dir.resolve() / "Geschichte 9-10.pdf")
                self.assertTrue((export_dir / "Geschichte 9-10.pdf").is_file())

                # Project page shows titled PDF & auto-export copy notice
                detail = client.get(f"/projects/{pid}")
                self.assertIn("Geschichte 9-10.pdf", detail.text)
                self.assertIn("Auto-export copy", detail.text)

                # Native DesktopAPI.save_pdf & open_folder honor configured output folder
                manual_dest = root / "Manual Save" / "Custom Name.pdf"
                fake_window = SimpleNamespace(
                    get_current_url=lambda: "http://127.0.0.1:8000/",
                    create_file_dialog=lambda *_a, **_kw: [str(manual_dest)],
                )
                api = DesktopAPI("http://127.0.0.1:8000", fake_window)
                self.assertEqual(Path(api.save_pdf(pid)), manual_dest)
                self.assertEqual(manual_dest.read_bytes(), b"%PDF-1.4\n%test\n")

                # Re-exporting the identical PDF does not duplicate or overwrite
                again_logs = []
                again_ctx = SimpleNamespace(
                    log=again_logs.append,
                    progress=lambda *_: None,
                    cancelled=lambda: False,
                )
                same = ocr_pipeline._export_finished_pdf(
                    db.get_project(pid), out_dir / "book.pdf", again_ctx
                )
                self.assertEqual(same, export_dir.resolve() / "Geschichte 9-10.pdf")
                self.assertTrue(
                    any("already up to date" in line for line in again_logs)
                )

                # A changed PDF never overwrites the existing export: numbered copy
                (out_dir / "book.pdf").write_bytes(b"%PDF-1.4\n%test revision 2\n")
                version_logs = []
                version_ctx = SimpleNamespace(
                    log=version_logs.append,
                    progress=lambda *_: None,
                    cancelled=lambda: False,
                )
                versioned = ocr_pipeline._export_finished_pdf(
                    db.get_project(pid), out_dir / "book.pdf", version_ctx
                )
                self.assertEqual(
                    versioned, export_dir.resolve() / "Geschichte 9-10 (2).pdf"
                )
                self.assertEqual(
                    (export_dir / "Geschichte 9-10.pdf").read_bytes(),
                    b"%PDF-1.4\n%test\n",
                )
                self.assertEqual(
                    (export_dir / "Geschichte 9-10 (2).pdf").read_bytes(),
                    b"%PDF-1.4\n%test revision 2\n",
                )
                self.assertTrue(
                    any("Kept existing export" in line for line in version_logs)
                )
                # Re-exporting that same revision reuses (2) instead of making (3)
                reused = ocr_pipeline._export_finished_pdf(
                    db.get_project(pid), out_dir / "book.pdf", again_ctx
                )
                self.assertEqual(
                    reused, export_dir.resolve() / "Geschichte 9-10 (2).pdf"
                )
                self.assertFalse((export_dir / "Geschichte 9-10 (3).pdf").exists())
                detail = client.get(f"/projects/{pid}")
                self.assertIn("Geschichte 9-10 (2).pdf", detail.text)

                # Active job blocks deletion; idle project deletes workspace while keeping camera originals
                jid = db.create_job(pid, "process", "")
                db.update_job(jid, status="running")
                busy_del = client.post(
                    f"/projects/{pid}/delete", follow_redirects=False
                )
                self.assertEqual(busy_del.status_code, 303)
                self.assertIsNotNone(db.get_project(pid))
                db.update_job(jid, status="done")

                proj_root = Path(proj["root_dir"])
                self.assertTrue(proj_root.is_dir())
                deleted = client.post(f"/projects/{pid}/delete", follow_redirects=False)
                self.assertEqual(deleted.status_code, 303)
                self.assertIsNone(db.get_project(pid))
                self.assertFalse(proj_root.exists())
                # Original camera photos must still exist
                self.assertTrue((cam / "01.jpg").is_file())

    def test_supersampled_dewarp_order_and_restore_text_crispness(self):
        from textbook_scanner.pipeline.preprocess import (
            preprocess_project,
            restore_text_crispness,
        )
        from textbook_scanner.pipeline.smart_dewarp import SmartDewarpResult

        # Restore clarity sharpens text edges while preserving smooth low-variance regions
        canvas = np.full((1200, 1000, 3), 238, np.uint8)
        rng = np.random.default_rng(3)
        canvas[50:300, 50:450] = np.clip(
            canvas[50:300, 50:450].astype(np.int16)
            + rng.integers(-1, 2, (250, 400, 3)),
            0,
            255,
        ).astype(np.uint8)
        cv2.putText(
            canvas,
            "Scharfe Typografie",
            (120, 620),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.8,
            (25, 25, 25),
            3,
            cv2.LINE_AA,
        )
        canvas = cv2.GaussianBlur(canvas, (0, 0), sigmaX=0.9, sigmaY=0.9)
        sharpened = restore_text_crispness(canvas, amount=0.22, sigma=0.55)
        self.assertGreater(
            float(cv2.Laplacian(sharpened[520:700, 80:900], cv2.CV_64F).var()),
            float(cv2.Laplacian(canvas[520:700, 80:900], cv2.CV_64F).var()),
        )
        # Smooth low-amplitude grain must stay unamplified
        self.assertAlmostEqual(
            float(sharpened[60:290, 60:440].std()),
            float(canvas[60:290, 60:440].std()),
            delta=0.2,
        )

        # Smart dewarp receives full source resolution BEFORE fit_to_page downsamples to 300 DPI
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                settings.ensure_dirs()
                db.init_db()
                pid = db.create_project(
                    "Supersample Test", "", str(cam), page_size="a4"
                )
                db.update_project(
                    pid,
                    dpi=300,
                    auto_rotate=0,
                    smart_crop=1,
                    smart_dewarp=1,
                    level_lighting=0,
                )
                scene = np.full((4600, 3400, 3), (120, 140, 160), np.uint8)
                cv2.rectangle(scene, (200, 200), (3200, 4400), (242, 242, 240), -1)
                Image.fromarray(cv2.cvtColor(scene, cv2.COLOR_BGR2RGB)).save(
                    cam / "01.jpg"
                )

                seen_shapes = []

                def fake_dewarp(img, *_args, **_kw):
                    seen_shapes.append(img.shape[:2])
                    return SmartDewarpResult(img.copy(), "accepted", "test_ok", {})

                ctx = SimpleNamespace(
                    log=lambda *_: None,
                    progress=lambda *_: None,
                    check_cancelled=lambda: None,
                    cache=False,
                )
                import_images(pid, ctx)
                imported = db.list_pages(pid)[0]
                with patch(
                    "textbook_scanner.pipeline.preprocess.smart_dewarp_page",
                    side_effect=fake_dewarp,
                ):
                    preprocess_project(pid, ctx)

                self.assertEqual(seen_shapes, [(imported["height"], imported["width"])])
                self.assertGreater(seen_shapes[0][0], 3508)
                updated = db.list_pages(pid)[0]
                self.assertEqual((updated["width"], updated["height"]), (2480, 3508))
                self.assertIn("clarity_restored", updated["flags"])
                before = Path(updated["work_path"]).with_name(
                    Path(updated["work_path"]).stem + "_before_dewarp.jpg"
                )
                self.assertTrue(before.is_file())
                with Image.open(before) as bim:
                    self.assertEqual(bim.size, (2480, 3508))

    def test_book_wide_orientation_consensus_prevents_stray_flip_on_review_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            for idx in range(3):
                Image.new("RGB", (600, 800), (240, 240, 240)).save(
                    cam / f"{idx:02d}.jpg"
                )
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                settings.ensure_dirs()
                db.init_db()
                pid = db.create_project("Consensus Book", "", str(cam))
                db.update_project(pid, auto_rotate=1, smart_crop=0)
                calls = 0

                def mock_orient(_bgr, **_kw):
                    nonlocal calls
                    calls += 1
                    # Third photo mimics an illustration spread whose noisy text votes 90 review
                    if calls == 3:
                        return {"angle": 90, "status": "review"}
                    return {"angle": 0, "status": "checked"}

                logs = []
                ctx = SimpleNamespace(
                    log=logs.append,
                    progress=lambda *_: None,
                    check_cancelled=lambda: None,
                )
                with (
                    patch(
                        "textbook_scanner.pipeline.import_images._orientation_executor",
                        side_effect=lambda max_workers: ThreadPoolExecutor(
                            max_workers=max_workers
                        ),
                    ),
                    patch(
                        "textbook_scanner.pipeline.import_images.detect_rotation",
                        side_effect=mock_orient,
                    ),
                ):
                    import_images(pid, ctx)

                pages = db.list_pages(pid)
                self.assertEqual(len(pages), 3)
                # Ambiguous page must keep consensus 0 deg and portrait orientation instead of being rotated 90 deg
                self.assertEqual((pages[2]["width"], pages[2]["height"]), (600, 800))
                self.assertNotIn("orientation_review", pages[2]["flags"])
                self.assertTrue(any("consensus" in msg for msg in logs))

    def test_polished_ui_routes_settings_and_no_low_quality_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            Image.new("RGB", (600, 800), "white").save(cam / "01.jpg")
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                settings.ensure_dirs()
                db.init_db()
                pid = db.create_project("Polish Check", "", str(cam))
                client = TestClient(app)

                # Before first import/process: Step 2 & reprocess tools are hidden
                fresh_html = client.get(f"/projects/{pid}").text
                self.assertIn('id="step-process" class="card hidden"', fresh_html)
                self.assertNotIn("Reprocess all pages from scratch", fresh_html)

                ctx = SimpleNamespace(
                    log=lambda *_: None,
                    progress=lambda *_: None,
                    check_cancelled=lambda: None,
                )
                import_images(pid, ctx)

                # UI polish checks after pages exist
                home_html = client.get("/").text
                self.assertIn("Model integrity", home_html)
                self.assertIn(f"/projects/{pid}/page/1/thumb", home_html)
                self.assertNotIn("D:\\Fotos\\Weimarer-Republik", home_html)
                settings_html = client.get("/settings").text
                self.assertIn("System health &amp; models", settings_html)
                self.assertNotIn("Compact file", settings_html)
                detail_html = client.get(f"/projects/{pid}").text
                self.assertIn('id="step-process" class="card">', detail_html)
                self.assertIn("Reprocess all pages from scratch", detail_html)
                self.assertIn("Polish Check.pdf", detail_html)
                self.assertNotIn("builds searchable book.pdf", detail_html)

    def test_custom_home_falls_back_to_source_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            custom_data = Path(tmp) / "data"
            custom_data.mkdir()
            with patch.object(settings, "DATA_DIR", custom_data):
                resolved = settings._default_model_root()
                if (settings._SOURCE_DATA_DIR / "uvdoc" / "UVDoc_grid.onnx").is_file():
                    self.assertEqual(resolved, settings._SOURCE_DATA_DIR)
                else:
                    self.assertEqual(resolved, custom_data)

    def test_inter_font_favicon_and_app_icon_assets(self):
        import desktop

        repo_root = Path(__file__).resolve().parents[1]
        font = repo_root / "src/textbook_scanner/static/fonts/InterVariable.woff2"
        self.assertTrue(font.is_file())
        self.assertEqual(font.read_bytes()[:4], b"wOF2")
        favicon = repo_root / "src/textbook_scanner/static/favicon.svg"
        self.assertTrue(favicon.is_file())
        self.assertIn("scan-beam", favicon.read_text(encoding="utf-8"))
        self.assertIn("url(#beam)", favicon.read_text(encoding="utf-8"))
        self.assertNotIn("M2 5.5", favicon.read_text(encoding="utf-8"))
        ico = repo_root / "assets/TextbookScanner.ico"
        self.assertTrue(ico.is_file())
        with Image.open(ico) as icon_img:
            sizes = icon_img.info.get("sizes", set())
            self.assertIn((256, 256), sizes)
            self.assertIn((16, 16), sizes)
        self.assertIsNotNone(desktop._app_icon_path())
        css = (repo_root / "src/textbook_scanner/static/style.css").read_text(
            encoding="utf-8"
        )
        self.assertIn("/static/fonts/InterVariable.woff2", css)
        base_html = (repo_root / "src/textbook_scanner/templates/base.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("/static/favicon.svg", base_html)
        self.assertIn("scan-beam", base_html)
        self.assertNotIn("M2 5.5", base_html)
        self.assertIn("scan-beam", desktop._SPLASH_HTML)
        self.assertNotIn("M2 5.5", desktop._SPLASH_HTML)

    def test_fast_orientation_sampling_and_outlier_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            for idx in range(14):
                Image.new("RGB", (600, 800), (240, 240, 240)).save(
                    cam / f"{idx:02d}.jpg"
                )
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                settings.ensure_dirs()
                db.init_db()
                pid = db.create_project("Big Book", "", str(cam))
                db.update_project(pid, auto_rotate=1, smart_crop=0)
                full_calls = []
                quick_calls = []

                def fake_full(_bgr, **_kw):
                    full_calls.append(1)
                    return {"angle": 0, "status": "checked"}

                def fake_quick(_bgr, expected, **_kw):
                    quick_calls.append(expected)
                    # Simulate one genuinely rotated photo among normal spreads
                    if len(quick_calls) == 2:
                        return {"angle": 180, "status": "checked"}
                    return {"angle": expected, "status": "checked"}

                logs = []
                ctx = SimpleNamespace(
                    log=logs.append,
                    progress=lambda *_: None,
                    check_cancelled=lambda: None,
                )
                with (
                    patch(
                        "textbook_scanner.pipeline.import_images._orientation_executor",
                        side_effect=lambda max_workers: ThreadPoolExecutor(
                            max_workers=max_workers
                        ),
                    ),
                    patch(
                        "textbook_scanner.pipeline.import_images.detect_rotation",
                        side_effect=fake_full,
                    ),
                    patch(
                        "textbook_scanner.pipeline.import_images.quick_verify_rotation",
                        side_effect=fake_quick,
                    ),
                ):
                    import_images(pid, ctx)

                self.assertEqual(len(full_calls), 10)
                self.assertEqual(len(quick_calls), 4)
                self.assertTrue(any("fast single-pass verification" in m for m in logs))
                pages = db.list_pages(pid)
                self.assertTrue(any("rotated:180" in p["flags"] for p in pages))

    def test_glare_reduction_and_extended_settings_persistence(self):
        from textbook_scanner.pipeline.preprocess import reduce_glare

        # Synthesize a glossy page with dark text whose black level was washed up by overhead glare
        img = np.full((240, 320, 3), 245, dtype=np.uint8)
        cv2.putText(
            img, "TEXT", (40, 140), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (115, 115, 115), 5
        )
        out = reduce_glare(img)
        before_ink = float(np.percentile(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), 2))
        after_ink = float(np.percentile(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY), 2))
        self.assertLess(after_ink, before_ink - 12.0)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            Image.new("RGB", (600, 800), "white").save(cam / "01.jpg")
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                settings.ensure_dirs()
                db.init_db()
                pid = db.create_project("Glare Book", "", str(cam))
                client = TestClient(app)
                resp = client.post(
                    f"/projects/{pid}/settings?ajax=1",
                    data={
                        "title": "Glare Book",
                        "source_dir": str(cam),
                        "page_size": "auto",
                        "dpi": "300",
                        "ocr_engine": "auto",
                        "ocr_language": "deu",
                        "level_lighting": "on",
                        "lighting_strength": "95",
                        "glare_reduction": "on",
                        "export_markdown": "on",
                    },
                )
                self.assertEqual(resp.status_code, 200)
                proj = db.get_project(pid)
                self.assertEqual(proj["lighting_strength"], 95)
                self.assertEqual(proj["glare_reduction"], 1)
                self.assertEqual(proj["export_markdown"], 1)

    def test_pdf_bookmarks_and_structured_markdown_export(self):
        from ocrmypdf.hocrtransform import BoundingBox, OcrClass, OcrElement
        from pypdf import PdfReader
        from pypdf import PdfWriter
        from textbook_scanner.ocr_layout import _extract_table_rows
        from textbook_scanner.pipeline import ocr as ocr_mod
        from textbook_scanner.pipeline.build_pdf import build_pdf
        from textbook_scanner.pipeline.preprocess import preprocess_project

        # Verify table cell reconstruction from OCR word boxes
        table_tree = OcrElement(
            ocr_class=OcrClass.PAGE,
            bbox=BoundingBox(left=0, top=0, right=400, bottom=200),
            children=[
                OcrElement(
                    ocr_class=OcrClass.WORD,
                    bbox=BoundingBox(left=20, top=20, right=80, bottom=40),
                    text="Jahr",
                ),
                OcrElement(
                    ocr_class=OcrClass.WORD,
                    bbox=BoundingBox(left=220, top=20, right=320, bottom=40),
                    text="Ereignis",
                ),
                OcrElement(
                    ocr_class=OcrClass.WORD,
                    bbox=BoundingBox(left=20, top=60, right=80, bottom=80),
                    text="1949",
                ),
                OcrElement(
                    ocr_class=OcrClass.WORD,
                    bbox=BoundingBox(left=220, top=60, right=340, bottom=80),
                    text="Grundgesetz",
                ),
            ],
        )
        rows = _extract_table_rows(table_tree)
        self.assertEqual(rows, [["Jahr", "Ereignis"], ["1949", "Grundgesetz"]])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            export_dir = root / "exports"
            for idx in range(2):
                Image.new("RGB", (600, 800), "white").save(cam / f"{idx:02d}.jpg")
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                settings.ensure_dirs()
                db.init_db()
                db.set_setting("default_output_dir", str(export_dir))
                pid = db.create_project("Kapitel Buch", "", str(cam))
                db.update_project(
                    pid, export_markdown=1, smart_crop=0, auto_rotate=0, smart_dewarp=0
                )
                ctx = SimpleNamespace(
                    log=lambda *_: None,
                    progress=lambda *_: None,
                    check_cancelled=lambda: None,
                    cache=False,
                )
                import_images(pid, ctx)
                preprocess_project(pid, ctx)
                build_pdf(pid, ctx)

                def fake_ocr_document(source, output, sidecar, engine, languages, _ctx):
                    src_reader = PdfReader(source)
                    w = PdfWriter()
                    for p in src_reader.pages:
                        w.add_page(p)
                    with Path(output).open("wb") as fh:
                        w.write(fh)
                    Path(sidecar).write_text(
                        "Kapitel 1\nEinleitung\f1.1 Unterpunkt\nInhalt",
                        encoding="utf-8",
                    )
                    structured_dir = Path(output).parent / "structured"
                    structured_dir.mkdir(parents=True, exist_ok=True)
                    (structured_dir / "page_000000.json").write_text(
                        json.dumps(
                            [
                                {
                                    "label": "doc_title",
                                    "text": "Kapitel 1: Nachkriegszeit",
                                },
                                {"label": "text", "text": "Einleitungstext"},
                                {
                                    "label": "table",
                                    "text": "Jahr Ereignis",
                                    "table_rows": rows,
                                },
                            ]
                        ),
                        encoding="utf-8",
                    )
                    (structured_dir / "page_000001.json").write_text(
                        json.dumps(
                            [
                                {
                                    "label": "paragraph_title",
                                    "text": "1.1 Die Besatzungszonen",
                                },
                                {
                                    "label": "aside_text",
                                    "text": "Hinweis im Randkasten",
                                },
                            ]
                        ),
                        encoding="utf-8",
                    )

                with (
                    patch(
                        "textbook_scanner.pipeline.ocr.ocr_document",
                        side_effect=fake_ocr_document,
                    ),
                    patch("textbook_scanner.pipeline.ocr._read_ocr_pdf") as mock_read,
                ):

                    def read_with_text(pdf_path, count):
                        reader = PdfReader(pdf_path)
                        return reader, [
                            "Kapitel 1: Nachkriegszeit\nEinleitungstext",
                            "1.1 Die Besatzungszonen\nHinweis im Randkasten",
                        ]

                    mock_read.side_effect = read_with_text
                    ocr_mod.run_ocr(pid, ctx)

                proj = db.get_project(pid)
                out_pdf = Path(proj["output_pdf"])
                out_md = Path(proj["output_md"])
                self.assertTrue(out_pdf.is_file())
                self.assertTrue(out_md.is_file())
                md_text = out_md.read_text(encoding="utf-8")
                self.assertIn("### Kapitel 1: Nachkriegszeit", md_text)
                self.assertIn("| Jahr | Ereignis |", md_text)
                self.assertIn("#### 1.1 Die Besatzungszonen", md_text)
                self.assertIn("> Hinweis im Randkasten", md_text)
                self.assertTrue((export_dir / "Kapitel Buch.md").is_file())

                reader = PdfReader(out_pdf)
                self.assertGreaterEqual(len(reader.outline), 1)

                client = TestClient(app)
                html = client.get(f"/projects/{pid}").text
                self.assertIn("Kapitel Buch.md", html)
                md_resp = client.get(f"/projects/{pid}/output/Kapitel%20Buch.md")
                self.assertEqual(md_resp.status_code, 200)
                self.assertIn("| Jahr | Ereignis |", md_resp.text)

    def test_compare_ocr_side_by_side_viewer(self):
        from pypdf import PdfReader, PdfWriter
        from textbook_scanner.jobs import JobContext
        from textbook_scanner.pipeline.compare import compare_ocr

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            for idx in range(3):
                Image.new("RGB", (600, 800), "white").save(cam / f"{idx:02d}.jpg")
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                settings.ensure_dirs()
                db.init_db()
                pid = db.create_project("Compare UI Book", "", str(cam))
                db.update_project(pid, smart_crop=0, auto_rotate=0, smart_dewarp=0)
                jid = db.create_job(pid, "compare", str(root / "j1.log"))
                ctx = JobContext(jid, root / "j1.log", db.get_project(pid))
                import_images(pid, ctx)

                def fake_cmp_ocr(source, output, sidecar, engine, languages, _ctx):
                    src_reader = PdfReader(source)
                    writer = PdfWriter()
                    for p in src_reader.pages:
                        writer.add_page(p)
                    with Path(output).open("wb") as fh:
                        writer.write(fh)
                    Path(sidecar).write_text(f"{engine} text", encoding="utf-8")

                real_reader = PdfReader

                def fake_cmp_reader(path):
                    r = real_reader(path)
                    if Path(path).name == "sample.pdf":
                        eng = Path(path).parent.name
                        return SimpleNamespace(
                            pages=[
                                SimpleNamespace(
                                    extract_text=lambda: f"Sample output from {eng}"
                                )
                            ]
                        )
                    return r

                with (
                    patch(
                        "textbook_scanner.pipeline.compare.ocr_document",
                        side_effect=fake_cmp_ocr,
                    ),
                    patch(
                        "textbook_scanner.pipeline.compare.PdfReader",
                        side_effect=fake_cmp_reader,
                    ),
                ):
                    compare_ocr(pid, ctx, selected=[2])

                client = TestClient(app)
                html = client.get(f"/projects/{pid}").text
                self.assertIn("Neural OCR (PP-OCRv6)", html)
                self.assertIn("Classic Tesseract", html)
                self.assertIn('data-compare-tab="2"', html)
                self.assertIn("Sample output from rapidocr", html)
                self.assertIn("Sample output from tesseract", html)

    def test_review_fixes_atomic_delete_orientation_gate_collision_and_gpu_fallback(
        self,
    ):
        from textbook_scanner import gpu
        from textbook_scanner.pipeline import doclayout, ocr as ocr_mod, orientation

        # REV-02: quick_verify_rotation requires >= 30 chars & >= 0.85 conf before skipping full check
        with (
            patch(
                "textbook_scanner.pipeline.orientation._get_rapid_orient_engine",
                return_value=object(),
            ),
            patch(
                "textbook_scanner.pipeline.orientation._rapid_score",
                return_value=(4.0, 12, 0.90),
            ),
            patch(
                "textbook_scanner.pipeline.orientation.detect_rotation",
                return_value={"angle": 180, "status": "checked"},
            ) as mock_full,
        ):
            res = orientation.quick_verify_rotation(
                np.full((400, 300, 3), 240, dtype=np.uint8), 0
            )
            self.assertEqual(res["angle"], 180)
            mock_full.assert_called_once()

        # REV-04: doclayout.detect_layout returns None cleanly on ONNX inference failure
        class BrokenSess:
            def run(self, *_args, **_kw):
                raise RuntimeError("DML transient error")

        with (
            patch(
                "textbook_scanner.pipeline.doclayout.is_available", return_value=True
            ),
            patch(
                "textbook_scanner.pipeline.doclayout._session",
                return_value=BrokenSess(),
            ),
        ):
            self.assertIsNone(
                doclayout.detect_layout(np.full((400, 300, 3), 240, dtype=np.uint8))
            )

        # REV-04: create_inference_session records runtime CPU fallback in acceleration_summary
        calls = []

        def fake_session(path, sess_options=None, providers=None):
            calls.append(providers)
            if providers and providers[0] != "CPUExecutionProvider":
                raise RuntimeError("GPU init failed")
            return object()

        with (
            patch.object(gpu, "_RUNTIME_CPU_FALLBACK", None),
            patch.object(gpu, "_MODEL_CPU_FALLBACK", {}),
            patch("textbook_scanner.gpu.onnx_providers", wraps=gpu.onnx_providers),
            patch(
                "textbook_scanner.gpu.available_onnx_providers",
                return_value=("DmlExecutionProvider", "CPUExecutionProvider"),
            ),
            patch("onnxruntime.InferenceSession", side_effect=fake_session),
        ):
            gpu.available_onnx_providers.cache_clear()
            gpu.create_inference_session("dummy.onnx")
            summary = gpu.acceleration_summary()
            # Fallback is scoped per model; other models keep GPU acceleration.
            self.assertTrue(summary["gpu_active"])
            self.assertIn("CPU fallback for", str(summary["detail"]))
            self.assertIn("dummy.onnx", summary["cpu_fallbacks"])
        gpu.available_onnx_providers.cache_clear()

        # Bookmark header deduplication across 3+ distinct pages
        structured = [
            [
                {"label": "doc_title", "text": "Running Book Title"},
                {"label": "doc_title", "text": "Chapter One"},
            ],
            [
                {"label": "doc_title", "text": "Running Book Title"},
                {"label": "paragraph_title", "text": "Section 1.1"},
            ],
            [
                {"label": "doc_title", "text": "Running Book Title"},
                {"label": "paragraph_title", "text": "Section 1.2"},
            ],
        ]
        bms = ocr_mod._extract_pdf_bookmarks(structured)
        titles = [t for _, _, t in bms]
        self.assertNotIn("Running Book Title", titles)
        self.assertEqual(titles, ["Chapter One", "Section 1.1", "Section 1.2"])

        # REV-01 & REV-03: locked-rename aborts without deleting files, and colliding titles disambiguate export names
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cam = root / "cam"
            cam.mkdir()
            Image.new("RGB", (600, 800), "white").save(cam / "01.jpg")
            export_dir = root / "exports"
            with patch.multiple(
                settings,
                APP_ROOT=root,
                DATA_DIR=root / "data",
                PROJECTS_DIR=root / "projects",
                DB_PATH=root / "data/app.db",
                LOG_DIR=root / "data/logs",
            ):
                settings.ensure_dirs()
                db.init_db()
                db.set_setting("default_output_dir", str(export_dir))
                p1 = db.create_project("Same Book Title", "", str(cam))
                p2 = db.create_project("Same Book Title", "", str(cam))
                n1, col1 = db.export_filename_for(db.get_project(p1), ".pdf")
                n2, col2 = db.export_filename_for(db.get_project(p2), ".pdf")
                self.assertTrue(col1 and col2)
                self.assertNotEqual(n1, n2)
                self.assertTrue(n1.startswith("Same Book Title ("))

                # Simulate Windows file lock on rename during delete: original project files & DB row stay untouched
                ctx = SimpleNamespace(
                    log=lambda *_: None,
                    progress=lambda *_: None,
                    check_cancelled=lambda: None,
                )
                import_images(p1, ctx)
                sentinel = Path(db.get_project(p1)["root_dir"]) / "originals"
                self.assertTrue(sentinel.exists())
                client = TestClient(app)
                with patch.object(
                    Path, "rename", side_effect=PermissionError("locked PDF")
                ):
                    resp = client.post(f"/projects/{p1}/delete", follow_redirects=False)
                self.assertEqual(resp.status_code, 303)
                self.assertIsNotNone(db.get_project(p1))
                self.assertTrue(sentinel.exists())


if __name__ == "__main__":
    unittest.main()
