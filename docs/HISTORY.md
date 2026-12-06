# Historical handoff — before release 0.2.0

Build hashes, paths, limitations and test counts below are historical evidence,
not the current release specification. See `../HANDOFF.md` for current state.

Updated 2026-11-25. For the next agent working in
`C:\Users\panag\Documents\GitHub\textbook-scanner`.

## What the app is

A local Windows desktop app for turning photos of a schoolbook into **one
searchable PDF**. It is deliberately not a library: one project = one book,
one output = `out/book.pdf`, and DocFetcher indexes the `out/` folders
afterwards. No uploads, no cloud.

The user is German and scans German schoolbooks with a **20° book cradle**
(Fujifilm APS-C body; 16 mm was too wide and soft, 23–27 mm is the plan for
spreads). They want any schoolbook format to work, not just A4/A5.

The UI must stay a native WinWebView2 window opened by a **single-file .exe**,
dark theme, no terminal, no browser tab.

## Current state

- **Maintenance update and review (2026-11-25), release 0.1.1:** refreshed all
  locked dependencies. FastAPI 0.163.2 → 0.165.0, pypdf 7.1.0 → 7.1.1, plus
  annotated-doc, certifi, charset-normalizer, fonttools, packaging, Pydantic/core,
  PyYAML and macOS-only PyObjC dependencies. uv/build backend updated to 0.13.10.
  `.python-version` now pins **3.14.10**, the newest stable interpreter with
  the required ONNX Runtime Windows wheel. Python 3.15.2 is not viable until
  that wheel is available. The source package's Python 3.12+ support is retained.
- OCRmyPDF 17.14.2, RapidOCR 3.10.0, OpenCV 5.1.0.95, ONNX Runtime 1.32.0,
  Pillow 13.0.0 and PyInstaller 6.22.3 were already current. Installed-package
  outdated and compatibility checks are clean. PP-OCRv6/UVDoc and Tesseract
  language-data hashes match their current upstream model families; unchanged.
  Tesseract 5.5.3 remains the Windows installer available in winget; upstream
  5.5.4 has no release assets, so no unverified native build was installed.
- **54 total tests passed in 59.8 s**, including the two opt-in full-OCR tests
  (52 tests plus two skips in the default run). A saved before/after fixture
  comparison has identical per-page text, flags and rendered pixels at scale 2.
  No preprocessing, geometry, calibration, OCR selection or quality gates changed.
- **New one-file exe:** 240,883,955 bytes, SHA-256
  `87F49E656030080D5222097B8AE4B1305725C4D0ABC40D341FD319BAFA1B671C`.
  An isolated packaged run opened a visible native window, ran import →
  one-click Process book with smart curl checking on, and produced 2 pages with
  5,317 text characters identical to the source baseline. Curl statuses were
  review/flat, with RapidOCR workers=2. Tests did not touch real books/state.
- Previous exe, source metadata/lockfile/docs, old Python 3.12 venv, and isolated
  validation artifacts are preserved at
  `C:\Users\panag\AppData\Local\Temp\opencode\textbook-scanner-before-update-20261125`.
- **Review findings:** see `REVIEW.md`. Temporary fault probes reproduced missing
  or stale pages in PDF assembly, destructive failed re-imports, settings changes
  during active jobs, and stale shape/output state. Automatic orientation also
  depends on external Tesseract and repeats checks on upright spreads. These
  are pre-existing issues, **not fixed by this maintenance update**.

Entries below are historical evidence; newer entries above supersede old build
hashes, version numbers, timings, and test counts.

