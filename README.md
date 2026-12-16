# Textbook Scanner

<p align="center">
  <img src="assets/TextbookScanner.png" width="120" alt="Textbook Scanner icon">
</p>

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline. It runs on Windows, macOS and Linux and works on any ordinary folder of camera photos.

[![License: CC BY-NC-SA 4.0](https://img.shields.io/badge/License-CC_BY--NC--SA_4.0-blue.svg)](https://creativecommons.org/licenses/by-nc-sa/4.0/)
![Platform](https://img.shields.io/badge/Platform-Windows_%7C_macOS_%7C_Linux-blue.svg)

**[Download the latest release](https://github.com/Panolix/Textbook-Scanner/releases/latest)**

## Features

- **Book workflow** — setup (title, author, spread splitting, page size, DPI, cleanup options and an optional white-sheet light reference), process and review, then export a searchable PDF with clickable bookmarks, a plain-text sidecar (`book.txt`) and optional structured Markdown.
- **Review tools** — live progress and activity log, flagged-page filter, approve/rotate/compare shortcuts, draggable margin crop, four-corner re-crop, spread-split overrides and a side-by-side **Compare OCR** view.
- **Built-in camera capture** — the **Camera** tab uses the bundled `fuji-tether` engine for **Create new book** / **Add to existing book** workflows, connection modes (Auto, HDMI + USB, SDK/raw USB-C, SDK/raw Wi-Fi local scan and camera IP), live page-quad and spine overlays, readiness checks (Page, Focus, Light, Steady, Hands, Glare), Manual lens, auto-refocus, live analysis and auto-capture toggles (with bundled palm/handpose/corner live-vision models in packaged builds).
- **Geometry and cleanup** — curved-boundary cropping, spine/gutter splitting, Coons mesh rectification, curl flattening with guarded neural UVDoc unwarping, illumination leveling, glare reduction and orientation consensus.
- **Offline OCR** — bundled RapidOCR (PP-OCRv6) with DirectML on Windows, CoreML on Apple Silicon, optional CUDA where `onnxruntime-gpu` is installed, and CPU fallback, plus optional Tesseract 5 (`deu`, `eng`, `deu+eng`).
- **Safe by default** — original photos are never modified or deleted; cached pages survive restarts; failed pages block PDF replacement; the newest five PDFs stay in `history/pdf/`; ZIP backup/restore is checksum-verified.

## Installation

Prebuilt packages are on [GitHub Releases](https://github.com/Panolix/Textbook-Scanner/releases/latest); verify them against the attached `SHA256SUMS*.txt` files.

### Windows (x64)

- **Installer:** `TextbookScanner-<version>-windows-x64-setup.exe` — per-user Inno Setup installer that preserves `data/` and `projects/` across upgrades and installs WebView2 if missing.
- **Portable:** `TextbookScanner-<version>-Windows-x64.zip`.

*Note:* installers are unsigned, so Windows
SmartScreen may show an "Unknown publisher" prompt. Verify the SHA-256 checksum first. See [docs/INSTALLER.md](docs/INSTALLER.md).

### macOS 15+ (universal)

Download `TextbookScanner_<version>_universal.dmg`, open it and drag **Textbook Scanner.app** to **Applications**. The app launches the native Apple Silicon (CoreML) or Intel payload automatically in a native WKWebView window. Builds are ad-hoc signed: right-click → **Open** on first launch, or run:

```bash
xattr -dr com.apple.quarantine "/Applications/Textbook Scanner.app"
```

### Linux (x86_64, glibc 2.34+)

- **Debian / Ubuntu:** `sudo apt install ./TextbookScanner_<version>_amd64.deb`
- **Fedora / RHEL / openSUSE:** `sudo dnf install ./TextbookScanner-<version>-1.x86_64.rpm`
- **AppImage:** `chmod +x TextbookScanner_<version>_amd64.AppImage && ./TextbookScanner_<version>_amd64.AppImage`
- **Portable tarball:** extract `TextbookScanner-<version>-Linux-x86_64.tar.gz`, enter the `TextbookScanner` folder and run `./textbook-scanner`.

App data (`projects/` and `data/`) lives next to the binary in portable builds, or in the OS user-data directory (`%LOCALAPPDATA%\Textbook Scanner`, `~/Library/Application Support/Textbook Scanner`, `$XDG_DATA_HOME/textbook-scanner`) for installed/macOS bundles. See [docs/PLATFORMS.md](docs/PLATFORMS.md) for platform details.

## Quick start

1. **Add photos** — create a book from **Books** with a camera photo folder, or capture directly into a new or existing book from the **Camera** tab.
2. **Configure** — check **1. Setup & options** (spread splitting, page proportions, 300 DPI, auto-rotate, Auto-crop to paper edges, curl correction, 75% lighting leveling) and optionally add a blank white-sheet reference photo.
3. **Process and review** — click **Start processing**. For flagged pages, drag corners, adjust splits, rotate, exclude or add expected OCR phrases, then **Reprocess changes** (cached pages are reused).
4. **Export** — open or **Save PDF…** from **3. Ready output**, or set a **Finished PDF output folder** in **Settings** for automatic non-overwriting exports.

## Build from source

Requires Python 3.12+ (release builds target Python 3.14; Intel macOS builds target 3.13) and `uv`.

```bash
# Windows
uv sync --locked
uv run --locked python scripts/models.py --download
uv run --locked python desktop.py

# macOS / Linux
bash scripts/setup_macos.sh   # or scripts/setup_linux.sh
./start.sh                    # add --browser for browser mode
```

Tests, linting and platform packages:

```bash
uv run --locked python -m unittest discover -s tests -v
uv tool run ruff check src tests desktop.py
bash scripts/build_macos.sh                 # macOS arm64 .app + ZIP
bash scripts/build_macos_intel.sh           # macOS x86_64 .app + ZIP
bash scripts/make_macos_universal_dmg.sh    # Universal macOS DMG
bash scripts/build_linux.sh                 # Linux .deb / .AppImage / .rpm / .tar.gz
```

Useful environment variables: `TEXTBOOK_SCANNER_HOME` (isolated app state), `TEXTBOOK_SCANNER_MODELS` (shared model cache), `TEXTBOOK_SCANNER_BROWSER=1` (force browser mode), `TEXTBOOK_SCANNER_FORCE_CPU=1`. Windows executable and Inno Setup steps are in [docs/INSTALLER.md](docs/INSTALLER.md).

## Scope and limitations

- Built for clean searchable book PDFs from camera photos, not general PDF management, full image editing or AI table extraction.
- Keep original camera files and inspect flagged pages for complex layouts, maps or historical typefaces.
- Respect copyright and institutional policies when scanning textbooks.

## Documentation

- [Platforms and limits](docs/PLATFORMS.md) · [Windows installer](docs/INSTALLER.md) · [Release notes for 1.4.7](docs/RELEASE_1.4.7.md) · [Release history](https://github.com/Panolix/Textbook-Scanner/releases)
- [Third-party licenses](THIRD_PARTY_LICENSES.md)

## License

Textbook Scanner is source-available under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) — see [LICENSE](LICENSE). Copyright © 2025–2026 Panagiotis Smponias. Non-commercial use requires attribution, a link back to this repository, disclosure of changes and share-alike licensing. Commercial use requires a paid license — see [COMMERCIAL.md](COMMERCIAL.md). See [NOTICE](NOTICE) and [CLA.md](CLA.md).
