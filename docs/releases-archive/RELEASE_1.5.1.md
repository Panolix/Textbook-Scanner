# Release 1.5.1 — Bundled `fuji-tether` 0.3.6 with raw Wi-Fi live view, recovery and transport-label fixes

This release refreshes the bundled `fuji-tether` wheel to **0.3.6** so the Camera tab gets the same fix as the rebuilt `TetherLab.app`, without changing detection thresholds, analysis algorithms, preview quality, or capture quality.

## Highlights

### fuji-tether 0.3.6
- **Raw Wi-Fi live view fixed:** the camera manager used a 50 ms frame-read timeout meant for USB, while raw Wi-Fi frame fetches legitimately take ~40–150 ms. After the first frame, the next `GetObject 0x1009` timed out and the raw PTP backend marked the whole session as interrupted, causing repeated reconnects even though auto discovery had already found the camera. Wi-Fi transports now use a 1 s frame-read timeout, and transient frame-poll timeouts return “no frame yet” without poisoning the session; real socket errors still break it.
- **Stop/Restart no longer hangs:** the live-view reopen/fallback recovery ladder ignored Stop and could block the manager thread for minutes when the camera was offline. Recovery now aborts promptly when the preview is stopped, and the delete-object release after a frame uses a proper timeout.
- **Transport labels corrected:** activity logs, the dashboard status pill and reconnect messages now derive the transport from the active backend and report Wi-Fi sessions as Wi-Fi rather than “USB-C standalone”; reconnect wording is transport-neutral.
- **Unchanged quality:** preview stays L 1024×680 / Fine JPEG at the 45 fps target; analysis, focus/hand/glare gates, auto-capture and full-resolution 40 MP still capture are untouched.
- **Wheel sync:** `packaging/tether/fuji_tether-0.3.6-py3-none-any.whl` (SHA-256 `f76c51e795144486045facf1a23837ad7202f2290c32b40eee950b02a901114c`).

### Textbook Scanner
- Bundled wheel, `pyproject.toml`, `uv.lock` and `scripts/build_macos_intel.sh` updated to `fuji-tether` 0.3.6; version bumped to 1.5.1.
- Camera tab connection UI, analysis, OCR pipeline and project processing are otherwise unchanged.
- **Tests:** fuji-tether **280 passed**, ruff clean; Textbook Scanner **232 passed, 5 skipped**, ruff clean; release workflows build and verify the Windows, macOS (arm64/Intel/universal DMG) and Linux installers.

## Downloads

- **Windows (x64):** `TextbookScanner-1.5.1-windows-x64-setup.exe`, `TextbookScanner-1.5.1-Windows-x64.zip`
- **macOS (universal):** `TextbookScanner_1.5.1_universal.dmg`
- **Linux (x64):** `TextbookScanner_1.5.1_amd64.deb`, `TextbookScanner-1.5.1-1.x86_64.rpm`, `TextbookScanner_1.5.1_amd64.AppImage`, `TextbookScanner-1.5.1-Linux-x86_64.tar.gz`
- **Checksums:** `SHA256SUMS.txt`, `SHA256SUMS-macos-universal.txt`, `SHA256SUMS-linux-x86_64.txt`

> Builds are unsigned. Windows SmartScreen or macOS Gatekeeper may prompt on first launch; verify downloads against the bundled checksum files.
