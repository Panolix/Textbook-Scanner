# Release 1.4.8 — Updated `fuji-tether` 0.3.3 (Windows-native raw USB PTP, raw-only Auto & soak hardening)

This release bundles `fuji-tether` **0.3.3** (up from 0.3.2) and updates the Camera tab integration for Windows USB-C raw PTP.

## Changes

- **Windows-native raw USB PTP (`usb_raw`) — no SDK runtime needed:** The bundled `fuji-tether` 0.3.3 adds a pure standard-library `ctypes` Windows Portable Devices (WPD/MTP-extension) transport (`wpd_usb.py`). Verified on an X-T5 fw 4.32 over USB-C (`USB TETHER SHOOTING AUTO`): open **0.10 s** (reopen 0.09 s), direct live **57.95 fps** L/Fine 1024×680 vs SDK USB **40.6 fps** (**1.43×**), captures while live **JPG 1.13 s / RAW 1.80 s / both 2.41 s** vs SDK 1.83 / 2.54 / 3.06 s, live view resumes in ~18 ms, manual AF `no_operation`, all props restored by readback (shutter/ISO untouched, full-res captures). Manager auto-selects `usb_raw` in ~0.3–0.5 s and measured **45.8 fps** at the 45 fps pacing target; analysis **18.47 Hz / avg 42.3 ms** (DirectML + pipeline-parallel overlap) with all six checks green.
- **Raw-only `Auto` and platform-native Connection options:** Auto order on both Windows and macOS is now `usb_raw → raw Wi-Fi` (`usb_raw → wifi_raw_ip` when a camera IP is set), with no SDK fallback. macOS uses ImageCaptureCore for `usb_raw`, Windows uses the built-in WPD transport, and raw Wi-Fi runs on both. The Camera tab **Connection** selector is the same generic **Auto / HDMI capture + USB / USB / Wi-Fi** (optional camera IP) on both platforms — no SDK entries or cross-OS-only options; legacy saved SDK selections migrate to raw equivalents.
- **Soak-found recovery hardening:** The first 15-minute Windows raw-USB soak surfaced a transient WPD `ERROR_BUSY` (`hr=0x800700aa`) on live-view `DeleteObject` that could leave the camera streaming after recovery (`0xA002` on subsequent live-view property writes). Fixed with bounded retries for transient WPD HRESULTs and session warm-up, unconditional `TerminateOpenCapture` on stop/close even after transport errors, and stale-stream terminate-and-retry in live-view start. Re-run 15-minute soak ? 900 s continuous streaming, mean status-measured 45.05 fps (40,120 observed frames; 16,113 analyses at 17.9 Hz, avg 42.6 ms, median 42.1 ms), all six checks green 16,061/16,113, 4 captures page_0001..0004.JPG (5152?7728, 1.39/1.40/1.41/1.43 s) + 4 sidecar records, clean stop/restart at 450 s (0.24/0.27 s, active usb_raw WPD), 0 errors/recoveries.
- **Quality unchanged:** Same L 1024×680 Fine JPEG preview, same ONNX models/preprocessing/thresholds, untouched full-res captures. Windows DirectML + pipeline-parallel saved-frame A/B: clean **52.6 → 38.0 ms** (−27.8%, 19.0 → 26.3 analyses/s), corpus avg **63.8 → 47.0 ms** (−26.3%), **406/406 exact core output matches**, 0 decision/check/geometry/spine/hand-source mismatches; capture advisory sidecar **190–217 ms** per 40 MP JPG with fields/SHA unchanged.
- **Camera tab integration:** the raw-only Camera tab UI already maps USB/Wi-Fi to native raw transports; this release updates the bundled wheel so Windows builds get WPD raw USB and adds a regression test that the bundled wheel contains `fuji_tether/wpd_usb.py` and the raw USB/raw Wi-Fi routing pieces. No Fujifilm SDK runtime or Tether App is required for raw USB or raw Wi-Fi; the optional SDK remains user-supplied only.

## Verification

- `fuji-tether` Windows suite: **258 passed, 12 skipped**, ruff clean, dashboard JS `node --check` clean.
- `TetherLab.exe` rebuilt and live-verified over raw USB (isolated settings, auto → `usb_raw` WPD): `TetherLab.exe` 120,621,580 bytes (2026-12-17 00:26:56): legacy `usb_quality:normal`/`usb_fps:25` upgraded to fine/45; only generic Auto / HDMI capture + USB / USB / Wi-Fi options (no SDK/platform labels); start 0.26 s, auto_order `["usb_raw","wifi_raw_local"]`, active usb_raw WPD, 45.0 fps target, 0 errors, analysis 51.6 ms with all six checks green 39/39 and Dml providers, capture `page_0001.JPG` 21,370,325 bytes in 1.37 s + sidecar, live resumed 45.1 fps, clean quit exit 0.
- Textbook Scanner regression suite: 228 tests OK (2 skipped locally; includes bundled-wheel Windows WPD check), ruff clean.
- Bundled wheel: `fuji_tether-0.3.3-py3-none-any.whl` (contains only the runtime `fuji_tether` package incl. `wpd_usb.py` + LICENSE/NOTICE/THIRD_PARTY_LICENSES; app release builds bundle the pinned Apache-2.0 `fuji-tether` live-vision models separately; no research docs or SDK files).
- Models: all 11 pinned model files (including the three `fuji-tether` models) verify against SHA-256 via `scripts/models.py`.
- Installer and platform packages are built by the release workflows on Windows, Linux and macOS.

## Downloads

- **Windows (x64):** `TextbookScanner-1.4.8-windows-x64-setup.exe`, `TextbookScanner-1.4.8-Windows-x64.zip`
- **macOS (universal):** `TextbookScanner_1.4.8_universal.dmg`
- **Linux (x64):** `TextbookScanner_1.4.8_amd64.deb`, `TextbookScanner-1.4.8-1.x86_64.rpm`, `TextbookScanner_1.4.8_amd64.AppImage`, `TextbookScanner-1.4.8-Linux-x86_64.tar.gz`
- **Checksums:** `SHA256SUMS.txt`, `SHA256SUMS-macos-universal.txt`, `SHA256SUMS-linux-x86_64.txt`

> Builds are unsigned. Windows SmartScreen or macOS Gatekeeper may prompt on first launch; verify downloads against the bundled checksum files.
