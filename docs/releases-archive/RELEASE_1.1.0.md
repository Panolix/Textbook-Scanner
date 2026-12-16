# Release 1.1.0 — Offline Inter, open-book app icon, PDF bookmarks, Markdown export, fast orientation & visual OCR compare

Released 2026-12-12. Builds on `1.0.0` with unified desktop branding, offline variable `Inter` typography, faster multi-spread orientation checking, adjustable lighting/glare cleanup, clickable PDF chapter bookmarks, structured Markdown export, and an interactive side-by-side OCR comparison viewer.

## Highlights

- **Bundled offline `Inter` & unified open-book icon (`static/fonts/`, `assets/TextbookScanner.ico`, `desktop.py`, `templates/base.html`).**
  - Bundled `InterVariable.woff2` (`@font-face` in `static/style.css`, SIL OFL 1.1) for crisp UI typography and tabular numerals offline.
  - Replaced the placeholder "TS" icon with an antialiased multi-resolution (`16–256 px`) open-book + cyan scan-beam `TextbookScanner.ico`, matching `static/favicon.svg`, splash emblem, and `webview.start(..., icon=...)` window/taskbar branding.
- **Auto PDF chapter bookmarks & structured Markdown export (`ocr_layout.py`, `pipeline/ocr.py`, `routes/projects.py`).**
  - Automatically turns `PP-DocLayoutV4` headings (`doc_title`, `paragraph_title`) into clickable PDF outline bookmarks in `<Book Title>.pdf`.
  - Added an optional **Export structured Markdown (`.md`)** toggle writing `<Book Title>.md` with headings, reading-order paragraphs, blockquotes, italic captions, and Markdown pipe tables reconstructed from OCR word boxes (including auto-export alongside `<Book Title>.pdf`).
- **Faster big-book orientation checking (`pipeline/orientation.py`, `pipeline/import_images.py`).**
  - Added `quick_verify_rotation()` + 10-page sampling for books with `> 12` photos so strongly aligned books verify remaining pages in a single RapidOCR pass while still falling back to full multi-angle detection on outliers.
- **Lighting/gutter strength slider & overhead glare reduction (`db.py`, `pipeline/preprocess.py`, `templates/project.html`).**
  - Added **Lighting & gutter whitening** (`25–100%`, default `75%`) and **Reduce overhead glare** (`reduce_glare()`) to recover dark ink strokes dimmed under glossy specular glare without affecting normal photos.
- **Side-by-side Compare OCR viewer (`pipeline/compare.py`, `templates/project.html`, `static/app.js`).**
  - Replaced the bare character-count table with smart content-page sampling, optional 1-click **Use flagged**, engine summary cards (words, characters, speed, recommendation), and interactive per-page 3-pane visual comparison (page image + Neural OCR + Classic Tesseract transcripts side by side).

## Verification

- `uv lock`, `uv sync --locked`, `node --check src/textbook_scanner/static/app.js`, `uvx ruff check src tests desktop.py`: **All checks passed**.
- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`: **147 tests ran** (`144` passed, `3` opt-in local fixture/corpus skipped).