- **Searchable-PDF quality pass (2026-12-06):** accepted smart-dewarp pages keep a
  hash-verified `before_dewarp` raster. If final OCR misses a page's supplied
  expected phrases, only those pages are retried from that raster; replacements must
  keep the page dimensions, and otherwise the previous PDF is kept. `report.json`
  adds per-page `warning` (`no_text`/`low_text`) and `used_before_curl`; review
  surfaces both. Auto OCR honors a comparison matching the current raw PDF,
  expectations and language; stale comparisons are labelled and ignored. Optional
  PDF `/PageLabels` follow imported pages through reorder/exclusion. Per-page curl
  override (`inherit`/`on`/`off`) is non-destructive. Also fixed: native guard scored
  the pre-warp page once and stopped when unavailable; EXIF-upright dimensions on
  single-JPEG passthrough; legacy flatfield pages in the work revision; UVDoc grid
  endpoint alignment; POSIX timeout escalation to the OCR process group; orientation
  fallback language; ZIP `ZipInfo` lookup and extracted byte caps; duplicate import
  hashing/reference logging and the redundant generation RAW copy; and wrapped-word
  QA matching. Verification: 100 source tests passed with both opt-in regressions;
  packaged smoke passed; a real five-spread book re-run selected Tesseract after a
  4/13 vs 13/13 comparison, emitted labels 10–19 and rendered pixel-identically to
  the previous PDF; a controlled page-18 retry restored all six expected phrases.
  Existing books reprocess once because the work revision changed.

- **OCR parallel speedup, output-neutral (2026-11-24):**
  `pipeline/ocr.py` now uses a conservative thread pool (up to 4 Tesseract
  or 2 RapidOCR workers, `use_threads=True`) and OCRmyPDF `optimize=1`
  (safe, lossless). On the real 10-page ownCloud phone book this changed the
  OCR stage from 62.6 s to 18.8 s with identical extracted text on every page
  and zero rendered-page pixel difference; PDF was 140 KB smaller. The
  RapidOCR fixture also produced identical text/pixels. `tests/test_ocr_options.py`
  covers the caps and options. No preprocessing, white balance, geometry,
  smart-dewarp, UVDoc, DPI or JPEG settings were changed.
- **54 unit tests pass** (2 opt-in fixture tests skipped by default); the
  two opt-in full-OCR regressions pass with the new options in 49.3 s.
- **Canonical exe rebuilt (2026-11-24):** `Textbook Scanner.exe`,
  237,959,580 bytes, SHA-256
  `3A4A6E9D2069920F68FAD99D79309174310645C016669B01F18EC14D565CB6C5`.
  Packaged smoke test passed: 2-page fixture, RapidOCR log shows `workers=2`,
  searchable PDF has 5,335 extracted characters. Previous exe backup:
  `C:\Users\panag\AppData\Local\Temp\opencode\Textbook Scanner-before-ocr-parallel-20261124-145813.exe`.

- **Guarded automatic curl correction implemented (2026-11-20):**
  `pipeline/smart_dewarp.py` uses OpenCV glyph components/printed baselines to
  detect curvature and fit a low-dimensional smooth vertical mesh. This is
  custom orchestration/math around established CV/OCR tools, not a new trained
  OCR engine or an unconstrained UVDoc pass. All frame edges are anchored.
- New project column `smart_dewarp` defaults to 1 and is in the update whitelist.
  It runs after rectification/lighting/resolution fitting, only on `page_rectified`
  or `page_warped` pages. It tests strengths 1/.75/.5/.4 and requires regular
  geometry, at least 20%/0.5-pixel straightness improvement, stable text-line
  count and at least 95% strong-token retention/confident-character count, with no
  material confidence drop. A stricter 98% native-resolution guard can veto thumbnail
  approval. Tesseract is preferred for checking, with bundled RapidOCR fallback
  when no external Tesseract is available. No guard model downloads are initiated.
- Accepted pages get `smart_dewarped` and a saved
  `work/page_XXXX_before_dewarp.jpg`; rejected/failed checks keep the existing
  image with `dewarp_review`. Flat/text-insufficient pages are left unchanged.
  Each page gets `work/page_XXXX.dewarp.json`. API:
  `/api/projects/<id>/pages/<page>/dewarp`. The page preview now has Processed /
  Before curl correction toggles on accepted pages. `dewarp_review` is amber.
- Full phone test with current gates: 2 accepted corrections (printed pages
  10 and 18), 5 flat no-ops, 3 conservative review fallbacks. Measured text-line
  curl score reductions were about 49% and 26%; these are **not** OCR accuracy
  percentages. The 13 selected introduction search terms remain present.
  The full PDF still has 10 pages; Tesseract reading-order/footer recognition
  errors remain, including on pages not changed by the new stage.
- **50 tests passed**, including synthetic geometry/word-coverage guards,
  native-resolution veto, no-download behavior, settings/preview/report routes,
  pipeline failure preservation, and both opt-in original OCR fixture tests.
  Real-image experiment uses isolated state under
  `C:\Users\panag\AppData\Local\Temp\opencode\smart-dewarp-lab`.

