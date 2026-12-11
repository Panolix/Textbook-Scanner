# Release 1.0.0 — Unified 3-step workspace, desktop polish, full-quality PDFs & faster orientation import

Released 2026-12-11. Builds on `0.3.4` with a cohesive 1.0 UI/UX overhaul, progressive 3-step book workflow, always-maximum PDF image fidelity, faster multi-page orientation checking with live progress reporting, and native desktop polish.

## Highlights

- **Progressive 3-step workspace & streamlined Home (`templates/index.html`, `templates/project.html`, `templates/base.html`).**
  - **Home (`Books`)**: Lists existing books with page-1 miniature cover thumbnails (`db.list_cover_thumbs()`), cleaner status badges, active topbar navigation state, and a focused **New book** flow leading straight into Step 1.
  - **1. Setup & options**: Consolidates every layout, cleanup, OCR engine, white-sheet light calibration, and delete control in one setup panel.
  - **2. Process & Review pages**: Hidden cleanly on unprocessed books until a job starts or pages exist, revealing the live progress bar, activity log, full-width page grid, and **Advanced tools** once pages are ready.
  - **Step 3 Ready banner**: Displays `<Book Title>.pdf` at the top with direct **Save PDF…**, **Open PDF**, backup, and output folder actions once built.
- **Full-clarity PDF output enforced (`templates/settings.html`, `pipeline/preprocess.py`, `routes/projects.py`).**
  - Removed the lower/compact JPEG quality option so every finished book saves at full clarity (`quality=92`, `subsampling=0`).
- **Cohesive typography, spacing & interactive review polish (`static/style.css`, `static/app.js`, `templates/partials/pages.html`).**
  - Normalized font scale, standard weights (`400`/`500`/`600`/`700`), consistent casing (`DPI`, `Auto size`), global file-picker styling, card footer alignment, pill badge spacing, pulsing job indicators, shimmer progress bars, auto-dismissing notifications, styled delete confirmation dialog, interactive draggable crop/split overlays, and hold-`C` compare view.
  - Replaced internal debug flag tags with human-readable labels (`Check edges`, `Check curve`, `Check rotation`, `Edited`, `Ready`, `Needs review`).
- **Book-wide orientation consensus & faster JPEG orientation probing (`pipeline/import_images.py`).**
  - Added book-wide majority consensus (`>= 65%` of confident spreads) so illustrated/low-text review pages keep the book's orientation instead of flipping erratically.
  - Added `load_preview_bgr()` using Pillow `draft()` decoding and live `Checking camera files` / `Checking orientation` / `Importing` progress updates during import.
- **Instant desktop splash & source model fallback (`desktop.py`, `settings.py`, `versions.py`).**
  - Opens an immediate dark splash screen while the local backend boots, reads the source version dynamically from `pyproject.toml`, and falls back to repo-bundled models when running from source with a custom `TEXTBOOK_SCANNER_HOME`.

## Verification

- `uv lock`, `node --check src/textbook_scanner/static/app.js`, `uvx ruff check src tests desktop.py`: **All checks passed**.
- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`: **142 tests ran** (`139` passed, `3` opt-in local fixture/corpus skipped).
