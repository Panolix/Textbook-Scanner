# Release 1.3.0 — Native macOS & Linux apps, Apple Silicon CoreML, page-boundary & warp fixes

Released 2026-12-14. Cross-platform and image-geometry release on `1.2.0`: the
same local-first scanner now runs as a native desktop app on Windows, macOS
(Apple Silicon) and Linux, with CoreML acceleration on Apple Silicon, shared
platform-aware packaging/CI, and substantially more reliable spread cropping,
spine detection and warp rectification found during real-book testing.

## Highlights

- **Spread boundary, spine and warp fixes (`pipeline/page_boundary.py`, `routes/projects.py`).**
  - **Outer page silhouette scan:** outer edges are now found by scanning inward
    from each frame border against the local background colour on that row or
    column, requiring a sustained non-background transition followed by bright
    paper. Warm/cream/peach page margins and sidebars that match desk wood
    chroma are preserved instead of being nibbled into the page, and dark
    clamps/cradles/cover bars are ignored rather than mistaken for the paper
    edge.
  - **Robust candidate fitting:** raw-edge RANSAC picks one consistent curve
    instead of blending book-cover and paper edges; quadratic curves are only
    kept within a modest curvature budget (linear otherwise), and `_eval_curve`
    linearly extrapolates past the observed edge rows/columns. This removes
    the wild corner extrapolation, pincushion/fisheye Coons warps and
    keystone ("Star Wars"-style) page shapes seen on some photos.
  - **Two-stage binding-crease detection:** a line-integral dark-valley search
    evaluates candidate gutters across the full page height with header/footer
    support. It prefers the best crease near the silhouette midpoint when it
    has at least 45% of the global optimum's evidence, so the dark left edge of
    a spiral note block or coloured content panel lying on one page is no
    longer mistaken for the middle of the double page. Genuinely off-centre
    bindings (e.g. thick page stacks near the end of a book) remain supported
    when the near-centre evidence is weak. The search is bounded to a sane
    slope range and requires either a solid lower-percentile valley or enough
    header/footer evidence.
  - **Safety fallback:** scanned geometry that fails shape sanity checks (page
    height/edge ratios, inconsistent top/bottom edge slopes) falls back to the
    previous mask-based curved-boundary detection, preserving dark-cradle/clamp
    book-shot workflows such as the camera fixture regression.
  - **Validated on a real textbook project:** all 129 spread photos detected;
    pages that were cut off at the spine, included strips of the facing page or
    picked up desk/cover strips are clean; spiral-bound summary pages recover
    their full left margin; page shapes are balanced instead of trapezoidal; a
    12-page end-to-end reprocess of the problem spreads produced clean
    full-page output with OCR/dewarp flags intact. The dark-cradle camera
    fixture regression still passes with its measured aspect (~1.399).

- **Better new-book defaults (`routes/projects.py`).** New books now start with
  **Split double-page spreads** enabled (still toggleable in Setup), together
  with the existing sensible defaults: page shape **Match the book (auto)**,
  300 DPI, Auto OCR engine, auto-rotate, curved-edge auto-crop, smart curl
  correction, lighting leveling at 75%, and the guarded automatic neural
  fallback. **Deep neural unwarp remains off by default** (opt-in for heavily
  warped sheets), as do auto white balance and glare reduction, which stay
  optional because lighting leveling already neutralizes most cast.

- **Native app window on every OS (`desktop.py`, `assets/`, `TextbookScannerMac.spec`, `TextbookScannerLinux.spec`).**
  - Windows keeps the existing WebView2 window and single-file installer.
  - macOS opens a native **WKWebView** window via PyObjC, with an open-book
    `.icns` icon and a real `.app` bundle (`Textbook Scanner.app`, assembled by
    `TextbookScannerMac.spec` on macOS 15+ Apple Silicon, `LSMinimumSystemVersion
    15.0`). The bundle icon is generated from the existing `.ico`.
  - Linux opens a native **Qt WebEngine** window via PySide6 (`linux-native`
    optional extra: `pywebview[pyside6]`, pinned PySide6 6.12.1 + QtPy 2.4.3 in
    `uv.lock`). The Linux packaged build bundles Qt WebEngine so no browser is
    needed; a `.desktop` entry, icon and one-folder tarball are produced.
  - Window polish: dark background before the UI loads (no white flash),
    platform-specific icon selection (`.ico` / `.icns` / `.png`), and native
    error/close-confirmation dialogs on Windows (MessageBox), macOS (osascript)
    and Linux (zenity/kdialog, with Qt message-box fallback).
  - The browser is now only a fallback: on macOS/Linux when no native webview
    backend can start (or with `TEXTBOOK_SCANNER_BROWSER=1` / `./start.sh
    --browser`). Frozen Linux builds set `PYWEBVIEW_GUI=qt` and
    `QTWEBENGINE_DISABLE_SANDBOX=1` for the local-only UI, since PyInstaller
    bundles do not include the system SUID sandbox helper.

