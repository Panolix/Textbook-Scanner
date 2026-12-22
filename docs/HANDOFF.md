# Textbook Scanner — historical handoff (pre-reset 1.6.3)

> **Historical / pre-reset snapshot.** This handoff covers the pre-reset `1.x` line up to **1.6.3** (2026-12-18). The public version line was subsequently reset to `1.0.0` (current release: **1.1.11**). For current state see [`../README.md`](../README.md), [`RELEASE_1.1.11.md`](RELEASE_1.1.11.md), [`PLATFORMS.md`](PLATFORMS.md), and [`INSTALLER.md`](INSTALLER.md). Pre-reset release notes live in `docs/releases-archive/`.

Updated 2026-12-18. Pre-reset release: **1.6.3** (`v1.6.3`, building on `v1.6.2` / `v1.6.1` / `v1.6.0`):
- Release 1.6.3 applies the deep-audit fixes, bundles `fuji-tether` **0.3.10** (wheel `fuji_tether-0.3.10-py3-none-any.whl`, SHA-256 `9ac559ae4d754e4839913cc089ed8a3669f7da3a33daf4a71255550575058d16`), refreshes dependencies, and hardens packaging/release workflows while leaving OCR/dewarp/detection thresholds and raw transports unchanged. See `docs/releases-archive/RELEASE_1.6.3.md`.
- Release 1.6.2 makes the processing pipeline's spine detector standalone (`pipeline/spine_detect.py`, zero `fuji_tether` imports under `pipeline/`), bundles `fuji-tether` **0.3.9** (pluggable `fuji_tether/detection/` packages + document/film35 separation, Windows Python 3.13 manager lazy-import deadlock fix, compatibility-preserving `CameraManager` API), fixes Camera-tab live preview freeze / contained-image overlay alignment / prompt close with camera restore, and makes the three live-vision models required + hash-checked in all PyInstaller builds. Wheel `packaging/tether/fuji_tether-0.3.9-py3-none-any.whl` (SHA-256 `c299323f6199df64c9af8ddfb96747547e0b57e1c37f067dc0ba9e8b66363f9b`). See `docs/releases-archive/RELEASE_1.6.2.md`.
- Release 1.6.1 removes the remaining Fujifilm SDK dependency from macOS camera tethering and bundles `fuji-tether` 0.3.8: raw ImageCaptureCore USB via `raw_usb_worker.py` (persistent shared main-thread worker for immediate Stop→Start, frozen app hook `FUJI_TETHER_RAW_USB_WORKER=1`), raw Wi-Fi only, no SDK host bundle/re-exec, legacy `usb`/`wifi_local`/`wifi_ip` selectors resolve to raw on macOS. Live-verified on X-T5 over USB-C and raw Wi-Fi with exact property restore. `docs/releases-archive/RELEASE_1.6.1.md`, wheel `packaging/tether/fuji_tether-0.3.8-py3-none-any.whl` (SHA-256 `81e97c94c40fc18c8f784f1ad37ef1f903a2d18bfa37cb19205d83e337428c8e`).
- Release 1.6.0 drops Intel macOS support and targets **macOS 15+ Apple Silicon (arm64) only**: the Intel build script/requirements, `macos-15-intel` CI job and universal wrapper DMG are removed; macOS now ships a single arm64 app in `TextbookScanner_1.6.0_arm64.dmg` + `SHA256SUMS-macos-arm64.txt`. Bundles `fuji-tether` 0.3.7 (macOS arch/Apple Silicon capability reporting, doctor warning on Intel macOS, wheel-sync cleanup); Windows/Linux builds and detection/capture behavior are unchanged. Textbook Scanner 1.5.1 was the last Intel-compatible release. See `docs/releases-archive/RELEASE_1.6.0.md`.
- Release 1.5.1 bundles `fuji-tether` 0.3.6, fixing raw Wi-Fi live view (Wi-Fi frames now use a 1 s read timeout instead of the 50 ms USB poll budget, transient frame-poll timeouts no longer mark the PTP session broken, recovery aborts promptly on Stop, and activity logs/dashboard label Wi-Fi sessions as Wi-Fi instead of USB-C); detection, analysis, preview baseline (L/Fine/45 fps target) and full-res capture are unchanged. See `docs/releases-archive/RELEASE_1.5.1.md`.
- Release 1.5.0 bundles `fuji-tether` 0.3.5 and applies the follow-up deep-audit fixes across both repositories: desktop browser-fallback cleanup, pre-bound uvicorn socket (no port race), lifespan job wait before lock release, safe settings manifest ordering and status preservation, guarded camera routes, reliable re-import of new source photos while preserving archived rebuilds, EXIF-normalized single-page imports, aligned `tone_source` manual overrides, doclayout checksum verification, per-model GPU fallback, OCR small-tier/matching export numbering, Tesseract/cache/DB/job/backup/models hardening, start-script alignment and pyproject cleanup; fuji-tether 0.3.5 adds CPU/ONNX load fixes, X-T5-only gating (incl. X-T50), WPD/SDK/macOS host-bundle hardening, raw-USB callback isolation, camera restore flags, windowed stderr safety, lazy doctor checksum diagnostics, runtime-assert removal, and clickable `TetherLab.app` (macOS) / `TetherLab.exe` (Windows) root builds. See `docs/releases-archive/RELEASE_1.5.0.md`.
- Release 1.4.9 bundles `fuji-tether` 0.3.4 and fixes installed-app System health model integrity (bundled `_MEIPASS/models` resolution for the three fuji-tether live-vision models), replaces the old open-book in-app favicon/brand/splash glyph with the current single-page scan-beam icon, and includes Camera/import audit fixes: captured pages mark the book `needs_import` so new photos are re-imported; Spread mode persists to the book's import setting and Start defaults from it; page counting uses unique decodable image stems (RAW sidecars don't add pages; `DSCF*.JPG` works) and RAW-only capture is removed from the Camera format dropdown; start/config/snap offload blocking manager work; Tesseract `configs`/`tessconfigs`/`pdf.ttf` are tracked under `packaging/tessdata` so all release builds include them; plus fuji-tether 0.3.4 audit hardening (non-Windows WPD import shim, pending-original restore across broken close, WPD transfer cleanup/COM owner cleanup, transport precedence, CLI doctor/wifi default Auto order + env Wi-Fi IP, AutoBackend capture no double-shutter retry, re-import/capture cleanup/timeout fixes). See `docs/releases-archive/RELEASE_1.4.9.md`.
- Previous release 1.4.8 bundled `fuji-tether` 0.3.3 (from 0.3.2): Windows-native raw USB PTP via the built-in Windows WPD/MTP-extension transport (`wpd_usb.py`, stdlib `ctypes`, no SDK runtime needed; X-T5 fw 4.32: open 0.10 s, direct live 57.95 fps L/Fine 1024×680 vs SDK USB 40.6 fps = 1.43×, captures while live JPG 1.13 s / RAW 1.80 s / both 2.41 s, live resumes ~18 ms, props restored by readback), raw-only Auto on both Windows and macOS (`usb_raw → raw Wi-Fi`, no SDK fallback), generic platform-native Connection options (same Auto / HDMI capture + USB / USB / Wi-Fi labels on both OSes; Windows WPD vs macOS ImageCaptureCore behind USB, raw Wi-Fi on both), and recovery hardening from the 15-min raw-USB soak (transient WPD `ERROR_BUSY` + session retry, unconditional `TerminateOpenCapture` on stop/close, stale live-view terminate-and-retry on start). Verified with TetherLab.exe live probe and 15-min soak re-run (900 s, 45.05 fps mean, 16,113 analyses at 17.9 Hz, 0 errors, 4 captures + restart); bundled-wheel regression test added; see `docs/releases-archive/RELEASE_1.4.8.md`.
- Previous release 1.4.7 bundled `fuji-tether` 0.3.2 (from 0.2.4): fast raw PTP Wi-Fi on Windows/macOS/Linux and raw USB PTP on macOS, raw-first Auto routing, fixed L/Fine max-fps preview baseline, per-OS acceleration defaults + pipeline-parallel analysis, capture hardlink fix, camera-safety/delete-guard/timed-out-request/stalled-preview/worker-race fixes, bundled pinned Apache-2.0 fuji-tether live-vision models (palm/handpose/corner) in app builds, a simplified raw-only Connection dropdown (Auto / HDMI + USB / USB / Wi-Fi with optional camera IP), uniform toggle cards, Manual lens / Live analysis / Auto-refocus / Auto-capture controls, and sequence-aware fresh-frame preview polling in the Camera tab. See `docs/releases-archive/RELEASE_1.4.7.md`.
- Release 1.4.6 bundled `fuji-tether` 0.2.4 (from 0.2.2): macOS USB-C/Wi-Fi XSDK tethering with an out-of-process SDK worker (including frozen-app support via `FUJI_TETHER_SDK_WORKER` in `desktop.py`), `XSDK_Init(LIB_HANDLE)` NULL-argument fix for Python 3.14 builds, Auto connection default (`source:auto`, `sdk_transport:auto`), max-quality live-preview defaults (L · Fine · 30 fps target for USB-C/Wi-Fi), ~9–10 Hz analysis cadence, keep-awake/USB detection hardening. Verified on X-T5 USB-C (~13 fps, 2.6 s JPG / 3.4 s RAW) and frozen `Textbook Scanner.app` worker (2.4 s open, 12.7 fps, 2.0 s JPG); full suite 223 tests OK (5 skipped). See `docs/releases-archive/RELEASE_1.4.6.md`.
- Release 1.4.5 refreshed the app icon (`assets/TextbookScanner.{png,icns,ico}`) with the new page-scan artwork; `TextbookScanner.icns` is rebuilt with all 10 macOS sizes (16–1024 px); see `docs/releases-archive/RELEASE_1.4.5.md`.
- Release 1.4.4 fixes the confirmed December 2026 audit findings without changing pipeline algorithms: Linux CUDA detection, graceful uvicorn Server shutdown/lifespan cleanup, Windows log rotation lock, macOS close dialog parsing/Cancel handling, POST backup export + same-origin `Sec-Fetch-Site` guard, restore lock release, camera/job-log/page-image request hardening, job/provenance/restore integrity fixes, cached Tesseract language discovery, blur attention flag, modal-safe job reload, and Unix `pip-audit` CI. Real-photo regression on 3 newest SD-card textbook spreads (6 pages) produced **0 output differences** vs pre-fix `HEAD` (only PDF timestamps differ). Full details in `docs/releases-archive/RELEASE_1.4.4.md`; deferred/risky items and measurements are in `docs/FUTURE_AUDIT.md`.
- Previous `1.4.0` CI runs: `Release Windows installer` (`49682407011`), `Release macOS and Linux packages` (`49682406939`), `Scanner regressions` (`49682406960`, `49682401313`) — all green.
- Integrated `fuji-tether` Camera Capture (`/capture`) via bundled pure-Python wheel (`packaging/tether/fuji_tether-0.3.9-py3-none-any.whl` currently (0.3.9 adds the detection-plugin separation) — 0.3.8 removes all macOS SDK coupling in favor of raw ImageCaptureCore USB/raw Wi-Fi; 0.3.7 added Apple Silicon capability reporting; 0.3.6 added the deep-audit hardening and the macOS/Windows `TetherLab` desktop build updates; 0.3.2 added the raw-only UI/Auto cleanup and raw USB on macOS; 0.2.4 added frozen-app macOS SDK worker support (`FUJI_TETHER_SDK_WORKER` early entry in `desktop.py`, host bundle built from the frozen executable; also fixes the `XSDK_Init(LIB_HANDLE)` NULL argument so Python 3.14 / frozen builds no longer crash) — verified with a rebuilt `Textbook Scanner.app` worker: USB-C open, ~12.7 fps L/Fine preview, 2.0 s JPEG capture on the X-T5; 0.2.3 added the macOS XSDK runtime bridge (host launcher bundle, USB + Wi-Fi `wifi_local`/`wifi_ip` transports, Wi-Fi/USB capture verified), a main-thread SDK worker process for macOS USB-C (FTLPTP blocks off the main thread), hardened camera keep-awake (PC-priority fallback + readback, `caffeinate -d -i`), Auto connection default (`source:auto`, `sdk_transport:auto`), max-quality live-preview defaults (L · Fine · 30 fps target for USB-C/Wi-Fi), ~9–10 Hz analysis cadence, and USB detection retries/`icdd` release; 0.2.2 cleared stale ONNX corner `last_error`; 0.2.1 added the Dec 2026 audit fixes: gphoto2 capture polling that honours `timeout`, `wired`/`local` transport aliases kept in settings, palm-model decay wiring, ONNX corner `last_error`) with unified **Connection** dropdown (Auto / HDMI + USB / USB-C / Wi-Fi local scan / Wi-Fi camera IP), **Refocus before every capture** toggle, fixed `/capture/new-book` creation + explicit **Create new book** / **Add to existing book** flow, UI congruence polish, faster frame analysis, and `page_boundary.py` weak-valley `ink_gap` fallback.

