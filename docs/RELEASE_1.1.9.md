# Textbook Scanner v1.1.9

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - faster Windows startup and clean single-instance handling

This release removes the slow per-launch unpack on Windows and fixes duplicate-launch handling. Models, OCR, layout, dewarp, preprocessing, PDF output, detection thresholds, quality settings, the web UI and the fuji-tether engine are unchanged from v1.1.8.

- **Windows one-folder payload.** The Windows installer now ships the PyInstaller one-folder app (`Textbook Scanner.exe` plus `_internal/`) instead of a 484 MB one-file executable. Launching the app no longer extracts the app and bundled models to `%TEMP%` on every start, and the installer is still delivered as a single `TextbookScanner-1.1.9-windows-x64-setup.exe`.
  - Measured on the release machine: window visible in ~1.1-1.2 s and home page ready in ~1.8-2.2 s, down from 8.5-16 s with the one-file payload.
  - The installer and portable ZIP still contain the same pinned models, runtime, license docs and third-party notices. Existing `data/` and `projects/` folders are preserved by install, upgrade and uninstall.
- **Single-instance focus instead of an error dialog.** The desktop entry point acquires the data-folder lock before importing the server app. A second launch while the first is still starting or running now exits quietly and brings the existing `Textbook Scanner` window to the front, instead of failing later with a misleading `3` startup error. Direct server/test runs keep their normal lifespan locking.
- **Release tooling for the one-folder payload.** `scripts/release_payload.py` fingerprints the complete installed payload (`Textbook Scanner.exe` plus `_internal/**`); `refresh_release_manifest.py`, `build_installer.py`, `test_installer.py`, `packaging/windows.iss`, the release workflow and installer docs verify that tree digest. `packaged_regression.py` reads `out/report.json` from the project folder instead of the blocked `/output/report.json` route.
- **No processing, model or UI changes.** All model pins, model integrity verification (including eager SHA-256 verification of every bundled model), pipeline defaults and UI behavior are identical to v1.1.8.

## Verification

- Textbook Scanner source suite: **300 tests OK (skipped=3)**; `ruff check src tests scripts desktop.py` clean.
- One-folder packaged regression: 2 pages, 5,652 OCR characters, searchable PDF, native window, original photos untouched.
- Windows installer smoke test: install, same-folder upgrade, native startup and uninstall passed with seeded user data preserved and production shortcuts untouched.
- New regression tests cover single-instance lock focusing, pre-acquired lifespan locking, release payload digests and one-folder packaging checks.

## Installers

- Windows x64: `TextbookScanner-1.1.9-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.9_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.9_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.

## Upgrade notes

No configuration or data migration is required. Installing 1.1.9 over a one-file 1.1.8 Windows installation replaces the executable with the one-folder layout; existing books, `data/` and `projects/` are kept.
