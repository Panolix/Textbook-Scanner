# Historical README — before release 0.2.0

This is preserved background documentation. For current operation, see the
repository's `README.md` and `docs/RELEASE_0.2.0.md`.

A small local Windows app for turning camera images of textbook pages into
searchable German PDFs. It is deliberately **not** a library: the output is one
PDF per book, and DocFetcher can index the `out` folder afterwards.

## Start on Windows

Double-click the **Textbook Scanner** shortcut on the Desktop or Start Menu.
It launches the packaged app:

`C:\Users\panag\Documents\GitHub\textbook-scanner\Textbook Scanner.exe`

That is a **single-file Windows `.exe`** (~230 MiB). Python, OCRmyPDF,
RapidOCR, OpenCV and the OCR/dewarp models are embedded; there is no separate
`_internal` folder and no Python installation needed. It opens a **native
WebView2 window** — no terminal and no browser tab. The UI is dark by default.
Closing the window stops the app. Nothing is uploaded.

On first start it creates `data/` and `projects/` next to the exe for the
database, logs and your books. The current location
`C:\Users\panag\Documents\GitHub\textbook-scanner` is fine.

If the shortcuts are missing, run:

```powershell
.\scripts\install-shortcuts.ps1
```

For development/debugging from source, run **`Textbook Scanner (debug).bat`**.

## Rebuild the single-file exe

```powershell
uv run pyinstaller --noconfirm --clean TextbookScannerOneFile.spec
```

The result is `dist\Textbook Scanner.exe`. The OCR models under
`data\tessdata`, `data\rapidocr` and `data\uvdoc` are embedded by the spec.
The one-folder `TextbookScanner.spec` is kept for faster development builds.

## What it does

Set the source folder, press **Save & import images**, then **Process book**.
One job runs preprocess → PDF → OCR and leaves a single searchable `book.pdf`.
The other files in `out/` are by-products you can ignore: `book.txt` is the
plain OCR text, and `book_raw.pdf` is the image-only PDF before OCR.

1. **Import** JPEG/PNG/TIFF files from an SD-card folder, rename them to
   `page_0001`, create thumbnails and optionally split double-page spreads.
2. **White balance and flat-field** correction from a separately added blank
   white-sheet photo (not a book page).
3. **Edge detection / perspective / crop / deskew** with OpenCV.
   **Automatic curl correction** then tries a restrained text-line-guided mesh
   on rectified pages and keeps it only after geometric and readability checks.
   Optional **UVDoc** dewarping for visibly curved pages. The ONNX model is
   downloaded into `data/uvdoc/` on first use (~32 MB, CPU).
4. **PDF assembly** with `img2pdf` (lossless JPEG embedding).
5. **German OCR** with OCRmyPDF:
    - **RapidOCR** by default — bundled neural text detection and recognition.
      It and Tesseract can miss different text; compare a few representative
      pages rather than assuming one engine is always best.
   - **Tesseract** available as the fast option for simple prose pages.
   - Pages are OCR'd with a conservative thread pool (up to 4 Tesseract or
     2 RapidOCR workers) and OCRmyPDF's safe lossless optimizer. The
     phone-page regression produced identical text and page pixels while
     running about 3.3× faster.
6. Keep the original page image. Maps, photos, tables and graphics are not
   redrawn or binarized. OCR is only an invisible text layer; tables and maps
   still need manual copying/cropping for lesson plans.

## Requirements