Earlier **1.3.1** release notes (`v1.3.1` commit `3f424fc`):

- `Release Windows installer` run `49347489302` — all green (source
  regressions, single-file payload build, CI manifest refresh, Inno Setup 6.7.3
  packaging, isolated installer smoke, asset verification, release upload).
- `Release macOS and Linux packages` run `49347489421` — all green (Linux
  x86_64 deb/AppImage/rpm/tarball, macOS arm64 + Intel payloads, universal DMG).
- `Scanner regressions` run `49347489435` — green on `v1.3.1` (and `main` run
  `49347483090` green).

Release assets:

- `TextbookScanner-1.3.1-windows-x64-setup.exe` — 433,195,494 bytes, SHA-256
  `1a6f94aa2a0ab83e3b713fe65a5c6d4d136f96708a908f7016b7877f6b72718a`.
- `TextbookScanner-1.3.1-Windows-x64.zip` — 454,219,393 bytes, SHA-256
  `87f03a6b849295079a531bdd6fa4f05862bf2e169f23f84cd031663b60182b0c`.
- `TextbookScanner_1.3.1_universal.dmg` — 833,300,845 bytes, SHA-256
  `43c86620786c9abb9f2b37f40054e896e41b755ccd50accc7a2cf38295f96309`.
- `TextbookScanner_1.3.1_amd64.AppImage` — 639,465,976 bytes, SHA-256
  `e161e1ab6408001633193b644c6bd0f48198d4c0e112b20c6a08f33eef8a884b`.
