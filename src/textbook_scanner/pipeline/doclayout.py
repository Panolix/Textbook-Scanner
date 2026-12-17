"""PP-DocLayoutV4 ONNX layout detection and Dual-Relation Reading Order decoding.

Identifies semantic regions (titles, multi-column text, sidebars, formulas,
tables, charts, figures, captions, headers, footnotes, page numbers) and
reconciles local successor relations with global precedence into reading order.
"""

from __future__ import annotations

import heapq
import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from .. import gpu, models, settings

LABELS: tuple[str, ...] = (
    "abstract",
    "algorithm",
    "aside_text",
    "chart",
    "content",
    "display_formula",
    "doc_title",
    "figure_title",
    "footer",
    "footer_image",
    "footnote",
    "formula_number",
    "header",
    "header_image",
    "image",
    "inline_formula",
    "number",
    "paragraph_title",
    "reference",
    "reference_content",
    "seal",
    "table",
    "text",
    "vertical_text",
    "vision_footnote",
)

VISUAL_LABELS: frozenset[str] = frozenset(
    {"image", "chart", "table", "seal", "header_image", "footer_image"}
)
TITLE_LABELS: frozenset[str] = frozenset(
    {"doc_title", "paragraph_title", "figure_title", "table", "display_formula", "algorithm"}
)
MARGIN_LABELS: frozenset[str] = frozenset(
    {"header", "footer", "number", "header_image", "footer_image"}
)

_SESSION_LOCK = gpu.execution_lock()
_SESSION_KEY: tuple[str, tuple[str, ...]] | None = None
_SESSION: ort.InferenceSession | None = None


@dataclass(frozen=True)
class LayoutBlock:
    """One detected layout element in logical reading order."""

    label: str
    score: float
    bbox: tuple[int, int, int, int]
    query_idx: int

    @property
    def is_visual(self) -> bool:
        return self.label in VISUAL_LABELS


def model_file() -> Path:
    return settings.LAYOUT_DIR / "PP-DocLayoutV4.onnx"


def is_available() -> bool:
    return model_file().is_file()


def _verify_model_file(path: Path) -> bool:
    try:
        entries = models.manifest().get("files", [])
        expected = next(
            str(entry["sha256"])
            for entry in entries
            if entry.get("folder") == "layout" and entry.get("name") == path.name
        )
        return models.verify(path, expected)
    except (OSError, StopIteration, KeyError, TypeError):
        return False


def _session() -> ort.InferenceSession:
    global _SESSION, _SESSION_KEY
    path = model_file()
    providers = tuple(gpu.onnx_providers())
    key = (str(path), providers)
    if _SESSION is not None and _SESSION_KEY == key:
        return _SESSION
    if not _verify_model_file(path):
        raise RuntimeError(
            "PP-DocLayoutV4.onnx failed checksum verification; using geometric layout"
        )
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.log_severity_level = 3
    _SESSION = gpu.create_inference_session(path, sess_options=opts)
    _SESSION_KEY = key
    return _SESSION


def bbox_overlap_metrics(
    a: tuple[int, int, int, int], b: tuple[int, int, int, int]
) -> tuple[float, float]:
    """Public wrapper for overlap metrics shared with ocr_layout."""
    return _bbox_overlap_metrics(a, b)


def order_blocks_column_coherent(
    blocks: list["LayoutBlock"], width: float, height: float
) -> list["LayoutBlock"]:
    """Public wrapper for column-coherent reading order."""
    return _order_blocks_column_coherent(blocks, width, height)


def _bbox_overlap_metrics(
    a: tuple[int, int, int, int], b: tuple[int, int, int, int]
) -> tuple[float, float]:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
    if inter <= 0:
        return 0.0, 0.0
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    iou = inter / (area_a + area_b - inter)
    contain = inter / min(area_a, area_b)
    return float(iou), float(contain)


def _priority_key(block: LayoutBlock) -> tuple[float, int]:
    # Within close confidence scores, prefer semantic titles/captions over generic text.
    semantic_bonus = 0.05 if block.label in TITLE_LABELS else 0.0
    return (round(block.score + semantic_bonus, 3), 0 if block.label == "text" else 1)


