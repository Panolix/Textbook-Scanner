# Release 1.4.7 — Updated `fuji-tether` 0.3.2 (fast raw PTP transports, faster analysis & reliability fixes)

This release bundles `fuji-tether` **0.3.2** (up from 0.2.4) and updates the Camera tab integration.

## Changes

- **Fast raw PTP camera transports (no Fujifilm SDK runtime needed):**
  - **Raw Wi-Fi** (`wifi_raw_local` / `wifi_raw_ip`) on Windows, macOS and Linux using the camera's WIRELESS TETHER mode; measured ~1.9× faster live view than the SDK Wi-Fi path (Windows X-T5: ~26.6 fps vs ~13.7 fps L/Fine).
  - **Raw USB PTP** (`usb_raw`) on macOS via ImageCaptureCore in the existing main-thread worker process (~49 fps raw loop; live view stays active through capture).
  - **Raw-first `Auto`** on macOS: raw USB → SDK USB → raw Wi-Fi → SDK Wi-Fi. On Windows: SDK USB → raw Wi-Fi → SDK Wi-Fi (SDK USB already ~40 fps direct; Windows-native raw USB is planned next).
  - Camera tab **Connection** is simplified to **Auto**, **HDMI capture + USB**, **USB**, and **Wi-Fi** (no SDK transport options in the UI). USB uses raw PTP (macOS now; Windows raw USB is planned). Wi-Fi auto-discovers when the optional camera IP field is blank, or uses camera-IP mode when an IP is entered.
  - HDMI capture + USB control remains available.
  - Bundled `fuji-tether` Auto routing is **raw-only** as of 0.3.2: macOS `usb_raw → raw Wi-Fi`; Windows is raw Wi-Fi today (`usb_raw` will be added ahead of it once the Windows raw USB transport is implemented). Legacy saved SDK transport selections migrate to raw equivalents; SDK backends are no longer part of the UI/Auto path.
- **Fixed highest-quality preview baseline:** live preview is always `L` 1024×680 Fine JPEG with the maximum achievable frame rate (45 fps pacing target; slower transports run back-to-back with no artificial sleep). Legacy saved preview presets are ignored/upgraded.
- **Faster detection and capture metadata:** pipeline-parallel read-only analysis stages overlap corner detection, palm model, interior metrics and focus; macOS defaults to OpenCV DNN CPU (CoreML opt-in), Windows keeps automatic DirectML, Linux CUDA when available. Earlier parity measurements showed ~29% faster clean-frame analysis on Apple Silicon (~67.6 → 48.0 ms) and ~217 ms vs ~285 ms capture metadata sidecar, with **0** decision/check/geometry/auto mismatches on the saved-frame corpus. Models, preprocessing, thresholds, preview quality and full-frame capture files are unchanged.
- **Reliability and camera-safety fixes:**
  - Same-filesystem capture publishing now really uses hardlinks instead of always copying 20–50 MB originals.
  - Raw PTP capture aborts if the pre-capture object-handle baseline cannot be read; SDK capture and live-view loops never delete zero-size/in-progress still objects; gphoto2 captures never treat a changed folder as empty and never delete files outside the volatile tether store.
  - Camera properties are snapshotted, read back and restored on close (including capture-function/live-view settings); raw live-view restore verifies readback.
  - Timed-out focus/capture requests are cancelled instead of firing later; stalled previews now restart cleanly from Start/Restart; worker/reconnect/HDMI-grabber/raw-USB shutdown races fixed; raw Wi-Fi bounds handshake lengths and ignores stale-txid containers.
- **Full live-vision model set bundled:** packaged apps now include the three pinned Apache-2.0 `fuji-tether` models — BlazePalm palm detection, HandPose 21-landmark refinement and DocQuadNet-256 page-corner fallback — so the Camera tab runs the full detection stack instead of the heuristic fallback. Also fixed the HandPose SHA-256 pin (was truncated to 63 hex chars), and the app points `fuji-tether` at its verified model folder. The proprietary Fujifilm SDK/Tether App runtime is still user-supplied only and is not bundled.
- **Camera tab UI cleanup:** removed the long explanatory paragraph, moved Auto-capture into a consistent 2-column grid of toggle cards, unified all toggle checkbox styling/alignment, and removed the proprietary SDK connection options from the Camera tab.
- **Textbook Scanner integration parity:** starting capture now stops any active/stalled camera session first before changing transport/config; Camera tab adds Manual lens (skip AF pulses) and Live analysis toggles, Auto-refocus toggle, sequence-aware preview frames (`after_seq` waits for a fresh frame instead of re-decoding duplicates), capture confirmation lists the actual saved filename(s), and the bundled wheel includes `fuji-tether` LICENSE/NOTICE/THIRD_PARTY_LICENSES notices.

## Verification

- Textbook Scanner regression suite: 227 tests run, 4 skipped locally, ruff clean.
- Bundled wheel: `fuji_tether-0.3.2-py3-none-any.whl` (contains only `fuji_tether` runtime package + LICENSE/NOTICE/THIRD_PARTY_LICENSES; app release builds bundle the pinned Apache-2.0 `fuji-tether` live-vision models separately, and no research docs or SDK files).
- Models: all 11 pinned model files (including the three `fuji-tether` models) verify against SHA-256 via `scripts/models.py`.
- Installer and platform packages are built by the release workflows on Windows, Linux and macOS.

## Downloads

- **Windows (x64):** `TextbookScanner-1.4.7-windows-x64-setup.exe`, `TextbookScanner-1.4.7-Windows-x64.zip`
- **macOS (universal):** `TextbookScanner_1.4.7_universal.dmg`
- **Linux (x64):** `TextbookScanner_1.4.7_amd64.deb`, `TextbookScanner-1.4.7-1.x86_64.rpm`, `TextbookScanner_1.4.7_amd64.AppImage`, `TextbookScanner-1.4.7-Linux-x86_64.tar.gz`
- **Checksums:** `SHA256SUMS.txt`, `SHA256SUMS-macos-universal.txt`, `SHA256SUMS-linux-x86_64.txt`

> Builds are unsigned. Windows SmartScreen or macOS Gatekeeper may prompt on first launch; verify downloads against the bundled checksum files.