- `TextbookScanner_1.3.1_amd64.deb` — 589,757,878 bytes, SHA-256
  `94c962bb1b747a9c4eee1b97719ee7584e634c2c103d92943d3441d31ff1b44a`.
- `TextbookScanner-1.3.1-1.x86_64.rpm` — 680,593,271 bytes, SHA-256
  `ee37ed7db1d738277802c88afa2120624c6c2aa65f10d6e8adcf52393008a96d`.
- `TextbookScanner-1.3.1-Linux-x86_64.tar.gz` — 682,519,224 bytes, SHA-256
  `4b99debe7d654e4e2bbdea0e2208c13cedaddf90f2384908e0526733f9df1b12`.
- `SHA256SUMS.txt`, `SHA256SUMS-macos-universal.txt` and
  `SHA256SUMS-linux-x86_64.txt` — attached to the release.
- Release URL: <https://github.com/Panolix/Textbook-Scanner/releases/tag/v1.3.1>.
The Windows workflow refreshes `packaging/release-manifest.json` in CI with the
freshly built single-file payload hash before building the installer; use the
attached `SHA256SUMS*.txt` files as the authoritative asset checksums.
Earlier history, reviews, audits and research are consolidated in
`docs/HISTORY.md`; the current release notes live in `docs/RELEASE_<version>.md` and older notes in `docs/releases-archive/`.

## Release 1.3.1 (boundary/full-bleed fixes, approval, progress & auto-export)

