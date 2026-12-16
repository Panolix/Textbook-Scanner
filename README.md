# Textbook Scanner

[![License: CC BY-NC-SA 4.0](https://img.shields.io/badge/License-CC_BY--NC--SA_4.0-blue.svg)](https://creativecommons.org/licenses/by-nc-sa/4.0/)
![Platform](https://img.shields.io/badge/Platform-Windows_%7C_macOS_%7C_Linux-blue.svg)

A local-first desktop app for Windows, macOS, and Linux that turns camera photos of textbook pages into clean, searchable, bookmarked PDFs—completely offline, using any ordinary image folder on your computer.

---

## Features

- **Book-oriented workflow:**
  1. **Setup & options** — Configure book title/author, spread splitting, page size (`auto`, `A5`, `A4`, `A3`, or custom mm), DPI, cleanup options, and an optional white-sheet light reference.
  2. **Process & review** — Live progress and activity log, flagged-page filter, interactive review dialog with keyboard shortcuts (`A` approve, `R` rotate, `C` hold-to-compare, `F` next flagged), draggable margin-crop, four-corner camera re-crop, spread-split overrides, and a side-by-side **Compare OCR** benchmark.
  3. **Ready output** — Book-titled searchable PDF (`<Book Title>.pdf`) with clickable bookmarks from `PP-DocLayoutV4` headings, optional printed-page PDF labels, plain-text sidecar (`book.txt`), optional structured Markdown (`<Book Title>.md`), and non-overwriting auto-export.
- **Built-in Camera Capture (`fuji-tether`):** Integrated **Camera** tab with **Create new book** / **Add to existing book** flow, unified **Connection** selector (Auto, HDMI + USB, USB-C, Wi-Fi local scan, Wi-Fi IP), live page-quad and spine overlays, six readiness checks (**Page**, **Focus**, **Light**, **Steady**, **Hands**, **Glare**), **Refocus before every capture**, **Auto-Capture**, and untouched full-frame `JPG Fine` / `RAW (.RAF)` acquisition.
- **Geometry & image cleanup:** Curved-boundary page cropping, multi-cue spine/gutter splitting, Coons mesh rectification, multi-pass curl flattening with guarded neural `UVDoc` unwarping, white-sheet illumination leveling, glare reduction, and `RapidOCR` neural orientation with book-wide consensus.
- **Offline OCR & acceleration:** Bundled **RapidOCR (PP-OCRv6)** with hardware acceleration (**DirectML** on Windows, **CoreML** on Apple Silicon, **CUDA** on Linux, automatic CPU fallback) and optional **Tesseract 5** (`deu`, `eng`, `deu+eng`).
- **Safe & reproducible:** Original photos are never modified or deleted; valid cached pages survive restarts; failed pages block PDF replacement; the newest 5 published PDFs are preserved in `history/pdf/`; checksum-verified ZIP backup/restore.

---

## Installation

Download prebuilt packages from [GitHub Releases](https://github.com/Panolix/Textbook-Scanner/releases/latest) and verify against the attached `SHA256SUMS*.txt` files:

### Windows (x64)
- **Installer:** `TextbookScanner-<version>-windows-x64-setup.exe` (per-user Inno Setup installer; preserves `data/` and `projects/` across upgrades and uninstalls; installs WebView2 if missing).
- **Portable:** `TextbookScanner-<version>-Windows-x64.zip`.
- *Note:* Installers are unsigned, so Windows
SmartScreen may show an "Unknown publisher" prompt. Verify the SHA-256 checksum first. See [docs/INSTALLER.md](docs/INSTALLER.md).

### macOS 15+ (Universal: Apple Silicon + Intel)
- Download `TextbookScanner_<version>_universal.dmg`, open it, and drag **Textbook Scanner.app** to **Applications**.
- Launches the native `arm64` (CoreML) or `x86_64` (CPU) payload automatically inside a native `WKWebView` window.
- *First launch (ad-hoc signed):* Right-click → **Open**, or run:
  ```bash
  xattr -dr com.apple.quarantine "/Applications/Textbook Scanner.app"
  ```

### Linux (x86_64, glibc 2.34+)
- **Debian / Ubuntu:** `sudo apt install ./TextbookScanner_<version>_amd64.deb`
- **Fedora / RHEL / openSUSE:** `sudo dnf install ./TextbookScanner-<version>-1.x86_64.rpm`
- **AppImage:** `chmod +x TextbookScanner_<version>_amd64.AppImage && ./TextbookScanner_<version>_amd64.AppImage`
- **Portable tarball:** Extract `TextbookScanner-<version>-Linux-x86_64.tar.gz` and run `./textbook-scanner`.

App data (`projects/` and `data/`) lives next to the binary in portable builds, or in the OS user-data directory (`%LOCALAPPDATA%\Textbook Scanner`, `~/Library/Application Support/Textbook Scanner`, `$XDG_DATA_HOME/textbook-scanner`) for installed/macOS bundles. See [docs/PLATFORMS.md](docs/PLATFORMS.md) for platform details.

---

## Quick start

1. **Add photos:** Create a book from **Books** by choosing a camera photo folder, or shoot directly into a new/existing book from the **Camera** tab.
2. **Configure:** Review defaults in **1. Setup & options** (spread splitting on, `auto` page proportions, `300 DPI`, auto-rotate, curved-edge auto-crop, curl correction, and `75%` lighting leveling) and optionally upload a blank white-sheet photo under the same lighting.
3. **Process & review:** Click **Start processing →**. Inspect any flagged thumbnails in **2. Process & Review pages**—drag corners, adjust splits, rotate, exclude, or add expected OCR phrases—then click **Reprocess changes** (cached unchanged pages are reused).
4. **Export:** Open or **Save PDF…** from **3. Ready output**, or configure a **Finished PDF output folder** in **Settings** for automatic non-overwriting exports.

---

## Source development & building

Requires Python 3.12+ (release builds target Python 3.14; Intel macOS builds target Python 3.13) and `uv`.

```bash
# Windows
uv sync --locked
uv run --locked python scripts/models.py --download
uv run --locked python desktop.py

# macOS / Linux
bash scripts/setup_macos.sh   # or scripts/setup_linux.sh
./start.sh                    # add --browser for browser mode
```

Useful environment variables: `TEXTBOOK_SCANNER_HOME` (isolated app state), `TEXTBOOK_SCANNER_MODELS` (shared model cache), `TEXTBOOK_SCANNER_BROWSER=1` (force browser mode), `TEXTBOOK_SCANNER_FORCE_CPU=1`.

### Running tests & building installers

```bash
uv run --locked python -m unittest discover -s tests -v
uv tool run ruff check src tests desktop.py

# Platform packages
bash scripts/build_macos.sh                 # macOS arm64 .app + ZIP
bash scripts/build_macos_intel.sh           # macOS x86_64 .app + ZIP
bash scripts/make_macos_universal_dmg.sh    # Universal macOS DMG
bash scripts/build_linux.sh                 # Linux .deb / .AppImage / .rpm / .tar.gz
```

Windows one-file executable and Inno Setup installer steps are documented in [docs/INSTALLER.md](docs/INSTALLER.md).

---

## Scope & limitations

- Designed to build clean searchable book PDFs from camera photos—not a general PDF library manager, full image editor, or AI table extractor.
- Keep original camera files; inspect flagged pages for complex layouts, maps, or historical typefaces.
- Respect copyright and institutional policies when scanning textbooks.

## Documentation & license

- [docs/PLATFORMS.md](docs/PLATFORMS.md) — Platform support, CoreML switches, and limits
- [docs/INSTALLER.md](docs/INSTALLER.md) — Windows installer build & verification
- [docs/RELEASE_1.4.4.md](docs/RELEASE_1.4.4.md) — Current release notes
- [docs/FUTURE_AUDIT.md](docs/FUTURE_AUDIT.md) — Deferred audit items and investigations
- [HANDOFF.md](HANDOFF.md) — Current implementation status and release notes ([docs/HISTORY.md](docs/HISTORY.md) for older logs)
- [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) — Bundled models, fonts, and library notices

**License:** Source-available under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) ([LICENSE](LICENSE)). Copyright © 2025–2026 Panagiotis Smponias. Non-commercial use requires attribution, a link back to this repository, disclosure of changes, and share-alike licensing. Commercial use requires a paid license ([COMMERCIAL.md](COMMERCIAL.md)). See [NOTICE](NOTICE) and [CLA.md](CLA.md).
