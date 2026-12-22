# Textbook Scanner v1.1.12

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - repository cleanup and documentation refresh

This release is a repository-hygiene and documentation release. Models, OCR, layout, dewarp, preprocessing, PDF output, detection thresholds, quality settings, the web UI and the `fuji-tether` engine are unchanged from v1.1.11.

- **Archived pre-reset release notes and refreshed docs.** Pre-reset notes (`RELEASE_1.4.7.md`–`RELEASE_1.6.3.md`) moved to `docs/releases-archive/`; added a version-reset note to `docs/HISTORY.md` and a historical banner to `docs/HANDOFF.md`; scrubbed hardcoded local Windows paths from docs; added a CI badge and Contributing section to `README.md`.
- **Organized debug scripts and removed unused spec.** Moved 10 standalone debug/prototype scripts into `scripts/debug/` (updating their root-path lookups) and removed the unused `TextbookScannerOneFile.spec` (Windows ships the one-folder `TextbookScanner.spec` payload for fast startup and LGPL-3.0 replaceable modules).
- **Workflow example cleanup.** Updated `workflow_dispatch` tag examples in `.github/workflows/release.yml` and `.github/workflows/release-unix.yml`.
- **No processing, model or UI changes.** Source code under `src/textbook_scanner/`, tests, dependencies, models, settings and user data are unchanged from v1.1.11.

## Installers

- Windows x64: `TextbookScanner-1.1.12-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.12_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.12_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.

## Upgrade notes

No configuration or data migration is required. Existing books, `data/` and `projects/` are preserved by install and uninstall.