- `pipeline/page_boundary.py`: `_scan_silhouette_candidates` now treats darker
  desk pixels with the same hue/chroma as cast shadow (brighter warm margins and
  coloured sidebars stay page-like), accepts sustained non-background page
  content inward for dark/full-bleed pages while still rejecting very dark
  cradle/clamp bars, and snaps candidates to LAB gradient peaks. On the Downloads
  textbook batch (131 photos / 260 pages, 129 spreads + 2 singles, 0 failures):
  DSCF4475 pages 8-9 now split at 48.3% with the full right page (old: 37.6%
  split, right edge at 72.4% frame width, page 9 only 1998x3508); the ~0.7-1.4%
  wood/shadow strip below pages is trimmed (176/260 pages moved inward >0.5% at
  the bottom, median -0.67%); pages 134/135 and 158/159 regain the bottom ~4%
  previously cut; left/right/top boundaries are otherwise unchanged within
  ~0.1% median. The dark-cradle spread fixture (`test_spread_regression`) still
  produces the exact 1.3.0 boundary quads and both tests pass.
- Flagged/approval: `low_text`/`no_text` OCR warnings no longer count as
  unresolved after a page is approved (or after "Approve all flagged") in
  `routes/projects.py`, `templates/partials/pages.html` and `static/app.js`;
  the warning chip remains as an informational neutral badge.
- Progress: parallel preprocessing reports a monotonic completed count
  (`Processed X/N pages`) instead of whichever page finished last (`Page
  253/260` then `Page 246/260`); OCR progress counters clamp out-of-order
  completions to stay monotonic.
- Auto-export: `pipeline/ocr.py::_export_finished_pdf` never overwrites existing
  files in the configured default output folder. Identical copies are skipped,
  changed PDFs/Markdown get numbered versions (`Title (2).pdf`), and
  `out/export.json` records the actual exported path. The project page shows
  "Auto-export copy: ... (existing exports are never overwritten)" and the
  settings/index copy explains the numbered-version behaviour.
- Tests added: shadowed desk + full-bleed dark spread and multi-aspect/multi-
  background spread boundary tests, flagged clearing for approved low-text
  pages, monotonic preprocessing/OCR progress, and auto-export non-overwrite.
  Verified with 207 tests (`TEXTBOOK_SCANNER_REGRESSION=1
  TEXTBOOK_SCANNER_CORPUS=1`), `ruff check`, `node --check app.js`, and a
  20-page end-to-end source run over the problem photos. Release notes:
  `docs/releases-archive/RELEASE_1.3.1.md`; the `v1.3.1` tag triggers the Windows installer
  workflow and the macOS/Linux package workflow.

## Release 1.3.0 (macOS/Linux native + Apple Silicon CoreML + boundary/warp fixes)

Status: included in release 1.3.0. Implemented and tested at source level on
Windows (201 tests pass including opt-in camera-fixture regression; Windows
native and browser-mode desktop smokes pass). A `unix` CI matrix
(`ubuntu-latest`, `macos-15` Apple Silicon with CoreML provider check)
validates the macOS/Linux source paths; macOS/Linux PyInstaller packages are
built on their target OS by `.github/workflows/release-unix.yml` and uploaded
to the same GitHub release (verified run `49324386983` for `v1.3.0`).

- `pipeline/page_boundary.py` (post-1.2.0 cropping/warp fixes from real-book
  testing): outer page edges now come from scanning inward from each frame
  border against local background colour with a sustained non-background run
  and a bright-paper inward check (preserves warm/cream page margins, ignores
  dark clamps/cradles/cover bars). Raw candidate points use RANSAC with
  linear-vs-quadratic selection and tight curvature limits
  (`_fit_candidate_curve`, left/right ≤1.2% width, top/bottom ≤3.5% height);
  `_eval_curve` linearly extrapolates beyond fitted ranges (no corner blow-up).
  Binding crease uses a two-stage line-integral dark-valley search across full
  page height: global vs near-silhouette-midpoint candidates, preferring the
  near candidate when it reaches ≥45% of global evidence (rejects spiral note
  block / coloured content panel edges as false spine; still supports genuine
  off-centre gutters). Scan geometry failing shape sanity (page height ratios,
  edge slope consistency ≤0.12) falls back to the legacy mask-based curved
  detector, preserving dark-cradle fixture workflows.
  - Geometry audit of a 131-photo real textbook project: 129/129 spread photos
    detected (cover/back-cover are single pages); no width/trapezoid anomalies.
  - 12-page end-to-end reprocess of the reported problem spreads gave clean
    full-page crops, balanced page aspects and no wild warps; spiral summary
    pages recover their left margins.
- New-book defaults (`routes/projects.py`): creating a book now defaults
  `split_spreads=1` (setup form can still disable it), alongside existing
  defaults page_size auto (route), 300 DPI, OCR engine auto, auto-rotate,
  smart crop, smart dewarp, lighting leveling 75%, guarded auto neural
  fallback; `dewarp=0` (deep neural unwarp stays opt-in), `auto_wb=0`,
  `glare_reduction=0`, `export_markdown=0`. Existing projects keep their saved
  options. Tested in `test_reliability.py`.

