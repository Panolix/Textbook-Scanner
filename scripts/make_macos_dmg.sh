#!/usr/bin/env bash
# Package the Apple Silicon (arm64) Textbook Scanner.app payload into a DMG.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "The macOS DMG must be assembled on macOS (uses ditto/hdiutil)." >&2
  exit 1
fi
if [[ "$(uname -m)" != "arm64" ]]; then
  echo "The macOS DMG targets Apple Silicon (arm64); build it on an arm64 Mac." >&2
  exit 1
fi

VERSION="${1:-$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')}"
ARM_ZIP="${2:-dist/release/TextbookScanner-${VERSION}-macOS-arm64.zip}"

if [[ ! -f "$ARM_ZIP" ]]; then
  echo "Missing macOS payload archive: $ARM_ZIP" >&2
  exit 1
fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/tbs-macos-dmg.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/unpack" "$WORK/dmg"

ditto -x -k "$ARM_ZIP" "$WORK/unpack"
APP="$WORK/unpack/Textbook Scanner.app"
if [[ ! -d "$APP" ]]; then
  echo "Archive did not contain Textbook Scanner.app: $ARM_ZIP" >&2
  exit 1
fi
APP_BIN="$APP/Contents/MacOS/Textbook Scanner"
if [[ ! -x "$APP_BIN" ]]; then
  echo "Packaged app executable is missing: $APP_BIN" >&2
  exit 1
fi
APP_ARCHS="$(lipo -archs "$APP_BIN" 2>/dev/null || echo unknown)"
echo "payload architecture: $APP_ARCHS"
if [[ "$APP_ARCHS" != "arm64" ]]; then
  echo "Expected an arm64-only app executable, got: $APP_ARCHS" >&2
  exit 1
fi

ditto "$APP" "$WORK/dmg/Textbook Scanner.app"
ln -s /Applications "$WORK/dmg/Applications"
cp assets/TextbookScanner.icns "$WORK/dmg/.VolumeIcon.icns"
if command -v SetFile >/dev/null 2>&1; then
  SetFile -a C "$WORK/dmg" || true
fi

mkdir -p dist/release
DMG="dist/release/TextbookScanner_${VERSION}_arm64.dmg"
rm -f "$DMG"
hdiutil create -volname "Textbook Scanner" -srcfolder "$WORK/dmg" -ov -format UDZO "$DMG" >/dev/null
(
  cd dist/release
  shasum -a 256 "$(basename "$DMG")" > "SHA256SUMS-macos-arm64.txt"
)
echo ""
echo "Built Apple Silicon DMG: $DMG"
echo "Checksums: dist/release/SHA256SUMS-macos-arm64.txt"