- **Real phone test / casual reference handling (2026-11-20):** user supplied
  `C:\Users\panag\ownCloud\Test` with `IMG_6576.JPG` (white sheet) and
  `IMG_6581.JPG`–`IMG_6585.JPG` (five spreads). iPhone Air, 48 MP, ISO 50,
  f/1.6, similar exposures. These `.JPG` files are MPO/multi-picture images
  with extra HDR/gain-map frames; the old calibration uploader rejected them.
  `store_reference` now accepts MPO and uses the EXIF-corrected primary frame.
- User explicitly rejected any requirement for precisely aligned sheet/page
  placement. External reference white balance now works across framing and
  orientation differences; spatial correction is attempted only when camera
  geometry is available, framing is compatible and the mapped white sheet
  covers at least 90% of the page image. Small shifts are tolerated. Otherwise
  processing uses `reference_wb,reference_wb_only` and continues, not an error.
  The UI explains this normal handheld fallback; old imports can use white
  balance without re-importing. No vendor/dependency files were changed.
- Phone tests run in isolated writable state under
  `C:\Users\panag\AppData\Local\Temp\opencode\textbook-phone-review-n4em9wl_`.
  Originals and the real application database/books remain untouched.
  Three initial complete runs (reference WB, auto WB, camera colour) produced
  10 upright pages, printed order 10–19, all rectified, ~28,340 text characters.
  Auto aspect varies 1.3868–1.3936 (<0.5%); user chose auto for this evaluation,
  so physical dimensions are not independently verified. Reference white point
  is already neutral (~225 RGB), correction <0.3%, no measured clipped whites.
- Visual QA: page numbers/headers/graphics retained, a narrow outer cover strip
  and residual gutter curl remain. A luminance-only edge-trim probe did not
  improve the phone crop and shifted the stable Fuji fixture, so it was rejected
  and **not** applied. Prefer a safe outer margin over clipping book content.
- OCR QA found a real limitation missed by character-count-only smoke tests:
  default RapidOCR drops several visible intro lines on printed pages 14/18.
  Tesseract recovers more of them but mixes some sidebars/line order. Testing
  RapidOCR's public `max_side_len=4096` setting alone did not fix this and was
  worse on the three probe pages; that setting was **not** adopted.
- New regression coverage includes MPO primary-frame handling, reference WB
  across different framing, old geometry-free spread imports, partial-sheet
  coverage, dark references, global white point and small-shift tolerance.

- **Single-page geometry fixed (2026-11-20):** import now auto-rotates the camera
  photo, detects four corners when smart crop is on, warps to the selected
  proportions and saves the same geometry sidecar used by calibration. Known
  A sizes follow the upright page orientation; custom dimensions also support
  square, landscape and narrow formats. The shared warp no longer ignores
  aspects outside the old 1.05–2.0 portrait-only interval.
- Single-page imports are tagged `single_page`, `page_rectified` when successful,
  and `orientation_checked` when checked at import (including zero rotation).
  Rectified pages skip another warp, Hough deskew and UVDoc. Failed detection
  keeps the full frame with `low_edge_confidence`; disabling smart crop really
  preserves the full single-photo frame. No cross-page crop template is guessed.
- Old raw single-page sources can be fixed by processing without re-import.
  Their runtime warp is tagged `page_warped`, not import provenance, and stale
  preprocessing-only rotation flags are discarded. Reprocessing starts from
  the original raw source and gives the same result; UVDoc is skipped when that
  legacy source has already been squared by the runtime four-point warp.
- `pipeline/page_geometry.py` holds shared single-page detection/corner ordering
  and aspect selection. `build_pdf.py` supplies an img2pdf layout callback using
  the intended physical long edge, eliminating rounding errors from JPEG DPI.
- **31 tests passed**, including full spread OCR and an isolated photographic
  single page from `DSCF3529.JPG` with 195×260 mm output and >1,500 characters.
  `tests/test_single_page.py` also checks rotations/reference mapping, A4/A5,
  auto proportions, square/landscape/narrow custom sizes, retained corner
  markers, idempotency, crop-off behavior and uncertain-edge fallback.
  A genuinely new standalone camera capture is still needed for visual QA.