- `gpu.py`: ONNX provider order is now CUDA → DirectML → **CoreML** → CPU.
  CoreML (official macOS `onnxruntime` wheel) uses `MLProgram`, `MLComputeUnits`
  (`ALL` default, env `TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS`), flexible shapes,
  `FastPrediction`, float32 accumulation and a persistent cache under
  `<data>/ml-cache/coreml` (`TEXTBOOK_SCANNER_COREML_CACHE_DIR`). CoreML session
  init failure falls back to CPU with diagnostics; RapidOCR/orientation/smart
  dewarp/UVDoc/layout all route through the same helpers and shared lock.
  `acceleration_summary()` reports `CoreML / Metal / ANE (<chip>, <units>)`.
- `settings.py`: frozen app root is platform-aware (macOS always
  `~/Library/Application Support/Textbook Scanner`; Windows writable-exe-dir or
  `%LOCALAPPDATA%\Textbook Scanner`; Linux writable-exe-dir or
  `$XDG_DATA_HOME/textbook-scanner`). Tesseract candidates and system tessdata
  discovery cover Homebrew/MacPorts/Linux locations; `_ensure_tessdata()` copies
  extras (pdf.ttf/configs/tessconfigs/langs) from discovered system dirs.
- `desktop.py`: native window on all platforms (Windows WebView2; macOS WKWebView
  via pyobjc; Linux Qt WebEngine via PySide6). Dark window background; platform
  icon selection (`.ico`/`.icns`/`.png`); native message/confirm helpers for
  Windows/macOS (osascript) and Linux (zenity/kdialog), with safe close fallback;
  browser fallback only when native backend cannot start on macOS/Linux or
  `TEXTBOOK_SCANNER_BROWSER=1` (frozen Linux sets `PYWEBVIEW_GUI=qt` and
  `QTWEBENGINE_DISABLE_SANDBOX=1` for the local-only UI).
- Packaging: `TextbookScannerMac.spec` (PyInstaller onedir + `BUNDLE` →
  `Textbook Scanner.app`, `.icns`, `LSMinimumSystemVersion=15.0`, reads version
  from `pyproject.toml`), `TextbookScannerLinux.spec` (onedir binary
  `textbook-scanner`). `scripts/bundle_inputs.py` is platform-aware (pythonnet/clr
  only on Windows; cocoa hidden import on macOS; gtk/qt + PySide6 Qt WebEngine
  hidden imports on Linux when the `linux-native` extra is installed) and bundles
  all three icon formats. `assets/TextbookScanner.png` (256 px) and
  `assets/TextbookScanner.icns` (16–1024 px) generated from the existing `.ico`.
- Linux native window: `pyproject.toml` optional extra
  `linux-native = ["pywebview[pyside6]>=6.2.1; sys_platform == 'linux'"]` (PySide6
  6.12.1 + QtPy in `uv.lock`; LGPL-3.0, notices in `packaging/qt-linux-notice.txt`
  + `packaging/licenses/LGPL-3.0.txt`). PySide6 Linux wheels are
  manylinux_2_34 x86_64 / manylinux_2_39 aarch64; Linux packaged build targets
  x86_64. `start.sh` syncs/runs with `--extra linux-native` on Linux with base-env
  fallback; `--browser` forces browser mode.
- Scripts/docs: `start.sh`, `scripts/setup_macos.sh`, `scripts/setup_linux.sh`,
  `scripts/build_macos.sh`, `scripts/build_linux.sh`, `scripts/install_linux.sh`
  (per-user `~/.local` install/`--uninstall` preserving data/projects),
  `docs/PLATFORMS.md`; README updated. `pyproject.toml` description now
  cross-platform. `.github/workflows/regression.yml` adds an `unix` job on
  `ubuntu-latest` and `macos-15` (Apple Silicon) including a real CoreML
  provider-registration check; Windows job unchanged.
- Tests: added `tests/test_cross_platform.py` (19 tests: CoreML selection/options/
  params/fallback/summary, platform data dirs, tessdata discovery/copy, icons,
  browser fallback, confirm-close, specs/scripts/workflow checks) and
  `tests/test_boundary_fixes.py` (5 tests: spiral-note-block spine, warm
  margins + dark content, dark cradle/clamp bars, bimodal raw-edge fit, linear
  curve extrapolation), plus a new-book defaults test in `test_reliability.py`;
  adapted frozen-settings and directory-picker tests to be platform-neutral.
- Not yet done: no physical Apple Silicon runtime/CoreML benchmark; macOS/Linux
  PyInstaller packages are built by CI on their target OS (`release-unix.yml`,
  run `49324386983` for `v1.3.0`) rather than on this Windows machine; the
  Windows-only `release.yml` creates the release, and `release-unix.yml` uploads
  the macOS/Linux archives to it (also on future `v*.*.*` tags).

## Product constraints

- Local-first desktop app for Windows, macOS (Apple Silicon) and Linux, with a
  native dark app window on each (WebView2, WKWebView, Qt WebEngine); Windows
  remains the single-file exe/installer release.
- Any ordinary local image folder; **no ownCloud integration**, no
  cloud upload, library manager or subscription.
- One book → one searchable, bookmarked `<Book Title>.pdf` (canonical internal
  `out/book.pdf`); optional `<Book Title>.md`, `out/book.txt`, `out/report.json`.
- Preserve camera originals, colours/figures and the last successful PDF.
- Do not change image-quality gates, assume A4, or silently skip failed pages.
- Licensing: CC BY-NC-SA 4.0, Copyright © 2025-2026 Panagiotis Smponias; see
  `LICENSE`, `NOTICE`, `COMMERCIAL.md`, `CLA.md`, `THIRD_PARTY_LICENSES.md`.

