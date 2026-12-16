# Textbook Scanner

[![License: CC BY-NC-SA 4.0](https://img.shields.io/badge/License-CC_BY--NC--SA_4.0-blue.svg)](https://creativecommons.org/licenses/by-nc-sa/4.0/)
![Platform](https://img.shields.io/badge/Platform-Windows_%7C_macOS_%7C_Linux-blue.svg)

A local-first desktop app for Windows, macOS (Apple Silicon) and Linux: camera
photos → corrected pages → one searchable, bookmarked PDF per book. **Choose any
ordinary image folder on your computer.** There is no ownCloud integration,
cloud upload, library manager or subscription.

## Installation

Download the **Windows installer** (`TextbookScanner-<version>-windows-x64-setup.exe`)
or **portable ZIP** from the [GitHub releases](https://github.com/Panolix/Textbook-Scanner/releases).
The installer is per-user, supports a custom install folder, and preserves
`data/` and `projects/` on upgrade and uninstall. If moving from the portable app,
install into its existing folder or export/restore your book backups; choosing
a new folder does not automatically migrate books from the old one. Tagged
`v*.*.*` releases can be built and published by `.github/workflows/release.yml`
or locally with the release scripts.

Windows installers are not code-signed with a paid certificate, so **Windows
SmartScreen may show an “Unknown publisher” warning**. Download only from this
repository’s GitHub Releases and verify the file’s SHA-256 against the release’s
`SHA256SUMS.txt` before running it. See [installer details](docs/INSTALLER.md).

If WebView2 is missing, the installer runs Microsoft's signed Evergreen
bootstrapper (internet required for that prerequisite). Tesseract remains an
optional separate installation; RapidOCR is bundled and works without it.

Double-click **Textbook Scanner.exe** or its Desktop/Start Menu shortcut.
The single-file release embeds Python, OpenCV, OCRmyPDF, RapidOCR and the pinned
OCR/layout/dewarp models. It opens a native dark app window (WebView2 on
Windows), not a terminal or browser tab. Windows 10/11 with Microsoft Edge
WebView2 is required.

Books live in `projects/`, and state/logs in `data/`, next to the exe on
Windows/Linux portable builds. On macOS, and when a Windows/Linux install folder
is read-only, they live in the platform user-data folder (`~/Library/Application
Support/Textbook Scanner` on macOS, `%LOCALAPPDATA%\Textbook Scanner` on Windows,
`$XDG_DATA_HOME/textbook-scanner` on Linux). Keep the app in a writable folder
when you want portable data. Only one app instance may use a data folder at a
time. Closing during a job asks before safely cancelling; completed pages and the
last successful PDF are retained. Books can be deleted from the Home list or
the book setup panel; deletion never removes the original camera folder.

### macOS (Intel + Apple Silicon) and Linux

Both platforms run the same local-first FastAPI core, neural OCR/layout/dewarp
pipeline and native dark app window, and ready-to-run packages are attached to
the [GitHub release](https://github.com/Panolix/Textbook-Scanner/releases/latest):

- **macOS 15+ (universal Intel + Apple Silicon):** download
  `TextbookScanner_<version>_universal.dmg`, open it and drag
  **Textbook Scanner.app** to **Applications**. One app bundle contains native
  Apple Silicon (arm64) and Intel (x86_64) payloads and starts the right one
  automatically. It uses a native WKWebView window via pyobjc; Apple Silicon
  uses ONNX Runtime **CoreML** acceleration (GPU + Neural Engine, automatic CPU
  fallback), Intel runs the CPU execution provider. The app is ad-hoc signed
  (not notarized), so on first launch right-click → Open, or clear quarantine:
  `xattr -dr com.apple.quarantine "/Applications/Textbook Scanner.app"`.
  From a source checkout: `bash scripts/setup_macos.sh && ./start.sh`; rebuild
  the arm64 payload with `bash scripts/build_macos.sh`, the Intel payload with
  `bash scripts/build_macos_intel.sh`, and the universal DMG with
  `bash scripts/make_macos_universal_dmg.sh`.
- **Linux x86_64 (glibc 2.34+):** native Qt WebEngine window via PySide6 (LGPLv3)
  bundled in every package. Download an installer:
  - Debian/Ubuntu: `TextbookScanner_<version>_amd64.deb`
    (`sudo apt install ./TextbookScanner_<version>_amd64.deb`)
  - Any distribution: `TextbookScanner_<version>_amd64.AppImage`
    (`chmod +x` and run)
  - Fedora/RHEL/openSUSE: `TextbookScanner-<version>-1.x86_64.rpm`
    (`sudo dnf install ./TextbookScanner-<version>-1.x86_64.rpm`)
  - Portable fallback: `TextbookScanner-<version>-Linux-x86_64.tar.gz`
    (extract and run `./textbook-scanner` inside `TextbookScanner/`).
  The `.deb`/`.rpm` install under `/opt/textbook-scanner` with a menu entry and
  `textbook-scanner` command; AppImage runs without installing. Data goes to
  `$XDG_DATA_HOME/textbook-scanner` for installed/AppImage runs, or stays
  portable in a writable extracted tarball folder. From a source checkout:
  `bash scripts/setup_linux.sh && ./start.sh`; rebuild packages with
  `bash scripts/build_linux.sh`. Browser mode remains available with
  `./start.sh --browser`.

System prerequisites, optional Tesseract setup, build/install steps, CoreML
environment switches and known platform limits are documented in
[docs/PLATFORMS.md](docs/PLATFORMS.md).

## What's included

- **Three-step workspace:** Home/Books list with page-1 cover thumbnails;
  **1. Setup & options** for every book setting; **2. Process & Review pages**
  with progress, activity log, flagged filter and page grid; **3. Ready output**
  banner with the finished PDF, **Save PDF…**, **Open PDF**, backup and output
  folder actions.
- **Built-in Camera Capture (`fuji-tether`):** Optional **Camera** tab with a unified
  **Connection** selector (Fujifilm USB-C tether, Wi-Fi tether, HDMI UVC capture,
  or Auto), live preview with real-time page-quad & spine overlays, 6 live checks
  (**Page**, **Focus**, **Light**, **Steady**, **Hands**, **Glare**),
  **Refocus before every capture** toggle, **Auto-Capture**, and `JPG Fine` /
  `RAW (.RAF)` / `RAW + JPG Fine` acquisition of untouched full-frame originals
  straight into a book's photo folder.
- **Upgraded spread spine detection:** `_fit_gutter_line` integrates
  `fuji-tether`'s content/whitespace-balance (`ink_gap`) and multi-height band
  scoring fallback on flat/bright spreads, cutting full-line spine MAE in half
  while preserving curved-boundary precision.
- **Outputs:** book-titled searchable PDF (`<Book Title>.pdf`), plain-text
  sidecar (`out/book.txt`), optional structured Markdown export
  (`<Book Title>.md` with headings, paragraphs, captions, blockquotes and
  reconstructed tables), and clickable PDF chapter bookmarks generated from
  `PP-DocLayoutV4` headings. Optional printed-page numbering
  (**Printed number on imported page 1**) sets PDF viewer page labels.
- **Image cleanup and quality:** white-sheet light reference (global white
  balance with safe fallback), **Lighting & gutter whitening** strength slider
  (25–100%), **Reduce overhead glare**, auto white balance, curved-boundary
  page-edge crop and spread-fold mesh rectification, automatic page-size
  proportion detection (A5/A4/A3/custom/auto), DPI choice, conservative
  multi-pass curl correction (including cubic top/middle/bottom warps) and a
  guarded, edge-preserving deep neural UVDoc unwarp fallback with
  before/after comparison.
- **Orientation:** automatic orientation uses bundled RapidOCR neural models
  with book-wide consensus for large imports; Tesseract OSD is the fallback.
  Pages are flagged for manual review when orientation evidence is uncertain.
- **OCR engines:** bundled Neural OCR (RapidOCR PP-OCRv6) and optional Classic
  Tesseract 5, with German, English or German+English language data.
- **Review and OCR benchmark:** side-by-side visual **Compare OCR** viewer with
  smart sample pages, **Use flagged**, sample PDFs, per-engine word/character
  counts, phrase recall and an explicit **Use Neural OCR/Tesseract** button.
  Comparisons never replace the published book PDF.
- **Output settings:** choose a **Finished PDF output folder** in Settings for
  automatic export at the end of processing (with collision-safe filename
  suffixing), or use native **Save PDF…** per book. The **System health & models**
  panel reports bundled models, accelerator provider (DirectML, CUDA, CoreML or
  CPU) and optional tools.
- **Desktop polish:** bundled offline Inter typography, open-book app icon,
  draggable crop/split/four-corner overlays, hold-to-compare previews, safe
  single-instance locking and a native dark app window (WebView2, WKWebView or
  Qt WebEngine depending on platform).

## Scan a book

1. On **Books**, use **New book**: click **Choose folder…** to select the
   camera-image folder, or enter a path such as `D:\Scans\MyBook`, then click
   **Continue to setup →**.
2. In **1. Setup & options**, set the book title/author and options:
   **Split double-page spreads**, OCR language/engine, page shape/DPI, and image
   cleanup. New books already default to spread splitting on, **Match the book
   (auto)** page shape, 300 DPI, auto-rotate, curved-edge auto-crop, smart curl
   correction and lighting leveling at 75%; deep neural unwarp stays opt-in
   (guarded automatic fallback still runs on difficult pages). **auto** page
   size estimates proportions and uses 297 mm only as a scale reference, not a
   measurement of the book.
3. Optionally upload a separate blank white-sheet photo as a **White-sheet
   light reference**. It is stored separately and excluded from the PDF,
   including an identical renamed file in the image folder.
4. Click **Save options only** to just save, **Import photos only** to import
   without running the full pipeline, or **Start processing →** to save and run
   import → preprocess → PDF → OCR. After pages exist, use **Reprocess changes**
   or **Process book** to reuse still-valid cached pages and rebuild only what
   changed. The **Reprocess, rebuild & OCR tools** panel at the top of Step 2
   has single-stage actions (**Reprocess pages only**, **Rebuild PDF only**,
   **Run OCR only**) and **Reprocess all pages from scratch** (ignores caches;
   original photos stay untouched). Imports are staged before switching the
   page list; a corrupt new photo cannot erase your previous book.
5. Review in **2. Process & Review pages**: use **Flagged (N)**, click a page
   card, arrow keys, **Next flagged**, zoom, and the **Processed** /
   **Rectified / before manual edits** / **Camera photo (upright)** /
   **Before curl correction** previews.
6. Approve images or save non-destructive rotation, trim-crop, camera-corner
   re-crop, curl and spread-split overrides. Use **Re-crop page from camera
   photo** to drag four corners onto the real page edges when automatic
   cropping cut off text or included the facing page. Exclude unwanted pages
   explicitly, or use **Move earlier** / **Move later**. Run **Process book**
   again to apply edits. Unchanged pages are reused.
7. Keep the finished `<Book Title>.pdf`. OCR is an invisible text layer;
   illustrations, colours, maps and tables remain images. DocFetcher can index
   the output afterwards.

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
  Previous PDFs are kept under `history/pdf/` (newest five).
- New imports archive **all original camera files**, not only RAW. The original
  white-sheet upload is also retained. Legacy imports need a one-time re-import
  to obtain original-camera archives; old derived pages remain usable.
- A project-manifest hash cache avoids re-reading every page and output on each
  review edit. It is internal; `project.json` remains the portable record.
- Unreferenced generation/work/thumbnail intermediates older than one hour are
  cleaned after a successful import or preprocessing run. Originals, published
  PDF history, backups and calibration originals are never removed this way.
- Book deletion renames the workspace first so a locked/windows-held file aborts
  cleanly without half-deleting originals or page artifacts.

## Review and OCR quality

**A** approves a processed image, **R** rotates it, **F** moves to the next
flagged page, arrows navigate, and Escape closes the native focus-trapped review
dialog. Trim-crop percentages refer to the rectified page before manual
rotation. **Re-crop page from camera photo** stores four camera-frame corners
per page, rebuilds that page from the original camera photo, and clears any
old trim crop; **Use automatic corners** removes the override. A split override
refers to the full upright camera frame and resets old crops and corner
overrides on both halves. All edits leave the original capture unchanged. Hold
**C** (or use **Hold to compare original**) to compare against the
before-curl/camera preview.

For an OCR check, add known visible phrases in the page inspector, one per line.
Missing expected phrases prevent replacing the last good PDF. **Compare OCR**
runs RapidOCR and Tesseract on selected pages without replacing the book. Inspect
both sample PDFs and the side-by-side transcript viewer; phrase recall is
meaningful only for the supplied phrases, and text length is **not** an accuracy
score. Reading order still needs review.

RapidOCR is bundled and handles OCR and automatic orientation by default.
Tesseract 5 is optional for OCR and used as an orientation fallback when the
bundled orientation models are unavailable; without either, the app flags
orientation for manual review instead of claiming it checked the photo. OCR
languages: German, English, or both. Complex tables, captions, maps and
historical fonts remain difficult. The Doctor caches installed tool versions
for the current app process, so restart the app after installing or changing
Tesseract.

### White-sheet reference and capture

Use a matte blank sheet under the same lighting; avoid clipped whites. Exact
placement is not required for global white balance. Broad shading correction
requires compatible framing and sufficient sheet coverage; otherwise WB-only
is the safe fallback, normal for handheld photographs. A white sheet corrects
illumination and colour cast, not perspective or curl.

Keep the camera steady, lighting even and page edges visible. A glass platen
helps curl and glare. For the X-T5, consistent manual focus/WB, low ISO and a
moderate focal length help more than aggressive software corrections. See the
[historical capture notes](docs/HISTORY.md#historical-capture-notes) for the detailed setup.

Curved page boundaries and curved spread folds are fitted with robust boundary
curves and rectified with a projective + Coons mesh patch, preserving full
outer margins and avoiding a strip of the facing page. Automatic curl
correction remains conservative: anchored edges, regular mesh, straightness
improvement, word retention and native-resolution checks; strong warps can be
handled over successive guarded passes. For pages whose text baselines are
sparse or whose residual warp is large, a guarded edge-preserving UVDoc
candidate is tried automatically (or explicitly via **Deep neural unwarp for
this page** / the book's **Deep neural unwarp** option). It must pass geometry,
straightness and readability gates at analysis and native resolution; uncertain
corrections keep the existing image and are flagged.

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

The project targets **Python 3.14.10** (the pinned interpreter used for builds);
`uv.lock` pins the cross-platform package environment. The source package retains
Python 3.12+ support; the shipped release is tested on the pinned interpreter.
Tesseract's available Windows installer remains 5.5.3; upstream 5.5.4 has no
release assets.

```powershell
uv sync --locked
uv run --locked python scripts\models.py --download
uv run --locked python desktop.py
```

On macOS and Linux use the setup scripts instead (they install the pinned models
and, on Linux, the `linux-native` PySide6 extra for the native window):

```bash
bash scripts/setup_macos.sh   # macOS 15+ Apple Silicon
bash scripts/setup_linux.sh   # Linux x86_64
./start.sh
```

`Textbook Scanner (debug).bat` also opens the native source app. For browser-only
debugging: `uv run --locked uvicorn textbook_scanner.main:app --host 127.0.0.1 --port 8000`.
Use `TEXTBOOK_SCANNER_HOME` for isolated source state and
`TEXTBOOK_SCANNER_MODELS` to share an existing verified model folder.
`TEXTBOOK_SCANNER_BROWSER=1` forces browser mode on any platform; on macOS and
Linux the app only falls back to the browser automatically if no native webview
backend can start. See [docs/PLATFORMS.md](docs/PLATFORMS.md) for CoreML switches
(`TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS`, `TEXTBOOK_SCANNER_COREML_CACHE_DIR`,
`TEXTBOOK_SCANNER_FORCE_CPU`).

Model URLs/revisions and SHA-256 checksums are in
`src/textbook_scanner/models.json`. Downloads are verified and atomic. Both
PyInstaller specs use the same verified asset collector, including the models,
license/notice docs and a generated release manifest. Do not update
dependencies/models mid-book.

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
uv run --locked python scripts\refresh_release_manifest.py --exe 'dist\Textbook Scanner.exe'
uv run --locked python scripts\packaged_regression.py --exe 'dist\Textbook Scanner.exe'
```

Installer and portable-asset builds use `scripts/build_installer.py`, Inno Setup
6.7.3, the verified app checksum in `packaging/release-manifest.json`, and a
Microsoft-signed WebView2 bootstrapper. The installer is built as
`TextbookScanner-<version>-windows-x64-setup.exe`; the portable ZIP remains a
Textbook Scanner-specific extra. License, notice and third-party files are
bundled in the exe resources, installer `docs/` and portable ZIP. See
[docs/INSTALLER.md](docs/INSTALLER.md) for build and isolated
install/upgrade/uninstall testing.

macOS and Linux packages are built natively on their target OS with the shared
asset collector and the same model/license bundle:

```bash
# macOS 15+ Apple Silicon payload -> dist/release/TextbookScanner-<version>-macOS-arm64.zip
bash scripts/build_macos.sh

# macOS 15+ Intel payload (macos-15-intel runner, Python 3.13, pinned Intel wheels)
bash scripts/build_macos_intel.sh

# Universal DMG (Intel + Apple Silicon) -> dist/release/TextbookScanner_<version>_universal.dmg
bash scripts/make_macos_universal_dmg.sh

# Linux x86_64 -> .deb, .AppImage, .rpm and portable tarball in dist/release/
bash scripts/build_linux.sh
bash scripts/install_linux.sh          # optional per-user menu entry + symlink
```

The GitHub workflow tests synthetic OCR, pipeline safety, UI/API and restore
behavior without redistributing private textbook photos on Windows,
`ubuntu-latest` and `macos-15` (Apple Silicon, including a CoreML provider
registration check). `testdata/`, `data/`, `projects/`, models and binaries
remain gitignored. No commit/push is automatic.

## Scope and limitations

This is a book-PDF builder, not a library, full image editor, AI table extractor,
or camera controller. Lossless PDF embedding does not mean perspective/WB/JPEG
processing is lossless. Keep originals and inspect flagged pages. The app cannot
recover hidden, blurred or glare-obscured text. Keep school scans private and
respect copyright and school rules; do not share entire copyrighted textbooks.

Current implementation/test details: [HANDOFF.md](HANDOFF.md).
Release notes: [docs/RELEASE_1.4.1.md](docs/RELEASE_1.4.1.md) (previous: [1.4.0](docs/RELEASE_1.4.0.md)).
Earlier reviews, audits, research notes and build history are preserved in
[docs/HISTORY.md](docs/HISTORY.md).

## Third-party components

Bundled fonts, OCR/layout/dewarp models and Python/engine dependencies remain
under their upstream licenses and notices. See
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) for the component list and
license links/details.

## License

Textbook Scanner is licensed under
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).

**License text:** [human-readable summary](https://creativecommons.org/licenses/by-nc-sa/4.0/) · [full legal code](https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode.en) · [SPDX entry](https://spdx.org/licenses/CC-BY-NC-SA-4.0.html) · [LICENSE](LICENSE)

**Source-available, not open source.** You may use, fork, modify and share it
for non-commercial purposes, provided you credit **Panagiotis Smponias**, link
back to this repository, state what you changed, and license your version
under the same terms.

Copyright © 2025-2026 Panagiotis Smponias.

**Commercial use requires a paid license** — see [COMMERCIAL.md](COMMERCIAL.md).
Attribution, share-alike and trademark terms: [NOTICE](NOTICE).
Contributions: [CLA.md](CLA.md).