def _deduplicate_blocks(raw: list[LayoutBlock]) -> list[LayoutBlock]:
    ranked = sorted(raw, key=_priority_key, reverse=True)
    kept: list[LayoutBlock] = []
    for candidate in ranked:
        duplicate = False
        for existing in kept:
            # Never let artwork/figures suppress overlapping captions or text blocks, nor vice versa.
            if (candidate.label in {"image", "chart", "seal"}) != (
                existing.label in {"image", "chart", "seal"}
            ):
                continue
            # Decorative header/footer logos duplicate text headers; suppress if text header already covers them.
            iou, contain = _bbox_overlap_metrics(candidate.bbox, existing.bbox)
            if iou > 0.45 or contain > 0.80:
                duplicate = True
                break
        if not duplicate:
            kept.append(candidate)
    # Suppress header_image/footer_image only when heavily overlapping a kept header/footer.
    text_margins = [b for b in kept if b.label in {"header", "footer"}]
    filtered: list[LayoutBlock] = []
    for blk in kept:
        if blk.label in {"header_image", "footer_image"} and any(
            _bbox_overlap_metrics(blk.bbox, m.bbox)[1] > 0.60 for m in text_margins
        ):
            continue
        filtered.append(blk)
    return filtered


def _suppress_gutter_line_numbers(
    blocks: list[LayoutBlock], width: int, height: int
) -> list[LayoutBlock]:
    body_blocks = [
        b for b in blocks if b.label in {"text", "content", "abstract", "reference_content"}
    ]
    if not body_blocks:
        return blocks
    result: list[LayoutBlock] = []
    for blk in blocks:
        x0, y0, x1, y1 = blk.bbox
        bw, bh = x1 - x0, y1 - y0
        cy = 0.5 * (y0 + y1)
        is_tiny_aside = (
            blk.label in {"aside_text", "number"}
            and bw < width * 0.035
            and bh < height * 0.025
            and 0.12 * height <= cy <= 0.88 * height
        )
        if is_tiny_aside:
            touches_body = any(
                max(bx0 - width * 0.03, x0) <= min(bx1 + width * 0.03, x1)
                and by0 - height * 0.01 <= cy <= by1 + height * 0.01
                for bx0, by0, bx1, by1 in (b.bbox for b in body_blocks)
            )
            if touches_body:
                continue
        result.append(blk)
    return result


def decode_reading_order(
    blocks: list[LayoutBlock], roor: np.ndarray, succ: np.ndarray
) -> list[LayoutBlock]:
    """Order blocks via PP-DocLayoutV4 S2R (global precedence + successor DAG)."""
    n = len(blocks)
    if n <= 1:
        return list(blocks)
    qs = [b.query_idx for b in blocks]
    rel = np.asarray(roor[np.ix_(qs, qs)], dtype=np.float64)
    suc = np.asarray(succ[np.ix_(qs, qs)], dtype=np.float64)
    suc_shift = suc - suc.max(axis=1, keepdims=True)
    suc_exp = np.exp(np.clip(suc_shift, -50.0, 0.0))
    suc_prob = suc_exp / suc_exp.sum(axis=1, keepdims=True)

    # rel[i, j] > 0 predicts i precedes j; sigmoid sum estimates how many blocks follow i.
    prec_score = (1.0 / (1.0 + np.exp(-np.clip(rel, -20.0, 20.0) / 3.0))).sum(axis=1)

    adj: list[list[int]] = [[] for _ in range(n)]
    indeg = [0] * n
    for u in range(n):
        v = int(np.argmax(suc_prob[u]))
        if v != u and suc_prob[u, v] >= 0.55 and rel[u, v] > -2.0:
            adj[u].append(v)
            indeg[v] += 1

    heap: list[tuple[float, int]] = [
        (-float(prec_score[u]), u) for u in range(n) if indeg[u] == 0
    ]
    heapq.heapify(heap)
    order: list[int] = []
    seen: set[int] = set()
    while len(order) < n:
        if not heap:
            rem = max(
                (u for u in range(n) if u not in seen),
                key=lambda u: float(prec_score[u]),
            )
            heapq.heappush(heap, (-float(prec_score[rem]), rem))
        _, u = heapq.heappop(heap)
        if u in seen:
            continue
        seen.add(u)
        order.append(u)
        for v in adj[u]:
            if v not in seen:
                indeg[v] -= 1
                if indeg[v] <= 0:
                    heapq.heappush(heap, (-float(prec_score[v]), v))
    return [blocks[u] for u in order]