- **Separate white-sheet calibration (2026-11-20):** the book workspace now has
  a file picker plus Add/Replace/Remove reference and a preview. No numbered
  book page needs to be designated as the calibration sheet. References live
  under `<book>/calibration/white-sheet.jpg` and survive media re-imports.
- New DB columns: `flatfield_path`, `flatfield_name`, `flatfield_hash`. Legacy
  `flatfield_page` settings remain readable until explicitly replaced/removed;
  ordinary settings saves preserve them. Matching reference files in the camera
  folder are excluded by their original SHA-256, even if renamed.
- Spread imports write `source/page_XXXX.geometry.json` recording the camera
  frame size, rotation and quad/aspect or fallback crop. The separate reference
  follows exactly that geometry before light correction. **Old spreads without
  sidecars require a one-time re-import**; both UI and processing explain it.
- Flat-field correction now uses a neutral white point (so it corrects colour
  cast), ignores the dark stand using a normalized masked blur, bounds gains,
  and takes priority over page-content auto WB. It still blends 85% correction.
- **19 automated tests passed**, including the opt-in complete fixture OCR
  pipeline. Writable state is temporary, so tests do not add books to the real
  database. No real calibration-sheet photo was available; light correction is
  checked with synthetic casts/gradients and geometry mapping tests.
- SQLite contexts now close their connections after commit/rollback (the old
  behavior leaked Windows database handles), and single-page image-size reads
  close their image file handles.

- Canonical exe: `Textbook Scanner.exe` (single file, 237,959,580 bytes, built
  2026-11-24, includes output-neutral OCR thread pool + lossless optimizer,
  guarded automatic curl correction, phone MPO support, flexible reference WB
  and fixed single-page geometry). Shortcuts point at it. It embeds Python, OCRmyPDF,
  RapidOCR, OpenCV, Tesseract data and the UVDoc model.
- Latest smart-curl build verified in the packaged exe on four actual phone
  pages: accepted / flat / review / flat. Before/after preview and report API
  passed; both preview images load at full dimensions, rejected pages have no
  comparison, and the UI was checked at 1440 and 1000 px widths. Installed
  canonical exe matches tested build by SHA-256. Prior exe backup:
  `C:\Users\panag\AppData\Local\Temp\opencode\Textbook Scanner-before-smart-curl-20261120-161202.exe`.
- Final smart-curl phone PDF and comparison images are under
  `data/smart-curl-review-2026-11-20/`; the 13 selected prose search terms remain
  present. Native word/character retention uses the stricter 98% threshold.
- Latest phone-reference build was tested from `dist/` on the user's actual
  multi-picture `IMG_6583.JPG` plus portrait `IMG_6576.JPG`: uploaded successfully,
  sheet excluded, 2 pages, 5,144 text characters, `reference_wb_only` on both,
  selected introductory search terms recovered with Tesseract. Installed exe
  matches the tested build by SHA-256. Previous exe backup:
  `C:\Users\panag\AppData\Local\Temp\opencode\Textbook Scanner-before-phone-test-20261120-143755.exe`.
- Complete phone review and result PDFs saved under
  `data/phone-test-review-2026-11-20/`. `book.pdf` is the 400 dpi Tesseract
  result (10 pages, 29,258 text characters, 32,873,133 bytes). The 300 dpi
  Tesseract and RapidOCR comparisons are also retained. See `REVIEW.md` there.
- On 13 selected search terms from two visible introductions, Tesseract
  300/400 dpi retained all 13; default RapidOCR retained 4. This is **not** an
  overall OCR accuracy percentage. Some Tesseract sidebar/line ordering and
  recognition errors remain. OCR labels/docs no longer claim one engine is
  universally best. The default engine selection was not changed blindly.
- **36 regression tests passed**, including the opt-in original spread and
  single-page OCR tests. No vendor/dependency files were changed; the edge trim
  and higher-RapidOCR-resolution probes were not adopted.
