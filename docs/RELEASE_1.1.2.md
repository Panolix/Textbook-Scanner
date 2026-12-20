# Textbook Scanner v1.1.2

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - shared locked RapidOCR engine for in-memory region OCR

This release rolls up everything in v1.1.1 (Windows DirectML and macOS CoreML OCR/import speedups, in-memory layout-region OCR, CoreML model-cache safety and audit fixes) plus one follow-up correctness/performance fix:

- **Shared locked RapidOCR engine for in-memory layout regions.** `ocrmypdf.rapidocr.engine.read_page()` resolves engines through its own module-level `_get_engine`, which previously bypassed the shared-engine patch used by `rapidocr_ocr`. The OCR plugin now patches that alias to the shared, locked engine as well, so the in-memory layout-region path reuses the process's single RapidOCR engine (and the cross-process CoreML compile lock) instead of building a second thread-local engine. Single-pass pages and multi-region pages now share the same engine and serialization. A regression test asserts both paths return one locked engine instance. No thresholds, models, OCR text, PDF text or rendered page pixels change.

### Included from v1.1.1

- Faster Windows DirectML OCR (VRAM-sized OCRmyPDF worker processes: 2/3/5/6 workers at 8/12/16/24 GB) and import orientation (up to 4 spawn workers for batches of 6+ photos); in-memory layout crops; ONNX Runtime memory-pattern tuning for DirectML RapidOCR. Real 19-page book OCR: 45.5 s (2 threads) -> 24.7 s (6 processes) -> 19.3 s with in-memory crops, with byte-identical sidecar/structured JSON and identical PDF text/pixels; 10-photo full pipeline 114.0 -> 67.0 s (1.70x); 22-photo orientation 22.7 -> 12.2 s (1.86x).
- Faster macOS CoreML OCR (3 OCRmyPDF worker processes) and import orientation (3-process spawn pool), `CPUAndGPU` default CoreML compute units, and serialized CoreML model compilation across worker processes (`gpu.coreml_compile_lock()`) with cleanup of incomplete cache packages missing `Manifest.json`.
- Deep-audit follow-ups (`FileProgress.disable` honored, dead-code/typing/mediabox cleanups) and macOS large-warp test tolerance stabilization. No quality gates, OCR/layout/dewarp/preprocess thresholds or model weights were changed.

## Verification

- Release CI `Scanner regressions` passed on Windows, Linux and macOS Apple Silicon (CoreML), including the macOS corpus OCR test that previously failed on a fresh shared CoreML cache.
- Windows source suite: **291 tests OK (skipped=3)**; `ruff check src tests desktop.py` and `node --check src/textbook_scanner/static/app.js` clean.
- Windows single-file payload rebuilt; installer install/upgrade/uninstall smoke passed; macOS/Linux packages are built by the tag-triggered release workflows.

## Installers

- Windows x64: `TextbookScanner-1.1.2-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.2_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.2_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.