def _order_blocks_column_coherent(
    blocks: list[LayoutBlock], width: int, height: int
) -> list[LayoutBlock]:
    """Enforce clean top->bottom column flow so sidebars/captions never interrupt prose."""
    if len(blocks) <= 1:
        return list(blocks)

    rank_map = {id(b): idx for idx, b in enumerate(blocks)}
    top_margins: list[LayoutBlock] = []
    bottom_margins: list[LayoutBlock] = []
    body: list[LayoutBlock] = []
    for blk in blocks:
        x0, y0, x1, y1 = blk.bbox
        bh = y1 - y0
        cy = 0.5 * (y0 + y1)
        is_thin = bh < height * 0.08
        if blk.label in {"header", "number", "header_image"} and is_thin and cy < height * 0.19:
            top_margins.append(blk)
        elif blk.label in {"footer", "number", "footer_image"} and is_thin and cy > height * 0.86:
            bottom_margins.append(blk)
        else:
            body.append(blk)

    top_margins.sort(key=lambda b: (b.bbox[1] // max(12, int(height * 0.015)), b.bbox[0]))
    bottom_margins.sort(key=lambda b: (b.bbox[1], b.bbox[0]))

    tol_x = max(6, int(round(width * 0.008)))
    tol_y = max(6, int(round(height * 0.006)))
    section_gap = max(32, int(round(height * 0.038)))
    inset_figure_labels = {"image", "chart", "seal", "figure_title"}

    def _partition_intervals(
        items: list[LayoutBlock], axis: int, tol: int, min_gap: int = 1
    ) -> list[list[LayoutBlock]]:
        # axis=0 -> horizontal x0..x1 columns; axis=1 -> vertical y0..y1 bands
        spans: list[tuple[int, int, LayoutBlock]] = []
        for it in items:
            s0 = it.bbox[axis]
            s1 = it.bbox[axis + 2]
            if tol > 0:
                shrink = min(tol, max(0, (s1 - s0) // 6)) if (s1 - s0) > tol * 3 else 0
            else:
                shrink = 0
            spans.append((s0 + shrink, s1 - shrink, it))
        spans.sort(key=lambda t: (t[0], t[1]))
        groups: list[list[LayoutBlock]] = []
        cur_end = -1
        cur_items: list[LayoutBlock] = []
        for s0, s1, it in spans:
            if cur_items and (s0 - cur_end) >= min_gap:
                groups.append(cur_items)
                cur_items = [it]
                cur_end = s1
            else:
                cur_items.append(it)
                cur_end = max(cur_end, s1)
        if cur_items:
            groups.append(cur_items)
        return groups

    def _order_zone(items: list[LayoutBlock], depth: int = 0) -> list[LayoutBlock]:
        if len(items) <= 1 or depth > 12:
            return items
        if depth == 0:
            # Separate genuine full-width horizontal row breaks (card grids, banners)
            # cleanly while ignoring normal paragraph/line leading (<3.8% height).
            major_rows = _partition_intervals(items, axis=1, tol=0, min_gap=section_gap)
            if len(major_rows) > 1:
                out: list[LayoutBlock] = []
                for row in major_rows:
                    out.extend(_order_zone(row, depth + 1))
                return out
        x_cols = _partition_intervals(items, axis=0, tol=tol_x)
        if len(x_cols) > 1:
            if (
                len(x_cols) == 2
                and all(b.label in inset_figure_labels for b in x_cols[0])
                and any(
                    b.label in {"text", "content", "abstract", "paragraph_title"}
                    for b in x_cols[1]
                )
            ):
                x_cols = [x_cols[1], x_cols[0]]
            out = []
            for col in x_cols:
                out.extend(_order_zone(col, depth + 1))
            return out
        y_bands = _partition_intervals(items, axis=1, tol=tol_y)
        if len(y_bands) > 1:
            # Coalesce consecutive Y-bands that share clean multi-column gutters so
            # line-level detections beneath a full-width banner/table keep column flow.
            coalesced: list[list[LayoutBlock]] = [y_bands[0]]
            for band in y_bands[1:]:
                combined = [*coalesced[-1], *band]
                if len(_partition_intervals(combined, axis=0, tol=tol_x)) > 1:
                    coalesced[-1] = combined
                else:
                    coalesced.append(band)
            out = []
            for band in coalesced:
                if len(band) < len(items):
                    out.extend(_order_zone(band, depth + 1))
                else:
                    row_snap = max(12, int(round(height * 0.01)))
                    out.extend(
                        sorted(
                            band,
                            key=lambda b: (
                                b.bbox[1] // row_snap,
                                b.bbox[0],
                                rank_map.get(id(b), 0),
                            ),
                        )
                    )
            return out
        # Leaf zone: sort top-to-bottom cleanly, using S2R rank on same-row overlaps.
        row_snap = max(12, int(round(height * 0.01)))
        return sorted(
            items,
            key=lambda b: (b.bbox[1] // row_snap, b.bbox[0], rank_map.get(id(b), 0)),
        )

    return [*top_margins, *_order_zone(body), *bottom_margins]


def _merge_adjacent_column_text(
    blocks: list[LayoutBlock], height: int
) -> list[LayoutBlock]:
    if len(blocks) <= 1:
        return blocks
    merged: list[LayoutBlock] = [blocks[0]]
    max_gap = max(12, int(round(height * 0.015)))
    for nxt in blocks[1:]:
        prev = merged[-1]
        if prev.label != "text" or nxt.label != "text":
            merged.append(nxt)
            continue
        px0, py0, px1, py1 = prev.bbox
        nx0, ny0, nx1, ny1 = nxt.bbox
        pw, nw = max(1, px1 - px0), max(1, nx1 - nx0)
        x_inter = max(0, min(px1, nx1) - max(px0, nx0))
        same_col = (
            x_inter / min(pw, nw) >= 0.80
            and max(pw, nw) / min(pw, nw) <= 1.25
        )
        v_gap = ny0 - py1
        if same_col and -max_gap <= v_gap <= max_gap and ny0 >= py0:
            merged[-1] = LayoutBlock(
                label="text",
                score=min(prev.score, nxt.score),
                bbox=(min(px0, nx0), min(py0, ny0), max(px1, nx1), max(py1, ny1)),
                query_idx=prev.query_idx,
            )
        else:
            merged.append(nxt)
    return merged


def _split_vertical_overlaps(
    blocks: list[LayoutBlock], bgr: np.ndarray
) -> list[LayoutBlock]:
    """Resolve small vertical overlaps between stacked blocks at the whitest row valley."""
    if len(blocks) <= 1 or bgr.size == 0:
        return blocks
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    updated = list(blocks)
    for i in range(len(updated)):
        a = updated[i]
        if a.is_visual:
            continue
        for j in range(len(updated)):
            if i == j:
                continue
            b = updated[j]
            if b.is_visual:
                continue
            ax0, ay0, ax1, ay1 = a.bbox
            bx0, by0, bx1, by1 = b.bbox
            if not (ay0 < by0 < ay1 < by1):
                continue
            x0, x1 = max(ax0, bx0), min(ax1, bx1)
            min_w = min(ax1 - ax0, bx1 - bx0)
            if x1 <= x0 or (x1 - x0) < 0.45 * min_w:
                continue
            ov_h = ay1 - by0
            if ov_h <= 0 or ov_h >= 0.80 * min(ay1 - ay0, by1 - by0):
                continue
            roi = gray[by0:ay1, x0:x1]
            if roi.size == 0:
                continue
            paper = float(np.percentile(roi, 90))
            ink = np.maximum(0.0, paper - roi.astype(np.float32)).mean(axis=1)
            min_ink = float(ink.min())
            quiet = np.flatnonzero(ink <= min_ink + 2.5)
            split_offset = int(round(float(np.median(quiet)))) if quiet.size else ov_h // 2
            split_y = by0 + split_offset
            if split_y - ay0 >= 6 and by1 - (split_y + 1) >= 6:
                a = LayoutBlock(a.label, a.score, (ax0, ay0, ax1, split_y), a.query_idx)
                updated[i] = a
                updated[j] = LayoutBlock(
                    b.label, b.score, (bx0, split_y + 1, bx1, by1), b.query_idx
                )
    return updated


def detect_layout(bgr: np.ndarray) -> list[LayoutBlock] | None:
    """Detect and order textbook layout blocks with PP-DocLayoutV4, or return None."""
    if bgr.size == 0 or not is_available():
        return None
    h, w = bgr.shape[:2]
    if h < 64 or w < 64:
        return None
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    resized = (
        cv2.resize(rgb, (800, 800), interpolation=cv2.INTER_CUBIC).astype(np.float32)
        / 255.0
    )
    blob = np.transpose(resized, (2, 0, 1))[None, ...]
    im_shape = np.array([[800.0, 800.0]], dtype=np.float32)
    scale_factor = np.array([[800.0 / h, 800.0 / w]], dtype=np.float32)

    try:
        with _SESSION_LOCK:
            sess = _session()
            outs = sess.run(
                None,
                {"im_shape": im_shape, "image": blob, "scale_factor": scale_factor},
            )
    except Exception as exc:  # noqa: BLE001 - fall back to geometric XY-cut layout cleanly
        logging.getLogger(__name__).warning(
            "PP-DocLayoutV4 inference failed (%s); falling back to geometric layout",
            exc,
        )
        return None

    boxes = outs[0]
    count = min(int(outs[1][0]), len(boxes))
    q_indices = outs[2][0]
    roor = outs[3][0]
    succ = outs[4][0]

    raw: list[LayoutBlock] = []
    for idx in range(count):
        cid = int(boxes[idx, 0])
        if cid < 0 or cid >= len(LABELS):
            continue
        label = LABELS[cid]
        score = float(boxes[idx, 1])
        min_score = 0.45 if label in TITLE_LABELS | {"image", "chart"} else 0.48
        if score < min_score:
            continue
        pts = boxes[idx, 2:10].reshape(4, 2)
        x0 = max(0, min(w, int(np.floor(pts[:, 0].min()))))
        y0 = max(0, min(h, int(np.floor(pts[:, 1].min()))))
        x1 = max(0, min(w, int(np.ceil(pts[:, 0].max()))))
        y1 = max(0, min(h, int(np.ceil(pts[:, 1].max()))))
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        raw.append(LayoutBlock(label, score, (x0, y0, x1, y1), int(q_indices[idx])))

    if not raw:
        return []
    deduped = _deduplicate_blocks(raw)
    cleaned = _suppress_gutter_line_numbers(deduped, w, h)
    ordered = decode_reading_order(cleaned, roor, succ)
    coherent = _order_blocks_column_coherent(ordered, w, h)
    merged = _merge_adjacent_column_text(coherent, h)
    return _split_vertical_overlaps(merged, bgr)


def has_complex_layout(blocks: list[LayoutBlock], width: int, height: int) -> bool:
    """Return True when the page has multi-column, inset-figure, table, or mixed layout."""
    body = [
        b
        for b in blocks
        if not (
            b.label in MARGIN_LABELS
            and (b.bbox[3] - b.bbox[1]) < height * 0.08
            and (b.bbox[1] < height * 0.14 or b.bbox[3] > height * 0.86)
        )
    ]
    if len(body) <= 1:
        return False
    # If the entire non-margin content is a single table/block, keep single-pass row order.
    non_margin_labels = {b.label for b in body}
    if any(b.label in {"image", "chart"} for b in body) and non_margin_labels - {
        "image",
        "chart",
    }:
        return True
    for i, a in enumerate(body):
        ax0, ay0, ax1, ay1 = a.bbox
        aw, ah = max(1, ax1 - ax0), max(1, ay1 - ay0)
        for b in body[i + 1 :]:
            bx0, by0, bx1, by1 = b.bbox
            bw, bh = max(1, bx1 - bx0), max(1, by1 - by0)
            y_ov = max(0, min(ay1, by1) - max(ay0, by0))
            x_ov = max(0, min(ax1, bx1) - max(ax0, bx0))
            if y_ov >= 0.25 * min(ah, bh) and x_ov < 0.15 * min(aw, bw):
                return True
    return False
