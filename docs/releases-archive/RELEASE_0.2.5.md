# Release 0.2.5 — layout-aware multi-column OCR

Released 2026-12-07. Local Windows, CPU, offline. Adds general layout-aware OCR region detection so multi-column textbook spreads, sidebars, and pages with gutter line numbers read cleanly column-by-column in both the PDF text layer and `book.txt` while keeping normal single-column block text untouched.

## Highlights

- **Hybrid Layout-Aware OCR (`textbook_scanner.ocr_layout`).** Analyzes page structure before OCR via OpenCV (0 MB extra model downloads) for both `Tesseract` and `RapidOCR`:
  - Leaves single-column block pages (`has_columns = False`) on the untouched single-pass OCR path.
  - Preserves full-width headers, timelines, maps, and complex diagrams via full-page band OCR, while cropping side-by-side prose columns and sidebars with paper-matched padding and word-center seam protection.
  - Ignores sparse gutter line numbers (`5, 10, 15, 20, ...`) during column splitting so neighboring columns no longer fuse into single horizontal lines across page gutters.
  - Adapts vertical section spacing above measured inter-line leading (`typical_row_gap`), handles uniform pastel callout boxes cleanly, and leaves short-cell borderless tables un-split so rows read left-to-right.
- **Automatic cache rebuild.** Bumps `ocr_revision` (`pipeline: 4`) so re-running OCR refreshes older multi-column PDF text layers cleanly.

## Verification

- **114/114 source tests pass** (`93.488s`, corpus + private camera fixtures enabled), including new unit and end-to-end PDF stream-order tests for single-column block text, 3-column prose with gutter numbers, pastel boxes, borderless tables, and both OCR engine wrappers.
- **Real five-spread benchmark (`ownCloud\Test` + white-sheet reference):** all 8 regression checks pass (`first_seconds: 73.301s`, `cached_seconds: 1.219s`, `29,129` PDF text characters, `100%` Tesseract sample phrase recall), with clean Column 1 → Column 2 → Column 3 reading order and zero cross-column line merges across pages 4, 5, 7, and 8.
- **Checks:** `ruff check --select E9,F` passes on all modified and new files.
