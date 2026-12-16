# Release 1.4.5 — App Icon Refresh

This patch refreshes the Textbook Scanner application icon to the new page-scan artwork and fixes the macOS icon bundle. No OCR, pipeline or UI behavior changed.

## Changes

- **New app icon:** replaced the bundled artwork on every platform:
  - `assets/TextbookScanner.png` — 1024×1024 RGBA master used by Linux packages and desktop integration
  - `assets/TextbookScanner.icns` — rebuilt with `iconutil` with all 10 macOS icon sizes (16–1024 px) for crisp Finder, Dock, DMG and `.app` rendering
  - `assets/TextbookScanner.ico` — multi-resolution 16–256 px Windows icon used by the executable, shortcuts and Inno Setup installer/uninstaller
- **Version:** bumped to `1.4.5` in `pyproject.toml` and `uv.lock`; README links the new release notes.

## Downloads

- **Windows (x64):** `TextbookScanner-1.4.5-windows-x64-setup.exe`, `TextbookScanner-1.4.5-Windows-x64.zip`
- **macOS (universal):** `TextbookScanner_1.4.5_universal.dmg`
- **Linux (x64):** `TextbookScanner_1.4.5_amd64.deb`, `TextbookScanner-1.4.5-1.x86_64.rpm`, `TextbookScanner_1.4.5_amd64.AppImage`, `TextbookScanner-1.4.5-Linux-x86_64.tar.gz`
- **Checksums:** `SHA256SUMS.txt`, `SHA256SUMS-macos-universal.txt`, `SHA256SUMS-linux-x86_64.txt`

> Builds are unsigned. Windows SmartScreen or macOS Gatekeeper may prompt on first launch; verify downloads against the bundled checksum files.
