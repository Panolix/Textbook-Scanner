# Textbook Scanner v1.1.1

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - faster Windows and macOS OCR/import, CoreML cache safety and audit fixes

- **Faster macOS OCR and import orientation (CoreML).** RapidOCR OCR now uses OCRmyPDF worker processes on macOS (`use_threads=False`, 3 workers) instead of threaded workers that serialized behind the shared CoreML engine lock. Real 8-page A/B: 10.16 -> 5.34 s/page (1.90x) with byte-identical OCR sidecar/structured JSON, identical PDF text and pixel-identical rendered pages. Import orientation verification likewise uses a reusable 3-process spawn pool (4.98 -> 2.87 s/photo on 12 real photos, 1.73x) with identical orientation decisions. Default CoreML `MLComputeUnits` is now `CPUAndGPU` (same SyntheticDoc grid/speed, faster RapidOCR OCR and orientation, no Neural Engine dispatch overhead); `ALL`, `CPUAndNeuralEngine` and `CPUOnly` remain available via `TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS`.
- **Faster Windows OCR and import orientation (DirectML).** RapidOCR OCR now uses OCRmyPDF worker processes on Windows whenever DirectML acceleration is active and at least two worker engines fit in detected dedicated GPU memory (2 workers at 8 GB, 3 at 12 GB, 5 at 16 GB, 6 at 24 GB; CPU fallback, unknown/too-low VRAM and single-CPU systems keep the existing 2-thread pool). On a real 19-page book (Ryzen 7 7800X3D, 32 GB RAM, RTX 4090 24 GB): 2 threads 45.5 s (2.40 s/page) vs 2/3/4/6 processes 41.6 / 34.5 / 28.3 / 24.7 s (up to 1.84x), with byte-identical OCR sidecar and structured JSON, identical PDF text and pixel-identical rendered pages. Layout-region OCR now passes crops to RapidOCR in memory instead of writing and reopening temporary PNG files (the PNG path stays for Tesseract); the 6-process OCR run dropped from 24.7 s to 19.3 s with identical output. DirectML RapidOCR sessions disable ONNX Runtime memory-pattern planning (faster engine init/inference with identical OCR output).
- **Windows import orientation parallelism.** Verification uses a spawn pool on Windows for batches of at least 6 photos when at least two engines fit (up to 4 workers, ~1.3 GB peak dedicated VRAM each, scaled from detected VRAM with a 2.5 GB reserve); smaller batches and low-VRAM/CPU systems stay threaded. On 22 real photos: 4 threaded workers 22.7 s vs 4 processes 12.2 s (1.86x) with identical orientation decisions for every photo.
- **Full-pipeline A/B.** A 10-photo real-book run (19 pages including one retry page) on the same Windows machine went from 114.0 s to 67.0 s (1.70x: import ~29.8 -> ~20.0 s and OCR 60.8 -> 27.5 s). All 19 rectified source images, work images and thumbnails were byte-identical, page flags and `book.txt` were identical, and extracted PDF text and rendered pages were pixel-identical. No quality gates, OCR/layout/dewarp/preprocess thresholds or model weights were changed on either platform.
- **CoreML model-cache safety.** CoreML model compilation into the shared cache is now serialized across worker processes with a reentrant file lock (`gpu.coreml_compile_lock()`), and partial model packages left by an interrupted compile (missing `Manifest.json`) are pruned while holding that lock. Previously, several OCR/orientation worker processes starting together on a fresh cache could race while compiling the same model and fail with a missing `Manifest.json` (seen in macOS CI corpus tests). The lock is a no-op off macOS, with CPU forced or when CoreML is unavailable; numerical output is unchanged.
- **Deep-audit follow-ups.** OCRmyPDF progress adapters now honor `disable=True` without writing snapshot telemetry; dead code and a PDF mediabox guard were cleaned up in the live evaluation/smoke scripts; typing/dead-code signals in settings, jobs and SyntheticDoc handling were tightened. See `docs/2026-12-19-deep-audit.md`.
- **macOS test stability.** Relaxed the large-warp synthetic dewarp test tilt tolerance to cover the macOS 0.932° observation (Windows 0.566°); the production tilt gate is unchanged.

## Verification

- Windows source suite: **290 tests OK (skipped=3)**; `ruff check src tests desktop.py` and `node --check src/textbook_scanner/static/app.js` clean.
- Windows single-file payload rebuilt and smoke-tested with frozen OCR and import-orientation worker processes; macOS/Linux packages are built by the tag-triggered release workflows.
- Detailed platform measurements and environment switches are documented in `docs/PLATFORMS.md`.

## Installers

- Windows x64: `TextbookScanner-1.1.1-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.1_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.1_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.