- Windows 10/11 with the Microsoft Edge WebView2 runtime for the desktop window
- The packaged exe needs **no separate Python installation**
- Source development uses [`uv`](https://docs.astral.sh/uv/) and the pinned
  Python **3.14.10** interpreter; the package still supports Python 3.12+
- Tesseract 5 **optional** for OCR, but currently **required for automatic page
  rotation** (RapidOCR is bundled through `ocrmypdf[rapidocr]`)
- No Ghostscript needed for normal PDF output

The app creates `data/`, `projects/`, and `data/tessdata/` automatically.
Keep `data/` and `projects/` out of git.

## Install

```powershell
# from this folder
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
uv sync --locked
```

If you want Tesseract:

```powershell
winget install --id tesseract-ocr.tesseract -e
```

Then put `deu.traineddata` in `data/tessdata/`. The app also copies the
Tesseract `configs`, `tessconfigs`, `eng` and `osd` files there on the first
Tesseract OCR run. RapidOCR downloads its models into `data/rapidocr/` on first
use.

## Run

```powershell
.\start.ps1
```

or:

```powershell
uv run uvicorn textbook_scanner.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>.

## Workflow

1. Shoot the pages: one page or a double-page spread per photo, glass platen,
   X-T5 at f/8, ISO 125, 1/125 s, EFCS, IBIS off, custom WB. Shoot a blank
   white sheet first if you want flat-field correction.
2. Create a book and point it at the photo folder. Optionally use
   **White-sheet light reference → Choose a white-sheet photo → Add reference**.
   Then press **Save & import images**. The reference is stored separately;
   it does not take a page number or appear in the PDF.
3. Check the thumbnails (amber flags need a look), then press **Process book**.
   It runs preprocess → PDF → OCR as one job.
4. Open `out/book.pdf`; the page images are unchanged and the invisible text
   layer is searchable. Point DocFetcher at the `out` folder.

### Settings that matter

- **Page shape:** “Match the book” estimates the page proportions from the
  photos, which is right for the many non-A4 schoolbook formats (19.5×26,
  17×24, 21×26 cm…). Pick A4/A5 or enter the exact width × height when you
  know it; a known size removes the last few percent of perspective error.
  Auto is a geometric estimate, especially for a single tilted page; use the
  measured book dimensions for reliable proportions. Changing the shape needs
  a re-import. Known A sizes follow the upright page's portrait/landscape
  orientation; custom width × height is used exactly as entered.
- **White-sheet light reference:** separately add a blank matte white sheet shot under the same
  light, camera position and cradle as the pages. It records the *lighting*
  (vignetting, lamp/cradle shadows, colour cast), not the page shape; the app
  uses it as an illumination map and divides it out, while neutralizing the
  reference's colour cast. Dark surroundings are excluded from the white-point
  measurement. Exact sheet/page placement is not required: the sheet supplies
  global white balance even if framing or orientation differ. It does **not** flatten
  the page — the four-point warp does that. Shoot it slightly underexposed (not
  clipped), fill the same frame area, and reshoot if the light moves. The
  reference is stored in the book's `calibration/` folder, survives re-imports,
  and can be previewed, replaced or removed in the UI. An identical reference
  file in the source folder is skipped during import, even if renamed.
  When framing is roughly compatible and the sheet covers the page area, the
  app also applies broad light correction, mapping the reference through the
  same rotation/crop/warp as each book photo. Small movements are allowed.
  Otherwise it uses white balance only, rather than stretching or extrapolating
  an unsuitable shading map. This is normal for handheld reference shots.
  Older imports without camera geometry can still use reference white balance;
  re-import is only needed to enable optional spatial light correction.
  iPhone HDR/multi-picture JPEGs are supported: only the primary visible photo,
  not the extra gain-map frames, is used for calibration.
  After adding, replacing or removing a reference, run **Process book** to
  update the output; an existing PDF is still the previous result until then.
- **Neutralize paper (auto WB):** optional fallback when you did not shoot a
  white sheet. It neutralizes the paper colour but can shift strong colour
  pages slightly. When a reference is present, its white balance takes priority
  so the app does not also guess white balance from the printed book page.
- **Auto-rotate pages:** corrects 90°/180°/270° photos. Tesseract OSD is tried
  first; if it is unsure (common on double-page spreads), the app OCRs all four
  rotations and keeps the one with the most confident German text.
- **Smart crop to page area:** single pages use a four-corner paper detector;
  spreads also fit the paper edges and fold inside the bright page region.
  With smart crop off, a single photo keeps its full frame. If the single-page
  detector is unsure, it keeps the frame and flags `low_edge_confidence`, rather
  than reusing another page's crop or guessing a rectangle.
- **Split double-page spreads:** rotates the whole spread first, then splits at
  the gutter, so the left page stays first in reading order.
- **Detected pages are warped flat, not just cropped:** the app finds each
  single page's four corners, or each spread page's top, bottom, fold and outer
  edge, then warps to the chosen proportions. On a V-cradle each page is a tilted plane and photographs as a
  trapezoid; the warp removes that keystone exactly. Without a cradle the pages
  are flat and the same warp only applies the (small) perspective correction.
  Page numbers, margins and headers stay in the picture.
- **Automatic curl correction (checked):** on by default. Detects bend from
  multiple printed text baselines, fits a smooth nonlinear warp and tries
  several strengths. It rejects frame movement, foldovers, excessive local
  stretching, worse word coverage or insufficient straightness improvement.
  Accepted corrections preserve page dimensions and margins; click a thumbnail
  to compare **Processed / Before curl correction**. Uncertain corrections keep
  the existing page and get an amber `dewarp_review` flag. Picture-only pages
  without enough text evidence are left unchanged. Re-run **Process book** after
  changing this option. The checks are useful evidence, not a guarantee of
  perfect flattening or OCR accuracy.
- **UVDoc for unrectified pages (experimental):** the existing learned dewarper
  remains optional. It is skipped on rectified pages because it can zoom/shift
  content and eat margins. The guarded automatic stage does not blindly enable it.
- **OCR language:** `deu` for German, `deu+eng` for mixed German/English.
  Old Fraktur needs a separate Tesseract model.
- **Low-resolution flag:** pages below ~1500 px on the long edge are flagged
  `low_resolution`; the PDF will be searchable but not print-quality.

## Project layout

```text
src/textbook_scanner/
  main.py             FastAPI routes and UI
  db.py               SQLite project/page/job state
  jobs.py             one-worker background runner
  settings.py         paths and tool discovery
  doctor.py           environment checks
  pipeline/
    import_images.py  copy, rename, rotate, split, rectify, thumbnails
    calibration.py    separate reference upload and camera-to-page alignment
    page_geometry.py  single-page corners and chosen/measured proportions
    spread.py         paper edge, gutter, four-point page warp
    preprocess.py     flat-field, edge detection, warp, deskew
    orientation.py    OSD + four-rotation OCR scoring
    dewarp.py         UVDoc ONNX
    smart_dewarp.py   text-line curl mesh, geometry/readability acceptance checks
    build_pdf.py      img2pdf assembly
    ocr.py            OCRmyPDF (RapidOCR/Tesseract)
  templates/          Jinja pages
  static/             CSS + small JS
scripts/
  make_sample.py      synthetic German pages for testing
  smoke_test.py       direct pipeline test
  ui_smoke.py         HTTP UI/job test
```

## Testing

Fast calibration/UI and single-page regressions run in temporary projects, not the real database:

```powershell
uv run python -m unittest discover -s tests -v
```

To also run the complete real-fixture pipeline (including OCR):

```powershell
$env:TEXTBOOK_SCANNER_REGRESSION = '1'
uv run python -m unittest discover -s tests -v
```

The full regression checks two spread pages, A4-like dimensions, page order
18/19 and more than 4,000 text characters. It also isolates one photographed
page from the fixture and checks 195×260 mm output with more than 1,500 text
characters. It needs the local fixture and installed OCR
models. Calibration tests cover separate storage, re-import persistence,
upload validation, legacy settings, source-folder exclusion, coordinate mapping,
colour casts and vignetting. A real white-sheet photo is still needed to judge
your lighting setup visually.

Single-page tests cover A4/A5, auto, portrait/landscape/square/narrow custom
formats, camera rotations, reference alignment, margin markers, repeated
processing, old raw imports and safe full-frame fallback. PDF assembly sets
the physical long edge directly instead of depending on JPEG's rounded DPI.

Smart-dewarp tests cover flat/blank no-ops, curved text, retained borders,
foldovers, unavailable/worse OCR evidence, full-resolution rejection, settings,
before/after preview endpoints and fail-closed processing. The guard uses
Tesseract when available, or the already-bundled RapidOCR models otherwise;
it does not initiate model downloads. Diagnostics are stored in
`work/page_XXXX.dewarp.json` and are available at
`/api/projects/<id>/pages/<page>/dewarp`.

The stable test image is `testdata/spread/DSCF3529.JPG` — the upside-down
double-page spread from the SD card, copied into the repo so no card is needed.

```powershell
# run the full pipeline on the fixture (creates a new project)
uv run python scripts/run_spread_better.py 0 300 fixture-run
```

`scripts/debug_cradle.py` is an older helper with a stale aspect argument;
use the automated regression above until that helper is updated. The other
older synthetic/UI scripts are still there:

```powershell
uv run python scripts/make_sample.py
uv run python scripts/smoke_test.py
```

For the UI test, start the server and run:

```powershell
$env:UI_BASE = "http://127.0.0.1:8000"
uv run python scripts/ui_smoke.py
```

## Limitations

- UVDoc helps with typical page curvature, but it is not magic on heavily
  crumpled pages. A glass platen is still the best input. It is skipped on
  pages that the four-point warp already straightened, because it zooms and
  shifts those and eats the margins.
- Full-bleed pages and fold-outs can get a `low_edge_confidence` flag; keep
  the full frame or fix them manually.
- Changing the page shape needs a re-import; the page warp happens at import.
- Auto proportions of a single tilted page are only an estimate: there is no
  second page to average out perspective bias. A known/custom format is best.
- Single-page processing has synthetic and isolated-camera-page regression
  coverage, but still needs testing on a genuinely new standalone capture.
- Automatic curl correction is intentionally conservative. It needs enough
  consistent text evidence; strong curls, unusual layouts and picture-heavy
  pages may be skipped or flagged. It cannot recover hidden or blurred text.
  Geometry and OCR-confidence checks do not prove every illustration or word
  is correct. Inspect flagged pages and retain the original photos.
- OCR of maps, posters and complex tables is unreliable by nature. The PDF
  keeps the image; copy/crop those elements in your PDF viewer or a layout tool.
- RapidOCR is CPU-only and slower than Tesseract. On a 7800X3D it is fine for a
  few hundred pages.
- Keep school material separate and respect § 60a / school rules; do not share
  whole copyrighted books.

## Tested on real German pages

- The SD-card spread `DSCF3529.JPG` (pages 18/19 of a history book, shot
  upside down on a 20° cradle): two upright pages, exact margins, page order
  18 then 19, ~5.2k characters.
- The other two shots of the same spread (different rotations/framings): all
  six pages upright and correctly split.
- CC BY-SA 4.0 worksheets from [segu Geschichte](https://segu-geschichte.de/)
  (Ägypten, Heimatfront, Zeittafel) plus photo-like composites. The processed
  pages kept the full layout, colours and graphics; RapidOCR produced German
  text on all pages. Those test files are local only and are not redistributed.

## Status and handoff

See **`HANDOFF.md`** for the current state, known issues, the test fixture and
the next recommended checks. The stable test image is
`testdata/spread/DSCF3529.JPG`.

See **`REVIEW.md`** for the 2026-11-25 assessment, reproduced reliability
issues, and prioritized improvements. These findings are not fixed by a
dependency update.

### Version baseline — 2026-11-25

Maintenance release **0.1.1** uses Python **3.14.10**, uv **0.13.10**,
FastAPI **0.165.0**, and pypdf **7.1.1**, with all resolved dependencies
refreshed in `uv.lock`. OCRmyPDF **17.14.2**, RapidOCR **3.10.0**,
OpenCV **5.1.0.95**, ONNX Runtime **1.32.0**, Pillow **13.0.0**, and
PyInstaller **6.22.3** were already the latest stable releases when checked.
`uv pip list --outdated` reported no outdated installed packages.

Python 3.15.2 is newer, but ONNX Runtime does not publish its required Windows
CPython 3.15 wheel yet; 3.14.10 is the newest compatible stable runtime tested
for this app. Tesseract **5.5.3** remains the available Windows installer in
winget; upstream **5.5.4** has no release assets. No native Tesseract installer
was replaced. The existing PP-OCRv6 small and UVDoc model files match upstream
checksums, as do German/OSD `tessdata_best` and English `tessdata_fast` data;
no model-family switch was made.

All **54 tests**, including both opt-in full-OCR fixture tests, passed on the
updated runtime. A saved two-page before/after comparison retained identical
OCR text, flags, and rendered pixels. The rebuilt native exe also passed an
isolated full-pipeline check with automatic curl checking enabled.

For later updates, finish the current book first, preserve the working exe,
then run:

```powershell
uv lock --upgrade
uv sync --locked
$env:TEXTBOOK_SCANNER_REGRESSION = '1'
uv run --locked python -m unittest discover -s tests -v
```

Rebuild and test the exe separately before replacing the working copy.
Updating source dependencies alone does not update an already packaged exe.

The code lives in a private repository:
<https://github.com/Panolix/Textbook-Scanner> (branch `main`). Book photos,
`data/`, `projects/`, `testdata/` and the exe are gitignored.

## Dewarping references

- UVDoc paper: <https://arxiv.org/abs/2302.02887>
- Grid-output ONNX model: <https://huggingface.co/fredcallagan/uvdoc-grid-onnx>
- Original code: <https://github.com/tanguymagne/UVDoc>
- ScanTailor Advanced (interactive dewarp fallback): <https://github.com/ScanTailor-Advanced/scantailor-advanced>
- DocRes / DocTr++ / BookNet are research models for harder cases; they are
  not bundled here.
