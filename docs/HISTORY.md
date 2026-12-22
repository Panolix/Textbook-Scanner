# Textbook Scanner — historical archive

> **Historical / superseded record.** Everything below documents earlier
> development snapshots, reviews, audits and research notes. It is **not**
> current state or current documentation. For current operation see
> [`../README.md`](../README.md), [`HANDOFF.md`](HANDOFF.md),
> [`INSTALLER.md`](INSTALLER.md), the current release notes in
> `docs/RELEASE_<version>.md`, and older notes in `docs/releases-archive/`.

This file consolidates the superseded standalone review, audit, handoff-plan,
pre-0.2 README and dewarp-research snapshots into one place.

## Release chronology

- **2026-11-20 — initial app:** local FastAPI/pywebview scanner with import →
  preprocess → img2pdf → OCRmyPDF pipeline, separate white-sheet light
  reference, single-page geometry, guarded automatic curl correction, MPO/phone
  reference support and packaged-exe smoke tests.
- **2026-11-24 — OCR parallel speedup:** output-neutral OCR worker pool (up to 4
  Tesseract / 2 RapidOCR workers) and lossless OCRmyPDF optimize=1.
- **2026-11-25 — 0.1.1 maintenance + review:** dependency/lock refresh, Python
  3.14.10 pin, broad safety review and implementation plan.
- **2026-11-26 — 0.2.0 audit fixes:** manifest hash cache/locking, backup
  validation, reference-safe cleanup, corrupt-sidecar handling, output
  containment, input validation, atomic sidecars, Doctor version cache, native
  review dialog and Windows installer.
- **2026-12-06 — searchable-PDF quality pass (0.2.1–0.2.5):** before-curl OCR
  retries for expected phrases, page warnings, page labels, per-page curl
  overrides, layout-aware multi-column OCR, safer DOCX/layout handling and
  better geometry.
- **2026-12-10/11 — 0.3.x–1.0.0:** DirectML GPU acceleration, PP-DocLayoutV4
  layout OCR, PP-OCRv6 medium recognition, pincushion-free dewarp and clarity
  restoration, titled PDFs, global output folder, safe deletion, unified
  3-step workspace, book-wide orientation consensus, bookmarks, Markdown export,
  glare/lighting controls and visual OCR compare.
- **2026-12-12 — 1.1.0/1.1.1:** offline Inter font, open-book icon, PDF
  bookmarks, Markdown export, fast orientation verification, visual OCR compare,
  lock-safe deletion, export collision guard and GPU fallback diagnostics.
- **2026-12-14 — 1.1.2:** post-1.1.1 audit fixes (serialized UVDoc inference,
  CUDA runtime fingerprint, `book.txt` page-text fast path, path containment,
  flag deduplication, compare/log guards, review reorder fix, flash allowlist).
- **2026-12-14 — 1.1.3:** CC BY-NC-SA 4.0 licensing/legal files and bundled
  notices, canonical installer publisher/metadata/license page/uninstall
  shortcut, `TextbookScanner-<version>-windows-x64-setup.exe` naming, README
  installation/features accuracy, and consolidation of superseded docs into
  this historical archive.
- **2026-12-14 — 1.1.4:** UI cleanup moving the reprocess/rebuild/OCR tools
  panel to the top of Step 2 with explicit stage/full-rebuild actions, preview
  dialog background scroll lock, and clean cancellation fixes (status reset
  after cancelled preprocessing and UI refresh after cancellation).
- **2026-12-14 — 1.2.0:** Curved page/spread boundary detection and projective +
  Coons mesh rectification; stronger cubic/multi-pass smart dewarp; guarded
  edge-preserving UVDoc fallback and per-page neural override; four-corner
  camera-photo re-crop override and review UI polish; 176-test regression suite.
- **2026-12-14 — 1.3.0:** native desktop windows on Windows/macOS/Linux
  (WebView2, WKWebView, bundled Qt WebEngine), Apple Silicon CoreML acceleration
  for UVDoc/layout/RapidOCR, platform-aware data paths/Tesseract discovery,
  macOS `.app` and Linux tarball/install scripts, Unix CI matrix and 195-test
  regression suite.

