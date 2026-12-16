# Release 1.1.3 — Licensing, canonical Windows installer naming & documentation cleanup

Released 2026-12-14. Patch release on `1.1.2` standardizing licensing, Windows packaging, repository metadata and documentation.

## Changes

- **Licensing and attribution:** Adopted CC BY-NC-SA 4.0 under Copyright © 2025-2026 Panagiotis Smponias. Added root `LICENSE`, `NOTICE`, `COMMERCIAL.md`, `CLA.md`, `THIRD_PARTY_LICENSES.md`, and `src/textbook_scanner/static/fonts/LICENSE.txt` (Inter SIL OFL 1.1). Updated `pyproject.toml` license/author/description/URLs and bundled the legal/notice files in PyInstaller `docs/` resources, installer `{app}\docs\`, and the portable ZIP.
- **Windows installer consistency:** Publisher is now `Panagiotis Smponias`; added `AppCopyright`, `VersionInfo*` metadata, `AppUpdatesURL`, and the `LicenseFile` license page. Added the Start Menu `Uninstall Textbook Scanner` shortcut alongside the app shortcut under `Programs\Textbook Scanner\`. Kept stable `AppId` and `AppUserModelID` (`Panolix.TextbookScanner`) for clean upgrades and kept per-user `.exe`-only Inno Setup.
- **Release assets and naming:** Installer is now `TextbookScanner-<version>-windows-x64-setup.exe` with `SHA256SUMS.txt`; the portable ZIP remains a documented Textbook Scanner-specific extra (`TextbookScanner-<version>-Windows-x64.zip`). Release title standardized to `Textbook Scanner v<version>` across scripts/workflow/docs.
- **Documentation cleanup:** Rewrote README installation/features/UI instructions and added the explicit unsigned Windows SmartScreen note, corrected RapidOCR/Tesseract orientation documentation, and linked current release notes. Updated `HANDOFF.md` and `docs/INSTALLER.md` to current state; consolidated superseded review/audit/handoff/research/pre-0.2 snapshots into `docs/HISTORY.md` and removed redundant standalone stale files. Versioned release notes were preserved unchanged.
- **Repository metadata:** Updated `pyproject.toml` description/repository/homepage/releases/issues URLs and GitHub repository description, homepage and topics.

## Verification

- `uv lock`, `uv sync --locked`, `node --check src/textbook_scanner/static/app.js`, `uv tool run ruff check src tests desktop.py`: **All checks passed**.
- `uv run --locked python -m unittest discover -s tests -q` with `TEXTBOOK_SCANNER_CORPUS=1`: **160 tests ran** (`158` passed, `2` opt-in private-fixture tests skipped).
- Rebuilt single-file payload with PyInstaller; verified legal/license files inside exe resources; built installer and portable ZIP locally with Inno Setup 6.7.3 and verified Microsoft WebView2 bootstrapper; isolated installer test passed install, same-folder upgrade, native installed-app startup, license-doc checks and uninstall; packaged app regression passed.
