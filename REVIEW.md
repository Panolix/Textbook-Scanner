# Textbook Scanner review — 2026-11-25

**Follow-up:** the practical safety, review, caching, backup, OCR validation and
packaging changes below were implemented for release 0.2.0. This file preserves
the original findings and reproductions; see `docs/RELEASE_0.2.0.md` and the
current `HANDOFF.md` for implementation and verification. Speculative GPU/model
rewrites and unvalidated detector/parallelism changes were not adopted.

## Verdict

**A good purpose-built personal scanner, but not yet a reliably unattended
whole-book pipeline.** The core stack and conservative image-quality decisions
are sound. Prioritize data safety, complete outputs and useful review controls
over a rewrite, more AI models or GPU acceleration.

Read: `README.md`, `HANDOFF.md`, the external `textbook-scanner-plan.md`,
`ownCloud/textbook_digitization_pipeline.md`, and
`data/phone-test-review-2026-11-20/REVIEW.md`, with saved experiment reports.
Checked the pipeline, routes, job runner, database, UI and packaging code.
Rendered the source UI with isolated sample state, and verified the updated
packaged app's native window and HTTP workflow. This is not a comprehensive
accessibility audit or a benchmark across different books.

The original plan is a draft, not a description of every implemented feature.

## What is already good

- Narrow scope: photos → one searchable PDF, without a library/cloud stack.
- Mature components: OpenCV, img2pdf, OCRmyPDF and interchangeable OCR engines.
- Colour/layout preservation rather than redrawing illustrations or tables.
- Conservative curl correction: anchored edges, geometric checks, independent
  readability evidence, native-resolution veto and retained before images.
- Flexible white-sheet handling, including phone MPO primary frames and a
  safe WB-only fallback when spatial calibration is unsuitable.
- Useful geometry/calibration tests and honest real-page notes. The docs
  correctly distinguish OCR character counts and curvature reductions from
  actual recognition accuracy.
- A simple native desktop shell, local processing and a one-file distribution.
- Existing capped OCR parallelism is sensible; do not remove its memory limits
  merely to use all cores.

## Fix first: correctness and data safety

### 1. Incomplete or stale pages can enter an apparently successful book

Locations: `src/textbook_scanner/pipeline/preprocess.py:498`,
`src/textbook_scanner/pipeline/build_pdf.py:17`,
`src/textbook_scanner/main.py:45`.

Preprocessing catches page failures and returns normally. PDF assembly selects
any existing work file, rather than verifying every expected non-reference page
successfully completed this run. A failed rerun also retains its old work path.

**Reproduced in temporary projects:** two imported pages, one missing source,
yielded `preprocessed_with_errors` followed by a one-page PDF and `pdf_built`.
After a successful earlier preprocessing run, the same fault left the failed
page's old work path and produced a two-page PDF using stale content.

**Recommendation:** block finalization on unresolved page errors unless the user
explicitly excludes them. Track run/revision IDs and compare expected page IDs
and count against the assembled and OCR output. Preserve the last successful
PDF until the complete new output has passed validation.

### 2. Failed re-imports destroy previous results before replacement succeeds

Location: `src/textbook_scanner/pipeline/import_images.py:50` and `:96`.

Import removes source/work/thumbs/out and clears page rows before decoding the
new images. Checking filenames/extensions is not enough to establish validity.

**Reproduced:** importing a corrupt `broken.jpg` raised `UnidentifiedImageError`,
after deleting the previous PDF and leaving zero page rows.

**Recommendation:** stage new imports in a separate generation, validate them,
then switch the database/current generation transactionally. Keep the previous
generation until successful completion, check disk space before starting, and
reject source folders inside directories that the importer resets.

### 3. Settings and outputs do not have consistent revision tracking

Locations: `src/textbook_scanner/main.py:173`,
`src/textbook_scanner/jobs.py:56`,
`src/textbook_scanner/pipeline/build_pdf.py:33`.

Calibration changes are blocked during an active job; ordinary settings saves
are not. The job manager serializes execution, but does not prevent duplicate
queued submissions or snapshot a single configuration for all stages.

**Reproduced:** a settings POST changed DPI to 600 while a process job was
queued. A changed custom size can also be saved without re-import, leaving old
pixel proportions while the PDF layout uses the new long edge. A simple probe
configured 195×260 mm but produced 170.84×260 mm. The UI warns about re-import,
but does not enforce it. Existing PDF freshness warnings cover calibration
changes, not all settings or intermediate-stage changes.

**Recommendation:** snapshot settings at job start, guard active-job changes on
the server, deduplicate submissions, and record which import/preprocessing/OCR
revision produced each output. Show exactly which stages need rerunning.

## Best quality improvements

### Measure OCR coverage, not just whether text exists

`pipeline/ocr.py:139` checks total extracted text; the fixture tests mostly
assert page count, dimensions, selected page numbers and character thresholds.
These checks can pass despite missing visible passages.

The saved phone review already shows the risk: RapidOCR retained 4/13 selected
introductory search terms, while Tesseract retained 13/13 on that sample. This
is not an overall accuracy score or a universal engine ranking.

**Recommendation:** create a small representative ground-truth corpus covering
body text, columns, sidebars, captions, maps, tables and small print. Measure
selected phrase recall, word/character error rates and reading order. Add a
per-book engine comparison on a few pages before processing hundreds. Consider
per-page fallback only after measured evidence; do not blindly merge text layers.

### Make flagged-page review actionable

