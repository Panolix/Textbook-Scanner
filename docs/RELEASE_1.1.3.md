# Textbook Scanner v1.1.3

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - updated bundled Fujifilm tether engine

This release rolls up everything in v1.1.2 (shared locked RapidOCR engine for in-memory region OCR, Windows DirectML and macOS CoreML OCR/import speedups, in-memory layout-region OCR, CoreML model-cache safety and audit fixes) and refreshes the bundled `fuji-tether` wheel used by the **Camera** tab:

- **Automatic single-page detection in the bundled tether engine.** The bundled `fuji-tether` 1.0.0 wheel is now built from the combined book engine: two-page spreads and single pages are recognised automatically, the legacy separate `single_page` profile is removed, and legacy profile ids resolve to `book`. Single pages and two-page spreads work out of the box with no Spread mode switch.
- **Engine-owned model catalog and architecture hardening.** The refreshed wheel adds the generic `ModelProvider` model catalog hook, engine-owned model specs, a centralized default detection profile (`book`) and detection-engine/core import-boundary checks. The Camera tab integration (`CameraManager`, raw USB/WPD and raw Wi-Fi transports) is unchanged and verified against the bundled wheel.
- **No processing changes.** OCR, layout, dewarp, preprocessing, PDF output behavior, thresholds and models are identical to v1.1.2.

## Verification

- Windows source suite: **291 tests OK (skipped=3)**; `ruff check src tests desktop.py` and `node --check src/textbook_scanner/static/app.js` clean.
- GitHub CI `Scanner regressions` passed on Windows, Linux and macOS Apple Silicon (CoreML) for the wheel-sync commit before tagging.
- macOS/Linux packages are built by the tag-triggered release workflows alongside the Windows installer.

## Installers

- Windows x64: `TextbookScanner-1.1.3-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.3_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.3_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.
