# Platform support: Windows, macOS (Apple Silicon) and Linux

Textbook Scanner keeps one local-first Python core (FastAPI + SQLite + OpenCV +
OCRmyPDF/RapidOCR + ONNX Runtime) and opens it in a **native desktop window on
every supported OS**:

| Platform | Native window | Inference acceleration | Packaged output |
| --- | --- | --- | --- |
| Windows 10/11 x64 | WebView2 via pywebview/WinForms (already required by the installer) | DirectML by default; CUDA optional (`scripts/setup_gpu_studio.ps1`) | Single-file `Textbook Scanner.exe`, installer |
| macOS 15+ on Apple Silicon (M1 or newer) | WKWebView via pywebview/PyObjC | **CoreML** execution provider (GPU, Neural Engine, CPU; automatic CPU fallback) | `dist/release/TextbookScanner_<version>_arm64.dmg` (single arm64 app bundle with CoreML) |
| Linux x86_64 (glibc 2.34+) | Qt WebEngine via pywebview + PySide6 (bundled in the packaged build) | CPU (ONNX Runtime CPU EP) | `TextbookScanner_<version>_amd64.deb` (local builds can also create AppImage, RPM and tarball) |

The desktop launcher (`desktop.py`) still falls back to the default browser if
no native backend can start on macOS/Linux, or when `TEXTBOOK_SCANNER_BROWSER=1`
is set. Normal releases and source setups below use the native window.

No book data leaves the machine on any platform. The camera/photo folder,
projects, PDFs and logs stay local.

## Where data is stored

| Mode | Location |
| --- | --- |
| Source checkout | Repo root: `data/`, `projects/` |
| Windows portable exe (writable folder) | Next to the exe: `data/`, `projects/` |
| Windows installer / read-only folder | `%LOCALAPPDATA%\Textbook Scanner` |
| macOS `.app` bundle | `~/Library/Application Support/Textbook Scanner` (never inside the signed bundle) |
| Linux portable tarball (writable folder) | Next to `textbook-scanner`: `data/`, `projects/` |
| Linux read-only/AppImage-like install | `$XDG_DATA_HOME/textbook-scanner` (default `~/.local/share/textbook-scanner`) |

`TEXTBOOK_SCANNER_HOME` overrides the app root everywhere (useful for isolated
tests); `TEXTBOOK_SCANNER_MODELS` shares an existing verified model folder.
The CoreML compile cache lives under `<data dir>/ml-cache/coreml` (override:
`TEXTBOOK_SCANNER_COREML_CACHE_DIR`).

## macOS (Apple Silicon)

Requirements:

- A Mac with **macOS 15 or newer** and **Apple Silicon (M1 or newer)**.
  Intel Macs are not supported (Textbook Scanner 1.5.1 was the last
  Intel-compatible release; macOS builds require `arm64`).
- Locked environment on Python 3.14 (`onnxruntime` 1.32 with CoreML,
  `opencv-python-headless` 5.1, `pikepdf` 10.18).
- `uv` (installed automatically by `scripts/setup_macos.sh` if missing).

### Run from source

```bash
bash scripts/setup_macos.sh
./start.sh
```

`setup_macos.sh` syncs `uv.lock`, copies local tessdata extras if present,
verifies/downloads the pinned models and checks imports. `start.sh` launches
`desktop.py`, which opens a native WKWebView window with the dark app background.
PyObjC (Cocoa, WebKit, Quartz, Security, UniformTypeIdentifiers) is installed
automatically on macOS by `pywebview`.

Optional Classic OCR (Tesseract):

```bash
brew install tesseract
```

Neural OCR (RapidOCR) is bundled and works without Tesseract. The pinned German
and English tessdata are downloaded by `scripts/models.py`.

### Build the Apple Silicon DMG

```bash
# On Apple Silicon macOS:
bash scripts/build_macos.sh
bash scripts/make_macos_dmg.sh
```

`build_macos.sh` builds the Apple Silicon onedir PyInstaller app bundle
(`TextbookScannerMac.spec` → `dist/Textbook Scanner.app`) into
`dist/release/TextbookScanner-<version>-macOS-arm64.zip`.
`make_macos_dmg.sh` wraps that single arm64 app bundle in a drag-to-Applications
`dist/release/TextbookScanner_<version>_arm64.dmg` plus
`SHA256SUMS-macos-arm64.txt` (no nested payloads or launcher indirection).
Published builds are attached to the GitHub release by
`.github/workflows/release-unix.yml` (`macos-15` arm64 payload job and
`macos-15` Apple Silicon DMG job).