Detailed per-release changes remain in the preserved `docs/RELEASE_*.md` files (current `1.x` line) and `docs/releases-archive/` (pre-reset releases `0.2.0`–`1.6.3`).

> **Version-reset note:** The earlier `1.x` release line ran up to `v1.6.3` (2026-12-18). The public version numbering was then reset to `v1.0.0` (continuing through `v1.1.12` and later). All pre-reset release notes (`0.2.0`–`1.6.3`) are archived in `docs/releases-archive/`.

## Pre-0.2.0 implementation snapshot (2026-11-20 to 2026-11-25)

- Built for a German user scanning schoolbooks with a 20° book cradle and
  Fujifilm APS-C camera; any local image folder is accepted, no cloud/ownCloud
  integration, native dark WebView2 window from a single-file exe.
- Initial architecture: `desktop.py` picks a free port and starts local uvicorn;
  `pipeline/import_images.py` archives originals, rotates spreads before
  splitting and rectifies pages; `preprocess.py` handles white-sheet/auto white
  balance, optional UVDoc, deskew and DPI; `build_pdf.py` embeds JPEGs via
  img2pdf; `ocr.py` runs OCRmyPDF/RapidOCR; SQLite in `data/app.db` stores
  projects/pages/jobs; `projects/<slug>/` stores derived artifacts and outputs.
- Historical test snapshots grew from 19 to 54 to 79 to 95+ tests while adding
  calibration, single-page geometry, smart curl checks, panel review/backup,
  job cancellation, restore validation and synthetic OCR corpus tests. Current
  test state is in [`HANDOFF.md`](HANDOFF.md).
