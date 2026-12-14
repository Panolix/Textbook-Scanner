# Textbook Scanner — current handoff

Updated 2026-12-14. Current release: **1.2.0**.

Current locally built payload: `dist\Textbook Scanner.exe`, **429,176,033 bytes**,
SHA-256
`51f272fd9ce17e0cabbdd71da7341d1c84fbcc759e7e5a59e2893d1f2a81d903`.
Installer: `TextbookScanner-1.2.0-windows-x64-setup.exe`, SHA-256
`be2c2d1c5e8aa8d15d4de31706cfe070b32bfb84b521117af3740328a7f7e15e`.
Portable ZIP (Textbook Scanner-specific extra): `TextbookScanner-1.2.0-Windows-x64.zip`,
SHA-256 `16c408bf034f40a5c30e1382fb28e84a5bc090d091927ebdb6829fa7de69f397`.
Verified payload/version hashes are in `packaging/release-manifest.json`.
Earlier history, reviews, audits and research are consolidated in
`docs/HISTORY.md`; versioned release notes remain in `docs/RELEASE_*.md`.

## Product constraints

- Local Windows desktop app, native dark WebView2 window, single-file exe.
- Any ordinary local Windows image folder; **no ownCloud integration**, no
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
  UVDoc, tessdata and license/notice docs.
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
  `scripts/setup_gpu_studio.ps1`); UVDoc/layout/RapidOCR dispatches serialized
  through a shared execution lock; runtime version fingerprint covers
  `onnxruntime`, `onnxruntime-directml` and `onnxruntime-gpu`; automatic CPU
  fallback diagnostics in System health.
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
`pipeline/`: import/preprocess/prepare/build_pdf/ocr/compare/orientation/
dewarp/smart_dewarp/layout/calibration/geometry.
`templates/`, `static/`: UI, offline Inter font + font license, app JS/CSS.
`packaging/windows.iss`: per-user Inno Setup installer; `scripts/build_installer.py`:
installer/portable ZIP/checksums; `scripts/bundle_inputs.py`: shared PyInstaller
assets/license docs; `scripts/test_installer.py` / `packaged_regression.py`.
`docs/INSTALLER.md`: packaging/install details; `docs/HISTORY.md`: historical archive.

## Verification

- Full source suite with `TEXTBOOK_SCANNER_REGRESSION=1` and
  `TEXTBOOK_SCANNER_CORPUS=1`: **176 tests ran and passed**;
  `ruff check src tests desktop.py` and
  `node --check src/textbook_scanner/static/app.js` pass.
- Local single-file payload built with PyInstaller (`dist\Textbook Scanner.exe`,
  hash above); package regression passed native window, 2 pages, 2,829/2,732
  extracted characters, originals untouched, job `done`.
- Local installer `TextbookScanner-1.2.0-windows-x64-setup.exe` built with Inno
  Setup 6.7.3 + verified Microsoft WebView2 bootstrapper. Isolated installer
  test passed install, same-folder upgrade, native installed-app startup and
  uninstall with seeded data/photo markers intact, license docs verified and
  production shortcuts untouched.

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
- Local release sequence:
  `uv sync --locked` → `scripts\models.py --download` → tests →
  `pyinstaller --noconfirm --clean TextbookScannerOneFile.spec` →
  `scripts\refresh_release_manifest.py --exe 'dist\Textbook Scanner.exe'` →
  `scripts\packaged_regression.py --exe 'dist\Textbook Scanner.exe'` →
  `scripts\build_installer.py ...` → `scripts\test_installer.py --installer ...`.
- Asset naming: `TextbookScanner-<version>-windows-x64-setup.exe` +
  `TextbookScanner-<version>-Windows-x64.zip` (portable extra) +
  `SHA256SUMS.txt`; release title `Textbook Scanner v<version>`.
- Tagged `v*.*.*` pushes can run `.github/workflows/release.yml`; local builds
  use the same scripts and are verified locally. CI refreshes the manifest hash
  for its own payload; release `SHA256SUMS.txt` is authoritative.
- Tool/runtime baseline: Python 3.14.10; uv/build backend 0.13.10; FastAPI
  0.165.0; pypdf 7.1.1; OCRmyPDF 17.14.2; RapidOCR 3.10.0; OpenCV 5.1.0.95;
  ONNX Runtime DirectML 1.24.4 (Windows; `onnxruntime` 1.32.0 for non-Windows
  lock); Pillow 13.0.0; pywebview 6.2.1; PyInstaller 6.22.3; native Windows
  Tesseract 5.5.3 (optional). Python 3.15 lacks the required ONNX Runtime
  Windows wheel.

## Remaining scope limits

- No guaranteed full OCR accuracy or reading order on complex layouts; no
  recovery of hidden, blurred or glare-obscured text.
- No GPU model rewrite or automatic assumption that downscaled detection or more
  workers improve quality; preprocessing remains deliberately bounded/serial.
- Complex tables, captions, maps and historical fonts remain difficult; review
  flagged pages and keep originals.
- Keep school scans private and respect copyright/school rules; do not share
  entire copyrighted textbooks.

