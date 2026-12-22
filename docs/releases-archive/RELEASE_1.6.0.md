# Release 1.6.0 - Apple Silicon macOS only

Textbook Scanner 1.6.0 drops Intel Mac (x86_64) support and focuses macOS on
Apple Silicon (arm64).

## Changes

- **macOS is Apple Silicon only:** requires macOS 15+ on an Apple Silicon Mac
  (M1 or newer). Textbook Scanner 1.5.1 remains the last Intel-compatible
  release; existing 1.5.1 assets stay available.
- **Single arm64 macOS app:** removed the Intel build script and pinned
  `packaging/macos-intel/requirements.txt`, the `macos-15-intel` CI job, and the
  universal wrapper launcher. The macOS build now produces a single arm64 app
  bundle packaged as `TextbookScanner_1.6.0_arm64.dmg` with
  `SHA256SUMS-macos-arm64.txt`; `build_macos.sh` / `setup_macos.sh` fail clearly
  on non-arm64 hosts and the PyInstaller spec targets `arm64`.
- **Bundled fuji-tether 0.3.7:** adds macOS architecture/Apple Silicon capability
  reporting and a `doctor` warning on Intel macOS, and removes the obsolete
  macOS Intel wheel path from the wheel sync script.
- **CoreML:** selected on macOS when the official ONNX Runtime wheel exposes
  `CoreMLExecutionProvider` (Apple Silicon); provider order/fallbacks and
  detection/OCR quality settings are unchanged.
- **Windows (x64) and Linux (x86_64)** packages, installers, checksums and
  workflows are unchanged.

## Verification

- Windows unit/regression tests, `ruff`, lockfile and build-script checks pass.
- macOS arm64 build/DMG workflow and scripts are covered by CI on `macos-15`;
  the Intel payload job and artifacts are removed.
