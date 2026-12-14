#!/usr/bin/env bash
# Build a portable Linux one-folder tarball with PyInstaller.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PATH="$HOME/.local/bin:$PATH"

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "The Linux build must run on Linux." >&2
  exit 1
fi
ARCH="$(uname -m)"

if [[ "$ARCH" != "x86_64" ]]; then
  echo "Linux packaged builds currently target x86_64 (PySide6-WebEngine has no $ARCH Linux wheel)." >&2
  exit 1
fi

uv sync --locked --extra linux-native
uv run --locked --extra linux-native python scripts/models.py --download

VERSION="$(uv run --locked --extra linux-native python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"

uv run --locked --extra linux-native pyinstaller --noconfirm --clean TextbookScannerLinux.spec

BUILT="dist/TextbookScanner"
if [[ ! -x "$BUILT/textbook-scanner" ]]; then
  echo "Build failed: $BUILT/textbook-scanner was not created." >&2
  exit 1
fi

STAGE_PARENT="dist/linux-stage"
STAGE="$STAGE_PARENT/TextbookScanner"
rm -rf "$STAGE_PARENT"
mkdir -p "$STAGE" dist/release
cp -a "$BUILT/." "$STAGE/"
cp assets/TextbookScanner.png "$STAGE/textbook-scanner.png"
for doc in LICENSE NOTICE COMMERCIAL.md CLA.md THIRD_PARTY_LICENSES.md; do
  if [[ -f "$doc" ]]; then
    cp "$doc" "$STAGE/"
  fi
done
mkdir -p "$STAGE/licenses"
cp packaging/licenses/LGPL-3.0.txt "$STAGE/licenses/"
cp packaging/qt-linux-notice.txt "$STAGE/"

cat > "$STAGE/textbook-scanner.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Textbook Scanner
Comment=Turn camera photos of textbook pages into searchable PDFs
Exec=textbook-scanner
Icon=textbook-scanner
Terminal=false
Categories=Office;Graphics;Scanning;
EOF

cat > "$STAGE/README-Linux.txt" <<'EOF'
Textbook Scanner for Linux
==========================

Run from this folder:
  ./textbook-scanner

The app opens in a native Qt WebEngine window (bundled, no browser needed). If Qt
cannot initialize (e.g. missing system graphics libraries), it falls back to your
default browser. Books and settings are stored in data/ and projects/ next to the
executable when that folder is writable (portable mode), otherwise in
$XDG_DATA_HOME/textbook-scanner (default ~/.local/share/textbook-scanner).

Optional Classic OCR needs Tesseract installed by your distribution, e.g.:
  Debian/Ubuntu: sudo apt-get install -y tesseract-ocr tesseract-ocr-deu
  Fedora:        sudo dnf install -y tesseract tesseract-langpack-deu
  Arch:          sudo pacman -S --needed tesseract tesseract-data-deu

Optional system-wide user install (menu entry + ~/.local/bin/textbook-scanner):
  Extract the tarball, then run scripts/install_linux.sh from a source checkout
  with --source pointing to this textbook-scanner folder.
EOF

TARBALL="dist/release/TextbookScanner-${VERSION}-Linux-${ARCH}.tar.gz"
rm -f "$TARBALL"
tar -C "$STAGE_PARENT" -czf "$TARBALL" TextbookScanner
(
  cd dist/release
  sha256sum "$(basename "$TARBALL")" > "SHA256SUMS-linux-${ARCH}.txt"
)

echo ""
echo "Built: $TARBALL"
echo "Checksums: dist/release/SHA256SUMS-linux-${ARCH}.txt"
