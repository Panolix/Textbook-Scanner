# Textbook Scanner v1.2.0

## Highlights

- **Fixed macOS DMG volume icon:** Switched DMG creation to explicit HFS+ (`-fs HFS+`), applied `.VolumeIcon.icns` in a separate `-nobrowse` pass after Finder layout (no `|| true`), failed loudly if `SetFile`/`GetFileInfo` are missing, and added a read-only verification check on the final compressed DMG so the mounted volume displays the Textbook Scanner icon on the Desktop.
- **Windows license & installer fixes:**
  - Fixed corrupted `?` characters in `LICENSE` (restored UTF-8 `—` and `©`) displayed in the Setup license page.
  - Updated `AppCopyright` and `VersionInfoCopyright` to `Copyright © 2025-2026 Panagiotis Smponias. Licensed under CC BY-NC-SA 4.0.`
  - Aligned Inno Setup defaults with the shared wizard (`{localappdata}\Programs\Textbook Scanner`, `lzma2/ultra64`, `LaunchProgram` checked by default).
- **Standardized release asset naming:**
  - Windows x64: `TextbookScanner-1.2.0-windows-x64-setup.exe`
  - macOS (Apple Silicon): `TextbookScanner-1.2.0-macos-arm64.dmg`
  - Linux x64 (Debian/Ubuntu): `TextbookScanner-1.2.0-linux-amd64.deb`
- **Updated bundled `fuji-tether` engine (`1.0.2` → `1.1.0`):** Includes the live document-analysis speedups (persistent 2-worker daemon pool, single grayscale conversions, ROI-cropped `_interior_metrics` with `CV_32F` Laplacian, reduced locking overhead) and removes the legacy compatibility shims.
- **Workflow inputs:** `release.yml` now accepts versions with or without a leading `v` and prefers `docs/releases/v<version>.md` (with fallback to `docs/RELEASE_<version>.md`).
