# Release 1.5.0 — Bundled `fuji-tether` 0.3.5 + follow-up deep-audit fixes across both repositories

This release refreshes the bundled `fuji-tether` wheel to **0.3.5** and resolves the remaining December 2026 deep-audit findings without changing detection thresholds, OCR/layout algorithms, or processing quality.

## Highlights

### fuji-tether 0.3.5
- **ONNX / vision fix:** avoids double-loading CPU ONNX sessions; explicit CPU opt-in respected; fixed `preprocess_stretch` transform dimensions while keeping normalized corner decoding unchanged; serialized DirectML/CoreML `session.run()`; replaced degenerate point ordering; fixed film analyzer `None` handling, decode-failure schema, and film-gate coordinate clamping.
- **Camera / transport hardening:** `AutoBackend` name/state/sync visibility; `gphoto2` autofocus restores live-view settings; scoped warning suppression and per-command callback isolation in raw USB; friendly raw Wi-Fi bind errors; X-T5-only full-resolution gating now excludes X-T50 and other non-X-T5 bodies; raw PTP string-length guard; WPD COM HRESULT checks and reusable read buffer; SDK worker record-size cap, pending-waiter wakeup and stdin guard; atomic locked macOS host-bundle swap; SDK Windows `sys.path` ordering; pre-marked camera property restore flags; Windows display-awake flag; collision-safe capture publishing; runtime `assert`s replaced with explicit guards; windowed-build stderr safety; lazy doctor model diagnostics with checksum verification.
- **Desktop builds in the main folder:** `scripts/build_macos.sh` builds a native `TetherLab.app` (clickable in the repo root) and `scripts/build_exe.ps1` builds/copies `TetherLab.exe` into the repo root; both bundle optional models present in `models/`.
- **Wheel sync:** `packaging/tether/fuji_tether-0.3.5-py3-none-any.whl` (SHA-256 `92858fb83dff61a70141d732ca3feb924396cc59468c16ffc070cbd24be28ff6`).

### Textbook Scanner
- **Desktop & lifecycle:** browser fallback now keeps the local server alive when native webview startup fails; server socket is bound up front (no bind/close/re-bind race); startup `closing()` handles an uninitialised DB; lifespan waits for `cancel_all()` workers before releasing `AppLock`; app-lock descriptor leak fixed; autoclose parsing guarded; log path resolved dynamically.
- **Projects / jobs / routes:** settings save writes the manifest before launching the import job, validates `start_import` before DB mutation, preserves higher-priority project statuses on title/author edits, and camera start/config/snap updates are guarded with `manager.edit`; job dedupe ignores cancelling jobs, early failures are captured, and progress uses one DB transaction; page flags filter empty strings; backup/restore cleanup hardened.
- **Import / vision / OCR:** new source/camera photos are detected and re-imported (flat-field reference excluded) while empty source folders still rebuild from archived originals; single-page JPEG imports normalize EXIF orientation consistently; manual crop/rotation stay aligned with the neural pre-tone raster on all geometry paths; `PP-DocLayoutV4.onnx` is checksum-verified before loading; dewarp model downloads honor cancellation; bundled small RapidOCR tiers are supported; PDF/Markdown auto-exports share version numbering; compare reports reject missing projects.
- **Core infrastructure:** per-model GPU CPU fallback (one failing model no longer forces all models onto CPU); model verification avoids caching `.part` files and is lock-protected; `db.connect()` no longer runs `ensure_dirs()` on every query (startup/`init_db` handles it); Tesseract language/version parsing checks exit status; doctor caches expire; OCR worker closes any owned log stream; `start.ps1` matches `start.sh`/`desktop.py`; redundant `tether` extra removed with refreshed `uv.lock`.
- **Tests:** fuji-tether **276 passed**; Textbook Scanner **227 passed, 5 skipped, 28 subtests passed**; ruff clean; `uv lock --check` clean.

## Downloads

- **Windows (x64):** `TextbookScanner-1.5.0-windows-x64-setup.exe`, `TextbookScanner-1.5.0-Windows-x64.zip`
- **macOS (universal):** `TextbookScanner_1.5.0_universal.dmg`
- **Linux (x64):** `TextbookScanner_1.5.0_amd64.deb`, `TextbookScanner-1.5.0-1.x86_64.rpm`, `TextbookScanner_1.5.0_amd64.AppImage`, `TextbookScanner-1.5.0-Linux-x86_64.tar.gz`
- **Checksums:** `SHA256SUMS.txt`, `SHA256SUMS-macos-universal.txt`, `SHA256SUMS-linux-x86_64.txt`

> Builds are unsigned. Windows SmartScreen or macOS Gatekeeper may prompt on first launch; verify downloads against the bundled checksum files.
