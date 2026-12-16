# Release 1.4.6 — Updated `fuji-tether` 0.2.4 (macOS Wi-Fi/USB Tethering, Faster Preview & Detection)

This release bundles `fuji-tether` **0.2.4** (up from 0.2.2) so the Camera tab and the packaged apps gain full macOS tethering parity with Windows plus faster, higher-quality live preview.

## Changes

- **macOS camera connection parity:**
  - USB-C and Wi-Fi (`Wi-Fi local scan` / `Wi-Fi camera IP`) tethering on macOS through the locally installed **FUJIFILM TETHER APP** XSDK runtime (or an official macOS SDK folder). The runtime is used read-only from the local install; no proprietary files are bundled in Textbook Scanner.
  - The SDK session on macOS runs in a small helper process whose main thread owns the SDK (its USB transport blocks on background threads). For the frozen `Textbook Scanner.app`, the helper is launched from the app's own executable via the `FUJI_TETHER_SDK_WORKER` entry in `desktop.py`, with a launcher bundle under `~/Library/Application Support/fuji-tether/sdk-host`.
  - Fixed `XSDK_Init` argument handling, which previously crashed when hosted by Python 3.14 (the Python version used by the packaged builds).
- **Connection default:** `Auto (HDMI → USB → Wi-Fi)` now really tries HDMI, then USB-C, then local Wi-Fi (`source:auto`, `sdk_transport:auto`).
- **Max-quality live preview defaults:** `L` (1024×680, the SDK live-view ceiling) · `Fine` JPEG · 30 fps pacing target for both USB-C and Wi-Fi. Slower transports run back-to-back without artificial sleeps; captures always remain full-resolution 40 MP JPEG Fine / RAW.
- **Faster detection cadence:** live analysis now runs on every new frame (~9–10 Hz at ~90 ms/frame with the ONNX models) instead of a fixed ~3–4 Hz timer, cutting check/overlay latency and improving hand/steadiness sampling.
- **Camera keep-awake & USB hardening:** keep-awake writes retry under PC priority with readback (Auto Power Off held OFF while streaming), macOS keeps the display awake while preview is live, USB detection retries briefly after plug/close and releases ImageCapture helpers if they hold the camera.
- **Verified on X-T5 (firmware 4.32) with a manual 50 mm lens:** USB-C L/Fine live view ~13 fps, 40 MP JPEG capture 2.6 s, RAW (`.RAF`) 3.4 s; Wi-Fi live view ~10–12 fps, 40 MP JPEG capture 5.3 s; frozen `Textbook Scanner.app` worker opened the camera over USB-C, streamed ~12.7 fps and captured a JPEG in 2.0 s. Full test suite: 223 tests OK (5 skipped).

## Downloads

- **Windows (x64):** `TextbookScanner-1.4.6-windows-x64-setup.exe`, `TextbookScanner-1.4.6-Windows-x64.zip`
- **macOS (universal):** `TextbookScanner_1.4.6_universal.dmg`
- **Linux (x64):** `TextbookScanner_1.4.6_amd64.deb`, `TextbookScanner-1.4.6-1.x86_64.rpm`, `TextbookScanner_1.4.6_amd64.AppImage`, `TextbookScanner-1.4.6-Linux-x86_64.tar.gz`
- **Checksums:** `SHA256SUMS.txt`, `SHA256SUMS-macos-universal.txt`, `SHA256SUMS-linux-x86_64.txt`

> Builds are unsigned. Windows SmartScreen or macOS Gatekeeper may prompt on first launch; verify downloads against the bundled checksum files.
