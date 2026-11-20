# Textbook Scanner

A small local Windows app for turning camera images of textbook pages into
searchable German PDFs. It is deliberately **not** a library: the output is one
PDF per book, and DocFetcher can index the `out` folder afterwards.

## Start on Windows

Double-click the **Textbook Scanner** shortcut on the Desktop or Start Menu.
It launches the packaged app:

`C:\Users\panag\Documents\GitHub\textbook-scanner\Textbook Scanner.exe`

That is a **single-file Windows `.exe`** (~227 MB). Python, OCRmyPDF,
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
2. **Flat-field** correction from a blank white reference page.
3. **Edge detection / perspective / crop / deskew** with OpenCV.
   Optional **UVDoc** dewarping for visibly curved pages. The ONNX model is
   downloaded into `data/uvdoc/` on first use (~32 MB, CPU).
4. **PDF assembly** with `img2pdf` (lossless JPEG embedding).
5. **German OCR** with OCRmyPDF:
   - **RapidOCR** by default — its text detector handles full-page schoolbook
     layouts (large margins, two columns, sidebars) better than Tesseract.
   - **Tesseract** available as the fast option for simple prose pages.
6. Keep the original page image. Maps, photos, tables and graphics are not
   redrawn or binarized. OCR is only an invisible text layer; tables and maps
   still need manual copying/cropping for lesson plans.

## Requirements

- Windows 10/11
- Python 3.12 via [`uv`](https://docs.astral.sh/uv/)
- Tesseract 5 **optional** (RapidOCR is bundled through `ocrmypdf[rapidocr]`)
- No Ghostscript needed for normal PDF output

The app creates `data/`, `projects/`, and `data/tessdata/` automatically.
Keep `data/` and `projects/` out of git.

## Install

```powershell
# from this folder
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
uv sync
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
2. Create a book, point it at the folder, set **Flat-field reference** to
   the white sheet page, and press **Save & import images**.
3. Check the thumbnails (amber flags need a look), then press **Process book**.
   It runs preprocess → PDF → OCR as one job.
4. Open `out/book.pdf`; the page images are unchanged and the invisible text
   layer is searchable. Point DocFetcher at the `out` folder.

### Settings that matter

- **Page shape:** “Match the book” measures the page proportions from the
  photos, which is right for the many non-A4 schoolbook formats (19.5×26,
  17×24, 21×26 cm…). Pick A4/A5 or enter the exact width × height when you
  know it; a known size removes the last few percent of perspective error.
  Changing the shape needs a re-import.
- **Flat-field reference:** a blank matte white sheet shot under the same
  light, camera position and cradle as the pages. It records the *lighting*
  (vignetting, lamp/cradle shadows, colour cast), not the page shape; the app
  uses it as an illumination map and divides it out. It does **not** flatten
  the page — the four-point warp does that. Shoot it slightly underexposed (not
  clipped), fill the same frame area, and reshoot if the light moves. The
  reference page is excluded from the PDF.
- **Neutralize paper (auto WB):** optional fallback when you did not shoot a
  white sheet. It neutralizes the paper colour but can shift strong colour
  pages slightly.
- **Auto-rotate pages:** corrects 90°/180°/270° photos. Tesseract OSD is tried
  first; if it is unsure (common on double-page spreads), the app OCRs all four
  rotations and keeps the one with the most confident German text.
- **Smart crop to page area:** finds the bright page region first, then the
  actual paper edge inside it. That keeps the stand and table out, and also
  leaves out a cover or a second book peeking past the page.
- **Split double-page spreads:** rotates the whole spread first, then splits at
  the gutter, so the left page stays first in reading order.
- **Every page is warped flat, not just cropped:** the app fits each page's top,
  bottom, fold and paper edge, then warps it to a rectangle with the paper's
  true aspect. On a V-cradle each page is a tilted plane and photographs as a
  trapezoid; the warp removes that keystone exactly. Without a cradle the pages
  are flat and the same warp only applies the (small) perspective correction.
  Page numbers, margins and headers stay in the picture.
- **Dewarp curved pages (UVDoc):** optional; use it when the page visibly
  curves, not for already-flat scans. It is skipped automatically on
  rectified pages, because UVDoc zooms and shifts those and eats the margins.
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
    spread.py         paper edge, gutter, four-point page warp
    preprocess.py     flat-field, edge detection, warp, deskew
    orientation.py    OSD + four-rotation OCR scoring
    dewarp.py         UVDoc ONNX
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

The stable test image is `testdata/spread/DSCF3529.JPG` — the upside-down
double-page spread from the SD card, copied into the repo so no card is needed.

```powershell
# draw the detected quads and write the two warped pages to data/
uv run python scripts/debug_cradle.py

# run the full pipeline on the fixture (creates a new project)
uv run python scripts/run_spread_better.py 0 300 fixture-run
```

The older synthetic/UI scripts are still there:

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
- Single-page imports still use the older crop path, not the four-point page
  warp. The spread path is the most mature.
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
