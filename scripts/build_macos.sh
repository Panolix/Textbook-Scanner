#!/usr/bin/env bash
# Build "Textbook Scanner.app" and a distributable ZIP on macOS (Apple Silicon).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PATH="$HOME/.local/bin:$PATH"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "The macOS .app bundle must be built on macOS." >&2
  exit 1
fi
ARCH="$(uname -m)"
if [[ "$ARCH" != "arm64" ]]; then
  echo "macOS builds require Apple Silicon (arm64); Intel Macs are no longer supported (current: $ARCH)." >&2
  exit 1
fi

uv sync --locked
uv run --locked python scripts/models.py --download

VERSION="$(uv run --locked python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"

uv run --locked pyinstaller --noconfirm --clean TextbookScannerMac.spec

APP="dist/Textbook Scanner.app"
if [[ ! -d "$APP" ]]; then
  echo "Build failed: $APP was not created." >&2
  exit 1
fi

if command -v lipo >/dev/null 2>&1; then
  ARCHS="$(lipo -archs "$APP/Contents/MacOS/Textbook Scanner" 2>/dev/null || true)"
  if [[ "$ARCHS" != "arm64" ]]; then
    echo "Expected an arm64-only app executable, got: ${ARCHS:-unknown}" >&2
    exit 1
  fi
fi

# Ad-hoc sign (no developer certificate is required) and fail the build if
# the resulting bundle signature is not valid.
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

mkdir -p dist/release
ZIP="dist/release/TextbookScanner-${VERSION}-macOS-arm64.zip"
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
(
  cd dist/release
  shasum -a 256 "$(basename "$ZIP")" > "SHA256SUMS-macos-arm64.txt"
)

echo ""
echo "Built: $ZIP"
echo "Checksums: dist/release/SHA256SUMS-macos-arm64.txt"
echo "Note: unsigned/ad-hoc builds require right-click > Open (or removing the quarantine attribute) on first launch."