- **Apple Silicon CoreML acceleration (`gpu.py`, `ocr_layout.py`, `pipeline/orientation.py`, `pipeline/smart_dewarp.py`, `pipeline/dewarp.py`, `pipeline/doclayout.py`).**
  - ONNX Runtime provider priority is now **CUDA → DirectML → CoreML → CPU**.
    On macOS the official `onnxruntime` wheel exposes
    `CoreMLExecutionProvider`, which is selected automatically on Apple Silicon.
  - CoreML provider options: `ModelFormat=MLProgram`, `MLComputeUnits=ALL`
    (CPU + GPU + Neural Engine; override with
    `TEXTBOOK_SCANNER_COREML_COMPUTE_UNITS=ALL|CPUAndGPU|CPUAndNeuralEngine|CPUOnly`),
    flexible input shapes (`RequireStaticInputShapes=0`), subgraph extension
    disabled, `SpecializationStrategy=FastPrediction`, float32 accumulation
    (`AllowLowPrecisionAccumulationOnGPU=0`) and a persistent compiled-model
    cache at `<data dir>/ml-cache/coreml` (override:
    `TEXTBOOK_SCANNER_COREML_CACHE_DIR`).
  - Covers UVDoc dewarp, PP-DocLayoutV4 layout detection, and RapidOCR used by
    OCRmyPDF, orientation consensus and smart-dewarp readability guards. All
    dispatches still go through the shared execution lock.
  - If a CoreML session fails at initialization, inference automatically falls
    back to CPU for the rest of the process and System health reports the
    provider failure; existing per-call guards (layout fallback, UVDoc/readability
    as unavailable evidence) remain in place. `TEXTBOOK_SCANNER_FORCE_CPU=1`
    remains the global CPU override.

- **Cross-platform settings, tools and tests (`settings.py`, `pipeline/ocr.py`, `tests/test_cross_platform.py`).**
  - Frozen builds store data next to the executable when writable (Windows and
    Linux portable builds) and otherwise use the platform user-data directory:
    `%LOCALAPPDATA%\Textbook Scanner` (Windows), `~/Library/Application
    Support/Textbook Scanner` (macOS, always outside the signed app bundle) or
    `$XDG_DATA_HOME/textbook-scanner` (Linux, default
    `~/.local/share/textbook-scanner`). `TEXTBOOK_SCANNER_HOME` still overrides.
  - Tesseract discovery checks Homebrew/MacPorts/Linux paths in addition to
    `PATH`; `_ensure_tessdata()` copies `pdf.ttf`, configs, tessconfigs and
    language files from discovered system tessdata folders without overwriting
    pinned app data. German tessdata detection covers the same locations.
  - `scripts/bundle_inputs.py` is platform-aware: Windows still collects
    pythonnet/clr; macOS adds `webview.platforms.cocoa`; Linux adds
    `webview.platforms.gtk`/`qt` and, when `linux-native` is installed, bundles
    PySide6 Qt WebEngine through PyInstaller's Qt hooks. All three icon formats
    and Linux LGPL/Qt notices are bundled where applicable.
  - `pyproject.toml` description is cross-platform; the optional
    `linux-native` extra is gated to Linux (`sys_platform == 'linux'`).
    Third-party notices now list PyObjC, QtPy and PySide6/Qt (LGPL-3.0) with
    `packaging/qt-linux-notice.txt` and `packaging/licenses/LGPL-3.0.txt`.

- **Setup, packaging, install and CI (`start.sh`, `scripts/*.sh`, `docs/PLATFORMS.md`, `.github/workflows/regression.yml`).**
  - `scripts/setup_macos.sh` / `scripts/setup_linux.sh` install the locked
    environment (Linux with the `linux-native` PySide6 extra, falling back to
    the base environment on unsupported glibc), copy system tessdata extras,
    download/verify pinned models and check imports.
  - `start.sh` launches `desktop.py` from source (with Linux extra detection and
    `--browser` support).
  - `scripts/build_macos.sh` produces the arm64 payload ZIP;
    `scripts/build_macos_intel.sh` builds the Intel x86_64 payload with Python
    3.13 and the pinned Intel-compatible requirements
    (`packaging/macos-intel/requirements.txt`: ONNX Runtime 1.23.2 CPU, pikepdf
    10.13.0.post1, cryptography 48.0.1); `scripts/make_macos_universal_dmg.sh`
    merges both into `dist/release/TextbookScanner_<version>_universal.dmg` +
    `SHA256SUMS-macos-universal.txt`.
  - `scripts/build_linux.sh` produces `.deb` (`dpkg-deb`), `.AppImage`
    (`appimagetool`), `.rpm` (`rpmbuild`) and the portable tarball under
    `dist/release/` + `SHA256SUMS-linux-x86_64.txt`; `scripts/install_linux.sh`
    provides an optional per-user `~/.local` menu entry/symlink and
    `--uninstall` that keeps `data/` and `projects/`.
  - `docs/PLATFORMS.md` documents the support matrix, data locations, macOS
    setup/CoreML details, Linux system libraries, packaging/install steps and
    known limits. README updated accordingly.
  - CI keeps the Windows job and adds a `unix` matrix: `ubuntu-latest` (with
    Tesseract) and `macos-15` Apple Silicon (with Tesseract and a real assertion
    that `CoreMLExecutionProvider` is available and selected by
    `gpu.onnx_providers()`).