Notes:

- PyInstaller applies an ad-hoc signature and the outer bundle is ad-hoc signed
  too. The build is not notarized with a paid Apple Developer ID. On first
  launch, right-click **Textbook Scanner.app** → **Open**, or clear the
  quarantine flag:
  `xattr -dr com.apple.quarantine "/Applications/Textbook Scanner.app"`.
- Builds must run on macOS Apple Silicon (runner `macos-15` in CI); the build
  scripts fail on non-arm64 hosts, and cross-builds from Windows/Linux are not
  supported by PyInstaller.
- The app stores data in `~/Library/Application Support/Textbook Scanner`.

### CoreML acceleration

`gpu.py` selects execution providers in this order:
**CUDA → DirectML → CoreML → CPU**. CoreML is selected on Apple Silicon
macOS where the official `onnxruntime` wheel exposes
`CoreMLExecutionProvider`. On Apple Silicon it is used for:

- UVDoc dewarp (`pipeline/dewarp.py`) and PP-DocLayoutV4 (`pipeline/doclayout.py`)
  through `gpu.create_inference_session()`.
- RapidOCR detection/recognition in OCRmyPDF (`ocr_layout.py`), orientation
  consensus (`pipeline/orientation.py`) and smart-dewarp readability guards
  (`pipeline/smart_dewarp.py`) through `gpu.rapidocr_provider_params()`.

Provider options (`gpu.coreml_provider_options()`):

| Option | Value | Why |
| --- | --- | --- |
| `ModelFormat` | `MLProgram` | Supported by CoreML 5+/macOS 12+; enables GPU/ANE execution and modern ops (e.g. `GridSample`, `LayerNormalization`) |
| `MLComputeUnits` | `CPUAndGPU` (default) | Apple Silicon benchmark default (M1 Pro, ONNX Runtime 1.32): GPU-backed CoreML matches `ALL` for SyntheticDoc (0.143 s warm, identical grid) and is faster for RapidOCR PP-OCRv6 OCR and orientation verification without Neural Engine dispatch overhead. Override with the env switch below. |
| `RequireStaticInputShapes` | `0` | Allows the models' dynamic shapes; ONNX Runtime partitions unsupported nodes/subgraphs to the CPU EP |
| `EnableOnSubgraphs` | `0` | Conservative partitioning of control-flow subgraphs |
| `SpecializationStrategy` | `FastPrediction` | Lower prediction latency after first compile |
| `AllowLowPrecisionAccumulationOnGPU` | `0` | Keeps float32 accumulation for OCR/geometry accuracy |
| `ModelCacheDirectory` | `<data dir>/ml-cache/coreml` | Persists compiled CoreML models; avoids slow recompiles every launch |

Environment switches:

- `TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS=ALL|CPUAndGPU|CPUAndNeuralEngine|CPUOnly`
  (unset or invalid values use `CPUAndGPU`).
- `TEXTBOOK_SCANNER_COREML_CACHE_DIR=/path` to relocate the CoreML model cache.
- `TEXTBOOK_SCANNER_FORCE_CPU=1` to disable acceleration completely.

### macOS OCR parallelism

- RapidOCR OCR uses OCRmyPDF worker processes on macOS (`use_threads=False`,
  3 workers) because threaded OCRmyPDF workers share one CoreML RapidOCR engine
  behind the shared execution lock and their OCR calls run serially. Each
  worker process owns its engine and runs concurrently. Real 8-page benchmark on
  an M1 Pro (16 GB): 10.16 s/page threaded (2 jobs) vs 6.98 s/page with 2
  processes, 6.09 s/page with 4 processes and 5.53 s/page with 4 processes +
  `CPUAndGPU`; OCR sidecar text and structured page JSON were byte-identical in
  every configuration. Each RapidOCR worker uses ~2.5-3 GB, so 16 GB Macs
  default to 3 workers (2-4 was measured; 4 can push macOS into swap when other
  apps are open). Linux keeps threaded workers; Windows uses the DirectML
  process pool described below.
- Import orientation verification uses 3 worker processes on macOS for the same
  reason (each owns its CoreML RapidOCR engine). On 12 real photos the old
  threaded path took 4.98 s/photo vs 2.87 s/photo with 3 processes (1.73x),
  with identical orientation decisions for every photo.

### Windows OCR and import parallelism (DirectML)

