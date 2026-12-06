# Release 0.2.3 — faster CPU pipeline, fixed curl/orientation in releases, streamlined UI

Released 2026-12-06. Local Windows, CPU, offline. Output pixels, page geometry, and OCR text quality are preserved while making processing ~2.65× faster and fixing release-build curl/orientation checks.

## Highlights

- **Fixed curl flattening & auto-orientation in Windows release builds.** `orientation.py` and `smart_dewarp.py` now pass `-c tessedit_create_tsv=1` directly to Tesseract instead of relying on `configs/tsv` (which was absent in GitHub Actions release bundles). RapidOCR fallback is used only when Tesseract or its language data is missing, preventing RapidOCR from overriding Tesseract readability checks on dense small print.
- **2.65× faster CPU pipeline with identical output quality.** Bounded thread pools parallelize spread import (up to 4 workers), page preprocessing (up to 6 workers, or 4 with UVDoc), and 4-angle orientation scoring. Temporary Tesseract guard checks write uncompressed `.bmp` instead of zlib-compressed `.png`, and thumbnails resize from in-memory images without re-decoding saved JPEGs.
- **No more lost settings or hidden spread splitting.** Added **Split double-page spreads** on **New book** (and mapped `German + English` to `deu+eng`), plus an `Unsaved` indicator and automatic saving of pending settings and white-sheet uploads when clicking **Process book**.
- **Streamlined UI & one-click batch approval.** Grouped book setup into clear steps with secondary options collapsed by default, clarified that `book.pdf` builds automatically without manual per-page approval, and added **Approve all flagged** (`POST /api/projects/{id}/pages/approve-all`) to clear advisory flags on preprocessed pages in one click.
- **Cleaner Windows installer upgrades.** `packaging/windows.iss` enables `CloseApplications=yes` so running instances close before upgrading, and checks `HKCU`/`HKLM` uninstall entries in `PrepareToInstall` to remove an earlier installation when changing directories or install scope while preserving `data/` and `projects/`.

## Verification

- **106/106 source tests pass** with both the synthetic OCR corpus and private camera fixture enabled (including 6 new regressions for inline TSV flags, RapidOCR fallback scope, `split_spreads` creation, AJAX settings auto-save, and batch approval).
- **Real five-spread benchmark (`ownCloud\Test` + white-sheet reference):** Import dropped from `47.47 s` to `11.18 s`, Preprocess from `103.97 s` to `33.71 s`, and total Import + Process from `171.92 s` to `64.94 s` — with identical per-page OCR character counts (`29,218` total), `10/10` `orientation_checked`, `13/13` expected phrases retained, and untouched original SHA-256 hashes.
- **Checks:** `ruff check --select E9,F` and `node --check` on `app.js` pass.