- **Tests:** added `tests/test_cross_platform.py` (20 tests) covering CoreML
  selection/options/RapidOCR params/session fallback/summary, Intel macOS
  CPU-only selection, compute-unit validation, platform data directories,
  tessdata discovery/copy, platform icons, browser fallback, close
  confirmation, Linux extra/frozen sandbox settings, specs/scripts and workflow
  checks. Added
  `tests/test_boundary_fixes.py` (5 tests) covering spiral-note-block spine
  false positives, warm page margins with dark content, dark cradle/clamp bars,
  bimodal raw-edge fitting and linear curve extrapolation, plus a new-book
  defaults regression in `test_reliability.py`. Frozen-settings and
  directory-picker tests are now platform-neutral. **201 tests** pass.

## Verification

- `uv lock --check`, `uv sync --locked`,
  `uv run --locked --extra linux-native` (no-op on Windows), `node --check
  src/textbook_scanner/static/app.js`, `uv run --locked ruff check src tests
  desktop.py`: **All checks passed**.
- `uv run --locked python -m unittest discover -s tests` with
  `TEXTBOOK_SCANNER_REGRESSION=1` and `TEXTBOOK_SCANNER_CORPUS=1` on Windows:
  **201 tests ran and passed**, including the opt-in dark-cradle camera
  fixture regression and the new boundary/default tests.
- Geometry audit on a 131-photo real textbook project: 129/129 spread photos
  detected (the two single cover/back-cover pages use the single-page path);
  no trapezoid width anomalies; a 12-page end-to-end reprocess of the reported
  problem spreads completed with clean crops and balanced page sizes.
- Windows desktop smokes with isolated `TEXTBOOK_SCANNER_HOME`: native WebView2
  window start/autoclose and forced browser-mode start/autoclose both exited 0
  with expected `desktop.log` entries.
- `scripts/bundle_inputs.py` executed directly with a temporary PyInstaller
  workpath on Windows: 798 datas, 13 binaries, 529 hidden imports, all three
  icons and Windows hidden imports present.
- `bash -n` passes for `start.sh` and all new shell scripts; all three
  PyInstaller specs parse; workflow YAML parses with `windows` and `unix` jobs.
- Release 1.3.0 assets are built and published by GitHub Actions:
  - Windows installer/portable ZIP by `.github/workflows/release.yml` on tag
    push (source tests, payload build, manifest refresh, Inno Setup packaging
    and isolated installer smoke), published with `SHA256SUMS.txt`.
  - Universal macOS DMG (Intel + Apple Silicon) and Linux x86_64 `.deb`,
    `.AppImage`, `.rpm` and tarball by `.github/workflows/release-unix.yml`
    (run `49330844380` on `v1.3.0`; jobs: `macos-15-intel` 5m48s Intel payload
    and dependency smoke, `macos-15` 1m47s arm64 payload, `macos-15` 3m13s
    universal DMG merge/publish, `ubuntu-22.04` 15m59s Linux package build and
    publish), with `SHA256SUMS-macos-universal.txt` and
    `SHA256SUMS-linux-x86_64.txt`.
  All seven downloads plus the three checksum files are attached to
  <https://github.com/Panolix/Textbook-Scanner/releases/tag/v1.3.0>.

## Notes and limits

- macOS requires **macOS 15+** on Apple Silicon or Intel. The universal DMG
  contains both payloads: Apple Silicon arm64 uses the locked Python 3.14
  environment with ONNX Runtime 1.32 and CoreML; Intel x86_64 uses Python 3.13
  with ONNX Runtime 1.23.2 (CPU), pikepdf 10.13.0.post1 and cryptography 48.0.1
  because newer releases of those packages no longer publish Intel macOS wheels.
- Linux packaged builds target **x86_64** (glibc 2.34+ for the PySide6 Qt extra;
  PySide6 aarch64 wheels require glibc 2.39+, e.g. Ubuntu 24.04 arm64). Older or
  non-x86_64 Linux systems can still run the base environment with the browser
  fallback.
- CoreML acceleration is unit-tested with mocks and CI checks real provider
  registration on `macos-15`, but has not yet been benchmarked on physical Apple
  Silicon in this development session; compare with `TEXTBOOK_SCANNER_FORCE_CPU=1`
  on the target Mac if performance is unexpected. Real UVDoc/layout/RapidOCR
  accuracy gates are unchanged.
- macOS and Linux distributables are built on their target OS by
  `.github/workflows/release-unix.yml` (`macos-15` Apple Silicon,
  `macos-15-intel` Intel and `ubuntu-22.04` x86_64) and uploaded to the same
  GitHub release. macOS bundles are ad-hoc signed (not notarized), and Linux
  builds are unsigned; the macOS/Linux binaries are build/CI-verified rather
  than manually launched in this Windows development session.
- No changes to OCR/PDF quality gates, project data formats, backups or the
  Windows installer behavior. Existing projects keep their saved options; the
  new defaults apply to newly created books.
