# Textbook Scanner v1.1.6

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - refreshed bundled Fujifilm tether engine (focus coach, gate refinement, Wi-Fi fallback)

This release rolls up everything in v1.1.5 and refreshes the bundled `fuji-tether` wheel used by the **Camera** tab (built from fuji-tether `445d3ed`):

- **Remembered camera IP for raw Wi-Fi.** When local UDP discovery times out (e.g. right after the camera restarts or wakes), the raw Wi-Fi transport now falls back to the last working camera IP, trying a quick direct connect and then a discovery wake-up on the camera's LAN route before giving up.
- **Per-frame telemetry and last-session summary.** `usb_live.telemetry` reports rolling frame-gap / read / analysis times (p50/p95/max/avg) and analysis Hz; stopping a session writes a small `last_session.json` summary (transport, duration, frames, avg fps, errors, recoveries) shown by `fuji-tether doctor`.
- **Live focus coaching and alignment hints (35 mm film engine).** Seven-zone shared-energy acutance (legacy left/right gate kept), an "at peak" focus coach (`at peak` / `near peak` / `past peak — turn back` / plateau) with per-frame-view epochs, and a tilt / field-curvature / single-corner advisory with display-only zone rectangles. Advisory only; never a capture gate.
- **Side-wise gate refinement + confidence.** Gate corners/edges are refined from sub-pixel scan-line transitions with per-side support, fixing the false "Clipped" report at ~12° tilt while genuinely clipped gates still report `Clipped` via border evidence. Low-confidence gates show as `Uncertain gate` (no auto-capture) or abstain instead of silently guessing.
- **Tether Lab UI cleanup.** The book/document engine's Spread toggle is hidden when the active detection engine is not a document engine (film profiles ignore spread mode).
- **Bundled engine refresh.** The `fuji_tether` 1.0.0 wheel also carries the film-scanner engine hardening and capture/transport fixes from v1.1.5 (faster raw-PTP capture polling, deferred sidecar metadata, immediate close/reopen recovery for desynced raw Wi-Fi streams, per-file/total capture bytes). The book/document detection engine sources are unchanged and all Camera-tab integration paths were re-verified against the refreshed wheel.
- **No processing changes.** OCR, layout, dewarp, preprocessing, PDF output behavior, thresholds and models are identical to v1.1.5.

## Verification

- Bundled wheel rebuilt from fuji-tether source and verified against it (`fuji_tether-1.0.0-py3-none-any.whl`, SHA-256 `02320dffe33f1d0bf0724c3db226847c82d0ef54a3de45b39079af72a791cdd2`); `uv sync --locked` passes.
- Textbook Scanner source suite: **291 tests OK (skipped=5)**; fuji-tether source suite: **440 passed**, Ruff clean.
- GitHub CI `Scanner regressions` and the tag-triggered release workflows run the Windows / Linux / macOS Apple Silicon builds and installer checks for this tag.

## Installers

- Windows x64: `TextbookScanner-1.1.6-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.6_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.6_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.
