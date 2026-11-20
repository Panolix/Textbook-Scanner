# Handoff — Textbook Scanner

Updated 2026-11-20. For the next agent working in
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

- Canonical exe: `Textbook Scanner.exe` (single file, ~227 MB, built
  2026-11-20 12:57). Shortcuts point at it. It embeds Python, OCRmyPDF,
  RapidOCR, OpenCV, Tesseract data and the UVDoc model.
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
   - auto WB, optional flat-field, optional UVDoc, page quad fallback, deskew,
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

`apply_flatfield()` in `preprocess.py` uses the reference photo as an
**illumination map**: it blurs the reference heavily, computes a per-pixel gain
that makes the reference uniform, and applies 85% of that gain to each page.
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
even, auto WB is enough. The reference page is marked `reference` and excluded
from the PDF.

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

Test the quad detection on the fixture (writes `data/cradle_page*.jpg`):

```powershell
uv run python scripts\debug_cradle.py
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

1. **Single-page imports are not rectified.** When `split_spreads` is off,
   `preprocess.py` uses `find_page_quad` + `warp_page` (max width/height) and
   the page shape is not enforced. The spread path is the mature one. This
   should be brought in line, then tested with a real single-page photo.
2. **`auto` page shape on a single image has nothing to average.** It only
   affects the DPI scale there. Fine for spreads; a gap for single pages.
3. **Residual curl at the gutter.** The four-point warp removes the plane, not
   the paper bend. UVDoc is skipped for rectified pages; a glass platen is the
   practical fix. Do not just re-enable UVDoc — it shifts/crops the page.
4. **Outer-edge detection assumes the paper margin is the brightest part** of
   the outer 8%. A full-bleed page falls back to the bright-mask edge (safe).
5. **Flat (no-cradle) books:** the gutter is the midpoint between the two paper
   outer edges. Good for a centred book; a badly off-centre one could still
   split slightly wrong. The V-cradle path is more precise.
6. **No automated tests.** The fixture is the only regression data. A small
   test that runs the pipeline on it and asserts 2 pages / A4-ish / >4k chars
   would be valuable.
7. **OCR quality on maps/sidebars** is text-layer only; the images are kept
   untouched by design. Do not binarize or redraw.
8. **Page shape changes need a re-import** — easy to forget. The UI hint says
   it; consider disabling `Process book` until the pages match the shape.
9. The UI's Environment paths are truncated with a tooltip; acceptable.
10. `TextbookScanner.spec` (one-folder) may lag the one-file spec.
11. Performance: ~20 s for 2 pages; a 300-page book is roughly 1–1.5 h
    including OCR. The user is fine with that.
12. The UI label **“Flat-field reference”** is photography jargon and confused
    the user. Consider renaming it to “White-sheet light reference” (keep the
    DB column `flatfield_page`), with the hint “corrects uneven light, not page
    shape”.

## Next recommended checks

1. Start the rebuilt exe, open the fixture project, confirm the UI and
   `Process book` (already verified once on 2026-11-20; re-verify after any
   change).
2. Implement/test the single-page path (item 1 above).
3. Test a genuinely non-A4 book with `auto` and with `custom` dimensions
   (e.g. 195×260) — the custom path is verified to produce 195×260 mm.
4. Test a flat/no-cradle spread if a photo becomes available.
5. Add the fixture regression test.
6. Only if boundary detection still fails on real books: consider a small
   learned page-boundary model (free ONNX) or a manual crop/split override.
   Do not hardcode colours or a specific book.