## Current implementation

- Local FastAPI + pywebview desktop app (`desktop.py`); pinned single-file
  PyInstaller build embeds Python, OpenCV, OCRmyPDF, RapidOCR, PP-DocLayoutV4,
  UVDoc, tessdata and license/notice docs. Platform-aware launcher/settings use
  WebView2 (Windows), WKWebView (macOS) and Qt WebEngine/PySide6 (Linux, bundled
  in the Linux build); browser fallback exists for macOS/Linux only when no
  native backend starts.
- Three-step workspace: Books/Home with cover thumbnails; **1. Setup & options**;
  **2. Process & Review pages** with progress/activity log, flagged filter and
  page grid; **3. Ready** output panel with **Save PDF…**, **Open PDF** and
  folder actions.
- Staged imports with original capture archives/hashes; complete-page validation;
  atomic output publication with `history/pdf/` retention (newest five);
  checksum/path-validated portable `project.json` export/restore; lock-safe
  project deletion; OS data-folder lock; same-origin mutation checks.
- Settings snapshots, active-job edit guards, per-page cache identities across
  inputs/settings/software/models/edits, stale-output detection and reference-
  safe cleanup of unreferenced derived intermediates.
- Preprocessing: white-sheet light reference (WB-only safe fallback), auto WB,
  lighting/gutter whitening slider (25–100%), overhead glare reduction,
  curved-boundary page/spread mesh rectification (projective + Coons patch,
  robust curved-fold detection), DPI resize, multi-pass/cubic conservative smart
  curl correction, guarded edge-preserving UVDoc fallback (auto on strong/sparse
  curl plus per-page/book neural options), automatic orientation consensus with
  bundled RapidOCR models and Tesseract OSD fallback, clarity restoration.
- OCR: bundled RapidOCR (PP-OCRv6) and optional Tesseract 5; layout-aware reading
  order and table/layout OCR via PP-DocLayoutV4; expected-phrase checks with
  scratch before-curl retry; PDF chapter bookmarks; structured Markdown export;
  optional printed-page labels; `book.txt`/`report.json` sidecars; side-by-side
  visual OCR comparison with explicit engine choice.
- Review dialog: approved/rotate/trim-crop/four-corner camera re-crop/split/
  curl (including deep neural per-page override)/exclude/move/expected phrases,
  keyboard shortcuts, focus-trapped native dialog, zoom, draggable overlays,
  processed/rectified/camera/before-curl previews, hold-to-compare.
- GPU acceleration: ONNX Runtime DirectML on Windows (CUDA optional via
  `scripts/setup_gpu_studio.ps1`) and CoreML on macOS Apple Silicon (MLProgram,
  GPU/ANE/CPU, persistent compile cache, env compute-unit override); UVDoc/layout/
  RapidOCR dispatches serialized through a shared execution lock; runtime version
  fingerprint covers `onnxruntime`, `onnxruntime-directml` and `onnxruntime-gpu`;
  automatic CPU fallback diagnostics in System health.
- Release 1.2.0 geometry/dewarp/manual-crop release: robust curved page/spread boundary reconstruction with projective + Coons mesh rectification, curved fold detection and gradient edge snapping; cubic/multi-pass guarded smart dewarp; edge-preserving guarded UVDoc fallback with per-page neural override; four-corner camera-photo re-crop override with validated persistence, backups and review UI polish. Side-by-side comparison against 1.1.4 on real test books confirmed complete curved page margins, no facing-page strips, full titles/inner text and straighter left-page text; tests now 176 passing.
- Release 1.1.4 UI/cancellation fixes: reprocess/rebuild/OCR tools moved to top of Step 2 with explicit stage/full-rebuild actions, preview modal background scroll lock, and cancelled preprocessing status/UI refresh fixes.
- Release 1.1.3 licensing/installer/docs standardization: CC BY-NC-SA 4.0 license/notice files bundled in exe/installer/ZIP, publisher/copyright/license-page/start-menu uninstall shortcut, `TextbookScanner-<version>-windows-x64-setup.exe` naming and historical doc consolidation.
- Release 1.1.2 audit fixes: serialized UVDoc inference, CUDA runtime fingerprint,
  `book.txt` page preview fast path, image path containment, flag deduplication,
  compare/log validation, review reorder DOM sync and resilient JSON error
  handling, flash-level allowlist.

## Key files

`desktop.py`: native pywebview window/startup.
`src/textbook_scanner/main.py`: FastAPI app, middleware, pipeline jobs.
`routes/projects.py`: home/settings/projects/backup/delete/output routes.
`routes/pages.py`: page metadata/edit/image/dewarp routes.
`routes/jobs.py`: job control/logs/engine/compare routes.
`routes/shared.py`: templates, shared validators/helpers.
`db.py`: SQLite schema/migrations/allowlists; `jobs.py`: single-worker runner,
cancellation; `provenance.py`: stage identities, manifest/hash cache;
`backups.py`: validated backup/restore; `maintenance.py`: safe GC;
`settings.py`, `versions.py`, `gpu.py`, `models.py`, `doctor.py`.
Cross-platform: `TextbookScannerMac.spec`, `TextbookScannerLinux.spec`,
`scripts/setup_macos.sh`, `scripts/setup_linux.sh`, `scripts/build_macos.sh`,
`scripts/build_linux.sh`, `scripts/install_linux.sh`, `start.sh`,
`assets/TextbookScanner.{png,icns}`, `docs/PLATFORMS.md`,
`packaging/qt-linux-notice.txt`, `packaging/licenses/LGPL-3.0.txt`,
`tests/test_cross_platform.py`, `tests/test_boundary_fixes.py`.
`pipeline/`: import/preprocess/prepare/build_pdf/ocr/compare/orientation/
dewarp/smart_dewarp/layout/calibration/geometry.
`templates/`, `static/`: UI, offline Inter font + font license, app JS/CSS.
`packaging/windows.iss`: per-user Inno Setup installer; `scripts/build_installer.py`:
installer/portable ZIP/checksums; `scripts/bundle_inputs.py`: shared PyInstaller
assets/license docs; `scripts/test_installer.py` / `packaged_regression.py`.
`docs/INSTALLER.md`: packaging/install details; `docs/HISTORY.md`: historical archive.

