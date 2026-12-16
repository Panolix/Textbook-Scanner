# Release 1.3.1 - Boundary shadow/full-bleed fixes, approval, progress & safe auto-export

Released 2026-12-14. Bug-fix release on `1.3.0` from real textbook batch testing.

## Fixes

- **Page-boundary detection (`pipeline/page_boundary.py`).**
  - Outer silhouette scanning is now shadow-tolerant: darker desk pixels with
    the same hue/chroma are treated as the book's cast shadow instead of page
    content, while brighter warm/cream margins and coloured sidebars remain
    page-like. This removes the wooden desk strip that appeared below most
    pages and restores bottoms that were cut off on full-bleed photo spreads.
  - Dark/full-bleed pages whose page edge has no bright paper inward are now
    accepted when sustained non-background content follows the edge (with a
    luminance floor that still rejects very dark cradle/clamp bars, preserving
    the dark-cradle camera fixture regression).
  - Edge positions snap to smoothed LAB gradient peaks. On a 131-photo / 260-page
    textbook batch: all pages detected, a broken full-bleed spread split/crop
    (37.6% split, right edge at 72.4% frame width) is fixed to 48.3% / 93.7%,
    and 176/260 pages had the bottom desk strip trimmed (>0.5%, median -0.67%).
    Left/right/top outer edges remain unchanged apart from small stack/shadow
    cleanups; the dark-cradle fixture produces identical boundary quads.
- **Approve all flagged / low-text warnings.** OCR `low_text` / `no_text`
  warnings no longer remain in the unresolved flagged count after a page is
  approved individually or via "Approve all flagged". The warning chip stays as
  a neutral informational label on approved pages.
- **Monotonic progress.** Parallel preprocessing reports completed pages as
  `Processed X/N pages` instead of out-of-order page numbers (no more
  `253/260` -> `246/260` jumps); OCR progress counters also ignore out-of-order
  completion values.
- **Safe auto-export (`pipeline/ocr.py`).** Copying finished PDFs/Markdown to
  the configured default output folder never overwrites existing files:
  identical copies are skipped, changed books get numbered versions such as
  `Title (2).pdf`, and `out/export.json` records the actual export path. The UI
  labels it as an auto-export copy that never overwrites existing exports and
  explains numbered versions in Settings.

## Verification

- 207 tests pass with `TEXTBOOK_SCANNER_REGRESSION=1` and
  `TEXTBOOK_SCANNER_CORPUS=1`, including new tests for shadowed desks, dark
  full-bleed spreads, multiple page aspect ratios/backgrounds, approved
  low-text flags, monotonic preprocessing/OCR progress, and non-overwriting
  auto-export.
- `ruff check src tests desktop.py` and `node --check static/app.js` pass.
- End-to-end source run (import, preprocess, PDF, OCR) over 12 problem/sample
  photos / 22 pages verified preserving text and clean crops.

## Known limits

- Thin edges of stacked underlying pages can still show along outer page
  borders on photographed books; manual Trim page margins / Re-crop page remain
  available. No automatic stack trimming was added because it can cut printed
  page borders.
- Deep neural unwarp remains opt-in; existing curl guards are unchanged.
