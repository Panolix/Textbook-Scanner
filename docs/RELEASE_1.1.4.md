# Textbook Scanner v1.1.4

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - refreshed bundled Fujifilm tether engine

This release rolls up everything in v1.1.3 and refreshes the bundled `fuji-tether` wheel used by the **Camera** tab with the latest shared capture/transport fixes (built from fuji-tether `d8c6898`):

- **Faster tether capture hand-off.** Sidecar metadata is now built off the camera thread, so live preview resumes earlier after each page capture, and raw-PTP capture polling is tighter (handle poll 40 → 20 ms, zero-size wait 50 → 20 ms, skipped leftover-handle sweep). Captures remain untouched full-frame camera originals; the sidecar stays advisory.
- **Automatic recovery from raw Wi-Fi stream drops.** A desynchronised raw Wi-Fi PTP stream (mid-frame timeout / stream desync) now triggers an immediate close-and-reopen of the camera session and restart of live view instead of waiting for the error streak; if the camera is temporarily unreachable the stream stops cleanly with a clear error.
- **Capture size details.** Capture results now include `file_bytes` per saved file and `total_bytes` (for RAW+JPEG captures these cover both originals, not just the JPEG measurement); existing `measurements.bytes` stays unchanged for compatibility.
- **Bundled engine refresh.** The `fuji_tether` 1.0.0 wheel also carries the latest film-scanner engine hardening/preview calibration; the book/document detection engine (single-page/spread auto-detection, overlays, checks) is unchanged and all Camera-tab integration paths were re-verified against the refreshed wheel.
- **No processing changes.** OCR, layout, dewarp, preprocessing, PDF output behavior, thresholds and models are identical to v1.1.3.

## Verification

- Bundled wheel rebuilt from fuji-tether source and verified against it (`fuji_tether-1.0.0-py3-none-any.whl`, SHA-256 `b3f4e5927668970973f197488ddd2ee6bdf5e22283eb28e8823ed585d4011d95`); `uv lock --check` and `uv sync --locked` pass.
- Textbook Scanner source suite: **291 tests OK (skipped=3)** (unittest; pytest: 288 passed, 3 skipped, 44 subtests passed); `ruff check src tests desktop.py` clean; fuji-tether source suite: 427 passed, 1 skipped.
- GitHub CI `Scanner regressions` and the tag-triggered release workflows run the Windows / Linux / macOS Apple Silicon builds and installer checks for this tag.

## Installers

- Windows x64: `TextbookScanner-1.1.4-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.4_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.4_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.
