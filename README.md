# Textbook Scanner

A local Windows desktop app: camera photos → corrected pages → one searchable
PDF per book. **Choose any ordinary image folder on your Windows machine.**
There is no ownCloud integration, cloud upload, library manager or subscription.

## Start

Download the **Windows installer** or **portable ZIP** from the
[GitHub releases](https://github.com/Panolix/Textbook-Scanner/releases).
The installer is per-user, supports a custom install folder, and preserves
`data/` and `projects/` on upgrade and uninstall. If moving from the portable app,
install into its existing folder or export/restore your book backups; choosing
a new folder does not automatically migrate books from the old one. Tagged
`v*.*.*` releases are built and published by `.github/workflows/release.yml`.

If WebView2 is missing, the installer runs Microsoft's signed Evergreen
bootstrapper (internet required for that prerequisite). Tesseract remains an
optional separate installation. The installer is not code-signed; compare its
SHA-256 with the release's `SHA256SUMS.txt`. See [installer details](docs/INSTALLER.md).

Double-click **Textbook Scanner.exe** or its Desktop/Start Menu shortcut.
The single-file release embeds Python, OpenCV, OCRmyPDF, RapidOCR and the pinned
OCR/dewarp models. It opens a native dark WebView2 window, not a terminal or
browser tab. Windows 10/11 with Microsoft Edge WebView2 is required.

Books live in `projects/`, and state/logs in `data/`, next to the exe. Keep the
app in a writable folder. Only one app instance may use a data folder at a time.
Closing during a job asks before safely cancelling; completed pages and the
last successful PDF are retained.

## Scan a book

1. Create a book. Use **Choose folder…** to select its camera-image folder,
   or enter a path such as `D:\Scans\MyBook`. The picker works in the desktop
   app; the browser/debug UI keeps the manual-path fallback.
2. Set **Split double-page spreads** if each photo contains two facing pages.
   Select the real page dimensions when known; **auto** estimates proportions
   and uses 297 mm only as a scale reference, not a measurement of the book.
3. Optionally upload a separate blank white-sheet photo as a **White-sheet
   light reference**. It is stored separately and excluded from the PDF,
   including an identical renamed file in the image folder.
4. **Save & import images**, then **Process book**. Imports are staged before
   switching the page list; a corrupt new photo cannot erase your previous book.
5. Open **Review pages**. Use **Flagged**, arrow keys, **Next flagged**, zoom,
   and the processed / rectified / camera / before-curl views.
6. Approve images or save non-destructive rotation, crop and spread-split
   overrides. Exclude unwanted pages explicitly, or move them earlier/later.
   Run **Process book** again to apply edits. Unchanged pages are reused.
7. Keep `out/book.pdf`. OCR is an invisible text layer; illustrations, colours,
   maps and tables remain images. DocFetcher can index the output afterwards.

### Important safeguards

- Unresolved processing errors block PDF publication rather than silently
  omitting pages or reusing a failed page's stale processed image.
- A job snapshots its settings. Concurrent settings/reference/review changes
  are blocked on the server; duplicate submissions do not duplicate the job.
- Changed geometry is rebuilt from archived originals when needed. Changed
  settings/software mark previous output stale until it is processed again.
- Per-page cache identities include inputs, settings, software/model identities
  and manual edits. Valid completed pages survive cancellation and restarts.
- Published PDFs are replaced only after page-count and text/phrase checks.
  Previous PDFs are kept under `history/pdf/`.
- New imports archive **all original camera files**, not only RAW. The original
  white-sheet upload is also retained. Legacy imports need a one-time re-import
  to obtain original-camera archives; old derived pages remain usable.
- A project-manifest hash cache avoids re-reading every page and output on each
  review edit. It is internal; `project.json` remains the portable record.
- Unreferenced generation/work/thumbnail intermediates older than one hour are
  cleaned after a successful import or preprocessing run. Originals, published
  PDF history, backups and calibration originals are never removed this way.

## Review and OCR quality

**A** approves a processed image, **R** rotates it, **F** moves to the next
flagged page, arrows navigate, and Escape closes the native focus-trapped review
dialog. Crop percentages refer to the rectified source before manual rotation.
A split override refers to the full upright camera frame and resets old crops
on both halves. All edits leave the original capture unchanged.

For an OCR check, add known visible phrases in the page inspector, one per line.
Missing expected phrases prevent replacing the last good PDF. **Compare OCR**
runs RapidOCR and Tesseract on selected pages without replacing the book. Inspect
both sample PDFs; phrase recall is meaningful only for the supplied phrases,
and text length is **not an accuracy score**. Reading order still needs review.

RapidOCR is bundled. Tesseract 5 is optional for OCR but currently required for
automatic orientation; without it the app flags orientation for manual review
instead of claiming it checked the photo. OCR languages: German, English, or
both. Complex tables, captions, maps and historical fonts remain difficult.
The Doctor caches installed tool versions for the current app process, so restart
the app after installing or changing Tesseract.

### White-sheet reference and capture

Use a matte blank sheet under the same lighting; avoid clipped whites. Exact
placement is not required for global white balance. Broad shading correction
requires compatible framing and sufficient sheet coverage; otherwise WB-only
is the safe fallback, normal for handheld photographs. A white sheet corrects
illumination and colour cast, not perspective or curl.

Keep the camera steady, lighting even and page edges visible. A glass platen
helps curl and glare. For the X-T5, consistent manual focus/WB, low ISO and a
moderate focal length help more than aggressive software corrections. See the
[historical capture notes](docs/PRE_0.2_README.md) for the detailed setup.

Automatic curl correction remains conservative: anchored edges, regular mesh,
straightness improvement, word retention and native-resolution checks. Uncertain
corrections keep the existing image and are flagged. Experimental UVDoc is not
blindly applied after successful perspective correction.

## Backup and portability

**Export backup** creates a ZIP containing the current pages, original captures,
calibration, output and a portable `project.json` manifest. If a required source,
original or derived file is missing, export fails with the file names instead of
creating a ZIP that restore would reject. **Restore a book** verifies paths,
checksums and settings and creates a new project; it never overwrites an existing
one. Rebuild from archived originals if the SD-card or camera folder is no longer
available.

Keep external backups of `projects/` and `data/app.db` as well. A local backup
next to the original files is not protection against drive failure.

## Source development

The project pins **Python 3.14.10**, the newest stable Windows interpreter with
the required ONNX Runtime wheel. `uv.lock` pins the package environment. The
source package retains Python 3.12+ support; the shipped release is tested on
the pinned interpreter. Tesseract's available Windows installer remains 5.5.3;
upstream 5.5.4 has no release assets.

```powershell
uv sync --locked
uv run --locked python scripts\models.py --download
uv run --locked python desktop.py
```

`Textbook Scanner (debug).bat` also opens the native source app. For browser-only
debugging: `uv run --locked uvicorn textbook_scanner.main:app --host 127.0.0.1 --port 8000`.
Use `TEXTBOOK_SCANNER_HOME` for isolated source state and
`TEXTBOOK_SCANNER_MODELS` to share an existing verified model folder.

Model URLs/revisions and SHA-256 checksums are in
`src/textbook_scanner/models.json`. Downloads are verified and atomic. Both
PyInstaller specs use the same verified asset collector, including the models
and a generated release manifest. Do not update dependencies/models mid-book.

```powershell
# Basic regressions
uv run --locked python -m unittest discover -s tests -v

# Include private camera fixtures and redistributable synthetic OCR layouts
$env:TEXTBOOK_SCANNER_REGRESSION = '1'
$env:TEXTBOOK_SCANNER_CORPUS = '1'
uv run --locked python -m unittest discover -s tests -v

# Full real-folder regression, in isolated state; folder location is arbitrary
uv run --locked python scripts\photo_folder_regression.py --source 'D:\Scans\TestBook' --reference 'white-sheet.jpg'

# Build and verify the Windows release before replacing the working exe
uv run --locked pyinstaller --noconfirm --clean TextbookScannerOneFile.spec
uv run --locked python scripts\packaged_regression.py --exe 'dist\Textbook Scanner.exe'
```

Installer and portable-asset builds use `scripts/build_installer.py`, Inno Setup
6.7.3, the verified app checksum in `packaging/release-manifest.json`, and a
Microsoft-signed WebView2 bootstrapper. See [docs/INSTALLER.md](docs/INSTALLER.md)
for build and isolated install/upgrade/uninstall testing.

The GitHub workflow tests synthetic OCR, pipeline safety, UI/API and restore
behavior without redistributing private textbook photos. `testdata/`, `data/`,
`projects/`, models and binaries remain gitignored. No commit/push is automatic.

## Scope and limitations

This is a book-PDF builder, not a library, full image editor, AI table extractor,
or camera controller. Lossless PDF embedding does not mean perspective/WB/JPEG
processing is lossless. Keep originals and inspect flagged pages. The app cannot
recover hidden, blurred or glare-obscured text. Keep school scans private and
respect copyright and school rules; do not share entire copyrighted textbooks.

Current implementation/test details: [HANDOFF.md](HANDOFF.md).
Release notes and review follow-up: [docs/RELEASE_0.2.1.md](docs/RELEASE_0.2.1.md).
Original assessment: [REVIEW.md](REVIEW.md). Earlier build history is preserved
in [docs/HISTORY.md](docs/HISTORY.md).
