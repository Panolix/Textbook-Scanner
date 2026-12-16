# Release 0.3.0 — DirectML GPU acceleration, PP-DocLayoutV4 layout OCR, and robustness hardening

Released 2026-12-10. Local Windows desktop, GPU-accelerated by default via `onnxruntime-directml` with automatic CPU fallback.

## Highlights

- **Windows DirectML GPU default (`textbook_scanner.gpu`).** Ships `onnxruntime-directml` as the standard Windows runtime so `PP-DocLayoutV4`, `UVDoc_grid`, and `RapidOCR` run on DirectML-capable GPUs out of the box (2.76x faster OCR on RTX 4090 vs forced CPU) while falling back cleanly to `CPUExecutionProvider` (`TEXTBOOK_SCANNER_FORCE_CPU=1` or CPU-only systems) under a shared cross-module GPU execution lock.
- **Semantic layout detection & column-coherent OCR (`PP-DocLayoutV4`).** Integrates pinned `PP-DocLayoutV4.onnx` with S2R topological ordering plus column-coherent band splitting, overlap valley trimming, sibling-region masking, and RapidOCR `Det.box_thresh = 0.3` (recovering curled spine lines missed at `0.5`). Pure artwork blocks are skipped on Tesseract to avoid halftone photo noise while diagram/map labels are preserved on RapidOCR.
- **Image processing & output quality.** Adds artwork-friendly soft-flatbed lighting + 1D inner-spine shadow recovery without halos, decoupled degree-2 / gated degree-3 asymmetric spine-curl fitting (`smart_dewarp`) with crisp stroke restoration, effective DPI / blur telemetry at import, and conservative de-hyphenation (`book.txt`).
- **Reliability & audit hardening (`AUD-01`–`AUD-20`).** Enables SQLite WAL + `user_version` migrations + column allowlisting, bounded `JobManager.wait_idle` shutdown and single-instance lock cleanup, rotating log files, `%LOCALAPPDATA%` read-only frozen fallback, modular FastAPI `routes/` with temporary backup-zip cleanup, bounded `history/pdf/` retention (5 newest), and `ruff` + `pip-audit` CI gates.

## Verification

- **Source & regression suite:** 132/132 unit, corpus, layout, calibration, and spread-regression tests pass (`TEXTBOOK_SCANNER_CORPUS=1`, `TEXTBOOK_SCANNER_REGRESSION=1`, `89.776s`).
- **Real 10-page spread benchmark (`ownCloud\Test`, 400 DPI):**
  - RapidOCR DirectML: `101.191s` total (`44.645s` OCR vs `98.121s` in `v0.2.5`), `28,779` chars, `0` wrapped soft hyphens in `book.txt`.
  - Tesseract (`DirectML` layout + clean image handling): `81.655s` total (`27.621s` OCR), `26,657` chars, `0` wrapped soft hyphens.
- **Static & security checks:** `ruff check src tests desktop.py` passes cleanly; `pip-audit` reports zero known dependency vulnerabilities.