- Latest packaged single-page check: separate reference → import → Process book
  produced 1 searchable page at **194.979 × 260.0 mm**, 2,433 text characters,
  1,446,589 bytes, flags `single_page,page_rectified,flatfield,reference_wb`.
  The test used one page isolated from the camera fixture and a synthetic
  neutral reference. It ran in `dist/`, leaving the real book/database untouched.
  Tested build was copied to the canonical exe and SHA-256 equality checked.
  Previous calibration-only exe preserved at
  `C:\Users\panag\AppData\Local\Temp\opencode\Textbook Scanner-before-single-page-20261120-134415.exe`.
- New one-file build verified with separate-reference upload → spread import →
  one-click Process book: 2 pages, A4-like geometry, 5,262 text characters,
  flags `flatfield,reference_wb` with no page-content `auto_wb`. This check used
  a synthetic neutral reference, not an actual lighting calibration. The build
  was tested in `dist/` to keep the real database and existing book untouched,
  then copied to the canonical exe. Prior exe backup:
  `C:\Users\panag\AppData\Local\Temp\opencode\Textbook Scanner-before-calibration-20261120-132259.exe`.
- The new controls were visually checked at 1440×1000 and the 1000×700 minimum
  window size; upload/preview were also exercised in the browser. The packaged
  app was confirmed to open a native window without a terminal.
- UI: rebuilt on 2026-11-20 — two columns, one primary **Process book** action,
  one primary `book.pdf` output, consistent form grid, neutral/amber page
  flags. A screenshot of the final UI was verified from the packaged exe.
- Pipeline: import → preprocess (page-edge warp, auto WB) → PDF → OCR.
  `Process book` runs the last three as one job with one progress bar.
- Verified on the stable fixture `testdata/spread/DSCF3529.JPG`:
  - 2 pages, page order 18 → 19
  - both pages **210.4 × 297.0 mm** (page shape = `auto`)
  - flags: `split_spread, rotated:180, spread_crop, page_rectified, auto_wb`
  - text layer: 5,340 characters
  - PDF: 3,547,553 bytes
  - runtime: roughly 20–25 s for the two pages
- Earlier, all three SD-card shots (same spread at different rotations) were
  run: 6 pages, 16,070 characters. They are not needed for future tests.
- `testdata/spread/DSCF3529.JPG` is a copy of the original SD file (19 MB), so
  tests no longer need the SD card. It is gitignored.

## How it works (short version)

1. **Import** (`pipeline/import_images.py`)
   - copies source images, detects 90/180/270 rotation on the whole spread,
     rotates, then splits.
   - For a spread it fits each page's outer edge, top, bottom and fold, then
     warps each page to a rectangle. This is the `page_rectified` path.
   - If that fails it falls back to the old bright-box crop + centre split.
2. **Preprocess** (`pipeline/preprocess.py`)
    - reference-based light/WB correction or auto WB, optional UVDoc, page quad fallback, deskew,
     downscale to the target DPI.
   - `page_rectified` pages skip UVDoc, the Hough deskew and the outer trim:
     the four-point warp already squared them.
3. **PDF** (`build_pdf.py`) — img2pdf, lossless JPEG embedding.
4. **OCR** (`pipeline/ocr.py`) — OCRmyPDF + RapidOCR (`deu` by default),
   invisible text layer.

### Page shape

`page_size` in the DB is one of `auto`, `a4`, `a5`, `custom`:

- `auto` measures the shape from the photos. It uses the mean width and the
  **taller** (least foreshortened) side of each quad, then averages the two
  pages of the spread so the left/right cradle bias cancels. For the fixture
  this lands at 210.4 × 297 mm — within 0.2% of A4.
- `a4`/`a5` force the exact paper ratio.
- `custom` uses `page_width_mm` × `page_height_mm` (100–500 mm each).

Changing the shape requires **Save & import images** (the warp happens at
import; preprocess only rescales). The UI hint says so.

### Flat-field reference — what it is, what it is not

`apply_flatfield()` in `preprocess.py` uses the separately uploaded reference
photo as an **illumination map**: it blurs the reference heavily, excludes dark
surroundings, computes bounded per-pixel gains with a shared neutral target,
and blends 85% correction into each page. The separate reference is mapped
through the import's camera-to-page geometry first.
It corrects low-frequency light falloff (vignetting), shadows from the
cradle/stand, and a colour cast.

It does **not** correct perspective or page curl, and it has nothing to do with
page flatness. “Flat field” is the photography term for a uniform illumination
target. The page is flattened by the four-point warp (plane), UVDoc (curl, not
used on rectified pages), and a glass platen (physical).