- RapidOCR OCR uses OCRmyPDF worker processes on Windows (`use_threads=False`)
  when DirectML GPU acceleration is active and at least two worker engines fit
  in detected dedicated GPU memory. Just like CoreML on macOS, threaded workers
  share one engine behind the process-wide GPU execution lock so their OCR
  calls serialize. On a real 19-page book (Ryzen 7 7800X3D, 32 GB RAM,
  RTX 4090 24 GB): 2 threads 45.5 s (2.40 s/page) vs 2 processes 41.6 s, 3
  processes 34.5 s, 4 processes 28.3 s and 6 processes 24.7 s (1.30 s/page,
  1.84x). OCR sidecar text, structured page JSON, PDF text and rendered pages
  were identical in every configuration.
- Layout-region OCR passes cropped region images to RapidOCR in memory instead
  of writing and reopening temporary PNG files (the PNG round trip is only
  kept for Tesseract, which needs a file path). On the same 19-page book the
  6-process OCR run dropped from 24.7 s to 19.3 s with identical sidecar,
  structured JSON, PDF text and rendered pixels.
- Windows worker count scales with dedicated VRAM
  (`floor((VRAM - 3500 MiB) / 2300 MiB)`, capped at 6 workers and the CPU
  count): about 2 workers at 8 GB, 3 at 12 GB, 5 at 16 GB and 6 at 24 GB.
  Measured peak dedicated VRAM above the idle baseline was ~5.7 GB for 2
  processes, ~8.5 GB for 3, ~10 GB for 4 and ~14 GB for 6. When VRAM cannot be
  determined, is too small for two workers, or acceleration falls back to CPU,
  the existing 2-thread shared-engine pool is kept.
- Import orientation verification uses a spawn pool on Windows for batches of
  at least 6 photos when at least two engines fit (up to 4 workers, ~1.3 GB
  peak dedicated VRAM each, scaled from detected VRAM with a 2.5 GB reserve).
  On 22 real photos 4 threaded workers took 22.7 s vs 12.2 s with 4 processes
  (1.86x) with identical orientation decisions for every photo; on the
  10-photo pipeline subset orientation took 14.3 s with threads vs 7.7 s with
  4 processes. Smaller batches (< 6 photos) keep the threaded pool because the
  spawn cost outweighs the gain, and low-VRAM/CPU systems also stay threaded.
- DirectML RapidOCR sessions disable ONNX Runtime memory-pattern planning
  (`gpu.configure_rapidocr_directml()`, applied through
  `gpu.rapidocr_provider_params()`): layout OCR feeds many differently sized
  region crops to the same engine, so skipping per-shape memory planning speeds
  up engine initialization and inference with identical OCR output.
- In-memory layout-region OCR and single-pass OCR resolve RapidOCR through the
  same shared, locked engine (`ocrmypdf.rapidocr.engine._get_engine` is patched
  alongside `rapidocr_ocr._get_engine`), so region crops reuse the process's
  engine and its CoreML compile lock instead of creating a second thread-local
  engine.
- Full 10-photo real-book pipeline (19 pages including one retry page) on the
  same Windows machine went from 114.0 s to 67.0 s (1.70x): import ~29.8 s ->
  ~20.0 s and OCR 60.8 s -> 27.5 s (the measured preprocess stage was 22.9 s
  before and 19.1 s after with no preprocessing algorithm change, reflecting
  model-load/run-to-run variation). All 19 rectified source images, work images
  and thumbnails were byte-identical, page flags and `book.txt` were identical,
  and extracted PDF text and rendered pages were pixel-identical.

Safety behavior:

- UVDoc/layout/RapidOCR dispatches are serialized through the shared execution
  lock (`gpu.execution_lock()`) so GPU/Neural Engine sessions do not run
  concurrently across threads.
- If a CoreML session fails at initialization, `create_inference_session()`
  records the failure and falls back to CPU for the rest of the process; System
  health shows `CPU (CoreMLExecutionProvider failed at init: …; using CPU fallback)`.
- Per-call inference failures stay handled by the existing guards (layout falls
  back to geometric blocks, UVDoc/readability guards treat the failure as
  unavailable evidence rather than approving a page).
- CoreML model compilation into the shared cache is serialized across worker
  processes with `gpu.coreml_compile_lock()` (reentrant process-local lock plus
  `fcntl.flock` on macOS; no-op off macOS, with CPU forced, or when CoreML is
  unavailable), so workers starting together on a fresh cache cannot race on a
  half-written `Manifest.json`.