## Verification

- Full source suite with `TEXTBOOK_SCANNER_REGRESSION=1` and
  `TEXTBOOK_SCANNER_CORPUS=1`: **201 tests ran and passed** (176 at v1.2.0 + 19
  cross-platform + 5 boundary-fix + 1 defaults tests); `ruff check src tests
  desktop.py` and `node --check src/textbook_scanner/static/app.js` pass.
  `uv lock --check` and `uv run --locked --extra linux-native` (no-op on
  Windows) pass. Opt-in dark-cradle camera fixture regression
  (`tests/test_spread_regression.py`) passes (aspect ~1.399).
- GitHub CI: `Scanner regressions` run `49320536473` on `main` passed on
  **Windows, Linux (`ubuntu-latest`) and macOS Apple Silicon (`macos-15`,
  including the real CoreMLExecutionProvider registration check)**. Release
  workflow run `49321584008` passed all source-regression, payload-build,
  installer-smoke, asset-verification and publish steps and created release
  `v1.3.0` with installer, portable ZIP and checksums. Release workflow
  `Release macOS and Linux packages` run `49330844380` (dispatched on `v1.3.0`)
  passed all four jobs: `macos-15-intel` 5m48s Intel payload + OCR/dependency
  smoke (`onnxruntime` 1.23.2, `pikepdf` 10.13.0.post1, RapidOCR import, CPU
  provider, `lipo -archs` x86_64), `macos-15` 1m47s arm64 payload, `macos-15`
  3m13s universal DMG merge/publish, and `ubuntu-22.04` 15m59s Linux package
  build/publish (`.deb`, `.AppImage`, `.rpm`, tarball). It published the
  universal DMG and removed the earlier arm64-only ZIP/checksum; the published
  release `SHA256SUMS.txt` was updated to list all seven downloads.
  Earlier run `49324386983` built the initial arm64 ZIP + Linux tarball.
- Note: the duplicate tag-push `Scanner regressions` run `49321583737` showed
  a Windows-only flake in `test_running_preprocess_job_can_be_cancelled_cleanly`
  (a background test job outlived its isolated temp DB on a slower runner).
  Fixed in the test suite after release by waiting for the job manager to go
  idle in `ReliabilityTests.tearDown` and extending cancellation test waits;
  `tests.test_reliability` (25 tests) passes locally after the fix. The release
  workflow's own source-regression step passed before publishing.
- Real-book validation: 131-photo textbook project audit (129/129 spread photos
  detected, 0 trapezoid width anomalies) and 12-page end-to-end reprocess of
  the reported problem photos; outputs visually checked full-page, balanced, no
  cut-off margins or spine-block confusion.
- Cross-platform desktop smokes on Windows: native WebView2 window start/autoclose
  and forced browser-mode start/autoclose both exited 0 with isolated
  `TEXTBOOK_SCANNER_HOME`. `scripts/bundle_inputs.py` verified directly with a
  temporary PyInstaller workpath on Windows (icons + Windows hidden imports).
  macOS/Linux builds & CoreML runtime are left to CI/real hardware.
- Release 1.2.0 local single-file payload and installer (historical): package
  regression passed native window, 2 pages, 2,829/2,732 extracted characters,
  originals untouched, job `done`; Inno Setup + verified Microsoft WebView2
  bootstrapper isolated install/upgrade/native-startup/uninstall smoke passed.
- Release 1.3.0: assets are produced by `.github/workflows/release.yml` on the
  `v1.3.0` tag (run `49321584008`): source regressions, PyInstaller single-file
  payload, CI manifest refresh, Inno Setup installer + portable ZIP, isolated
  silent installer install/upgrade/uninstall smoke (`--skip-native`), asset
  verification and GitHub release publish all passed. Hashes above are from the
  published release; verify downloads against its `SHA256SUMS.txt`.

## Important invariants

- Rotate the whole spread before splitting; otherwise left/right order reverses.
- Rectified pages skip redundant warp/Hough deskew/UVDoc. Unknown boundaries keep
  the frame; do not reintroduce blind outer trim or cross-page crop guesses.
- Calibration uses the primary EXIF-corrected phone MPO frame. WB-only is a normal
  fallback; precise white-sheet/page placement is not required.
- A guard failure is unavailable evidence, never approval. Keep current curl
  mesh constraints and native-resolution retention gates.
- Approval is not permission to omit a failed page. Only explicit exclusion
  changes the expected output page set.