How to shoot it:

- matte white sheet, not glossy photo paper;
- same camera, lens, aperture, ISO, WB and light as the book;
- ideally on the cradle where the page sits, filling the same frame area;
- slightly underexposed so the sheet is not clipped at 255;
- one shot per lighting setup; reshoot if the lamp, camera or cradle moves.

Because the map is blurred, small position differences are harmless. A shadow
that falls on the book but not on the sheet is not. If the light is already
even, auto WB is enough. The separate reference never appears in the page list
or PDF. For backwards compatibility only, an older selected book page is still
marked `reference` and excluded until that setting is replaced or removed.

## Files that matter

```
desktop.py                     pywebview window, picks a free port, uvicorn
src/textbook_scanner/
  main.py                      routes, page_shape(), JOBS, run_full_pipeline
  jobs.py                      single-worker runner, JobContext, StageContext
  db.py                        SQLite schema + migrations; update whitelist
  settings.py                  paths, PAGE_SIZES, page_long_edge_mm
  templates/project.html       project UI, page-shape form, one-click pipeline
  templates/partials/pages.html page tiles, flags
  static/style.css             dark theme, layout, components
  static/app.js                job polling, preview modal, keyboard support
  pipeline/spread.py           bright mask, gutter, white edge, quads, warp
  pipeline/import_images.py    import/rotate/split/rectify
  pipeline/calibration.py      reference validation/storage and geometry mapping
  pipeline/page_geometry.py    single-page detection/corner order/aspect selection
  pipeline/preprocess.py       WB, UVDoc, quad fallback, deskew, DPI
  pipeline/orientation.py      OSD + four-rotation OCR scoring
  pipeline/dewarp.py           UVDoc ONNX
  pipeline/build_pdf.py        img2pdf
  pipeline/ocr.py              OCRmyPDF/RapidOCR
TextbookScannerOneFile.spec    one-file build; embeds data/tessdata, rapidocr, uvdoc
scripts/debug_cradle.py        draw quads + warp one image (uses the fixture by default)
scripts/run_spread_better.py   full pipeline on a folder (uses testdata/spread by default)
scripts/frozen_smoke.py        packaged-exe HTTP smoke test
testdata/spread/DSCF3529.JPG   stable fixture (gitignored)
```

## Run, build, test

From source (debug):

```powershell
.\Textbook Scanner (debug).bat
```

or:

```powershell
uv run python desktop.py
```

Web UI only:

```powershell
uv run uvicorn textbook_scanner.main:app --host 127.0.0.1 --port 8138
```

Build the one-file exe:

```powershell
uv run pyinstaller --noconfirm --clean TextbookScannerOneFile.spec
Copy-Item 'dist\Textbook Scanner.exe' 'Textbook Scanner.exe' -Force
Remove-Item build,dist -Recurse -Force
```

Current regression tests (isolated writable state):

```powershell
uv run python -m unittest discover -s tests -v
$env:TEXTBOOK_SCANNER_REGRESSION='1'
uv run python -m unittest discover -s tests -v
```

Full pipeline on the fixture (creates a new project each run):

```powershell
uv run python scripts\run_spread_better.py 0 300 fixture-run
```

Packaged-exe smoke test:

```powershell
$env:TEXTBOOK_SCANNER_PORT='8140'
$env:TEXTBOOK_SCANNER_AUTOCLOSE='240'
Start-Process '.\Textbook Scanner.exe' -WorkingDirectory (Get-Location)
$env:UI_BASE='http://127.0.0.1:8140'
$env:SOURCE_DIR='C:\Users\panag\Documents\GitHub\textbook-scanner\testdata\spread'
uv run python scripts\frozen_smoke.py
```

`frozen_smoke.py` creates a test project; delete it afterwards or it will
clutter the project list.

## Important invariants and gotchas

- **Rotate the whole spread before splitting.** Rotating the halves afterwards
  reverses the reading order.