- `tests/test_cross_platform.py` covers provider selection, options, RapidOCR
  parameters, compute-unit validation, session fallback and summary text with
  mocks. CI runs a real provider-registration assertion on `macos-15`.

**Apple Silicon CoreML measurements (M1 Pro, 16 GB, macOS 27.3, ONNX Runtime
1.32):** SyntheticDoc unwarp warm grid inference 0.143 s on CoreML (`ALL` and
`CPUAndGPU`, identical grid) vs 0.539 s on the CPU EP; CoreML matched the CPU
grid within 8.3e-7 and remapped pixels within 1/255. RapidOCR PP-OCRv6 full-page
OCR and orientation verification were faster on CoreML than the single-thread
CPU EP (orientation verification ~6-7 s/photo vs 40-52 s/photo). PP-DocLayoutV4
falls back to CPU at init (~0.55 s warm/page, identical blocks). Use
`TEXTBOOK_SCANNER_FORCE_CPU=1` for an A/B reference run.

## Linux

Supported target: **x86_64**, glibc 2.34+ (Ubuntu 22.04+, Debian 12+, Fedora 35+,
Arch, etc.). PySide6 WebEngine Linux wheels are tagged manylinux_2_34 x86_64
(and manylinux_2_39 aarch64, e.g. Ubuntu 24.04 arm64); the Linux packaged build
is built on x86_64.

### System libraries

The PySide6 wheel includes Qt itself, but Qt WebEngine needs the usual desktop
graphics/network libraries. Typical packages:

```bash
# Debian/Ubuntu
sudo apt-get install -y \
  tesseract-ocr tesseract-ocr-deu \
  libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
  libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 \
  libnss3 libnspr4 libgbm1 libasound2t64 fonts-liberation
# (on Ubuntu 22.04 / Debian 12 use libasound2 instead of libasound2t64)

# Fedora
sudo dnf install -y tesseract tesseract-langpack-deu \
  mesa-libEGL mesa-libGL libxkbcommon-x11 xcb-util-cursor xcb-util-wm \
  xcb-util-image xcb-util-keysyms xcb-util-renderutil nss nspr gbm alsa-lib

# Arch
sudo pacman -S --needed tesseract tesseract-data-deu \
  libgl libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-image \
  xcb-util-keysyms xcb-util-renderutil nss nspr gbm alsa-lib
```

Tesseract is optional (Classic OCR); Neural OCR works without it. Packages for
classic OCR must include `tesseract-ocr-deu`/equivalent, or rely on the pinned
`deu.traineddata` downloaded by `scripts/models.py`.

### Run from source

```bash
bash scripts/setup_linux.sh
./start.sh
```

`setup_linux.sh` runs `uv sync --locked --extra linux-native` (PySide6 + QtPy
from the lockfile), copies system tessdata extras, verifies/downloads pinned
models and checks imports. `start.sh` runs `desktop.py` with the `linux-native`
extra; `pywebview` selects Qt WebEngine and opens a native dark window. If Qt
cannot initialize (for example a headless/remote session), `desktop.py` logs the
reason and serves the same UI in the default browser; force that with:

```bash
./start.sh --browser
# or
TEXTBOOK_SCANNER_BROWSER=1 uv run --locked --extra linux-native python desktop.py
```

In browser mode native folder/save dialogs are unavailable (the web UI hides
those buttons); paths can be typed and the PDF is opened/downloaded via the
browser. The native Qt window has the same native folder picker, Save PDF dialog
and open-folder behavior as Windows/macOS; closing during an active job confirms
via zenity/kdialog or the Qt message box (if neither is available it cancels the
job safely and closes, matching the previous non-Windows behavior).

For frozen Linux builds, `desktop.py` sets `QTWEBENGINE_DISABLE_SANDBOX=1` and
`PYWEBVIEW_GUI=qt` before importing pywebview: PyInstaller bundles do not ship
the system SUID sandbox helper, and the window only renders the local
same-origin UI. Source runs keep Qt's normal sandbox.

### Build, package and install

```bash
bash scripts/build_linux.sh
```

Builds `TextbookScannerLinux.spec` (one-folder `dist/TextbookScanner/`),
collects PySide6/Qt WebEngine through PyInstaller's Qt hooks, stages docs,
license notices (`licenses/LGPL-3.0.txt`, `qt-linux-notice.txt`), icon and a
`.desktop` file, then creates in `dist/release/`:

- `TextbookScanner_<version>_amd64.deb` — Debian/Ubuntu package installing to
  `/opt/textbook-scanner`, with `/usr/bin/textbook-scanner`, menu entry and icon;
  declares the Qt WebEngine runtime library dependencies.
- `TextbookScanner_<version>_amd64.AppImage` — single-file portable executable
  built with `appimagetool` (no installation needed).
- `TextbookScanner-<version>-1.x86_64.rpm` — Fedora/RHEL/openSUSE package built
  with `rpmbuild` when available (`apt-get install rpm`).
- `TextbookScanner-<version>-Linux-x86_64.tar.gz` — portable one-folder archive
  (optional per-user `scripts/install_linux.sh`).
- `SHA256SUMS-linux-x86_64.txt` — checksums of all four assets.

The GitHub release publishes `TextbookScanner_<version>_amd64.deb`; the other
formats are available from local builds with `scripts/build_linux.sh`.
The workflow runs on `ubuntu-22.04` (glibc 2.35 baseline, compatible with the
x86_64 glibc 2.34+ requirement).

Install a package:

```bash
sudo apt install ./TextbookScanner_<version>_amd64.deb     # Debian/Ubuntu
sudo dnf install ./TextbookScanner-<version>-1.x86_64.rpm  # Fedora/RHEL
chmod +x TextbookScanner_<version>_amd64.AppImage && ./TextbookScanner_<version>_amd64.AppImage
```

Installed packages and AppImage runs are read-only, so books and settings are
stored in `$XDG_DATA_HOME/textbook-scanner` (default
`~/.local/share/textbook-scanner`).

Extract and run `./textbook-scanner` directly (portable), or install per-user:

```bash
bash scripts/install_linux.sh --source /path/to/extracted/TextbookScanner
# or from the repo after build_linux.sh:
bash scripts/install_linux.sh
```

`install_linux.sh` copies the app to `~/.local/opt/TextbookScanner`, symlinks
`~/.local/bin/textbook-scanner`, and writes
`~/.local/share/applications/textbook-scanner.desktop` with absolute `Exec=` and
`Icon=` paths. `--uninstall` removes the executable, symlink, icon and menu
entry while leaving `data/` and `projects/` intact. `--prefix DIR` changes the
install prefix.

Qt/PySide6 are LGPL-3.0; see `THIRD_PARTY_LICENSES.md` and
`packaging/qt-linux-notice.txt`. The Qt shared libraries stay as replaceable
files in `_internal` (one-folder distribution).

## Verification

Local checks (any OS):

```bash
uv run --locked ruff check src tests desktop.py
node --check src/textbook_scanner/static/app.js
uv run --locked python -m unittest discover -s tests -q
# with corpus/regression flags as documented in docs/HANDOFF.md
```

CI (`.github/workflows/regression.yml`):

- `windows-latest`: existing lint, `pip-audit`, model download, full test suite.
- `unix` matrix:
  - `ubuntu-latest`: lint, optional Tesseract install, model download, full
    test suite.
  - `macos-15` (Apple Silicon): lint, Tesseract via Homebrew, model download,
    full test suite, and a real check that `CoreMLExecutionProvider` is listed
    and selected by `gpu.onnx_providers()`.

Windows packaging uses the one-folder PyInstaller payload (`TextbookScanner.spec`,
`scripts/build_installer.py`) so installed launches do not unpack the bundled
models and runtime to %TEMP% every time; the shared `scripts/bundle_inputs.py`
only collects Windows-specific webview/pythonnet modules on Windows and bundles
the platform icon (`.ico`, `.icns`, `.png`).

## Known limits

- macOS requires macOS 15 or newer on Apple Silicon (arm64); Intel Macs are not
  supported (1.5.1 was the last Intel-compatible release).
- Linux packaged builds target x86_64; on Linux arm64 the PySide6 WebEngine
  wheel requires glibc 2.39+ (Ubuntu 24.04+), otherwise the browser fallback is
  used. PyInstaller Linux wheels are x86_64.
- macOS/Linux distribution builds are not code-signed with paid certificates
  (Windows installer is also unsigned apart from the Microsoft WebView2
  bootstrapper).
- CoreML speedups are model- and chip-dependent; unsupported ops stay on CPU.
  Benchmark on target hardware; the OCR quality gates and page review behavior
  are unchanged across platforms.
- The macOS arm64 DMG and Linux `.deb`/`.AppImage`/`.rpm` packages are
  built and published by GitHub Actions on macOS and Ubuntu runners; the app was
  not manually launched on macOS/Linux in the Windows development session.
