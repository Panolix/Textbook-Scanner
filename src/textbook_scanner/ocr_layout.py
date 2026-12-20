"""OCRmyPDF plugin for general multi-column and mixed textbook layout OCR.

Detects prose columns, horizontal divider rules, artwork/diagram blocks, and
borderless tables before OCR so dense multi-column spreads (including pages
with gutter line numbers) are read in true column order while pure single-column
pages and short-cell tables keep the fast untouched single-pass path.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np
from ocrmypdf import hookimpl
from ocrmypdf.builtin_plugins.tesseract_ocr import TesseractOcrEngine
from ocrmypdf.hocrtransform import BoundingBox, HocrParser, OcrClass, OcrElement
from PIL import Image

from . import gpu, settings
from .models import bundled_rapidocr_rec_type
from .pipeline import doclayout


def _analyze_page_elements(
    bgr: np.ndarray,
) -> tuple[
    list[tuple[int, int, int, int]],
    list[tuple[int, int, int, int]],
    list[tuple[int, int, int, int]],
    float,
]:
    """Detect candidate word boxes, non-text artwork blocks, and horizontal rules."""
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    bg = cv2.GaussianBlur(gray, (0, 0), max(9.0, w / 80.0))
    diff = np.clip(bg.astype(np.int16) - gray.astype(np.int16), 0, 255).astype(
        np.uint8
    )
    _, fg = cv2.threshold(diff, 22, 255, cv2.THRESH_BINARY)

    # Trim only extreme 0.4% scanner border pixels so tight-margined text stays visible.
    edge_x = max(3, int(w * 0.004))
    edge_y = max(3, int(h * 0.004))
    fg[:, :edge_x] = 0
    fg[:, w - edge_x :] = 0
    fg[:edge_y, :] = 0
    fg[h - edge_y :, :] = 0

    # Strip tall, narrow opposing-page spine strips or binding tabs hugging outer 3.5% edges.
    n_raw, _, raw_stats, _ = cv2.connectedComponentsWithStats(fg)
    for i in range(1, n_raw):
        rx, ry, rw, rh, _ = raw_stats[i]
        touches_left = rx < w * 0.035 and rx + rw < w * 0.055
        touches_right = rx + rw > w * 0.965 and rx > w * 0.945
        if (touches_left or touches_right) and (rh > h * 0.08 or rw < w * 0.028):
            fg[ry : ry + rh, rx : rx + rw] = 0

    # Detect thin horizontal rules (section dividers) and vertical rules.
    horiz_kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (max(40, int(w * 0.22)), 1)
    )
    rules_mask = cv2.morphologyEx(fg, cv2.MORPH_OPEN, horiz_kernel)
    n_rules, _, rstats, _ = cv2.connectedComponentsWithStats(rules_mask)
    rules_y: list[tuple[int, int, int, int]] = []
    for i in range(1, n_rules):
        rx, ry, rw, rh, _ = rstats[i]
        if rw > w * 0.22 and rh < max(14, int(h * 0.012)):
            rules_y.append((int(ry), int(ry + rh), int(rx), int(rx + rw)))

    vert_kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (1, max(40, int(h * 0.15)))
    )
    vrules_mask = cv2.morphologyEx(fg, cv2.MORPH_OPEN, vert_kernel)
    clean_fg = fg.copy()
    clean_fg[
        cv2.dilate(rules_mask | vrules_mask, np.ones((3, 3), np.uint8)) > 0
    ] = 0

    n_cc, _, stats, _ = cv2.connectedComponentsWithStats(clean_fg)
    min_gh = max(5, int(h * 0.003))
    max_gh = max(24, int(h * 0.06))
    glyph_heights = [
        stats[i][3]
        for i in range(1, n_cc)
        if min_gh <= stats[i][3] <= max_gh
        and 2 <= stats[i][2] <= int(w * 0.06)
        and stats[i][4] >= 6
    ]
    med_h = max(8.0, float(np.median(glyph_heights)) if glyph_heights else h * 0.01)

    # Detect contiguous photos/maps/illustrations from local texture + color gradients
    # (uniform pastel callout boxes have zero internal gradient and remain text-splittable).
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    sat_grad = cv2.morphologyEx(
        hsv[:, :, 1], cv2.MORPH_GRADIENT, np.ones((5, 5), np.uint8)
    )
    local_fg = (diff > 14).astype(np.uint8) * 255
    color_tex = ((sat_grad > 14) & (gray < 242)).astype(np.uint8) * 255
    art_src = cv2.bitwise_or(local_fg, color_tex)
    art_src[:, :edge_x] = 0
    art_src[:, w - edge_x :] = 0
    art_src[:edge_y, :] = 0
    art_src[h - edge_y :, :] = 0

    # Suppress narrow edge-hugging spine shading in art_src too.
    edge_band = max(12, int(w * 0.036))
    art_src[:, :edge_band] = np.where(
        fg[:, :edge_band] > 0, art_src[:, :edge_band], 0
    )
    art_src[:, w - edge_band :] = np.where(
        fg[:, w - edge_band :] > 0, art_src[:, w - edge_band :], 0
    )

    art_closed = cv2.morphologyEx(art_src, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    k_art = max(7, int(med_h * 1.5))
    art_seed = cv2.erode(
        art_closed, cv2.getStructuringElement(cv2.MORPH_RECT, (k_art, k_art))
    )
    art_grow = cv2.dilate(
        art_seed, cv2.getStructuringElement(cv2.MORPH_RECT, (k_art + 8, k_art + 8))
    )
    art_tight = cv2.dilate(art_closed, np.ones((3, 3), np.uint8))
    art_mask = cv2.bitwise_and(art_grow, art_tight)

    n_art, _, astats, _ = cv2.connectedComponentsWithStats(art_mask)
    art_boxes: list[tuple[int, int, int, int]] = []
    for i in range(1, n_art):
        ax, ay, aw, ah, _ = astats[i]
        if aw >= med_h * 5 and ah >= med_h * 4:
            if aw > w * 0.35 and ah < med_h * 3.0:
                rules_y.append((int(ay), int(ay + ah), int(ax), int(ax + aw)))
            else:
                art_boxes.append((int(ax), int(ay), int(ax + aw), int(ay + ah)))

    def _inside_art(x: int, y: int, cw: int, ch: int) -> bool:
        cx, cy = x + cw * 0.5, y + ch * 0.5
        for ax0, ay0, ax1, ay1 in art_boxes:
            if ax0 <= cx <= ax1 and ay0 <= cy <= ay1:
                return True
        return False

    word_mask = np.zeros_like(clean_fg)
    for i in range(1, n_cc):
        x, y, cw, ch, area = stats[i]
        if _inside_art(x, y, cw, ch):
            continue
        if cw > w * 0.14 or ch > med_h * 4.5:
            if cw >= med_h * 4 and ch >= med_h * 4:
                art_boxes.append((int(x), int(y), int(x + cw), int(y + ch)))
            continue
        if ch >= max(4, med_h * 0.35) and area >= 6:
            word_mask[y : y + ch, x : x + cw] = clean_fg[y : y + ch, x : x + cw]

    kx = max(2, int(round(med_h * 0.25)))
    ky = max(1, int(round(med_h * 0.10)))
    dil = cv2.dilate(word_mask, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, ky)))
    n_w, _, wstats, _ = cv2.connectedComponentsWithStats(dil)
    words = [
        (int(wstats[i][0]), int(wstats[i][1]), int(wstats[i][0] + wstats[i][2]), int(wstats[i][1] + wstats[i][3]))
        for i in range(1, n_w)
        if wstats[i][3] >= max(5, med_h * 0.4) and wstats[i][2] >= 3
    ]
    return words, art_boxes, rules_y, med_h


def _cluster_rows(
    word_elems: list[tuple[int, int, int, int, str]], med_h: float
) -> list[list]:
    rows: list[list] = []
    for wb in sorted(word_elems, key=lambda b: (b[1] + b[3]) / 2):
        cy = (wb[1] + wb[3]) / 2
        if rows and abs(cy - rows[-1][0]) < med_h * 0.55:
            rows[-1][1].append(wb)
            rows[-1][0] = sum((p[1] + p[3]) / 2 for p in rows[-1][1]) / len(
                rows[-1][1]
            )
        else:
            rows.append([cy, [wb]])
    return rows


def _row_segments(rows: list[list], med_h: float) -> list[tuple[int, int, int, int]]:
    segs: list[tuple[int, int, int, int]] = []
    for _, rwords in rows:
        rwords.sort(key=lambda b: b[0])
        cur = list(rwords[0][:4])
        for idx_w, wb in enumerate(rwords[1:], 1):
            gap = wb[0] - cur[2]
            wb_w = wb[2] - wb[0]
            cur_w = cur[2] - cur[0]
            next_gap = (
                (rwords[idx_w + 1][0] - wb[2]) if (idx_w + 1 < len(rwords)) else 9999.0
            )
            wb_isolated_tiny = (
                wb_w < med_h * 1.8
                and gap > med_h * 0.38
                and next_gap > med_h * 0.38
            )
            cur_isolated_tiny = cur_w < med_h * 1.8 and gap > med_h * 0.48
            if (
                gap <= med_h * 0.85
                and not wb_isolated_tiny
                and not cur_isolated_tiny
            ):
                cur[0] = min(cur[0], wb[0])
                cur[1] = min(cur[1], wb[1])
                cur[2] = max(cur[2], wb[2])
                cur[3] = max(cur[3], wb[3])
            else:
                segs.append((cur[0], cur[1], cur[2], cur[3]))
                cur = list(wb[:4])
        segs.append((cur[0], cur[1], cur[2], cur[3]))
    return segs


def _looks_tabular(
    segs: list[tuple[int, int, int, int]],
    rows: list[list],
    art_elems: list[tuple[int, int, int, int, str]],
    med_h: float,
) -> bool:
    """Avoid splitting borderless row-by-row tables/vocabulary lists vertically."""
    if art_elems or len(rows) < 4 or not segs:
        return False
    widths = sorted(s[2] - s[0] for s in segs)
    med_seg_w = widths[len(widths) // 2]
    long_segs = sum(1 for sw in widths if sw >= med_h * 7.5)
    # Prose columns wrap across many wide lines; short-cell tables rarely exceed ~6.5*med_h per cell.
    return med_seg_w < med_h * 6.0 and long_segs < max(3, int(len(rows) * 0.35))


def _best_gutter_cut(
    x_prose: np.ndarray, x_tiny: np.ndarray, run_start: int, run_end: int
) -> int:
    """Pick clean cut inside gutter, placing sparse margin numbers on the right column."""
    sub_p = x_prose[run_start:run_end]
    sub_t = x_tiny[run_start:run_end]
    score = sub_p * 10 + sub_t
    min_score = score.min()
    runs: list[tuple[int, int]] = []
    cur_s: int | None = None
    for k, val in enumerate(score == min_score):
        if val:
            if cur_s is None:
                cur_s = k
        else:
            if cur_s is not None:
                runs.append((cur_s, k))
                cur_s = None
    if cur_s is not None:
        runs.append((cur_s, len(score)))
    if not runs:
        return (run_start + run_end) // 2
    if sub_t.max() > 0 and len(runs) >= 2:
        substantial = [r for r in runs if (r[1] - r[0]) >= 3]
        if substantial:
            r = substantial[0]
            return run_start + (r[0] + r[1]) // 2
    r = max(runs, key=lambda pair: pair[1] - pair[0])
    return run_start + (r[0] + r[1]) // 2


def _split_xy(
    elements: list[tuple[int, int, int, int, str]],
    bbox: tuple[int, int, int, int],
    med_h: float,
    rules_y: list[tuple[int, int, int, int]],
    depth: int = 0,
) -> list[tuple[int, int, int, int]]:
    x0, y0, x1, y1 = bbox
    sub = [
        e
        for e in elements
        if min(x1, e[2]) - max(x0, e[0]) > 0.5 * (e[2] - e[0])
        and min(y1, e[3]) - max(y0, e[1]) > 0.5 * (e[3] - e[1])
    ]
    if not sub or depth > 6:
        return [bbox] if sub else []

    bw, bh = x1 - x0, y1 - y0
    if bw < med_h * 5 or bh < med_h * 2.5:
        return [bbox]

    # 1. Explicit horizontal divider rules inside this region
    cut_ys = []
    for ry0, ry1, rx0, rx1 in rules_y:
        ry_mid = (ry0 + ry1) // 2
        if y0 + med_h * 1.5 < ry_mid < y1 - med_h * 1.5:
            if (min(x1, rx1) - max(x0, rx0)) > bw * 0.50:
                cut_ys.append(ry_mid)
    if cut_ys:
        ys = [y0] + sorted(cut_ys) + [y1]
        out: list[tuple[int, int, int, int]] = []
        for a, b in zip(ys, ys[1:]):
            if b - a > med_h * 1.5:
                out.extend(_split_xy(sub, (x0, a, x1, b), med_h, rules_y, depth + 1))
        return out

    # 2. Horizontal whitespace Y-cuts (adaptive above normal inter-line leading; tighter near artwork)
    y_occ = np.zeros(bh + 1, dtype=np.int32)
    y_art = np.zeros(bh + 1, dtype=np.int32)
    for _, ey0, _, ey1, kind in sub:
        y_occ[max(0, ey0 - y0) : min(bh, ey1 - y0)] += 1
        if kind == "art":
            y_art[max(0, ey0 - y0) : min(bh, ey1 - y0)] += 1
    row_gaps: list[int] = []
    gap_run = 0
    seen_ink = False
    for yy in range(bh):
        if y_occ[yy] > 0:
            if seen_ink and 2 <= gap_run <= int(med_h * 3.0):
                row_gaps.append(gap_run)
            seen_ink = True
            gap_run = 0
        elif seen_ink:
            gap_run += 1
    typical_row_gap = float(np.median(row_gaps)) if len(row_gaps) >= 3 else 0.0
    min_ygap_text = max(
        20, int(round(max(med_h * 1.70, typical_row_gap * 1.75)))
    )
    min_ygap_art = max(10, int(round(med_h * 0.65)))
    y_splits = []
    run_start: int | None = None
    for yy in range(bh):
        if y_occ[yy] == 0:
            if run_start is None:
                run_start = yy
        else:
            if run_start is not None:
                gap_len = yy - run_start
                if run_start > 0 and gap_len >= min_ygap_art:
                    near_pad = max(8, int(round(med_h * 1.5)))
                    art_adjacent = (
                        y_art[max(0, run_start - near_pad) : run_start].sum() > 0
                        or y_art[yy : min(bh, yy + near_pad)].sum() > 0
                    )
                    if gap_len >= min_ygap_text or art_adjacent:
                        y_splits.append(y0 + (run_start + yy) // 2)
                run_start = None
    if y_splits:
        ys = [y0] + y_splits + [y1]
        out = []
        for a, b in zip(ys, ys[1:]):
            out.extend(_split_xy(sub, (x0, a, x1, b), med_h, rules_y, depth + 1))
        return out

    # 3. Column gutter X-cuts (never split single-row headings or short-cell tables)
    word_elems = [e for e in sub if e[4] == "word"]
    art_elems = [e for e in sub if e[4] == "art"]
    rows = _cluster_rows(word_elems, med_h)

    if len(rows) < 4 and not art_elems:
        return [bbox]

    segs = _row_segments(rows, med_h)
    if _looks_tabular(segs, rows, art_elems, med_h):
        return [bbox]

    x_prose = np.zeros(bw + 1, dtype=np.int32)
    x_tiny = np.zeros(bw + 1, dtype=np.int32)
    x_art = np.zeros(bw + 1, dtype=np.int32)
    for sx0, _, sx1, _ in segs:
        a, b = max(0, sx0 - x0), min(bw, sx1 - x0)
        if (sx1 - sx0) >= med_h * 2.5:
            x_prose[a:b] += 1
        else:
            x_tiny[a:b] += 1
    for ax0, _, ax1, _, _ in art_elems:
        x_art[max(0, ax0 - x0) : min(bw, ax1 - x0)] += 1

    n_rows = max(1, len(rows))
    max_bridge = max(0, int(0.18 * n_rows)) if n_rows >= 8 else 0
    is_gutter = (
        (x_art == 0)
        & (x_prose <= max_bridge)
        & (x_tiny <= max(1, int(0.28 * n_rows)))
        & ((n_rows - x_prose - x_tiny) >= (6 if max_bridge > 0 else 1))
    )
    min_xgap = max(15, int(round(med_h * 1.25)))

    x_splits = []
    run_start = None
    for xx in range(bw):
        if is_gutter[xx]:
            if run_start is None:
                run_start = xx
        else:
            if run_start is not None:
                if (
                    run_start > med_h * 4
                    and (bw - xx) > med_h * 4
                    and (xx - run_start) >= min_xgap
                ):
                    x_splits.append(
                        x0 + _best_gutter_cut(x_prose, x_tiny, run_start, xx)
                    )
                run_start = None

    if x_splits:
        xs = [x0] + x_splits + [x1]
        valid_xs = [xs[0]]
        for a, b in zip(xs, xs[1:]):
            slice_elems = [
                e for e in sub if min(b, e[2]) - max(a, e[0]) > 0.5 * (e[2] - e[0])
            ]
            slice_words = [e for e in slice_elems if e[4] == "word"]
            slice_art = [e for e in slice_elems if e[4] == "art"]
            slice_rows = _cluster_rows(slice_words, med_h)
            if (len(slice_rows) >= 4 and (b - a) >= med_h * 9.0) or slice_art:
                valid_xs.append(b)
            elif len(valid_xs) > 1:
                valid_xs[-1] = b
        if len(valid_xs) >= 3:
            out = []
            for a, b in zip(valid_xs, valid_xs[1:]):
                out.extend(_split_xy(sub, (a, y0, b, y1), med_h, rules_y, depth + 1))
            if out:
                return out

    return [bbox]


def _coalesce_blocks(
    blocks: list[tuple[int, int, int, int]],
    elements: list[tuple[int, int, int, int, str]],
    med_h: float,
) -> list[tuple[int, int, int, int]]:
    non_empty = []
    for x0, y0, x1, y1 in blocks:
        inside = [
            e
            for e in elements
            if min(x1, e[2]) - max(x0, e[0]) > 0.5 * (e[2] - e[0])
            and min(y1, e[3]) - max(y0, e[1]) > 0.5 * (e[3] - e[1])
        ]
        if any(e[4] == "art" for e in inside) or (
            sum((e[2] - e[0]) >= med_h * 0.8 for e in inside) >= 1
        ):
            non_empty.append((x0, y0, x1, y1))

    merged: list[tuple[int, int, int, int]] = []
    for blk in non_empty:
        if merged:
            px0, py0, px1, py1 = merged[-1]
            cx0, cy0, cx1, cy1 = blk
            if (
                abs(px0 - cx0) <= med_h * 2
                and abs(px1 - cx1) <= med_h * 2
                and cy0 <= py1 + med_h * 3
            ):
                merged[-1] = (min(px0, cx0), py0, max(px1, cx1), cy1)
                continue
        merged.append(blk)
    return merged


def _recover_uncovered_text_blocks(
    blocks: list[doclayout.LayoutBlock],
    elements_full: list[tuple[int, int, int, int, str]],
    fw: int,
    fh: int,
    med_h_full: float,
    rules_full: list[tuple[int, int, int, int]],
) -> list[doclayout.LayoutBlock]:
    """Recover genuine ink text regions missed by the neural layout model without duplicating figures/blocks."""
    if not blocks or not elements_full:
        return blocks
    pad = max(6, int(round(med_h_full * 0.45)))
    uncovered = []
    for wx0, wy0, wx1, wy1, kind in elements_full:
        wcx = 0.5 * (wx0 + wx1)
        wcy = 0.5 * (wy0 + wy1)
        if any(
            (bx0 - pad) <= wcx <= (bx1 + pad) and (by0 - pad) <= wcy <= (by1 + pad)
            for bx0, by0, bx1, by1 in (b.bbox for b in blocks)
        ):
            continue
        uncovered.append((wx0, wy0, wx1, wy1, kind))
    if len(uncovered) < 5:
        return blocks

    raw = _split_xy(uncovered, (0, 0, fw, fh), med_h_full, rules_full)
    coalesced = _coalesce_blocks(raw, uncovered, med_h_full)
    added: list[doclayout.LayoutBlock] = []
    min_w = max(40, int(round(med_h_full * 3.0)))
    min_h = max(12, int(round(med_h_full * 0.7)))
    visual_boxes = [b.bbox for b in blocks if b.is_visual]
    for rx0, ry0, rx1, ry1 in coalesced:
        members = [
            (wx0, wy0, wx1, wy1)
            for wx0, wy0, wx1, wy1, _ in uncovered
            if rx0 <= 0.5 * (wx0 + wx1) <= rx1 and ry0 <= 0.5 * (wy0 + wy1) <= ry1
        ]
        if len(members) < 5:
            continue
        tb = (
            min(m[0] for m in members),
            min(m[1] for m in members),
            max(m[2] for m in members),
            max(m[3] for m in members),
        )
        if (tb[2] - tb[0]) < min_w or (tb[3] - tb[1]) < min_h:
            continue
        if any(
            doclayout.bbox_overlap_metrics(tb, vb)[1] > 0.30
            for vb in visual_boxes
        ):
            continue
        added.append(
            doclayout.LayoutBlock(
                label="text",
                score=0.75,
                bbox=tb,
                query_idx=len(blocks) + len(added),
            )
        )
    if not added:
        return blocks
    combined = list(blocks) + added
    return doclayout.order_blocks_column_coherent(combined, fw, fh)


def _detect_layout_plan(
    full_bgr: np.ndarray,
) -> tuple[
    list[doclayout.LayoutBlock] | None,
    list[tuple[int, int, int, int]],
    list[tuple[int, int, int, int]],
    float,
]:
    """Detect semantic (PP-DocLayoutV4) or geometric (XY-cut) regions cleanly."""
    fh, fw = full_bgr.shape[:2]
    target_w = 1685.0
    scale = min(1.0, target_w / max(1, fw))
    small = (
        cv2.resize(
            full_bgr,
            (int(round(fw * scale)), int(round(fh * scale))),
            interpolation=cv2.INTER_AREA,
        )
        if scale < 0.99
        else full_bgr
    )
    words, art_boxes, rules_y, med_h = _analyze_page_elements(small)
    inv = 1.0 / scale
    words_full = [
        (
            int(round(w0 * inv)),
            int(round(w1 * inv)),
            int(round(w2 * inv)),
            int(round(w3 * inv)),
        )
        for (w0, w1, w2, w3) in words
    ]
    med_h_full = float(med_h * inv)

    dl_blocks = doclayout.detect_layout(full_bgr)
    if dl_blocks:
        expanded: list[doclayout.LayoutBlock] = []
        elements_full = [
            (w0, w1, w2, w3, "word") for (w0, w1, w2, w3) in words_full
        ]
        rules_full = [
            (
                int(round(r0 * inv)),
                int(round(r1 * inv)),
                int(round(r2 * inv)),
                int(round(r3 * inv)),
            )
            for (r0, r1, r2, r3) in rules_y
        ]
        for blk in dl_blocks:
            bw = blk.bbox[2] - blk.bbox[0]
            if (
                blk.label == "table"
                and bw >= fw * 0.55
                and not _is_tabular_block(blk.bbox, words_full, med_h_full)
            ):
                sub_raw = _split_xy(elements_full, blk.bbox, med_h_full, rules_full)
                sub_cols = _coalesce_blocks(sub_raw, elements_full, med_h_full)
                if len(sub_cols) > 1:
                    for sb in sub_cols:
                        expanded.append(
                            doclayout.LayoutBlock(
                                label="text",
                                score=blk.score,
                                bbox=sb,
                                query_idx=blk.query_idx,
                            )
                        )
                    continue
            expanded.append(blk)

        expanded = _recover_uncovered_text_blocks(
            expanded, elements_full, fw, fh, med_h_full, rules_full
        )
        if not doclayout.has_complex_layout(expanded, fw, fh):
            # Keep the semantic label for a single whole-page region (e.g. a
            # lone table, title or caption) while still using the fast
            # full-page OCR pass. Multi-region single-column pages keep the
            # existing full-page behaviour so OCR grouping/text is unchanged.
            single = expanded if len(expanded) == 1 else None
            return single, [(0, 0, fw, fh)], words_full, med_h_full
        blocks = [b.bbox for b in expanded]
        return expanded, blocks, words_full, med_h_full

    elements = [(w0, w1, w2, w3, "word") for (w0, w1, w2, w3) in words] + [
        (a0, a1, a2, a3, "art") for (a0, a1, a2, a3) in art_boxes
    ]
    sh, sw = small.shape[:2]
    raw_blocks = _split_xy(elements, (0, 0, sw, sh), med_h, rules_y)
    blocks_s = _coalesce_blocks(raw_blocks, elements, med_h)

    blocks = []
    for x0, y0, x1, y1 in blocks_s:
        fx0 = max(0, min(fw, int(round(x0 * inv))))
        fy0 = max(0, min(fh, int(round(y0 * inv))))
        fx1 = max(0, min(fw, int(round(x1 * inv))))
        fy1 = max(0, min(fh, int(round(y1 * inv))))
        if fx1 - fx0 >= 16 and fy1 - fy0 >= 16:
            blocks.append((fx0, fy0, fx1, fy1))

    return None, blocks, words_full, med_h_full


def detect_layout_regions(
    full_bgr: np.ndarray,
) -> tuple[list[tuple[int, int, int, int]], list[tuple[int, int, int, int]], float]:
    """Return ordered (x0, y0, x1, y1) layout blocks and word boxes in full-image pixels."""
    _, blocks, words_full, med_h_full = _detect_layout_plan(full_bgr)
    return blocks, words_full, med_h_full


def _paper_fill_color(crop: np.ndarray) -> tuple[int, int, int]:
    """Estimate background paper BGR inside crop so padding matches cream or white stock."""
    if crop.size == 0:
        return (248, 248, 248)
    luma = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    thresh = np.percentile(luma, 75)
    mask = luma >= thresh
    if not np.any(mask):
        return (248, 248, 248)
    pixels = crop[mask]
    med = np.median(pixels, axis=0)
    return (int(med[0]), int(med[1]), int(med[2]))


def _crop_region_image(
    full_bgr: np.ndarray,
    block: tuple[int, int, int, int],
    words_full: list[tuple[int, int, int, int]],
    med_h_full: float,
    dpi: float = 300.0,
    pad: int | None = None,
    min_canvas: int = 420,
    sibling_blocks: Sequence[tuple[int, int, int, int, bool]] | None = None,
    mask_interior: bool = False,
) -> tuple[np.ndarray, float, float]:
    """Crop a layout region with word-center seam protection and DPI-scaled padding."""
    dpi_scale = max(0.5, min(2.5, float(dpi) / 300.0))
    if pad is None:
        pad = max(12, int(round(24 * dpi_scale)))
    v_margin = max(4, int(round(8 * dpi_scale)))
    seam_margin = max(1, int(round(2 * dpi_scale)))

    fh, fw = full_bgr.shape[:2]
    bx0, by0, bx1, by1 = block
    reach = max(12, min(int(round(36 * dpi_scale)), int(round(med_h_full * 1.1))))
    cx0 = max(0, bx0 - reach)
    cy0 = max(0, by0 - v_margin)
    cx1 = min(fw, bx1 + reach)
    cy1 = min(fh, by1 + v_margin)
    crop = full_bgr[cy0:cy1, cx0:cx1].copy()
    bg_bgr = _paper_fill_color(crop)

    # Keep track of X extent claimed by belonging words (wcx inside [bx0, bx1])
    # so neighbor fragments or gutter numbers outside [bx0, bx1] never bleed into the crop.
    # Never trim inside [bx0, bx1] itself, because initial letters at the margin may be
    # filtered out of words_full while still valid on the image.
    left_keep = bx0
    right_keep = bx1
    belonging_x: list[tuple[int, int]] = []
    masked_outside: list[tuple[int, int, int, int]] = []
    for wx0, wy0, wx1, wy1 in words_full:
        if wy1 < cy0 or wy0 > cy1 or wx1 < cx0 or wx0 > cx1:
            continue
        wcx = 0.5 * (wx0 + wx1)
        if bx0 <= wcx <= bx1:
            left_keep = min(left_keep, wx0)
            right_keep = max(right_keep, wx1)
            belonging_x.append((wx0, wx1))
        else:
            masked_outside.append((wx0, wy0, wx1, wy1))

    for wx0, wy0, wx1, wy1 in masked_outside:
        mx0 = max(0, wx0 - cx0 - seam_margin)
        my0 = max(0, wy0 - cy0 - seam_margin)
        mx1 = min(crop.shape[1], wx1 - cx0 + seam_margin)
        my1 = min(crop.shape[0], wy1 - cy0 + seam_margin)
        if mx1 > mx0 and my1 > my0:
            crop[my0:my1, mx0:mx1] = bg_bgr

    # Tighten isolated sparse header/footer strips (e.g., standalone page numbers)
    # so detectors don't run on panoramic empty strips; otherwise only trim outer reach.
    is_narrow_isolated = False
    if belonging_x and (bx1 - bx0) >= fw * 0.90 and (by1 - by0) < max(260, med_h_full * 10.0) and len(belonging_x) <= 4:
        words_left = min(x0 for x0, _ in belonging_x)
        words_right = max(x1 for _, x1 in belonging_x)
        if (words_right - words_left) < (bx1 - bx0) * 0.45:
            tight_x0 = max(0, words_left - reach)
            tight_x1 = min(fw, words_right + reach)
            if tight_x1 > tight_x0 + 4:
                crop = full_bgr[cy0:cy1, tight_x0:tight_x1].copy()
                bg_bgr = _paper_fill_color(crop)
                cx0, cx1 = tight_x0, tight_x1
                is_narrow_isolated = True
    if not is_narrow_isolated:
        trim_left = max(0, left_keep - seam_margin - cx0)
        trim_right = max(0, cx1 - (right_keep + seam_margin))
        if trim_left > 0:
            crop[:, :trim_left] = bg_bgr
        if trim_right > 0:
            crop[:, crop.shape[1] - trim_right :] = bg_bgr

    if sibling_blocks:
        own_x0 = max(0, bx0 - cx0)
        own_y0 = max(0, by0 - cy0)
        own_x1 = min(crop.shape[1], bx1 - cx0)
        own_y1 = min(crop.shape[0], by1 - cy0)
        erase_mask = np.zeros(crop.shape[:2], dtype=bool)
        for sx0, sy0, sx1, sy1, sx_is_visual in sibling_blocks:
            if mask_interior and sx_is_visual:
                continue
            mx0 = max(0, sx0 - cx0 - seam_margin)
            my0 = max(0, sy0 - cy0 - seam_margin)
            mx1 = min(crop.shape[1], sx1 - cx0 + seam_margin)
            my1 = min(crop.shape[0], sy1 - cy0 + seam_margin)
            if mx1 > mx0 and my1 > my0:
                erase_mask[my0:my1, mx0:mx1] = True
        if not mask_interior and own_x1 > own_x0 and own_y1 > own_y0:
            # Never clip pixels belonging strictly to the target block's core box.
            erase_mask[own_y0:own_y1, own_x0:own_x1] = False
        if np.any(erase_mask):
            crop[erase_mask] = bg_bgr

    pad_x = pad
    pad_y = pad
    if min_canvas > 0:
        if crop.shape[1] + 2 * pad_x < min_canvas:
            pad_x = max(pad_x, (min_canvas - crop.shape[1] + 1) // 2)
        if crop.shape[0] + 2 * pad_y < min_canvas:
            pad_y = max(pad_y, (min_canvas - crop.shape[0] + 1) // 2)

    padded = cv2.copyMakeBorder(
        crop, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_CONSTANT, value=bg_bgr
    )
    return padded, float(cx0 - pad_x), float(cy0 - pad_y)


def _scale_element(node: OcrElement, factor: float) -> OcrElement:
    if node.bbox is not None:
        node.bbox = BoundingBox(
            left=node.bbox.left * factor,
            top=node.bbox.top * factor,
            right=node.bbox.right * factor,
            bottom=node.bbox.bottom * factor,
        )
    if node.poly is not None:
        node.poly = [(px * factor, py * factor) for px, py in node.poly]
    for child in node.children:
        _scale_element(child, factor)
    return node


def _shift_element(
    node: OcrElement, dx: float, dy: float, max_w: float, max_h: float
) -> OcrElement:
    if node.bbox is not None:
        left = max(0.0, min(max_w, node.bbox.left + dx))
        top = max(0.0, min(max_h, node.bbox.top + dy))
        right = max(left, min(max_w, node.bbox.right + dx))
        bottom = max(top, min(max_h, node.bbox.bottom + dy))
        node.bbox = BoundingBox(left=left, top=top, right=right, bottom=bottom)
    if node.poly is not None:
        node.poly = [
            (max(0.0, min(max_w, px + dx)), max(0.0, min(max_h, py + dy)))
            for px, py in node.poly
        ]
    for child in node.children:
        _shift_element(child, dx, dy, max_w, max_h)
    return node


def _read_page_image(input_file: Path) -> tuple[np.ndarray, float]:
    with Image.open(input_file) as pil_im:
        dpi_info = pil_im.info.get("dpi", (300.0, 300.0))
        dpi = float(dpi_info[0] if isinstance(dpi_info, tuple) else dpi_info) or 300.0
        rgb = np.asarray(pil_im.convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), dpi


def _is_tabular_block(
    block: tuple[int, int, int, int],
    words_full: list[tuple[int, int, int, int]],
    med_h_full: float,
) -> bool:
    bx0, by0, bx1, by1 = block
    sub_words = [
        (wx0, wy0, wx1, wy1, "word")
        for wx0, wy0, wx1, wy1 in words_full
        if min(bx1, wx1) - max(bx0, wx0) > 0.5 * (wx1 - wx0)
        and min(by1, wy1) - max(by0, wy0) > 0.5 * (wy1 - wy0)
    ]
    if len(sub_words) < 4:
        return False
    rows = _cluster_rows(sub_words, med_h_full)
    segs = _row_segments(rows, med_h_full)
    return _looks_tabular(segs, rows, [], med_h_full)


def _psm_for_block(
    label: str | None,
    block: tuple[int, int, int, int],
    fw: int,
    words_full: list[tuple[int, int, int, int]],
    med_h_full: float,
) -> int | None:
    if label == "chart":
        return 3
    if label in {"image", "seal"}:
        return None
    if label is not None:
        return 6
    bx0, _, bx1, _ = block
    is_narrow_prose = (bx1 - bx0) < fw * 0.90 and not _is_tabular_block(
        block, words_full, med_h_full
    )
    return 6 if is_narrow_prose else None


def _extract_table_rows(tree: OcrElement | None) -> list[list[str]]:
    """Reconstruct aligned cell rows from OCR word boxes inside a table region."""
    if tree is None:
        return []
    tokens: list[tuple[float, float, float, float, str]] = []
    for word in tree.iter_by_class(OcrClass.WORD):
        bbox = getattr(word, "bbox", None)
        txt = (getattr(word, "text", None) or word.get_text_recursive() or "").strip()
        if bbox is None or not txt:
            continue
        tokens.append((float(bbox.left), float(bbox.top), float(bbox.right), float(bbox.bottom), txt))
    if len(tokens) < 2:
        return []
    heights = sorted(max(4.0, b[3] - b[1]) for b in tokens)
    med_h = heights[len(heights) // 2]

    # Cluster words into visual horizontal lines.
    row_groups: list[list] = []
    for tok in sorted(tokens, key=lambda t: ((t[1] + t[3]) * 0.5, t[0])):
        cy = (tok[1] + tok[3]) * 0.5
        if row_groups and abs(cy - row_groups[-1][0]) <= med_h * 0.65:
            row_groups[-1][1].append(tok)
            row_groups[-1][0] = sum((p[1] + p[3]) * 0.5 for p in row_groups[-1][1]) / len(
                row_groups[-1][1]
            )
        else:
            row_groups.append([cy, [tok]])
    if len(row_groups) < 2:
        return []

    # Merge tightly spaced words on each line into cells split by wider gaps (> 1.8 * med_h).
    cell_rows: list[list[tuple[float, str]]] = []
    all_x_starts: list[float] = []
    for _, line_words in row_groups:
        line_words.sort(key=lambda t: t[0])
        cells: list[tuple[float, float, list[str]]] = [
            (line_words[0][0], line_words[0][2], [line_words[0][4]])
        ]
        for wx0, _, wx1, _, wtxt in line_words[1:]:
            prev_x0, prev_x1, parts = cells[-1]
            if wx0 - prev_x1 <= med_h * 1.8:
                parts.append(wtxt)
                cells[-1] = (prev_x0, max(prev_x1, wx1), parts)
            else:
                cells.append((wx0, wx1, [wtxt]))
        row_cells = [(cx0, " ".join(parts).strip()) for cx0, _, parts in cells if parts]
        if row_cells:
            cell_rows.append(row_cells)
            all_x_starts.extend(cx0 for cx0, _ in row_cells)

    if len(cell_rows) < 2 or not all_x_starts:
        return []
    # Cluster cell left positions into table column anchors.
    anchors: list[float] = []
    col_tol = max(18.0, med_h * 2.2)
    for x in sorted(all_x_starts):
        placed = False
        for idx, anchor in enumerate(anchors):
            if abs(x - anchor) <= col_tol:
                anchors[idx] = (anchor + x) * 0.5
                placed = True
                break
        if not placed:
            anchors.append(x)
    anchors.sort()
    if len(anchors) < 2 or sum(len(r) >= 2 for r in cell_rows) < 2:
        return []

    grid: list[list[str]] = []
    for row_cells in cell_rows:
        out_row = [""] * len(anchors)
        for cx0, ctxt in row_cells:
            col_idx = min(range(len(anchors)), key=lambda idx: abs(anchors[idx] - cx0))
            out_row[col_idx] = (out_row[col_idx] + " " + ctxt).strip() if out_row[col_idx] else ctxt
        if any(out_row):
            grid.append(out_row)
    return grid


def _record_page_structure(page_number: int, items: list[dict]) -> None:
    """Persist structured per-page OCR blocks for bookmarks and Markdown export when requested."""
    raw_dir = os.environ.get("TEXTBOOK_SCANNER_STRUCTURED_DIR", "").strip()
    if not raw_dir or page_number < 0:
        return
    try:
        out_dir = Path(raw_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / f"page_{int(page_number):06d}.json"
        tmp = out_dir / f".tmp-{uuid.uuid4().hex}.json"
        tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)
    except OSError:
        pass


def _generate_layout_ocr(
    input_file: Path,
    options,
    page_number: int,
    run_single,
    *,
    skip_image_blocks: bool = False,
    run_region=None,
) -> tuple[OcrElement, str]:
    """Run OCR using semantic (PP-DocLayoutV4) or geometric region cropping.

    When ``run_region`` is provided (RapidOCR), cropped layout regions are
    passed directly as in-memory PIL images instead of being written to
    temporary PNG files and reopened. This avoids PNG encode/decode and disk
    I/O while producing the same pixels, metadata DPI and OCR output.
    """
    full_bgr, dpi = _read_page_image(input_file)
    fh, fw = full_bgr.shape[:2]
    dl_blocks, blocks, words_full, med_h_full = _detect_layout_plan(full_bgr)
    has_columns = bool(dl_blocks) or any(
        (bx1 - bx0) < fw * 0.90 for (bx0, _, bx1, _) in blocks
    )
    collect_structure = bool(
        os.environ.get("TEXTBOOK_SCANNER_STRUCTURED_DIR", "").strip()
    )

    if not has_columns or len(blocks) <= 1:
        tree, txt = run_single(input_file, options, page_number, None, dpi)
        if collect_structure and txt and txt.strip():
            lbl = dl_blocks[0].label if dl_blocks else "text"
            entry: dict = {"label": lbl, "text": txt.strip()}
            if lbl == "table":
                rows = _extract_table_rows(tree)
                if rows:
                    entry["table_rows"] = rows
            _record_page_structure(page_number, [entry])
        return tree, txt

    all_siblings = (
        [(b.bbox[0], b.bbox[1], b.bbox[2], b.bbox[3], b.is_visual) for b in dl_blocks]
        if dl_blocks
        else None
    )

    temp_ctx = (
        tempfile.TemporaryDirectory()
        if run_region is None
        else contextlib.nullcontext()
    )
    with temp_ctx as td:
        td_path = Path(td) if td is not None else None
        page_children: list[OcrElement] = []
        text_parts: list[str] = []
        structured_items: list[dict] = []
        for idx, block in enumerate(blocks):
            dl_blk = dl_blocks[idx] if dl_blocks else None
            if (
                skip_image_blocks
                and dl_blk
                and dl_blk.label
                in {
                    "image",
                    "seal",
                    "header_image",
                    "footer_image",
                }
            ):
                continue
            siblings = (
                [s for j, s in enumerate(all_siblings) if j != idx]
                if all_siblings is not None
                else None
            )
            is_art_crop = bool(dl_blk and dl_blk.label in {"image", "chart", "seal"})
            padded, dx, dy = _crop_region_image(
                full_bgr,
                block,
                words_full,
                med_h_full,
                dpi=dpi,
                sibling_blocks=siblings,
                mask_interior=is_art_crop,
            )
            crop_pil = Image.fromarray(cv2.cvtColor(padded, cv2.COLOR_BGR2RGB))
            if run_region is not None:
                region_tree, blk_txt = run_region(crop_pil, options, page_number, dpi)
            else:
                crop_img = td_path / f"blk_{idx}.png"
                crop_pil.save(crop_img, dpi=(dpi, dpi))
                psm = _psm_for_block(
                    dl_blk.label if dl_blk else None, block, fw, words_full, med_h_full
                )
                region_tree, blk_txt = run_single(
                    crop_img, options, page_number, psm, dpi
                )
            for child in region_tree.children:
                _shift_element(child, dx, dy, float(fw), float(fh))
                page_children.append(child)
            if blk_txt and blk_txt.strip():
                cleaned_blk = blk_txt.strip()
                text_parts.append(cleaned_blk)
                if collect_structure:
                    lbl = dl_blk.label if dl_blk else "text"
                    entry = {"label": lbl, "text": cleaned_blk}
                    if lbl == "table":
                        rows = _extract_table_rows(region_tree)
                        if rows:
                            entry["table_rows"] = rows
                    structured_items.append(entry)

    if collect_structure:
        _record_page_structure(page_number, structured_items)

    root = OcrElement(
        ocr_class=OcrClass.PAGE,
        bbox=BoundingBox(left=0.0, top=0.0, right=float(fw), bottom=float(fh)),
        dpi=dpi,
        page_number=page_number,
        children=page_children,
    )
    return root, "\n\n".join(text_parts)


def _with_tesseract_psm(options, psm: int):
    if options is None or not hasattr(options, "tesseract"):
        return options
    if getattr(options.tesseract, "pagesegmode", None) is not None:
        return options
    if hasattr(options, "model_copy") and hasattr(options.tesseract, "model_copy"):
        tess = options.tesseract.model_copy(update={"pagesegmode": psm})
        return options.model_copy(update={"tesseract": tess})
    cloned = copy.copy(options)
    cloned.tesseract = copy.copy(options.tesseract)
    cloned.tesseract.pagesegmode = psm
    return cloned


def _run_tesseract_single(
    image_path: Path,
    options,
    page_number: int = 0,
    psm_override: int | bool | None = None,
    dpi: float = 300.0,
) -> tuple[OcrElement, str]:
    if psm_override is True:
        effective_opts = _with_tesseract_psm(options, 6)
    elif psm_override:
        effective_opts = _with_tesseract_psm(options, int(psm_override))
    else:
        effective_opts = options
    upscale = min(2.5, 300.0 / max(72.0, dpi)) if 0 < dpi < 220.0 else 1.0
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        target_image = image_path
        if upscale > 1.05:
            with Image.open(image_path) as im:
                new_size = (
                    max(1, int(round(im.width * upscale))),
                    max(1, int(round(im.height * upscale))),
                )
                up_im = im.resize(new_size, Image.Resampling.BICUBIC)
                target_image = td_path / "upscaled.png"
                up_im.save(target_image, dpi=(dpi * upscale, dpi * upscale))
        hocr_p, txt_p = td_path / "page.hocr", td_path / "page.txt"
        # Direct plugin/OCRmyPDF calls also need hocr/configs next to tessdata.
        settings.ensure_tessdata()
        TesseractOcrEngine.generate_hocr(target_image, hocr_p, txt_p, effective_opts)
        tree = HocrParser(hocr_p).parse()
        if upscale > 1.05:
            inv = 1.0 / upscale
            _scale_element(tree, inv)
            tree.dpi = dpi
        return tree, txt_p.read_text(encoding="utf-8", errors="replace")


class LayoutTesseractEngine(TesseractOcrEngine):
    """Layout-aware wrapper around TesseractOcrEngine for OCRmyPDF."""

    @staticmethod
    def supports_generate_ocr() -> bool:
        return True

    @staticmethod
    def generate_ocr(
        input_file: Path, options, page_number: int = 0
    ) -> tuple[OcrElement, str]:
        return _generate_layout_ocr(
            input_file,
            options,
            page_number,
            _run_tesseract_single,
            skip_image_blocks=True,
        )


_RAPID_PATCHED = False
_GPU_RAPID_LOCK = gpu.execution_lock()
_GPU_RAPID_ENGINES: dict[object, object] = {}


def _configure_rapidocr_gpu() -> None:
    """Tune RapidOCR thresholds and inject GPU execution providers when available."""
    global _RAPID_PATCHED
    if _RAPID_PATCHED:
        return
    from ocrmypdf.builtin_plugins import rapidocr_ocr
    from ocrmypdf.rapidocr import engine as rapidocr_engine

    config_cls = getattr(rapidocr_ocr, "_EngineConfig", None) or getattr(
        rapidocr_ocr, "EngineConfig", None
    )
    if config_cls is None:
        return
    original_params = config_cls.rapidocr_params
    original_get_engine = rapidocr_ocr._get_engine
    if not getattr(rapidocr_engine, "_textbook_scanner_compile_locked", False):
        # RapidOcrEngine.generate_ocr() calls engine.py's thread-local
        # _get_engine(), which builds engines through this module-level
        # _create_engine(). Wrap the actual creation so CoreML compiles (and
        # model downloads) are serialized across worker processes; the
        # wrapper is reentrant, so shared_gpu_engine's lock nests safely.
        original_create_engine = rapidocr_engine._create_engine

        def locked_create_engine(config):
            with gpu.coreml_compile_lock():
                return original_create_engine(config)

        rapidocr_engine._create_engine = locked_create_engine
        rapidocr_ocr._create_engine = locked_create_engine
        rapidocr_engine._textbook_scanner_compile_locked = True

    def patched_rapidocr_params(self, rapidocr):
        params = original_params(self, rapidocr)
        # Default PP-OCRv6 Det.box_thresh (0.5) drops curled/low-contrast
        # margin/prose lines near textbook spines; 0.3 recovers them cleanly.
        params["Det.box_thresh"] = 0.3
        if getattr(self.rec, "ocr_version", "") == "PP-OCRv6":
            rec_tier = bundled_rapidocr_rec_type() or "medium"
            params["Det.ocr_version"] = rapidocr.OCRVersion("PP-OCRv6")
            params["Det.model_type"] = rapidocr.ModelType("small")
            params["Rec.model_type"] = rapidocr.ModelType(rec_tier)
        if gpu.is_gpu_onnx_active():
            params.pop("EngineConfig.onnxruntime.intra_op_num_threads", None)
            params.pop("EngineConfig.onnxruntime.inter_op_num_threads", None)
            params.update(gpu.rapidocr_provider_params())
        return params

    def shared_gpu_engine(config):
        if not gpu.is_gpu_onnx_active():
            return original_get_engine(config)
        with _GPU_RAPID_LOCK:
            engine = _GPU_RAPID_ENGINES.get(config)
            if engine is None:
                with gpu.coreml_compile_lock():
                    engine = rapidocr_ocr._create_engine(config)
                _GPU_RAPID_ENGINES[config] = engine
            return engine

    config_cls.rapidocr_params = patched_rapidocr_params
    rapidocr_ocr._get_engine = shared_gpu_engine
    # ocrmypdf.rapidocr.engine.read_page() (used by the in-memory region path)
    # calls its own module-level _get_engine, so patch that alias too; otherwise
    # it bypasses the shared engine and the cross-process CoreML compile lock.
    rapidocr_engine._get_engine = shared_gpu_engine
    _RAPID_PATCHED = True


def _png_metadata_dpi(dpi: float) -> float:
    """DPI PIL reports after a PNG save/load round trip with ``dpi=(dpi, dpi)``."""
    return int(float(dpi) / 0.0254 + 0.5) * 0.0254


def _make_rapidocr_wrapper():
    from ocrmypdf.builtin_plugins.rapidocr_ocr import RapidOcrEngine, _engine_config
    from ocrmypdf.rapidocr.engine import PageImage, read_page
    from ocrmypdf.rapidocr.output import ocr_tree_to_text

    _configure_rapidocr_gpu()

    def _run_rapid_single(p: Path, opts, pno: int, _is_prose_column: bool, _dpi: float):
        if gpu.is_gpu_onnx_active():
            with _GPU_RAPID_LOCK:
                return RapidOcrEngine.generate_ocr(p, opts, page_number=pno)
        return RapidOcrEngine.generate_ocr(p, opts, page_number=pno)

    def _run_rapid_region(
        pil_image: Image.Image, opts, pno: int, dpi: float
    ) -> tuple[OcrElement, str]:
        def _ocr_loaded() -> tuple[OcrElement, str]:
            page_image = PageImage(pil_image, _png_metadata_dpi(dpi))
            tree = read_page(
                page_image,
                _engine_config(opts),
                language=opts.languages[0] if opts.languages else None,
                page_number=pno,
            )
            return tree, ocr_tree_to_text(tree)

        if gpu.is_gpu_onnx_active():
            with _GPU_RAPID_LOCK:
                return _ocr_loaded()
        return _ocr_loaded()

    class LayoutRapidOcrEngine(RapidOcrEngine):
        """Layout-aware wrapper around RapidOcrEngine for OCRmyPDF."""

        @staticmethod
        def generate_ocr(
            input_file: Path, options, page_number: int = 0
        ) -> tuple[OcrElement, str]:
            return _generate_layout_ocr(
                input_file,
                options,
                page_number,
                _run_rapid_single,
                run_region=_run_rapid_region,
            )

    return LayoutRapidOcrEngine()


@hookimpl
def get_ocr_engine(options=None):
    """Return layout-aware OCR engine matching the selected engine option."""
    engine = getattr(options, "ocr_engine", "auto") if options is not None else "auto"
    if engine == "rapidocr":
        return _make_rapidocr_wrapper()
    return LayoutTesseractEngine()
