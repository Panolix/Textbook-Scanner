# Textbook Scanner — current handoff

Updated 2026-12-06. Current feature release: **0.2.3**.

Canonical exe: `Textbook Scanner.exe`, **240,975,714 bytes**, SHA-256
`ADE670D008DDCFE0A9BC551DF25983E3D8461E298E4BBE453DE51CA64C9EA5B5` (0.2.1).
The locally built and packaged-tested 0.2.2 payload is `dist\Textbook Scanner.exe`,
**240,988,245 bytes**, SHA-256
`8C2A2E5A2E255DD07484062DB7EC2214FDF7E9F34F3AEC59BEBE037EA169E6F3`.
Replace the canonical/installed app only after the 0.2.2 installer is installed
and verified; this source checkout was not silently upgraded.

## Product constraints

- Local Windows desktop, native dark WebView2 window, single-file exe.
- Any ordinary local Windows image folder; **no ownCloud integration**.
- One book → one searchable `out/book.pdf`; no library/search service.
- Preserve camera originals, colours/figures and the last successful PDF.
- Do not change image-quality gates, assume A4, or silently skip failed pages.

## Implemented since the initial review

- Staged import generations and transactional page-list promotion. Original
  JPEG/PNG/TIFF/WebP and RAW files are retained with content hashes.
- Archived originals can rebuild the book when the source folder disappears.
- Complete-page validation; failed or stale work cannot enter a successful PDF.
- Settings snapshots, active-job edit guards, deduplication, source/geometry
  revision tracking, automatic geometry rebuild and stale-output warnings.
- Per-page preprocessing and PDF/OCR caching with software/model identities.
- Isolated OCR child process with real progress, cancellation and safe output
  promotion. A Windows progress-file read lock cannot abort OCR.
- Versioned work/preview artifacts avoid overwriting images held by a viewer.
- Native folder picker on new-book and settings screens, with manual fallback
  in the browser/debug UI. Its bridge is restricted to the local app origin.
- Flagged-page filtering/navigation, native accessible review dialog, zoom,
  source/camera/before-curl previews, approval, rotation, crop, split override,
  exclusion, ordering and optional expected-phrase checks.
- OCR comparison on selected pages. Expected-phrase omissions veto publication;
  engine choice remains explicit and comparisons never replace the book PDF.
- Portable `project.json`, checksum/path-validated ZIP export/restore into a
  new project; OS-backed instance lock and same-origin mutation checks.
- Pinned model manifest, verified atomic downloads, richer Doctor checks,
  shared one-file/one-folder asset collection and release metadata.
- Redistributable synthetic OCR corpus and Windows CI workflow. Private real
  photos are not committed or redistributed.
- **2026-11-26 audit fixes:** a manifest-only size/mtime hash cache with serialized
  saves; export refuses missing/unreadable required files and validates original
  checksums; reference-safe cleanup of unreferenced generations/work/thumbnails;
  corrupt JSON sidecars and reports degrade instead of returning 500; manifest
  failures no longer turn committed edits or completed stages into errors;
  `out/` path containment; validated `flatfield_page` input; atomic geometry and
  dewarp sidecars; and a process-lifetime Doctor tool-version cache.
- **2026-12-06 searchable-PDF quality pass (source only; canonical exe not replaced):**
  accepted curl corrections keep a hash-verified pre-curl raster, and OCR retries
  only the pages whose supplied phrases were lost by that warp. The OCR report flags
  blank or unusually sparse pages in review, and Auto honors a current engine
  comparison instead of silently preferring RapidOCR. Added per-page curl overrides
  and optional PDF printed-page labels. Also fixed: native guard retries on
  unavailable evidence, EXIF dimensions in DB rows, legacy white-sheet cache
  invalidation, UVDoc grid alignment, POSIX child cleanup, orientation fallback
  language, ZIP member lookup and extraction bounds, duplicate hashing/RAW copies.
  The processing revision was bumped once, so affected pages reprocess on the next
  run; published PDFs and originals are untouched until then.

## Key files

`main.py`: routes, guarded mutations, review/comparison APIs, pipeline.
`db.py`: backward-compatible migrations, transactional import/order updates.
`jobs.py`: single-job executor, immutable settings snapshot, cancellation.
`provenance.py`: stage identities, portable manifest, hash cache, diagnostic paths.
`backups.py`: checksum/path/settings validation and non-overwriting restore.
`maintenance.py`: reference-safe cleanup of derived intermediates.
`desktop_bridge.py`: same-origin native folder selection.
`app_lock.py`: OS data-folder lock.
`ocr_worker.py` / `ocr_progress.py`: isolated OCR and best-effort IPC telemetry.
`models.json` / `models.py`: pinned assets and verification.
`pipeline/prepare.py`: shared original-import/rebuild decision.
`pipeline/import_images.py`, `preprocess.py`, `build_pdf.py`, `ocr.py`,
`compare.py`: stages and quality checks.
`scripts/bundle_inputs.py`: both release specs' shared verified assets.
`scripts/refresh_release_manifest.py`: refresh the CI payload hash before packaging.
`.github/workflows/release.yml`: tagged Windows build/installer/release workflow.

## Verification

- **95/95 source tests passed** in the 2026-11-26 audit-fix run (**3 skipped**),
  including 16 new regressions for manifest caching/locking, safe manifest
  failures, backup validation, reference-safe cleanup, corrupt sidecars, output
  containment, settings parsing and missing-original restore rejection. No image,
  OCR, geometry or page-order algorithms were changed.
- **100/100 source tests passed** on 2026-12-06 with both opt-in corpus and private
  camera regressions enabled. The rebuilt single-file executable passed the packaged
  two-page smoke test (2,759/2,819 characters, native window, originals unchanged).