- Early packaged builds verified separate white-sheet calibration, MPO/phone
  JPEG primary-frame handling, flexible reference white balance, single-page
  195×260 mm and A4 output, two-page spread fixture output, and native window
  startup. Original photos and the real app database were kept untouched;
  temporary state lived under `%TEMP%\opencode\`.
- **Old constraints:** flat-field/white-sheet calibration corrects lighting and
  colour cast, not perspective or page curl; rectified pages skip UVDoc/Hough
  deskew; whole spread is rotated before splitting; failed/uncertain crops keep
  the full frame and flag review; images are never binarized/redrawn (OCR is an
  invisible text layer only).
- Historical build hashes, temporary backup paths and old exe names were
  superseded by release manifests and the current `docs/INSTALLER.md`.

## 2026-11-25 review (superseded)

The original review verdict was that the pipeline was a useful personal scanner
but needed stronger safety before unattended whole-book use. Its main findings
were implemented for 0.2.0:

- **Data safety:** staged imports/generations so failed re-imports cannot
  destroy the previous book; complete-page validation so stale/failed pages
  cannot enter a PDF; immutable original camera archives with hashes; settings
  snapshots and active-job edit guards; revision keys for import/prep/PDF/OCR;
  atomic publication with rollback and PDF history retention.
- **Quality/review:** expected-phrase OCR checks with before-curl retry,
  flagged-page filtering and keyboard review, modal preview with crop/split/curl
  overrides, source/camera/before-curl comparisons, zoom and focus handling.
- **Portability/recovery:** checksum/path-validated portable `project.json` and
  ZIP backup/restore into a new project; rebuild from archived originals;
  reference-safe cleanup; corrupt JSON sidecars/reports degrade safely.
- **Packaging/docs:** pinned models with SHA-256, verified atomic downloads,
  PyInstaller asset collector shared by release specs, Windows Inno installer,
  ruff + pip-audit CI gates, synthetic OCR corpus and docs split into current
  handoff vs history.
- **Not adopted:** speculative large GPU/model rewrites, unvalidated detector
  parallelism changes or aggressive image-quality shortcuts.

## 2026-11-26 independent audit (superseded)

Findings from the v0.2.0 audit and their resolution:

| ID | Topic | Outcome |
| --- | --- | --- |
| A1 | Manifest re-hashed whole project on every edit | Implemented size/mtime manifest cache with serialized saves |
| A2 | Intermediate generations/work/thumbs grew unbounded | Reference-safe GC of unreferenced intermediates |
| A3 | Export could create archive restore rejects | Export validates required files and original hashes first |
| A4 | Corrupt/partial JSON sidecars returned 500 | Safe JSON reads and graceful degradation |
| A5 | Manifest write failures masked work or turned successes into errors | Best-effort manifest saves with warnings |
| A6 | Output route could serve arbitrary project files | Output containment within `out/` |
| A7 | Malformed `flatfield_page` caused 500 | Validated positive page number with redirect error |
| A8 | Manifest write race | Judged overstated; existing re-read + atomic write converged |
| A9 | `GET /backup` mutated `project.json` | Intentional manifest refresh |
| A10 | Restore held manager lock during I/O | Intentional single-user serialization |
| A11 | Doctor checks on every project page load | Optimization implemented via process-lifetime caching |
| A12 | Origin check only when `Origin` present | Intentional local same-origin guard |

Preserved invariants: approval never permits omitting a failed page; only
explicit exclusion changes the output page set; job settings stay fixed during a
run; progress telemetry must not fail valid OCR; restore validates before
registration and creates a fresh project; legacy source imports need one-time
re-import for camera archives.

## 2026-11-26 agent work plan (superseded)

The implementation plan mapped tasks to the audit findings: manifest cache +
lock (A1), backup export validation (A3), reference-safe GC (A2), safe JSON and
non-fatal manifest failure handling (A4/A5), and small validation/containment
fixes (A6/A7). All were completed and covered by `tests/test_audit_fixes.py`;
the detailed step-by-step plan and open questions are obsolete.

## 2026-12-06 dewarp and page-flattening research (superseded)

Experiments at v0.2.1 evaluated keeping perspective rectification plus the
symmetric curl fit, asymmetric span-fitted candidates, edge fallbacks,
page_dewarp-style cubic models, UVDoc, Flattener, SyntheticDoc, DocTr and
DocScanner. Recommendation and result:

- Keep existing perspective rectification and conservative symmetric curl
  fitting; the asymmetric candidate improved synthetic bends but lost on a
  photographed page.
- Fix redundant OCR work before spending time on new weights; a conservative
  edge fallback for singles/spreads remained a possible future study, not an
  active requirement.
- Learned-model alternatives were not adopted; benchmark on real textbook
  scans and reject changes that lose protected content or fail geometry guards.
- **License note retained for distribution:** upstream UVDoc is MIT-licensed;
  the pinned third-party ONNX export card labels the export Apache-2.0. Retain
  upstream MIT notice and verify artifact provenance before redistribution (see
  `THIRD_PARTY_LICENSES.md`).

## Historical capture notes

Preserved from the pre-0.2 README for camera/lighting setup context:

- Shoot with a glass platen if helpful; for the Fujifilm X-T5 use consistent
  manual focus/WB, low ISO (125), f/8, 1/125 s, EFCS, IBIS off and a moderate
  focal length (16 mm was too wide/soft for spreads; 23–27 mm preferred).
- One page or one double-page spread per photo. Rotate spreads before splitting.
- For a white-sheet reference, use a matte blank sheet (not glossy photo paper)
  under the same lighting, camera/lens/aperture/ISO/WB; fill the same frame
  area, avoid clipped whites by shooting slightly underexposed, and reshoot if
  the lamp/camera/cradle moves. Exact placement is not required for global white
  balance; spatial correction needs compatible framing/coverage with safe
  WB-only fallback.
- White-sheet reference corrects illumination/colour cast, not perspective or
  curl. Auto WB is the fallback when no sheet was shot.
- Page shape `auto` estimates proportions from photos (297 mm only a scale
  reference); known A5/A4/A3 or measured custom dimensions are more exact.
  Changing page shape requires re-import.
- Keep school scans private and respect copyright/school rules; do not share
  complete copyrighted textbooks.

## Historical open questions (as of 2026-11-25; now superseded)

Old notes listed retention limits, whether `approved` should gate publication,
single-page real-capture validation, flat-book gutter behavior and potential
new boundary models. These questions were resolved or superseded by later
releases (bounded PDF history/backup retention, explicit review/exclusion
semantics, image-quality gates, source re-import rules and current packaging).
See [`HANDOFF.md`](HANDOFF.md) for current open scope limits only.
