# Textbook Scanner v1.1.8

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - refreshed bundled Fujifilm tether engine (v1.0.2 reliability fixes)

This release refreshes the bundled `fuji-tether` engine used by the **Camera** tab to **v1.0.2** (`fuji_tether-1.0.2-py3-none-any.whl`, built from fuji-tether commit `0b8379a`, wheel SHA-256 `e24523c3f70ad374d419e9294fa3414c5808d75fec3f64361ed6cc8d08037822`). It rolls up all v1.1.7 fixes and adds the fixes from the fuji-tether v1.0.1 deep code review:

- **Crash-safe session ledger ordering.** `SessionLedger` now appends/fsyncs the journal event before mutating in-memory state and rewrites the manifest with the same event timestamp. A disk-full or I/O failure during the journal write can no longer leave an unpersisted capture in memory, and `"uncertain"` events now retain their `backend` field across journal replay and reload.
- **Windows WPD cancel watchdog honors long timeouts.** `_watchdog_window()` now clamps to 60 s instead of 5 s. The 5 s transport default and 0.25 s minimum are unchanged, while explicit longer timeouts (e.g. `GetObject` at 60 s) are no longer cancelled by `IPortableDevice::Cancel` mid-transfer. This change is unit-tested; Windows hardware verification was not repeated for this patch.
- **Exposure advisory with unreadable DR.** The `iso_above_base` hint now still appears when the camera reports ISO but cannot read dynamic range (`0xD007`), while DR200/DR400/AUTO continue to emit only the dynamic-range warning.
- **RAW probe CFA-phase preservation (optional tooling).** `probe_raw_arrays()` now strides directly on the visible plane by whole CFA blocks, fixing Bayer/X-Trans channel scrambling or dropped sites when subsampling. The Camera tab's live/capture path and `rawpy` opt-in extra are unchanged.
- **ReplayBackend live-state restore (test harness).** Captures now restore the previous live-view state after normal completion, `capture_busy` and `capture_lost` instead of unconditionally enabling live view.
- **No processing changes.** OCR, layout, dewarp, preprocessing, PDF output, detection thresholds, models and book/document engine sources are identical to v1.1.7. No Camera-tab API or configuration changes are required.

## Verification

- Bundled wheel rebuilt from fuji-tether v1.0.2 source and verified byte-for-byte against it (`fuji_tether-1.0.2-py3-none-any.whl`, SHA-256 `e24523c3f70ad374d419e9294fa3414c5808d75fec3f64361ed6cc8d08037822`); `uv sync --locked` passes (installed `fuji-tether 1.0.2`, `textbook-scanner 1.1.8`).
- Textbook Scanner source suite: **291 tests OK (skipped=5)**; `ruff check src tests desktop.py` clean. Camera UI wheel-content assertions now verify `raw_probe.py`/`flat_field.py` and require engine version >= 1.0.2.
- fuji-tether v1.0.2: **532 tests passed**, Ruff clean; new regression tests cover CFA subsampling phase, journal-write failure, uncertain-event `backend`, unknown-DR ISO advisory, replay live-state restoration and watchdog windows up to 60 s.
- GitHub CI `Scanner regressions` and the tag-triggered release workflows run the Windows / Linux / macOS Apple Silicon builds and installer checks for this tag.

## Installers

- Windows x64: `TextbookScanner-1.1.8-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.8_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.8_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.

## Upgrade notes

No configuration or data migration required. Existing capture folders continue to work with the session ledger and sidecar format; the engine update is a drop-in replacement for v1.0.1.
