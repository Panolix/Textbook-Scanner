#!/usr/bin/env bash
# Combine the arm64 and x86_64 macOS app payloads into one universal DMG.
# The outer .app selects the native payload for the running Mac architecture.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "The universal DMG must be assembled on macOS (uses ditto/hdiutil/codesign)." >&2
  exit 1
fi

VERSION="${1:-$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')}"
ARM_ZIP="${2:-dist/release/TextbookScanner-${VERSION}-macOS-arm64.zip}"
INTEL_ZIP="${3:-dist/release/TextbookScanner-${VERSION}-macOS-x86_64.zip}"

for archive in "$ARM_ZIP" "$INTEL_ZIP"; do
  if [[ ! -f "$archive" ]]; then
    echo "Missing macOS payload archive: $archive" >&2
    exit 1
  fi
done

WORK="$(mktemp -d "${TMPDIR:-/tmp}/tbs-universal.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/arm" "$WORK/intel" "$WORK/stage"

ditto -x -k "$ARM_ZIP" "$WORK/arm"
ditto -x -k "$INTEL_ZIP" "$WORK/intel"
ARM_APP="$WORK/arm/Textbook Scanner.app"
INTEL_APP="$WORK/intel/Textbook Scanner.app"
for app in "$ARM_APP" "$INTEL_APP"; do
  if [[ ! -d "$app" ]]; then
    echo "Archive did not contain Textbook Scanner.app: $app" >&2
    exit 1
  fi
done
ARM_BIN="$ARM_APP/Contents/MacOS/Textbook Scanner"
INTEL_BIN="$INTEL_APP/Contents/MacOS/Textbook Scanner"
if [[ ! -x "$ARM_BIN" || ! -x "$INTEL_BIN" ]]; then
  echo "Packaged app executables are missing." >&2
  exit 1
fi

echo "arm64 payload: $(lipo -archs "$ARM_BIN" 2>/dev/null || echo unknown)"
echo "intel payload: $(lipo -archs "$INTEL_BIN" 2>/dev/null || echo unknown)"

OUTER="$WORK/stage/Textbook Scanner.app"
mkdir -p "$OUTER/Contents/MacOS" \
  "$OUTER/Contents/Resources/arm64" \
  "$OUTER/Contents/Resources/x86_64"
ditto "$ARM_APP" "$OUTER/Contents/Resources/arm64/Textbook Scanner.app"
ditto "$INTEL_APP" "$OUTER/Contents/Resources/x86_64/Textbook Scanner.app"
cp assets/TextbookScanner.icns "$OUTER/Contents/Resources/TextbookScanner.icns"

cat > "$OUTER/Contents/MacOS/Textbook Scanner" <<'EOF'
#!/bin/bash
# Universal launcher: run the native arm64 or x86_64 payload inside this bundle.
CONTENTS="$(cd "$(dirname "$0")/.." && pwd)"
if [[ "$(uname -m)" == "arm64" ]]; then
  TARGET="$CONTENTS/Resources/arm64/Textbook Scanner.app/Contents/MacOS/Textbook Scanner"
else
  TARGET="$CONTENTS/Resources/x86_64/Textbook Scanner.app/Contents/MacOS/Textbook Scanner"
fi
exec "$TARGET" "$@"
EOF
chmod +x "$OUTER/Contents/MacOS/Textbook Scanner"

python3 - "$OUTER/Contents/Info.plist" "$VERSION" <<'PY'
import plistlib
import sys

path, version = sys.argv[1], sys.argv[2]
info = {
    "CFBundleDevelopmentRegion": "en",
    "CFBundleDisplayName": "Textbook Scanner",
    "CFBundleExecutable": "Textbook Scanner",
    "CFBundleIconFile": "TextbookScanner.icns",
    "CFBundleIdentifier": "com.panolix.textbookscanner",
    "CFBundleInfoDictionaryVersion": "6.0",
    "CFBundleName": "Textbook Scanner",
    "CFBundlePackageType": "APPL",
    "CFBundleShortVersionString": version,
    "CFBundleVersion": version,
    "LSApplicationCategoryType": "public.app-category.productivity",
    "LSMinimumSystemVersion": "15.0",
    "NSHighResolutionCapable": True,
    "NSHumanReadableCopyright": "© 2025-2026 Panagiotis Smponias",
    "NSPrincipalClass": "NSApplication",
}
with open(path, "wb") as fh:
    plistlib.dump(info, fh)
PY
printf 'APPL????' > "$OUTER/Contents/PkgInfo"
codesign --force --sign - "$OUTER" >/dev/null 2>&1 || true

DMG_STAGE="$WORK/dmg"
mkdir -p "$DMG_STAGE"
ditto "$OUTER" "$DMG_STAGE/Textbook Scanner.app"
ln -s /Applications "$DMG_STAGE/Applications"
cp assets/TextbookScanner.icns "$DMG_STAGE/.VolumeIcon.icns"
if command -v SetFile >/dev/null 2>&1; then
  SetFile -a C "$DMG_STAGE" || true
fi

mkdir -p dist/release
DMG="dist/release/TextbookScanner_${VERSION}_universal.dmg"
rm -f "$DMG"
hdiutil create -volname "Textbook Scanner" -srcfolder "$DMG_STAGE" -ov -format UDZO "$DMG" >/dev/null
(
  cd dist/release
  shasum -a 256 "$(basename "$DMG")" > "SHA256SUMS-macos-universal.txt"
)
echo ""
echo "Built universal DMG: $DMG"
echo "Checksums: dist/release/SHA256SUMS-macos-universal.txt"