- `page_rectified` pages must skip UVDoc and the Hough deskew. UVDoc zooms and
  shifts them (it ate page 19's left margin), and the Hough deskew adds ~1°.
- The white-edge trim in `spread.py` is a **parallel shift** of the reliable
  mask edge, not a separate line fit. A separate fit introduced shear.
- `_profiles()` coordinates are relative to the bright box. Do not mix them
  with absolute image coordinates (this bug cost an hour).
- `db.update_project()` silently drops unknown keys; when adding a project
  column, also add it to the `allowed` set in `db.py`.
- The custom page size needs both fields; invalid input redirects with an
  error. `page_shape()` does the validation.
- OCRmyPDF sometimes reports a false CJK `川` glyph; harmless, the text layer
  warns that the glyph is invisible.
- A killed app marks its running job `Interrupted by app restart`; the UI
  shows that as an error. This is expected, not a pipeline failure.
- `data/`, `projects/`, `testdata/`, `sample_pages/`, `test_pages/`, the exe,
  `build/` and `dist/` are gitignored, so the repository contains code and docs
  only — no book photos, models or binaries.

## Repository

Private: <https://github.com/Panolix/Textbook-Scanner>, branch `main`.
The initial commit (2026-11-20) is the whole app: 49 files, 0.7 MB, no images.
`gh` is authenticated and `git push` works. Keep `testdata/` and `projects/`
out of git; they contain the book photos.

## Known issues / open work

1. **Single-page geometry is fixed** and covered by the new pipeline tests.
   Next validate the actual paper boundary/margins on a new standalone photo.
2. **`auto` on one tilted page remains an estimate.** It now uses the detected
   quad proportions, but there is no second page to average out perspective
   bias. Known/custom dimensions are the reliable choice for exact shape.
3. **Residual curl at the gutter:** the new automatic text-line mesh can improve
   some pages safely; it does not guarantee a fully flat surface. Strong/graphic
   curls may be retained for review. UVDoc still stays off on rectified pages.
   A glass platen helps physically but is not mandatory for the pipeline.
4. **Outer-edge detection assumes the paper margin is the brightest part** of
   the outer 8%. A full-bleed page falls back to the bright-mask edge (safe).
5. **Flat (no-cradle) books:** the gutter is the midpoint between the two paper
   outer edges. Good for a centred book; a badly off-centre one could still
   split slightly wrong. The V-cradle path is more precise.
6. **Regression coverage now exists:** `tests/test_calibration.py` and
   `tests/test_spread_regression.py`. The full OCR fixture test is opt-in with
   `TEXTBOOK_SCANNER_REGRESSION=1`; the fixture remains gitignored. The old
   `scripts/debug_cradle.py` still passes the string `"a4"` to a function that
   expects a numeric aspect and crashes; use the new fixture test instead.
7. **OCR quality on maps/sidebars** is text-layer only; the images are kept
   untouched by design. Do not binarize or redraw.
8. **Page shape changes need a re-import** — easy to forget. The UI hint says
   it; consider disabling `Process book` until the pages match the shape.
9. The UI's Environment paths are truncated with a tooltip; acceptable.
10. `TextbookScanner.spec` (one-folder) does not embed the three model folders;
    do not treat it as equivalent to the one-file release build without arranging
    those model files separately.
11. Performance estimates depend on capture, engine and curl checks. The old
    1–1.5 h / 300-page estimate predates the OCR thread-pool speedup. Profile a
    representative batch before making a new book-wide runtime claim.
12. **White-sheet calibration now has its own upload UI**, named “White-sheet
    light reference”. Next validate with a real separately photographed sheet,
    under the user's actual light/cradle setup. Exact placement is not required
    for white balance; spatial correction needs compatible framing and coverage.
    Do not clip the whites.

## Next recommended checks

1. Start the rebuilt exe, open the fixture project, confirm the UI and
   `Process book` (already verified once on 2026-11-20; re-verify after any
   change).
2. Test the fixed single-page path on a new standalone camera capture (item 1 above).
3. Test a genuinely non-A4 book with `auto` and with `custom` dimensions
   (e.g. 195×260) — the custom path is verified to produce 195×260 mm.
4. Test a flat/no-cradle spread if a photo becomes available.
5. Run `uv run python -m unittest discover -s tests -v`; set
   `TEXTBOOK_SCANNER_REGRESSION=1` to include the full OCR fixture test.
6. Only if boundary detection still fails on real books: consider a small
   learned page-boundary model (free ONNX) or a manual crop/split override.
   Do not hardcode colours or a specific book.