- **Real ownCloud book re-run (2026-12-06):** five spreads → ten pages, labels
  10–19. A current comparison measured RapidOCR 4/13 vs Tesseract 13/13 of the
  previously inspected prose terms; Auto selected Tesseract. At 150 dpi the revised
  PDF rendered pixel-identically to the previous published PDF. A controlled page-18
  case confirmed that the before-curl retry recovered all six supplied phrases the
  stronger warp lost. Direct UVDoc/Flattener probes were rejected by the existing
  geometry/OCR checks and remain disabled.
- **0.2.1 single-file packaged regression passed:** native window, 2 pages,
  5,578 extracted characters, originals unchanged, job `done`; result at
  `C:\Users\panag\AppData\Local\Temp\opencode\scanner-release-39pmcycc\result.json`.
- **0.2.1 installer validation passed** install, same-folder upgrade from 0.2.0,
  native installed-app startup and uninstall, with seed database/original markers
  retained and production shortcuts untouched; result at
  `C:\Users\panag\AppData\Local\Temp\opencode\scanner-installer-39oevk1d\result.json`.
- **79/79 source tests passed** with both private-camera and synthetic-corpus
  regressions enabled (73.3 s). Syntax-critical Ruff checks also pass. The
  one-folder packaged distribution passed a visible native-window and 2-page
  RapidOCR fixture check with 5,578 extracted characters.
- The single-file packaged release also passed native-window and full real-book
  validation: **10 pages**, **29,218 extracted characters**, all supplied expected
  phrases retained, and source hashes unchanged. Its results are in
  `C:\Users\panag\AppData\Local\Temp\opencode\textbook-scanner-release-0.2.0\test-book-r2\result.json`.

- Full source suite includes unit, UI/API, geometry/calibration, safety,
  cancellation, directory-picker bridge, restore, synthetic OCR and two private
  camera fixtures. Set both regression environment variables in README.
- Real five-spread/white-sheet test ran in isolated state. Results:
  `data/owncloud-improvements-2026-11-25-r2/result.json`.
  Ten pages, white sheet excluded, left/right order retained, original hashes
  unchanged, backup/restore verified, and omissions vetoed publication.
- Source test processing: 122.901 s initially, 1.731 s cached, without resampling.
  On 13 selected visible words, Tesseract retained 13, RapidOCR retained 7 at
  400 dpi. These are targeted checks, **not whole-book accuracy percentages**.
- UI keyboard checks verified flagged filtering, modal focus trapping and Escape
  focus restoration. Directory-picker select/cancel and origin checks use a
  mocked OS dialog boundary; the shipped native bridge must also be smoke-tested.
- `scripts/packaged_regression.py` launches a copied exe in disposable state,
  verifies a visible native window, public workflow, PDF counts/text/phrases,
  and source hashes; it never launches against the real application database.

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

## Tools/builds

Windows setup: `packaging/windows.iss`, built by `scripts/build_installer.py`
using Inno Setup 6.7.3 and a Microsoft-signed WebView2 bootstrapper. Verified
payload version/hash are in `packaging/release-manifest.json`. Portable ZIP and
installer hashes are emitted to `dist/release/SHA256SUMS.txt`. Installer testing
uses `scripts/test_installer.py` with an isolated AppId/data folder; it never
replaces production shortcuts. See `docs/INSTALLER.md`.
Tagged `v*.*.*` pushes trigger `.github/workflows/release.yml`, which builds,
runs the silent installer smoke and publishes the release assets. The CI build
uses `scripts/refresh_release_manifest.py` because its payload hash differs from
the locally verified build; the release's own `SHA256SUMS.txt` is authoritative.
Local 0.2.2 installer validation passed install, upgrade and uninstall with
original/database markers retained; native installed-app startup was skipped
locally (the payload itself passed the native-window packaged regression).
0.2.2 setup SHA-256 is
`02763f2b6b261158f232a61f9a8954034acb11d31ddf0e1741bf11648eb8fd10`;
portable ZIP SHA-256 is
`60e881936b49fef2d173986f26634c7629c8f2c45f736dcb13c191acdc4b6a71`.
The tagged CI build republishes its own hashes in `SHA256SUMS.txt`.

Python 3.14.10; uv/build backend 0.13.10; FastAPI 0.165.0; pypdf 7.1.1.
OCRmyPDF 17.14.2; RapidOCR 3.10.0; OpenCV 5.1.0.95; ONNX Runtime 1.32.0;
Pillow 13.0.0; PyInstaller 6.22.3. Native Windows Tesseract remains 5.5.3.
Python 3.15 lacks the required ONNX Runtime Windows wheel.

Previous deployed 0.1.1 exe, metadata/docs and read-only DB snapshot:
`C:\Users\panag\AppData\Local\Temp\opencode\textbook-scanner-before-improvements-20261125`.
The previous 0.2.0 canonical exe is at
`C:\Users\panag\AppData\Local\Temp\opencode\textbook-scanner-before-0.2.1-20261126\Textbook Scanner-0.2.0.exe`.
0.2.2 build/test outputs are in `dist\release` and the approved temp folders;
the canonical exe must only be replaced after the release installer is
installed and its packaged checks pass.

Remaining scope limits: no guaranteed full OCR accuracy or reading order on
complex layouts, no recovery of hidden/blurred text, no GPU model rewrite, and
no automatic assumption that downscaled detection or more workers improve
quality. Preprocessing remains deliberately bounded/serial; the large measured
gain is validated reuse, not weakened geometry/readability checks.

Earlier history is in `docs/HISTORY.md`, not this current-state summary.
