# Release 1.4.9 — Updated `fuji-tether` 0.3.4 (model integrity fix, current in-app icon, Camera/import audit fixes)

This release bundles `fuji-tether` **0.3.4** (up from 0.3.3) and fixes issues found in the post-1.4.8 audit of the installed app and Camera workflow.

## Fixes

- **System health model integrity (installed apps):** The three bundled `fuji-tether` live-vision models — BlazePalm palm detection (`palm_detection_mediapipe_2023feb.onnx`), MediaPipe HandPose (`handpose_estimation_mediapipe_2023feb.onnx`) and DocQuadNet-256 (`docquadnet256-entropia-v4.onnx`) — were embedded under `_MEIPASS/models` but the health check looked in `data/fuji_tether`, showing `Missing/damaged: ...` in 1.4.7/1.4.8. `settings.FUJI_TETHER_DIR` now resolves the bundle's `_MEIPASS/models` directory in frozen builds (source checkouts keep `MODEL_ROOT/fuji_tether`), so all 11 pinned models verify and the Camera tab uses the bundled models with no manual setup. Regression test added.
- **In-app icon matches the current app icon:** the old open-book glyph in `favicon.svg`, the top-bar brand mark and the startup splash has been replaced with the current single-page + blue scan-beam icon from the 1.4.5 assets (the EXE/installer icon was already current); the favicon URL is version-cache-busted. Regression assertions added.
- **Camera/import workflow audit fixes:**
  - **New captures are re-imported:** a successful capture now marks the book `needs_import`, so "Import & Process" picks up newly captured pages after a previous run instead of silently processing only the old set.
  - **Spread mode persists to the book:** toggling Spread mode on the Camera tab (and Start Preview without an explicit mode) updates/uses the project's saved `split_spreads`, so pipeline splitting matches the live-analysis mode instead of reverting to the creation-time setting. The tooltip also clarifies that centered single pages/covers stay unsplit and OFF treats every photo as one page.
  - **Correct page counting / RAW handling:** page counting now counts unique decodable image stems across supported image types (e.g. `DSCF*.JPG` works; a RAW+JPG pair counts as one page; RAW-only counts as 0), and the Camera tab no longer offers a RAW-only option that the import pipeline cannot process (JPEG Fine and RAW + JPG Fine remain).
  - **Non-blocking camera endpoints:** start/config/snap offload manager work to the thread pool so status/frame polling stays responsive while the camera opens, captures or restarts; config rejects an invalid book source instead of leaving a stale auto-capture folder.
  - **Bundled Tesseract configs for all release builds:** `configs/`, `tessconfigs/` and `pdf.ttf` are now tracked under `packaging/tessdata` and bundled if `data/tessdata` doesn't contain them, with a hard build error if missing (previously clean Linux/macOS CI builds could omit them).
- **`fuji-tether` 0.3.4 deep-audit fixes:** fixed non-Windows import of `wpd_usb` via a local `wintypes` shim (tests collect on macOS/Linux); camera originals are kept pending across a broken close and restored on the next clean close instead of re-snapshotting modified values; WPD data-in treats missing transfer-total as unknown-size, cleans up transfer context on read/write errors, rejects incomplete writes, avoids retrying non-idempotent data chunks and only uninitializes COM on its owning thread; `configure_analysis(split_spreads=None)`/`capture_dir` partial updates preserve Spread mode; raw backend env aliases no longer override explicit `--transport`; CLI `doctor`/`wifi` report the real raw-only default Auto order and accept env `FUJI_TETHER_WIFI_IP`; `AutoBackend.capture` no longer retries internal TypeError (double-shutter risk); post-capture cleanup only touches handles discovered in that capture; `read_frame` bounds per-op timeouts by the caller budget; partial live-view writes mark the restore flag; `hatchling>=1.27` for PEP 639 metadata.

## Verification

- `fuji-tether` Windows suite: **264 passed, 12 skipped**, ruff clean, dashboard JS `node --check` clean; `TetherLab.exe` rebuilt (120,621,428 bytes, 2026-12-17 01:16:29 local) with `/api/state` + HTML smoke passed (the camera was detached during the 0.3.4 audit; the previous 0.3.3 live raw-USB probe and clean 15-minute soak remain the last hardware run).
- Textbook Scanner regression suite: **232 tests OK (2 skipped locally)**, ruff clean; includes bundled-wheel, frozen-model-path, icon, tessdata-bundling, spread-persistence and re-import tests.
- Bundled wheel: `fuji_tether-0.3.4-py3-none-any.whl` (contains only the runtime `fuji_tether` package incl. `wpd_usb.py` + LICENSE/NOTICE/THIRD_PARTY_LICENSES; app release builds bundle the pinned Apache-2.0 `fuji-tether` live-vision models separately; no research docs or SDK files).
- Models: all 11 pinned model files (including the three `fuji-tether` models) verify against SHA-256 via `scripts/models.py`.
- Installer and platform packages are built by the release workflows on Windows, Linux and macOS.

## Downloads

- **Windows (x64):** `TextbookScanner-1.4.9-windows-x64-setup.exe`, `TextbookScanner-1.4.9-Windows-x64.zip`
- **macOS (universal):** `TextbookScanner_1.4.9_universal.dmg`
- **Linux (x64):** `TextbookScanner_1.4.9_amd64.deb`, `TextbookScanner-1.4.9-1.x86_64.rpm`, `TextbookScanner_1.4.9_amd64.AppImage`, `TextbookScanner-1.4.9-Linux-x86_64.tar.gz`
- **Checksums:** `SHA256SUMS.txt`, `SHA256SUMS-macos-universal.txt`, `SHA256SUMS-linux-x86_64.txt`

> Builds are unsigned. Windows SmartScreen or macOS Gatekeeper may prompt on first launch; verify downloads against the bundled checksum files.