- Keep job settings fixed; mutable UI state cannot change a running job.
- Progress is telemetry, not a reason to fail otherwise valid OCR.
- Restore validates before registration and always creates a fresh project.
- Legacy source imports lack camera archives/import snapshots. They remain
  usable, but need a one-time original re-import for full reconstruction.
- Keep `AppId` `Panolix.TextbookScanner` and `AppUserModelID`
  `Panolix.TextbookScanner` stable for clean upgrades; only display publisher is
  `Panagiotis Smponias`. Uninstaller leaves `data/` and `projects/` untouched.
- License/legal files (`LICENSE`, `NOTICE`, `COMMERCIAL.md`, `CLA.md`,
  `THIRD_PARTY_LICENSES.md`, Inter font `LICENSE.txt`) must stay bundled in exe
  resources, installer `{app}\docs\` and portable ZIP; versioned release notes
  must remain untouched.

## Tools/builds

- Windows setup: `packaging/windows.iss`, built by `scripts/build_installer.py`
  using Inno Setup 6.7.3 and a Microsoft-signed WebView2 bootstrapper.
- Historical local release sequence (current Windows builds use the one-folder `TextbookScanner.spec`, see [`INSTALLER.md`](INSTALLER.md)):
  `uv sync --locked` → `scripts\models.py --download` → tests →
  `pyinstaller --noconfirm --clean TextbookScanner.spec` →
  `scripts\refresh_release_manifest.py --dir 'dist\Textbook Scanner'` →
  `scripts\packaged_regression.py --exe 'dist\Textbook Scanner\Textbook Scanner.exe'` →
  `scripts\build_installer.py ...` → `scripts\test_installer.py --installer ...`.
- Asset naming: `TextbookScanner-<version>-windows-x64-setup.exe` +
  `TextbookScanner-<version>-Windows-x64.zip` (portable extra) +
  `SHA256SUMS.txt`; release title `Textbook Scanner v<version>`.
- macOS (Apple Silicon / arm64 only): `bash scripts/setup_macos.sh` →
  `bash scripts/build_macos.sh` (arm64 ZIP payload) →
  `bash scripts/make_macos_dmg.sh` → `dist/release/TextbookScanner_<version>_arm64.dmg`
  + `SHA256SUMS-macos-arm64.txt`. Intel Macs are not supported (1.5.1 was the
  last Intel-compatible release).
- Linux: `bash scripts/setup_linux.sh` → `bash scripts/build_linux.sh` →
  `dist/release/TextbookScanner_<version>_amd64.deb`,
  `TextbookScanner_<version>_amd64.AppImage`,
  `TextbookScanner-<version>-1.x86_64.rpm`,
  `TextbookScanner-<version>-Linux-x86_64.tar.gz` +
  `SHA256SUMS-linux-x86_64.txt`; optional `bash scripts/install_linux.sh`.
- Linux native-window extra: `linux-native` (PySide6 6.12.1 + QtPy 2.4.3 in
  `uv.lock`; LGPL-3.0; only installed on Linux). Linux wheel floor for PySide6:
  glibc 2.34 x86_64 / glibc 2.39 aarch64.
- Tagged `v*.*.*` pushes can run `.github/workflows/release.yml`; local builds
  use the same scripts and are verified locally. CI refreshes the manifest hash
  for its own payload; release `SHA256SUMS.txt` is authoritative.
- Tool/runtime baseline: Python 3.14.10; uv/build backend 0.13.10; FastAPI
  0.165.0; pypdf 7.1.1; OCRmyPDF 17.14.2; RapidOCR 3.10.0; OpenCV 5.1.0.95;
  ONNX Runtime DirectML 1.24.4 (Windows; `onnxruntime` 1.32.0 for non-Windows
  lock); Pillow 13.0.0; pywebview 6.2.1; PyInstaller 6.22.3; native Windows
  Tesseract 5.5.3 (optional). Python 3.15 lacks the required ONNX Runtime
  Windows wheel. macOS builds require Apple Silicon (arm64) with the locked
  Python 3.14 environment; CoreML is selected on macOS where the official
  `onnxruntime` wheel exposes it. Intel macOS support was dropped in 1.6.0
  (1.5.1 was the last Intel-compatible release).
- Release `SHA256SUMS.txt` lists all seven published downloads; per-platform
  checksum files are attached alongside it. The 1.3.0 checksum manifest is
  verified against the uploaded assets and the release body lists all hashes.

## Remaining scope limits

- No guaranteed full OCR accuracy or reading order on complex layouts; no
  recovery of hidden, blurred or glare-obscured text.
- No GPU model rewrite or automatic assumption that downscaled detection or more
  workers improve quality; preprocessing remains deliberately bounded/serial.
- Cross-platform limits: macOS needs 15+ Apple Silicon (pinned ONNX Runtime 1.32
  wheel is arm64 + macOS 14; OpenCV 5.1/pikepdf wheels need macOS 15; Intel Macs
  are not supported since 1.6.0); Linux
  packaged builds target x86_64 (glibc 2.34+); CoreML acceleration is
  unit-tested and CI-checked for provider registration but still needs real
  Apple Silicon performance/accuracy verification. macOS/Linux distributables are
  unsigned/ad-hoc; they are published to the GitHub release by
  `release-unix.yml` (CI-built/verified, not manually launched on real macOS/Linux
  hardware in this Windows session).
- Complex tables, captions, maps and historical fonts remain difficult; review
  flagged pages and keep originals.
- Keep school scans private and respect copyright/school rules; do not share
  entire copyrighted textbooks.

