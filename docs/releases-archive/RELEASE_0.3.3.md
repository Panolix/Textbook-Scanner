# Release 0.3.3 — Streamlined UI, quieter page cards, and in-app OCR text preview

Released 2026-12-11. Builds on `0.3.2` with focused desktop UI simplifications that reduce button/badge clutter while surfacing extracted searchable text directly inside page review.

## Highlights

- **Uncluttered review grid (`templates/partials/pages.html`).** Replaced per-card routine provenance pill stacks (`split spread`, `orientation checked`, `leveled lighting`, etc.) with hover tooltips (`title`) so thumbnail cards display only actionable badges (`Excluded`, `Approved`, `No/Little searchable text`, or unresolved warnings).
- **1-click book creation & simplified controls (`templates/index.html`, `templates/project.html`, `routes/projects.py`, `static/app.js`).**
  - Placed **Source folder** first on Home, auto-filled **Title** from the chosen folder name when blank, and added a **Create & process** button alongside **Create book**.
  - Streamlined project controls around one primary **Process book** action (tucking import-only and single-step jobs under collapsible `More processing & OCR options` / `Single-step tools`).
  - Removed the legacy DocFetcher hint and added an origin-locked **Open output folder** button in the Output card (`desktop_bridge.DesktopAPI.open_folder`).
- **Extracted PDF text preview (`templates/base.html`, `routes/pages.py`, `static/style.css`).** Clicking any processed page thumbnail now includes a collapsible **Extracted PDF text** box inside the review dialog showing the live text extracted from `book.pdf` for that page.

## Verification

- `uv lock`, `ruff check src tests desktop.py`, and `136/136` unit, corpus, UI route/bridge, layout, calibration, and spread-regression tests pass (`TEXTBOOK_SCANNER_CORPUS=1`, `TEXTBOOK_SCANNER_REGRESSION=1`, `117.815s`).
