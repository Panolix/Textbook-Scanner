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
MOUNT_ROOT="$WORK/mount"
MOUNT_DIR=""
cleanup() {
  if [[ -n "$MOUNT_DIR" && -d "$MOUNT_DIR" ]]; then
    hdiutil detach "$MOUNT_DIR" >/dev/null 2>&1 || true
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT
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
  SetFile -c icnC "$WORK/dmg/.VolumeIcon.icns" || true
  SetFile -a C "$WORK/dmg" || true
fi

VOLNAME="Textbook Scanner"
APP_NAME="Textbook Scanner.app"
RW_DMG="$WORK/rw.dmg"
hdiutil create -volname "$VOLNAME" -srcfolder "$WORK/dmg" -ov -format UDRW "$RW_DMG" >/dev/null

MOUNT_DIR="$MOUNT_ROOT/$VOLNAME"
mkdir -p "$MOUNT_DIR"
hdiutil attach "$RW_DMG" -readwrite -noverify -noautoopen -mountpoint "$MOUNT_DIR" >/dev/null
layout_ok=0
for attempt in 1 2 3; do
  if osascript <<EOF
tell application "Finder"
  tell disk "$VOLNAME"
    open
    set current view of container window to icon view
    set toolbar visible of container window to false
    set statusbar visible of container window to false
    set the bounds of container window to {10, 274, 670, 674}
    set theViewOptions to the icon view options of container window
    set arrangement of theViewOptions to not arranged
    set icon size of theViewOptions to 128
    set text size of theViewOptions to 16
    set background color of theViewOptions to {65535, 65535, 65535}
    set label position of theViewOptions to bottom
    set position of item "$APP_NAME" of container window to {180, 170}
    set position of item "Applications" of container window to {480, 170}
    update without registering applications
    delay 1
    close container window
  end tell
end tell
EOF
  then
    layout_ok=1
    break
  fi
  sleep 1
done
sync
if [[ "$layout_ok" -ne 1 ]]; then
  echo "Failed to apply Finder layout to the VM disk image" >&2
  exit 1
fi
hdiutil detach "$MOUNT_DIR" >/dev/null
MOUNT_DIR=""

mkdir -p dist/release
DMG="dist/release/TextbookScanner_${VERSION}_arm64.dmg"
rm -f "$DMG"
hdiutil convert "$RW_DMG" -format UDZO -imagekey zlib-level=9 -ov -o "$DMG" >/dev/null
(
  cd dist/release
  shasum -a 256 "$(basename "$DMG")" > "SHA256SUMS-macos-arm64.txt"
)
echo ""
echo "Built Apple Silicon DMG: $DMG"
echo "Checksums: dist/release/SHA256SUMS-macos-arm64.txt"
