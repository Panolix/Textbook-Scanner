# Textbook Scanner v1.1.7

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - refreshed bundled Fujifilm tether engine (capture safety, exposure HUD, session ledger)

This release refreshes the bundled `fuji-tether` engine used by the **Camera** tab to **v1.0.1** (`fuji_tether-1.0.1-py3-none-any.whl`, built from fuji-tether commit `0d1cdd2`, wheel SHA-256 `e3ec6aa43076630531a151e0ae8b9ceccb78e05466665e268dc5ea85d7cc991c`). It rolls up all v1.1.6 fixes and adds:

- **Capture safety.** Shutter action writes (S1/S2 capture-function) are one-shot and transport retries are opcode-aware — `InitiateCapture` and capture-function writes are never auto-retried, preventing duplicate exposures after an ambiguous busy/error response. A disconnected/uncertain post-shutter outcome raises an uncertain-capture state that blocks blind re-triggering until reconciled or explicitly acknowledged. A WPD `Cancel` watchdog bounds hung Windows `SendCommand` calls. Captured originals remain untouched full-frame camera files; the Camera tab's existing `capture_to` flow is unchanged.
- **Read-only exposure HUD data.** `CameraManager.status()` now includes `camera_exposure` (dynamic range, ISO, shutter, aperture where exposed) with advisory warnings — DR200/DR400/AUTO underexposes RAW by 1–2 stops, manual-lens aperture is unknown, ISO above base. Because Textbook Scanner's `/api/capture/status` returns the manager status payload, these fields are already exposed to the Camera tab API; no camera settings are written and capture is never blocked.
- **Crash-safe session ledger & nondestructive retake (engine API).** Capture folders gain `session.json` + `session.journal.jsonl`, fsynced publication (incl. `F_FULLFSYNC` on macOS where supported), and sidecar provenance fields (`capture_id`, `session_id`, `logical_slot`, `revision`, `stream_generation`) while keeping `schema: fuji-tether.capture/1` and all existing fields. Retakes publish as new revisions (`page_NNNN_rRR.<EXT>`) via `CameraManager.retake_to()` / `TetherEngine.retake()`; earlier captures are never overwritten. The Camera tab button still uses normal capture/import; the retake API is available for a future UI hook.
- **Frame identity & freshness.** Monotonic `frame_seq` across stream restarts, per-stream `stream_generation`, stale queued-capture rejection, and frame-synchronous analysis lookup (`get_analysis_for_frame()` / `/api/analysis?seq=`).
- **Bundled tooling modules.** The wheel also ships the optional `raw-probe`/`flat-field` modules and the explicit-only `ReplayBackend` test harness; these add no new required dependencies (`rawpy` remains an opt-in extra and is not bundled).
- **Frozen bundle completeness.** `scripts/bundle_inputs.py` now collects the full `fuji_tether` package (submodules, metadata and package data such as `dashboard.html`) with `collect_all("fuji_tether")`, matching the bundled wheel; wheel-content regression assertions were extended accordingly.
- **No processing changes.** OCR, layout, dewarp, preprocessing, PDF output, detection thresholds, models and book/document engine sources are identical to v1.1.6.

## Verification

- Bundled wheel rebuilt from fuji-tether v1.0.1 source and verified byte-for-byte against it (`fuji_tether-1.0.1-py3-none-any.whl`, SHA-256 `e3ec6aa43076630531a151e0ae8b9ceccb78e05466665e268dc5ea85d7cc991c`); `uv sync --locked` passes (installed `fuji-tether 1.0.1`, `textbook-scanner 1.1.7`).
- Textbook Scanner source suite: **291 tests OK (skipped=4)**; targeted Camera UI/API tests include the refreshed wheel contents (`session_ledger`, `exposure_status`, `replay_backend`, `dashboard.html`).
- fuji-tether v1.0.1: **527 tests passed**, Ruff clean; live X-T5 hardware verification (45 fps raw USB, exposure HUD, capture + retake with original unchanged).
- GitHub CI `Scanner regressions` and the tag-triggered release workflows run the Windows / Linux / macOS Apple Silicon builds and installer checks for this tag.

## Installers

- Windows x64: `TextbookScanner-1.1.7-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.7_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.7_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.

## Upgrade notes

No configuration or data migration required. Existing capture folders are adopted into the session ledger on the next capture; the sidecar additions are optional fields and older consumers continue to work.