The present grid and modal provide previews, but not the planned approve,
rotate, crop/split override, exclude, reorder, or next-flagged workflow.
Raw flags such as `dewarp_review` tell users something happened, but do not
explain the diagnostic reason or offer a correction in the inspector.

**Recommendation:** add a flagged-only view, next/previous flagged shortcuts,
plain-language reasons, original-camera/rectified/processed comparisons, zoom,
and a small set of non-destructive manual overrides. This would save more time
than trying to make every detector perfectly automatic. Keep advanced settings
and routine environment checks secondary once import is complete.

The custom preview modal also lacks dialog semantics, focus transfer/trapping
and focus restoration in `templates/base.html` / `static/app.js`; address those
when improving review controls.

### Preserve actual camera originals and recoverable project settings

Original external files are not modified, but the project does not archive
every original JPEG/PNG/TIFF: rectified/split imports store derived JPEGs, and
only RAW files are explicitly archived untouched. The misleading distinction
between an external original and a derived `source/page_XXXX.jpg` matters once
the SD card is cleared or the camera folder moves.

The database holds essential settings, page associations and ordering; there is
no implemented `project.json` manifest that can fully rebuild them. Back up
`data/app.db` as well as project folders. The draft's filesystem-only recovery
claim is not currently satisfied.

**Recommendation:** archive original camera files with hashes and immutable
IDs, save project/settings/order/geometry provenance in a portable manifest,
and provide backup/export and restore validation. Process derivatives from
those originals rather than repeatedly decoding already-rectified JPEGs when
geometry changes.

## Best performance improvements

1. **Stop repeating upright-spread orientation checks.** Imports record a
   nonzero rotation but do not record a successful zero-angle check on spreads.
   Preprocessing therefore checks each half again. A mock-backed probe recorded
   one import check plus two preprocessing checks for one upright spread.
   Persist checked/uncertain/unavailable outcomes separately.
2. **Cache by page and settings revision.** Reuse geometry, lighting, curl
   diagnostics and processed images when their inputs are unchanged. An OCR
   language/engine-only change should reuse preprocessing and PDF assembly.
   Resume completed pages after interruption rather than rerunning everything.
3. **Profile stage timings before adding parallelism.** Curl guards can run OCR
   repeatedly at analysis and native resolution. Detection/flat-field operations
   on 40–48 MP images also allocate large arrays. Benchmark low-resolution
   detection with coordinates mapped back to full resolution and a bounded
   preprocessing pool; preserve all current quality gates and cap memory use.
4. **Improve progress and cancellation.** OCR currently leaves the overall bar
   near the start of that stage until completion. Surface pages completed and
   elapsed/estimated time. Add graceful cancel and a close-with-active-job warning.

Automatic orientation currently requires external Tesseract: `detect_rotation`
returns zero if it is absent, while the single-page importer still adds
`orientation_checked`. Portable RapidOCR-only installations need either a
bundled orientation fallback or an explicit unavailable warning. Do not treat
zero as proof the image was inspected.

## Packaging, maintenance and documentation

- Keep the native dark WebView2 shell; no rewrite to Rust/React is justified by
  the findings. The bigger opportunity is operational reliability.
- Share model/package collection between the one-file and one-folder specs;
  the latter currently omits the three explicit model folders.
- Record model revisions/checksums and verify atomic downloads. Check model
  availability, disk capacity and write permissions in Doctor, not merely
  whether a Python package imports.
- Add a release/model manifest and automate isolated packaged smoke tests.
  The existing `frozen_smoke.py` has stale flag checks and does not itself
  validate OCR text; supplement it with explicit PDF assertions.
- A clean clone cannot run the copyrighted real fixture regression, because
  the fixture is gitignored. Keep it private, but add a redistributable corpus
  for automated CI alongside synthetic geometry tests.
- Simplify the handoff into current state plus chronological history. Keep
  outdated benchmark estimates and draft features clearly labeled historical.
- Explicitly separate packaged-app requirements from source-development ones,
  explain automatic rotation's Tesseract dependency, and clarify that lossless
  PDF embedding does not mean all image-processing steps are lossless.

## Maintenance update completed in this review

- Release 0.1.1; Python 3.14.10; uv/build backend 0.13.10; refreshed `uv.lock`.
- FastAPI 0.165.0 and pypdf 7.1.1; all installed packages checked current and
  compatible on the verification date. Existing OCR/image packages were current.
- PP-OCRv6 small / UVDoc and existing language-model families match upstream
  hashes. No new model family or experimental GPU backend was introduced.
- Python 3.15.2 has no required ONNX Runtime Windows wheel. Tesseract upstream
  5.5.4 has no release assets; installed Windows 5.5.3 was left unchanged.
- 54/54 tests passed, including two full-OCR fixtures. A saved before/after
  two-page comparison has identical text, flags and rendered pixels.
- The rebuilt one-file executable passed native-window and full-pipeline
  validation, including smart curl checking and RapidOCR workers=2. Its two
  pages contain 5,317 extracted characters identical to the source baseline.
- Previous executable/environment and validation artifacts are preserved under
  `C:\Users\panag\AppData\Local\Temp\opencode\textbook-scanner-before-update-20261125`.

The correctness/UX improvements above remain recommendations. This update
does not silently change image processing or claim to fix those issues.

## Suggested implementation order

1. Complete-page validation, safe staged imports, atomic output promotion.
2. Settings snapshots, stale-output tracking, immutable originals/manifests.
3. Flagged-page review controls and semantic OCR regressions.
4. Cached/resumable stages and measured memory-safe performance work.
5. Packaging automation, portable orientation and documentation cleanup.
