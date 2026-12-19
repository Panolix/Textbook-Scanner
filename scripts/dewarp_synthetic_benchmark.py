"""Synthetic ground-truth benchmark for guarded line-based dewarping.

Generates German/English multi-layout document pages with known smooth curl
fields, runs ``smart_dewarp_page`` and checks all-line / per-column geometry
against the known flat references. Use ``--ocr`` to also compare RapidOCR
token retention and confidence on the bundled offline models.

Exit status is non-zero when an accepted page worsens geometry, a flat page is
warped, or too few curled pages are accepted. Outputs are written only to the
chosen ``--out`` directory (or a temporary directory).
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from textbook_scanner.pipeline import smart_dewarp as sd  # noqa: E402
from textbook_scanner.pipeline.smart_dewarp import Readability  # noqa: E402

PAPER = (247, 246, 242)
INK = (28, 28, 30)
MUTED = (70, 70, 75)
EN_SENTENCES = [
    "The history of trade routes shows how cities grew along rivers and coasts.",
    "Merchants compared prices, weights and local rules before they signed a contract.",
    "A source is only useful when we ask who wrote it and why it was written.",
    "Democratic institutions depend on written rules, public debate and shared trust.",
    "Maps combine measurements with decisions about what is worth showing.",
    "Every table tells a story through the order of its rows and columns.",
    "Students should explain their reasoning with evidence from the text.",
    "A caption connects a picture to the argument of the chapter.",
    "Waterways, roads and railways changed the speed of communication.",
    "When prices rose, families had to change what they bought each week.",
    "Original documents are preserved so later readers can check the claim.",
    "This synthetic paragraph exists only to test document geometry and OCR.",
]
DE_SENTENCES = [
    "Handel und Reisen veränderten das Leben in den Städten über Jahrhunderte.",
    "Kaufleute verglichen Preise, Maße und Rechte, bevor sie einen Vertrag schlossen.",
    "Eine Quelle wird erst dann verständlich, wenn wir fragen, wer sie geschrieben hat.",
    "Demokratie braucht Regeln, Beteiligung und den Mut, Entscheidungen zu erklären.",
    "Karten verbinden Messungen mit der Auswahl dessen, was gezeigt werden soll.",
    "Jede Tabelle erzählt eine Geschichte durch die Ordnung ihrer Zeilen und Spalten.",
    "Die Schülerinnen und Schüler begründen ihre Meinung mit Belegen aus dem Text.",
    "Eine Bildunterschrift verbindet die Abbildung mit dem Gedanken des Kapitels.",
    "Flüsse, Straßen und Eisenbahnen beschleunigten den Austausch von Nachrichten.",
    "Als die Preise stiegen, mussten Familien ihre Ausgaben für den Alltag ändern.",
    "Originale Dokumente werden aufbewahrt, damit spätere Leser die Aussage prüfen können.",
    "Dieser synthetische Absatz dient ausschließlich der Prüfung von Geometrie und Texterkennung.",
]

_FONT_CANDIDATES = {
    "serif": [
        "C:/Windows/Fonts/georgia.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/System/Library/Fonts/Supplemental/Georgia.ttf",
    ],
    "serif_bold": [
        "C:/Windows/Fonts/georgiab.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
    ],
    "sans": [
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ],
    "sans_bold": [
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ],
}


def _font_cache() -> dict[str, str | None]:
    cache: dict[str, str | None] = {}
    for key, candidates in _FONT_CANDIDATES.items():
        cache[key] = next((p for p in candidates if Path(p).is_file()), None)
    return cache


_FONTS = _font_cache()


def _font(kind: str, size: int):
    path = _FONTS.get(kind) or _FONTS.get("sans") or _FONTS.get("serif")
    if path:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        test = (current + " " + word).strip()
        if draw.textlength(test, font=fnt) <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _paragraph(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    width: int,
    fnt,
    sentences: list[str],
    line_gap: float = 1.42,
    count: int | None = None,
    color=INK,
) -> int:
    line_h = int(round(fnt.size * line_gap))
    produced = 0
    for sentence in sentences * 3:
        for line in _wrap(draw, sentence, fnt, width):
            if count is not None and produced >= count:
                return y
            draw.text((x, y), line, font=fnt, fill=color)
            y += line_h
            produced += 1
    return y


def make_page(name: str, width: int = 1700, height: int = 2400) -> Image.Image:
    img = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(img)
    w = width
    if name == "prose_single_en":
        draw.text(
            (190, 150),
            "Trade Routes and Civic Life",
            font=_font("serif_bold", 54),
            fill=INK,
        )
        draw.text(
            (190, 235),
            "Chapter 4  |  A synthetic reading page",
            font=_font("sans", 32),
            fill=MUTED,
        )
        _paragraph(draw, 190, 340, w - 380, _font("serif", 30), EN_SENTENCES, count=26)
    elif name == "prose_single_de":
        draw.text(
            (185, 150),
            "Städte, Handel und Wandel",
            font=_font("serif_bold", 52),
            fill=INK,
        )
        draw.text(
            (185, 232),
            "Kapitel 4  |  Eine synthetische Leseseite",
            font=_font("sans", 31),
            fill=MUTED,
        )
        _paragraph(draw, 185, 335, w - 370, _font("serif", 29), DE_SENTENCES, count=26)
    elif name == "two_col_de":
        m, gap = 120, 55
        col_w = (w - 2 * m - gap) // 2
        draw.text(
            (m, 105),
            "ZWEI SPALTEN: QUELLEN VERGLEICHEN",
            font=_font("sans_bold", 50),
            fill=INK,
        )
        draw.text(
            (m, 195),
            "Die linke Spalte erzählt von Städten",
            font=_font("sans_bold", 33),
            fill=INK,
        )
        _paragraph(draw, m, 260, col_w, _font("sans", 27), DE_SENTENCES[1:], count=20)
        x2 = m + col_w + gap
        draw.text(
            (x2, 195),
            "Die rechte Spalte enthält Aufgaben",
            font=_font("sans_bold", 33),
            fill=INK,
        )
        _paragraph(draw, x2, 260, col_w, _font("sans", 27), DE_SENTENCES[3:], count=12)
        draw.rectangle([x2, 800, x2 + col_w, 1170], fill=(222, 213, 196))
        _paragraph(
            draw, x2 + 28, 835, col_w - 56, _font("sans", 27), DE_SENTENCES[5:], count=5
        )
        _paragraph(draw, m, 1240, col_w, _font("sans", 27), DE_SENTENCES[7:], count=4)
        draw.rectangle([m, 1520, w - m, 2040], fill=(203, 214, 224))
        draw.text(
            (m + 24, 2070),
            "Abbildung 3: Eine vereinfachte Karte der Handelswege.",
            font=_font("sans", 22),
            fill=MUTED,
        )
    elif name == "two_col_en":
        m, gap = 135, 60
        col_w = (w - 2 * m - gap) // 2
        draw.text(
            (m, 120), "Voices from the Harbor", font=_font("serif_bold", 56), fill=INK
        )
        draw.line([(m, 205), (w - m, 205)], fill=MUTED, width=3)
        draw.text(
            (m, 245), "Merchants and Markets", font=_font("serif_bold", 35), fill=INK
        )
        _paragraph(draw, m, 315, col_w, _font("serif", 29), EN_SENTENCES, count=24)
        x2 = m + col_w + gap
        draw.text(
            (x2, 245), "Reading the Evidence", font=_font("serif_bold", 35), fill=INK
        )
        _paragraph(draw, x2, 315, col_w, _font("serif", 29), EN_SENTENCES[2:], count=17)
        _paragraph(draw, x2, 1070, col_w, _font("serif", 29), EN_SENTENCES[5:], count=5)
        _paragraph(draw, m, 1750, col_w, _font("serif", 29), EN_SENTENCES[6:], count=4)
    elif name == "three_col_en":
        m, gap = 95, 46
        col_w = (w - 2 * m - 2 * gap) // 3
        draw.text(
            (m, 105),
            "Three Column Briefing: Ports and Provisions",
            font=_font("sans_bold", 48),
            fill=INK,
        )
        for i, head in enumerate(("First Report", "Second Report", "Third Report")):
            x = m + i * (col_w + gap)
            draw.text((x, 200), head, font=_font("sans_bold", 30), fill=INK)
            _paragraph(
                draw, x, 255, col_w, _font("sans", 25), EN_SENTENCES[i:], count=34
            )
    elif name == "letter_en":
        f_addr, f_body = _font("serif", 27), _font("serif", 34)
        m = 210
        draw.text((m, 160), "14 Harbor Lane", font=f_addr, fill=MUTED)
        draw.text((m, 200), "Portsmouth, PO1 3AX", font=f_addr, fill=MUTED)
        draw.text((w - m - 250, 160), "12 December 2026", font=f_addr, fill=MUTED)
        y = 480
        for line in (
            "Dear Ms. Carter,",
            "Thank you for your letter about the school archive project.",
            "We have checked the shipping ledgers from the spring of 1841.",
            "The totals match the customs summary, apart from three damaged pages.",
            "Please let us know which week you would like to visit the reading room.",
            "With best wishes, Eleanor Hayes",
        ):
            draw.text((m, y), line, font=f_body, fill=INK)
            y += 64
    elif name == "table_en":
        m = 140
        draw.text(
            (m, 110),
            "Table 2: Port Trade, 1820 to 1860",
            font=_font("sans_bold", 46),
            fill=INK,
        )
        rows = [
            ("Year", "Port", "Ships", "Goods"),
            ("1820", "London", "412", "Wool, tin, tea"),
            ("1830", "Liverpool", "538", "Cotton, sugar, salt"),
            ("1840", "Bristol", "289", "Wine, timber, grain"),
            ("1850", "Hull", "364", "Timber, flax, oil"),
            ("1860", "Newcastle", "472", "Coal, iron, glass"),
            ("1870", "Cardiff", "503", "Iron, coal, flour"),
            ("1880", "Glasgow", "611", "Cotton, coal, rope"),
        ]
        y = 230
        draw.line([(m, y - 14), (w - m, y - 14)], fill=INK, width=3)
        for ri, row in enumerate(rows):
            fnt = _font("sans_bold", 28) if ri == 0 else _font("sans", 27)
            for ci, cell in enumerate(row):
                draw.text((m + ci * 360, y), cell, font=fnt, fill=INK)
            y += 82
        draw.line([(m, y - 14), (w - m, y - 14)], fill=INK, width=3)
        draw.text(
            (m, 1000),
            "Source: Synthetic harbour records, compiled for layout testing.",
            font=_font("sans", 27),
            fill=MUTED,
        )
        _paragraph(
            draw, m, 1180, w - 2 * m, _font("sans", 28), EN_SENTENCES[2:], count=10
        )
    elif name == "large_print":
        m = 170
        draw.text((m, 170), "The Big Red Kite", font=_font("sans_bold", 88), fill=INK)
        y = 440
        for line in (
            "Mia took her kite to the hill.",
            "The wind was strong and cool.",
            "Her friend Ben held the string.",
            "They ran across the green grass.",
            "The kite went up high in the sky.",
            "A small bird flew past the kite.",
            "Mia laughed and held on tight.",
            "At last the kite came down.",
        ):
            draw.text((m, y), line, font=_font("sans", 74), fill=INK)
            y += 130
    elif name == "dense_notes":
        m = 105
        draw.text(
            (m, 95),
            "Dense Reference Notes on Maritime Trade",
            font=_font("serif_bold", 44),
            fill=INK,
        )
        _paragraph(
            draw,
            m,
            170,
            w - 2 * m,
            _font("serif", 22),
            EN_SENTENCES,
            count=52,
            line_gap=1.36,
        )
    elif name == "mixed_fig_en":
        m = 125
        draw.text(
            (m, 105),
            "Maps, Figures and Arguments",
            font=_font("sans_bold", 46),
            fill=INK,
        )
        draw.text(
            (m + 790, 205), "Reading the Map", font=_font("sans_bold", 31), fill=INK
        )
        draw.rectangle([m, 200, m + 720, 670], fill=(188, 196, 176))
        draw.rectangle([m + 90, 260, m + 610, 600], fill=(140, 158, 166))
        draw.text(
            (m, 685),
            "Figure 1: A synthetic map with a river and two towns.",
            font=_font("sans", 23),
            fill=MUTED,
        )
        _paragraph(
            draw,
            m + 790,
            270,
            w - m - (m + 790),
            _font("sans", 28),
            EN_SENTENCES[3:],
            count=9,
        )
        _paragraph(
            draw, m, 800, w - 2 * m, _font("sans", 28), EN_SENTENCES[0:], count=18
        )
        draw.rectangle([m + 360, 1500, w - m, 1900], fill=(216, 203, 196))
        draw.text(
            (m, 1935),
            "Figure 2: A chart comparing freight costs over time.",
            font=_font("sans", 23),
            fill=MUTED,
        )
        _paragraph(
            draw, m, 2040, w - 2 * m, _font("sans", 28), EN_SENTENCES[6:], count=7
        )
    elif name == "narrow_sidebar_en":
        m = 110
        draw.rectangle([m, 110, w - m, 215], fill=(206, 220, 226))
        draw.text(
            (m + 25, 135),
            "SIDEBAR WORKBOOK: SKILLS AND SOURCES",
            font=_font("sans_bold", 28),
            fill=INK,
        )
        _paragraph(draw, m, 270, 690, _font("sans", 26), EN_SENTENCES[1:], count=28)
        sx = w - m - 390
        _paragraph(draw, sx, 270, 390, _font("sans", 23), EN_SENTENCES[4:], count=34)
    else:
        raise ValueError(name)
    return img


LAYOUTS = [
    "prose_single_en",
    "prose_single_de",
    "two_col_de",
    "two_col_en",
    "three_col_en",
    "letter_en",
    "table_en",
    "large_print",
    "dense_notes",
    "mixed_fig_en",
    "narrow_sidebar_en",
]
FIELDS = [
    ("bowl", 0.012, 0),
    ("gutter_right", 0.014, 0),
    ("gutter_left", 0.012, 0),
    ("asym", 0.013, 0),
    ("s_wave", 0.012, 0),
]


def make_field(shape, kind: str, amp_frac: float, seed: int = 0) -> np.ndarray:
    del seed
    h, w = shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    gx = xx / max(w - 1, 1) * 2.0 - 1.0
    gy = yy / max(h - 1, 1) * 2.0 - 1.0
    if kind == "bowl":
        f = (gx * gx - 1.0) * (0.75 + 0.25 * gy)
    elif kind == "gutter_right":
        bump = np.exp(-((gx - 0.72) ** 2) / 0.18)
        f = -(0.75 * bump + 0.35 * (gx * gx - 1.0)) * (0.65 + 0.35 * gy)
    elif kind == "gutter_left":
        bump = np.exp(-((gx + 0.72) ** 2) / 0.18)
        f = -(0.75 * bump + 0.35 * (gx * gx - 1.0)) * (0.65 - 0.35 * gy)
    elif kind == "asym":
        f = (0.75 * (gx * gx - 1.0) + 0.45 * (gx**3 - gx)) * (
            0.65 + 0.35 * gy + 0.18 * gy * gy
        ) + 0.45 * np.exp(-((gx + 0.35) ** 2) / 0.12) * (gx * gx - 1.0) * (
            1.0 + 0.2 * gy
        )
    elif kind == "s_wave":
        f = (gx * gx - 1.0) * (0.25 + 0.55 * gy * gy + 0.35 * gy) + 0.25 * np.exp(
            -((gx - 0.3) ** 2) / 0.16
        ) * (gx * gx - 1.0) * gy
    else:
        raise ValueError(kind)
    f = f / max(float(np.abs(f).max()), 1e-6) * (amp_frac * h)
    protected = max(4, round(min(h, w) * 0.03))
    dist_x = np.minimum(xx, w - 1 - xx)
    dist_y = np.minimum(yy, h - 1 - yy)
    ex = np.clip((dist_x - protected) / max(12.0, w * 0.03), 0.0, 1.0)
    ey = np.clip((dist_y - protected) / max(12.0, h * 0.03), 0.0, 1.0)
    taper = (ex * ex * (3 - 2 * ex)) * (ey * ey * (3 - 2 * ey))
    dy = (f * taper).astype(np.float32)
    return np.stack([np.zeros_like(dy), dy], axis=-1)


def _curl(image: np.ndarray, field: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    yy, xx = np.indices((h, w), dtype=np.float32)
    return cv2.remap(
        image,
        xx + field[..., 0],
        yy + field[..., 1],
        cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def build_corpus(out: Path) -> dict:
    flat_dir, curl_dir = out / "flat", out / "curled"
    flat_dir.mkdir(parents=True, exist_ok=True)
    curl_dir.mkdir(parents=True, exist_ok=True)
    flat: dict[str, str] = {}
    curled: list[dict] = []
    for layout in LAYOUTS:
        img = make_page(layout)
        path = flat_dir / f"{layout}.png"
        img.save(path)
        flat[layout] = str(path)
        arr = cv2.imread(str(path))
        for kind, amp, seed in FIELDS:
            field = make_field(arr.shape[:2], kind, amp, seed)
            out_path = curl_dir / f"{layout}__{kind}.jpg"
            cv2.imwrite(
                str(out_path), _curl(arr, field), [int(cv2.IMWRITE_JPEG_QUALITY), 95]
            )
            curled.append(
                {"layout": layout, "field": kind, "amp": amp, "path": str(out_path)}
            )
    for layout in ("two_col_en", "prose_single_de"):
        arr = cv2.imread(flat[layout])
        small = cv2.resize(
            arr, (arr.shape[1] // 2, arr.shape[0] // 2), interpolation=cv2.INTER_AREA
        )
        small_path = flat_dir / f"{layout}_lowres.png"
        cv2.imwrite(str(small_path), small)
        flat[layout + "_lowres"] = str(small_path)
        field = make_field(small.shape[:2], "bowl", 0.012)
        out_path = curl_dir / f"{layout}__bowl_lowres.jpg"
        cv2.imwrite(
            str(out_path), _curl(small, field), [int(cv2.IMWRITE_JPEG_QUALITY), 95]
        )
        curled.append(
            {
                "layout": layout + "_lowres",
                "field": "bowl",
                "amp": 0.012,
                "path": str(out_path),
            }
        )
    return {"flat": flat, "curled": curled}


def _geometry_eval(
    lines, width: int, height: int, flat_ref: dict | None = None
) -> dict:
    report = sd._geometry_report(lines, width, height)
    out = {
        "n": report["n"],
        "dev_mean": report["dev_mean"],
        "dev_p90": report["dev_p90"],
        "tilt_p90": report["tilt_p90"],
        "curv_p90": report["curv_p90"],
        "worst_col_dev": report["worst_col_dev"],
        "flat_dev_mean": flat_ref["dev_mean"] if flat_ref else None,
        "worst_col_dev_flat": flat_ref["worst_col_dev"] if flat_ref else None,
    }
    return out


def evaluate(out: Path, use_ocr: bool = False) -> dict:
    corpus = build_corpus(out)
    profile = Readability(95, 1500, frozenset(f"w{i}" for i in range(100)), "test")
    scorer = None if use_ocr else (lambda *_: profile)
    failures: list[str] = []
    flat_results = []
    flat_refs: dict[str, dict] = {}
    for name, path in sorted(corpus["flat"].items()):
        img = cv2.imread(path)
        sample = sd.analysis_image(img)
        lines = sd.inclusive_text_lines(sample)
        report = sd._geometry_report(lines, sample.shape[1], sample.shape[0])
        flat_refs[name] = {
            "dev_mean": report["dev_mean"],
            "worst_col_dev": report["worst_col_dev"],
        }
        res = sd.smart_dewarp_page(sample, "deu", scorer, "single", passes_left=2)
        flat_results.append(
            {
                "name": name,
                "status": res.status,
                "reason": res.reason,
                "lines": len(lines),
            }
        )
        if res.status == "accepted":
            failures.append(f"flat reference {name} was warped")
    curled_results = []
    for item in corpus["curled"]:
        img = cv2.imread(item["path"])
        sample = sd.analysis_image(img)
        h, w = sample.shape[:2]
        lines = sd.inclusive_text_lines(sample)
        before = _geometry_eval(lines, w, h, flat_refs.get(item["layout"]))
        side = (
            "left"
            if item["field"] == "gutter_right"
            else ("right" if item["field"] == "gutter_left" else "single")
        )
        res = sd.smart_dewarp_page(sample, "deu", scorer, side, passes_left=2)
        rec = {
            "layout": item["layout"],
            "field": item["field"],
            "status": res.status,
            "reason": res.reason,
            "passes": res.metrics.get("passes"),
            "before": before,
            "after": None,
            "ocr": None,
        }
        if len(lines) < sd.SPARSE_MIN_LINES:
            rec["status"] = res.status
            curled_results.append(rec)
            continue
        if res.status != "accepted":
            trial_rej = sorted(
                {
                    str(t.get("rejected"))
                    for t in res.metrics.get("trials", [])
                    if t.get("rejected")
                }
            )
            rec["trial_rejects"] = trial_rej
            if len(lines) >= 12:
                failures.append(
                    f"curled {item['layout']}/{item['field']} not accepted: {res.status}:{res.reason} {trial_rej}"
                )
            else:
                rec["conservative_skip"] = True
            curled_results.append(rec)
            continue
        after_sample = res.image
        after_lines = sd.inclusive_text_lines(after_sample)
        after = _geometry_eval(after_lines, w, h, flat_refs.get(item["layout"]))
        rec["after"] = after
        if after["dev_mean"] > before["dev_mean"] + 0.005:
            failures.append(
                f"{item['layout']}/{item['field']} dev_mean worse {before['dev_mean']:.3f}->{after['dev_mean']:.3f}"
            )
        if after["worst_col_dev"] > before["worst_col_dev"] + 0.15:
            failures.append(
                f"{item['layout']}/{item['field']} worst column worse {before['worst_col_dev']:.3f}->{after['worst_col_dev']:.3f}"
            )
        if after["tilt_p90"] > before["tilt_p90"] + 0.35:
            failures.append(
                f"{item['layout']}/{item['field']} tilt worse {before['tilt_p90']:.2f}->{after['tilt_p90']:.2f}"
            )
        # post-hoc per-column check using the pre-warp columns
        before_report = sd._geometry_report(lines, w, h)
        after_rows = sd._line_geometry_rows(after_lines, w)
        for ci, (bc, ac) in enumerate(
            zip(
                before_report["col_stats"],
                sd._column_geometry(after_rows, before_report["columns"]),
            )
        ):
            if bc.get("n", 0) < 3:
                continue
            if ac.get("n", 0) < max(2, int(bc["n"] * 0.55)):
                failures.append(
                    f"{item['layout']}/{item['field']} lost lines in column {ci}"
                )
            elif (
                ac.get("dev_p90", 99) > bc["dev_p90"] + 0.15
                or ac.get("abs_med", 99) > bc["abs_med"] + 0.30
            ):
                failures.append(
                    f"{item['layout']}/{item['field']} column {ci} worse: dev {bc['dev_p90']:.2f}->{ac['dev_p90']:.2f}, tilt {bc['abs_med']:.2f}->{ac['abs_med']:.2f}"
                )
        if use_ocr:
            from textbook_scanner.pipeline.smart_dewarp import readability_score

            flat_img = sd.analysis_image(cv2.imread(corpus["flat"][item["layout"]]))
            flat_r = readability_score(flat_img, "deu")
            before_r = readability_score(sample, "deu")
            after_r = readability_score(after_sample, "deu")
            rec["ocr"] = {
                "flat_conf": round(flat_r.confidence, 3) if flat_r else None,
                "before_conf": round(before_r.confidence, 3) if before_r else None,
                "after_conf": round(after_r.confidence, 3) if after_r else None,
                "tokens_vs_flat_before": (
                    len(before_r.tokens & flat_r.tokens) / max(len(flat_r.tokens), 1)
                    if before_r and flat_r
                    else None
                ),
                "tokens_vs_flat_after": (
                    len(after_r.tokens & flat_r.tokens) / max(len(flat_r.tokens), 1)
                    if after_r and flat_r
                    else None
                ),
            }
            if before_r and after_r and after_r.confidence < before_r.confidence - 1.5:
                failures.append(
                    f"{item['layout']}/{item['field']} OCR confidence dropped {before_r.confidence:.2f}->{after_r.confidence:.2f}"
                )
        curled_results.append(rec)
    eligible = [r for r in curled_results if r["after"] is not None]
    all_eligible = [
        r for r in curled_results if r["before"]["n"] >= sd.SPARSE_MIN_LINES
    ]
    if len(eligible) < max(1, int(0.95 * len(all_eligible))):
        failures.append(
            f"only {len(eligible)}/{len(all_eligible)} eligible curled pages accepted"
        )
    return {
        "flat": flat_results,
        "curled": curled_results,
        "eligible": len(all_eligible),
        "accepted": len(eligible),
        "skipped_low_lines": len(curled_results) - len(all_eligible),
        "failures": failures,
    }


def _summary(result: dict) -> None:
    print(f"flat references: {dict(Counter(r['status'] for r in result['flat']))}")
    for r in result["flat"]:
        if r["status"] == "accepted":
            print(f"  WARPED FLAT {r['name']}")
    curled = result["curled"]
    acc = [r for r in curled if r["after"] is not None]
    print(
        f"curled pages: {result['accepted']}/{result['eligible']} eligible accepted "
        f"({result['skipped_low_lines']} skipped with <{sd.SPARSE_MIN_LINES} baselines)"
    )
    sparse = [r for r in curled if sd.SPARSE_MIN_LINES <= r["before"]["n"] < 12]
    if sparse:
        conservative = [
            f"{r['layout']}/{r['field']}({r['status']}:{r['reason']})"
            for r in sparse
            if r["after"] is None
        ]
        print(
            f"  sparse (<12 baselines) pages: {sum(r['after'] is not None for r in sparse)}/{len(sparse)} accepted"
            + (f"; conservative skips: {conservative}" if conservative else "")
        )
    if acc:
        dv = np.array([r["after"]["dev_mean"] - r["before"]["dev_mean"] for r in acc])
        dt = np.array([r["after"]["tilt_p90"] - r["before"]["tilt_p90"] for r in acc])
        dc = np.array([r["after"]["curv_p90"] - r["before"]["curv_p90"] for r in acc])
        red = np.array(
            [
                (r["before"]["dev_mean"] - r["after"]["dev_mean"])
                / max(r["before"]["dev_mean"], 1e-6)
                for r in acc
            ]
        )
        excess = np.array(
            [r["after"]["dev_mean"] - r["after"]["flat_dev_mean"] for r in acc]
        )
        print(
            f"  dev_mean med {np.median([r['before']['dev_mean'] for r in acc]):.3f} -> "
            f"{np.median([r['after']['dev_mean'] for r in acc]):.3f} "
            f"(reduction med {np.median(red) * 100:.0f}%, min {red.min() * 100:.0f}%)"
        )
        print(
            f"  d_dev_mean med {np.median(dv):+.4f} max {dv.max():+.4f} | "
            f"d_tilt90 med {np.median(dt):+.2f} max {dt.max():+.2f} | "
            f"d_curv90 med {np.median(dc):+.2f} max {dc.max():+.2f}"
        )
        print(
            f"  after vs flat-reference detections: dev_mean excess med {np.median(excess):+.4f} max {excess.max():+.4f}"
        )
        if any(r["ocr"] for r in acc):
            ocr = [r["ocr"] for r in acc if r["ocr"]]
            print(
                f"  OCR confidence: before med {np.median([r['before_conf'] for r in ocr if r['before_conf'] is not None]):.2f}, "
                f"after med {np.median([r['after_conf'] for r in ocr if r['after_conf'] is not None]):.2f}, "
                f"flat med {np.median([r['flat_conf'] for r in ocr if r['flat_conf'] is not None]):.2f}"
            )
    print(f"failures: {len(result['failures'])}")
    for failure in result["failures"][:20]:
        print("  -", failure)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="Corpus/output directory (default: temporary)")
    parser.add_argument(
        "--ocr", action="store_true", help="Also run bundled RapidOCR checks"
    )
    parser.add_argument("--json", action="store_true", help="Print JSON summary")
    args = parser.parse_args(argv)
    started = time.time()
    if args.out:
        out = Path(args.out).resolve()
        result = evaluate(out, use_ocr=args.ocr)
    else:
        with tempfile.TemporaryDirectory(prefix="dewarp-synth-") as tmp:
            result = evaluate(Path(tmp), use_ocr=args.ocr)
    print(f"elapsed {time.time() - started:.1f}s")
    if args.json:
        print(json.dumps(result, indent=1, ensure_ascii=False))
    else:
        _summary(result)
    return 1 if result["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
