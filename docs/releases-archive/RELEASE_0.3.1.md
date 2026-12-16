# Release 0.3.1 — Reliable orientation detection, single-cover preservation, and desk-border spread rectification

Released 2026-12-11. Patch release hardening real-world camera captures across colored desks, dark full-bleed photo spreads, closed book covers, orientation scoring, and multi-column PDF OCR.

## Highlights

- **Accurate `RapidOCR` orientation detection (`pipeline/orientation.py`).** Replaced blind trust in Tesseract OSD `180°` flips (which mis-rotated upright textbook spreads upside down) with bundled `RapidOCR` angle scoring that filters out vertically oriented margin boxes and falls back to upright-vs-inverted verification when OSD is unsure (`131/131` spreads verified upright).
- **Single-cover preservation & clean rectangular framing (`pipeline/spread.py`, `pipeline/page_geometry.py`, `pipeline/import_images.py`).** Added `detect_single_cover_quad()` so closed portrait books and standalone covers stay unsplit (`1` page instead of `2`), improved `grabcut_book_mask` Lab border separation so desk shadows don't pull bottom corners diagonally, and added median-trimmed outer edge line fitting (`78°–102°`) with clean sequential `1..N` post-import numbering.
- **No more distorted spread warps + full-bleed dark photo spreads (`pipeline/spread.py`, `pipeline/preprocess.py`, `pipeline/import_images.py`).**
  - Enforced strict corner-angle (`78°–102°`), opposite-edge taper (`>= 0.86` width / `>= 0.84` height), left/right symmetry, and gutter-continuity checks in `_quad_ok` / `_quads_from_mask`, and removed reckless `convexHull` force-fits.
  - Added multi-slice `±4.5°` chromatic desk-border fitting (`_find_desk_spread_quads`) plus dark spine-valley crease detection (`find_spine_x`) and conservative desk trimming (`_trim_desk_box`), cleanly framing tinted/yellow pages and full-bleed dark photo spreads right down the book spine without affecting dark book cradles.
- **Offline readability guard & missed-block OCR recovery (`pipeline/smart_dewarp.py`, `ocr_layout.py`, `templates/project.html`).** Prefer bundled `RapidOCR` in `smart_dewarp` when offline models are present and tuned native token retention (`0.95`) so valid baseline curl corrections are no longer falsely rejected; added `_recover_uncovered_text_blocks()` after `PP-DocLayoutV4` so omitted word blocks on rasterized pages are preserved in column-coherent reading order.

## Verification

- **Static & full test suite:** `ruff check src tests desktop.py` passes cleanly; `134/134` unit, corpus, layout, calibration, and spread-regression tests pass (`TEXTBOOK_SCANNER_CORPUS=1`, `TEXTBOOK_SCANNER_REGRESSION=1`, `124.280s`).
- **Real camera spread benchmark (`Entdecken und Verstehen 9-10`, 8 challenging spreads: cover, yellow TOC, dark photo spreads, curved prose, tiny bibliography):**
  - Pages rectified cleanly: `15/15` (vs `6/16` in `0.3.0`), `0` `low_edge_confidence` flags (down from `6`), `0` `orientation_review` flags (down from `16`).
  - Searchable PDF text: `47,657` chars / `418` German umlauts (vs `46,239` chars / `407` umlauts in `0.3.0`).
