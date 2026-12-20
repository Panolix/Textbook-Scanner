"""Tests for general layout-aware multi-column OCR and table/single-column safety."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import cv2
import img2pdf
import numpy as np
import ocrmypdf
import pypdf
from PIL import Image, ImageDraw, ImageFont

from textbook_scanner import ocr_layout, settings


def _load_font(size: int) -> ImageFont.ImageFont:
    for candidate in (
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default(size=size)


class LayoutSegmentationTests(unittest.TestCase):
    def test_single_column_block_prose_stays_unsplit(self):
        img = Image.new("RGB", (1685, 2339), (245, 245, 245))
        draw = ImageDraw.Draw(img)
        title_font = _load_font(42)
        body_font = _load_font(26)
        draw.text(
            (160, 180),
            "Die Verfassung der Republik",
            fill=(25, 25, 25),
            font=title_font,
        )
        y = 280
        line = "Im Zentrum der politischen Ordnung stand das Zusammenspiel von Senat und Volk."
        for _ in range(3):
            for _ in range(10):
                draw.text((160, y), line, fill=(30, 30, 30), font=body_font)
                y += 40
            y += 36
        draw.text((1450, 2220), "24", fill=(30, 30, 30), font=body_font)
        bgr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
        blocks, _, _ = ocr_layout.detect_layout_regions(bgr)
        has_columns = any((x1 - x0) < bgr.shape[1] * 0.90 for x0, _, x1, _ in blocks)
        self.assertFalse(has_columns, f"Unexpected column split: {blocks}")

    def test_three_column_prose_with_gutter_numbers_splits_cleanly(self):
        img = Image.new("RGB", (1685, 2339), (244, 244, 242))
        draw = ImageDraw.Draw(img)
        texts = [
            "Die erste Spalte handelt von Rom und dem Gesetz.",
            "Die zweite Spalte berichtet vom Forum Romanum.",
            "Die dritte Spalte beschreibt die gesamte Stadt.",
        ]
        # Linux fonts (DejaVu) are wider than Arial; shrink if needed so the
        # three columns keep a clean gap instead of overlapping.
        font_size = 22
        font = _load_font(font_size)
        while font_size > 14:
            font = _load_font(font_size)
            widest = max(float(draw.textlength(text, font=font)) for text in texts)
            if widest <= 500.0:
                break
            font_size -= 1
        cols = list(zip((50, 600, 1150), texts))
        for row in range(24):
            y = 320 + row * 44
            for col_idx, (x, text) in enumerate(cols):
                draw.text((x, y), text, fill=(25, 25, 25), font=font)
                if row % 5 == 4 and col_idx > 0:
                    draw.text((x - 32, y + 2), str((col_idx * 25) + row), fill=(50, 50, 50), font=_load_font(16))
        bgr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
        blocks, words, med_h = ocr_layout.detect_layout_regions(bgr)
        narrow = [b for b in blocks if (b[2] - b[0]) < bgr.shape[1] * 0.45]
        self.assertEqual(len(narrow), 3, f"Expected 3 columns, got {blocks}")
        # Verify strict left-to-right column order
        self.assertLess(narrow[0][2], narrow[1][2])
        self.assertLess(narrow[1][2], narrow[2][2])
        # Seam crop of Column 1 must zero out words belonging to Column 2
        crop_col1, _, _ = ocr_layout._crop_region_image(bgr, narrow[0], words, med_h)
        self.assertLess(crop_col1.shape[1], 700)

    def test_pastel_callout_box_is_not_treated_as_opaque_artwork(self):
        img = Image.new("RGB", (1685, 2339), (248, 248, 248))
        draw = ImageDraw.Draw(img)
        font = _load_font(24)
        # Draw a flat pastel blue callout box across the left side
        draw.rectangle((80, 300, 820, 1200), fill=(212, 232, 248))
        for row in range(14):
            y = 340 + row * 48
            draw.text(
                (110, y),
                "Infobox: Hier stehen wichtige Begriffe zum Thema.",
                fill=(20, 25, 30),
                font=font,
            )
            draw.text(
                (900, y),
                "Der Haupttext auf der rechten Seite laeuft hier weiter.",
                fill=(20, 25, 30),
                font=font,
            )
        bgr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
        _, art_boxes, _, _ = ocr_layout._analyze_page_elements(bgr)
        # Ensure the pastel box itself did not become an artwork box covering all text
        covering_art = [
            a for a in art_boxes if (a[2] - a[0]) > 500 and (a[3] - a[1]) > 500
        ]
        self.assertEqual(covering_art, [], f"Pastel box misread as artwork: {art_boxes}")
        blocks, _, _ = ocr_layout.detect_layout_regions(bgr)
        cols = [b for b in blocks if (b[2] - b[0]) < bgr.shape[1] * 0.65]
        self.assertEqual(len(cols), 2, f"Expected sidebar + main split, got {blocks}")

    def test_borderless_short_cell_table_keeps_row_order(self):
        img = Image.new("RGB", (1685, 2339), (246, 246, 246))
        draw = ImageDraw.Draw(img)
        font = _load_font(24)
        pairs = [
            ("senatus", "Senat"),
            ("plebs", "Volk"),
            ("consul", "Konsul"),
            ("lex", "Gesetz"),
            ("pax", "Frieden"),
            ("rex", "Koenig"),
            ("urbs", "Stadt"),
            ("bellum", "Krieg"),
        ]
        for idx, (left, right) in enumerate(pairs):
            y = 400 + idx * 52
            draw.text((220, y), left, fill=(25, 25, 25), font=font)
            draw.text((920, y), right, fill=(25, 25, 25), font=font)
        bgr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
        blocks, _, _ = ocr_layout.detect_layout_regions(bgr)
        has_columns = any((x1 - x0) < bgr.shape[1] * 0.90 for x0, _, x1, _ in blocks)
        self.assertFalse(has_columns, f"Table should not split vertically: {blocks}")

    def test_plugin_selects_matching_layout_wrapper_for_engine(self):
        tess = ocr_layout.get_ocr_engine(SimpleNamespace(ocr_engine="tesseract"))
        self.assertIsInstance(tess, ocr_layout.LayoutTesseractEngine)
        self.assertTrue(tess.supports_generate_ocr())
        rapid = ocr_layout.get_ocr_engine(SimpleNamespace(ocr_engine="rapidocr"))
        self.assertEqual(type(rapid).__name__, "LayoutRapidOcrEngine")
        self.assertTrue(rapid.supports_generate_ocr())

    def test_region_and_single_rapidocr_paths_share_locked_engine(self):
        from contextlib import nullcontext
        from unittest.mock import patch

        from ocrmypdf.builtin_plugins import rapidocr_ocr
        from ocrmypdf.rapidocr import engine as rapid_engine

        # Ensure the plugin's RapidOCR patches are installed in this process.
        ocr_layout.get_ocr_engine(SimpleNamespace(ocr_engine="rapidocr"))
        self.assertIs(rapid_engine._get_engine, rapidocr_ocr._get_engine)
        created: list[object] = []
        locks = 0

        def fake_lock():
            nonlocal locks
            locks += 1
            return nullcontext()

        def fake_create(config):
            created.append(config)
            return SimpleNamespace(config=config)

        config = ("region-shared-engine-test", "unique")
        try:
            with (
                patch.object(ocr_layout.gpu, "is_gpu_onnx_active", return_value=True),
                patch.object(ocr_layout.gpu, "coreml_compile_lock", side_effect=fake_lock),
                patch.object(rapidocr_ocr, "_create_engine", side_effect=fake_create),
            ):
                single = rapidocr_ocr._get_engine(config)
                region = rapid_engine._get_engine(config)
            self.assertIs(single, region)
            self.assertEqual(created, [config])
            self.assertEqual(locks, 1)
        finally:
            ocr_layout._GPU_RAPID_ENGINES.pop(config, None)

    def test_png_metadata_dpi_matches_png_roundtrip(self):
        import io

        for dpi in (72.0, 200.0, 300.0, 300.4, 400.5):
            image = Image.new("RGB", (8, 8), "white")
            buffer = io.BytesIO()
            image.save(buffer, "PNG", dpi=(dpi, dpi))
            buffer.seek(0)
            with Image.open(buffer) as reopened:
                expected = reopened.info["dpi"][0]
            self.assertEqual(ocr_layout._png_metadata_dpi(dpi), expected)

    def test_in_memory_region_ocr_skips_temp_png_roundtrip(self):
        from unittest.mock import patch

        from ocrmypdf.hocrtransform import BoundingBox, OcrClass, OcrElement

        bgr = np.full((300, 200, 3), 250, np.uint8)
        blocks = [(10, 10, 90, 100), (100, 20, 180, 120)]
        seen = []

        def fake_region(pil_image, options, page_number, dpi):
            seen.append((pil_image.mode, pil_image.size, dpi))
            tree = OcrElement(
                ocr_class=OcrClass.PAGE,
                bbox=BoundingBox(left=0.0, top=0.0, right=100.0, bottom=120.0),
                dpi=dpi,
                page_number=page_number,
                children=[],
            )
            return tree, "REGION"

        def forbidden_single(*args, **kwargs):
            raise AssertionError("run_single must not be called when run_region is set")

        with (
            patch.object(ocr_layout, "_read_page_image", return_value=(bgr, 300.0)),
            patch.object(
                ocr_layout,
                "_detect_layout_plan",
                return_value=(None, blocks, [], 12.0),
            ),
            patch.object(
                ocr_layout,
                "_crop_region_image",
                return_value=(np.full((120, 100, 3), 250, np.uint8), 5.0, 6.0),
            ),
        ):
            root, text = ocr_layout._generate_layout_ocr(
                Path("unused.png"),
                SimpleNamespace(languages=["deu"]),
                0,
                forbidden_single,
                run_region=fake_region,
            )
        self.assertEqual(text, "REGION\n\nREGION")
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], ("RGB", (100, 120), 300.0))
        self.assertEqual(root.bbox.right, 200.0)
        self.assertEqual(root.bbox.bottom, 300.0)

    @unittest.skipUnless(
        settings.find_tesseract() is not None, "Tesseract not installed"
    )
    def test_end_to_end_pdf_reads_column_one_before_column_two(self):
        img = Image.new("RGB", (1685, 2339), (248, 248, 248))
        draw = ImageDraw.Draw(img)
        font = _load_font(26)
        col1 = [
            "ALPHA_START Erster Satz in der linken Spalte.",
            "Zweite Zeile bleibt weiterhin ganz links stehen.",
            "Dritte Zeile fuehrt den Text sauber weiter.",
            "Vierte Zeile gehoert noch zur ersten Spalte.",
            "ALPHA_END Schluss der linken Spalte unten.",
        ]
        col2 = [
            "BETA_START Erster Satz in der rechten Spalte.",
            "Rechts beginnt der naechste eigenstaendige Block.",
            "Alle Woerter rechts muessen spaeter folgen.",
            "Auch die vierte Zeile bleibt sauber rechts.",
            "BETA_END Schluss der rechten Spalte unten.",
        ]
        for idx in range(len(col1)):
            y = 420 + idx * 48
            draw.text((110, y), col1[idx], fill=(20, 20, 20), font=font)
            draw.text((920, y), col2[idx], fill=(20, 20, 20), font=font)

        env = settings.tesseract_env()
        previous = {k: os.environ.get(k) for k in ("PATH", "TESSDATA_PREFIX")}
        try:
            for k, v in env.items():
                if k in previous:
                    os.environ[k] = v
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                jpg = td_path / "two_col.jpg"
                raw_pdf = td_path / "raw.pdf"
                out_pdf = td_path / "out.pdf"
                sidecar = td_path / "out.txt"
                img.save(jpg, dpi=(200, 200), quality=95)
                raw_pdf.write_bytes(img2pdf.convert(str(jpg)))
                lang = "deu" if "deu" in settings.tesseract_languages() else "eng"
                code = ocrmypdf.ocr(
                    str(raw_pdf),
                    str(out_pdf),
                    language=[lang],
                    output_type="pdf",
                    optimize=1,
                    jobs=1,
                    use_threads=True,
                    sidecar=str(sidecar),
                    progress_bar=False,
                    plugins=["textbook_scanner.ocr_layout"],
                )
                self.assertEqual(int(code), 0)
                reader = pypdf.PdfReader(out_pdf)
                stream_chunks: list[str] = []
                reader.pages[0].extract_text(
                    visitor_text=lambda text, cm, tm, fd, fs: (
                        stream_chunks.append(text.strip())
                        if text and text.strip()
                        else None
                    )
                )
                joined = "\n".join(stream_chunks)
                self.assertIn("ALPHA_START", joined)
                self.assertIn("ALPHA_END", joined)
                self.assertIn("BETA_START", joined)
                self.assertIn("BETA_END", joined)
                self.assertLess(joined.index("ALPHA_END"), joined.index("BETA_START"))
        finally:
            for k, v in previous.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
