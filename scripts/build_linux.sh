#!/usr/bin/env bash
# Build Linux x86_64 packages: portable tarball, .deb, .AppImage and .rpm.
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
cp -R packaging/licenses/. "$STAGE/licenses/"
cp packaging/qt-linux-notice.txt "$STAGE/"
cp packaging/THIRD-PARTY-NOTICES.txt "$STAGE/"

write_desktop_file() {
  local executable="$1"
  local destination="$2"
  cat > "$destination" <<EOF
[Desktop Entry]
Type=Application
Name=Textbook Scanner
Comment=Turn camera photos of textbook pages into searchable PDFs
Exec=${executable}
Icon=textbook-scanner
Terminal=false
Categories=Office;Graphics;Scanning;
StartupNotify=true
StartupWMClass=textbook-scanner
EOF
}

write_desktop_file "textbook-scanner" "$STAGE/textbook-scanner.desktop"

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

WORK="$(mktemp -d "${TMPDIR:-/tmp}/tbs-linux-pkg.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# ---- Debian/Ubuntu .deb --------------------------------------------------
DEB_ROOT="$WORK/deb"
DEB="$ROOT/dist/release/TextbookScanner-${VERSION}-linux-amd64.deb"
mkdir -p "$DEB_ROOT/DEBIAN" \
  "$DEB_ROOT/opt/textbook-scanner" \
  "$DEB_ROOT/usr/bin" \
  "$DEB_ROOT/usr/share/applications" \
  "$DEB_ROOT/usr/share/icons/hicolor/256x256/apps" \
  "$DEB_ROOT/usr/share/doc/textbook-scanner"
cp -a "$STAGE/." "$DEB_ROOT/opt/textbook-scanner/"
rm -f "$DEB_ROOT/opt/textbook-scanner/textbook-scanner.desktop"
ln -s /opt/textbook-scanner/textbook-scanner "$DEB_ROOT/usr/bin/textbook-scanner"
cp assets/TextbookScanner.png "$DEB_ROOT/usr/share/icons/hicolor/256x256/apps/textbook-scanner.png"
write_desktop_file "/opt/textbook-scanner/textbook-scanner" \
  "$DEB_ROOT/usr/share/applications/textbook-scanner.desktop"
for doc in LICENSE NOTICE COMMERCIAL.md CLA.md THIRD_PARTY_LICENSES.md; do
  [[ -f "$doc" ]] && cp "$doc" "$DEB_ROOT/usr/share/doc/textbook-scanner/"
done
cp packaging/qt-linux-notice.txt "$DEB_ROOT/usr/share/doc/textbook-scanner/"
cp -R packaging/licenses/. "$DEB_ROOT/usr/share/doc/textbook-scanner/"
INSTALLED_SIZE="$(du -sk "$DEB_ROOT/opt" | cut -f1)"
cat > "$DEB_ROOT/DEBIAN/control" <<EOF
Package: textbook-scanner
Version: ${VERSION}
Section: graphics
Priority: optional
Architecture: amd64
Installed-Size: ${INSTALLED_SIZE}
Depends: libegl1, libgl1, libxkbcommon-x11-0, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0, libxcb-xinerama0, libnss3, libnspr4, libgbm1, libasound2 | libasound2t64, libxcomposite1, libxdamage1, libxrandr2, libxtst6, libxkbfile1
Maintainer: Panagiotis Smponias <panagiotis98@outlook.de>
Homepage: https://github.com/Panolix/Textbook-Scanner
Description: Local-first textbook scanner with offline OCR and PDF export
 Turns camera photos of textbook pages into corrected, searchable,
 bookmarked PDFs using bundled neural OCR/layout/dewarp models.
EOF
rm -f "$DEB"
dpkg-deb --build --root-owner-group "$DEB_ROOT" "$DEB" >/dev/null

# ---- AppImage -------------------------------------------------------------
APP_DIR="$WORK/AppDir"
APPIMAGE="$ROOT/dist/release/TextbookScanner_${VERSION}_amd64.AppImage"
mkdir -p "$APP_DIR/usr/bin" \
  "$APP_DIR/usr/share/applications" \
  "$APP_DIR/usr/share/icons/hicolor/256x256/apps" \
  "$APP_DIR/usr/share/doc/textbook-scanner"
cp -a "$STAGE/textbook-scanner" "$APP_DIR/usr/bin/"
cp -a "$STAGE/_internal" "$APP_DIR/usr/bin/"
cp assets/TextbookScanner.png "$APP_DIR/usr/share/icons/hicolor/256x256/apps/textbook-scanner.png"
cp assets/TextbookScanner.png "$APP_DIR/textbook-scanner.png"
ln -s textbook-scanner.png "$APP_DIR/.DirIcon"
write_desktop_file "textbook-scanner" "$APP_DIR/usr/share/applications/textbook-scanner.desktop"
# appimagetool also requires the .desktop file at the AppDir root.
cp "$APP_DIR/usr/share/applications/textbook-scanner.desktop" "$APP_DIR/textbook-scanner.desktop"
for doc in LICENSE NOTICE COMMERCIAL.md CLA.md THIRD_PARTY_LICENSES.md; do
  [[ -f "$doc" ]] && cp "$doc" "$APP_DIR/usr/share/doc/textbook-scanner/"
done
cp packaging/qt-linux-notice.txt "$APP_DIR/usr/share/doc/textbook-scanner/"
cp -R packaging/licenses/. "$APP_DIR/usr/share/doc/textbook-scanner/"
cat > "$APP_DIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export PATH="$HERE/usr/bin:$PATH"
exec "$HERE/usr/bin/textbook-scanner" "$@"
EOF
chmod +x "$APP_DIR/AppRun"
APPIMAGETOOL="${APPIMAGETOOL:-$WORK/appimagetool-x86_64.AppImage}"
APPIMAGETOOL_SHA256="${APPIMAGETOOL_SHA256:-e8c1169c4af66c3184d7ee110713d4be04befe671fa358e2c1591ee840553b03}"
if [[ ! -x "$APPIMAGETOOL" ]]; then
  curl -fsSL --retry 3 -o "$APPIMAGETOOL" \
    "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
  chmod +x "$APPIMAGETOOL"
fi
if ! printf '%s  %s\n' "$APPIMAGETOOL_SHA256" "$APPIMAGETOOL" | sha256sum -c --status -; then
  echo "appimagetool SHA-256 verification failed (expected $APPIMAGETOOL_SHA256)" >&2
  exit 1
fi
rm -f "$APPIMAGE"
if ! ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$APPIMAGETOOL" "$APP_DIR" "$APPIMAGE" >"$WORK/appimagetool.log" 2>&1; then
  cat "$WORK/appimagetool.log" >&2
  echo "AppImage build failed" >&2
  exit 1
fi

# ---- RPM ------------------------------------------------------------------
RPM_PKG=""
if command -v rpmbuild >/dev/null 2>&1; then
  RPM_TOP="$WORK/rpm"
  mkdir -p "$RPM_TOP"/{BUILD,RPMS,SOURCES,SPECS,SRPMS,root/opt/textbook-scanner,root/usr/share/applications,root/usr/share/icons/hicolor/256x256/apps,root/usr/share/doc/textbook-scanner}
  cp -a "$STAGE/." "$RPM_TOP/root/opt/textbook-scanner/"
  rm -f "$RPM_TOP/root/opt/textbook-scanner/textbook-scanner.desktop"
  cp assets/TextbookScanner.png "$RPM_TOP/root/usr/share/icons/hicolor/256x256/apps/textbook-scanner.png"
  write_desktop_file "/opt/textbook-scanner/textbook-scanner" "$RPM_TOP/root/usr/share/applications/textbook-scanner.desktop"
  for doc in LICENSE NOTICE COMMERCIAL.md CLA.md THIRD_PARTY_LICENSES.md; do
    [[ -f "$doc" ]] && cp "$doc" "$RPM_TOP/root/usr/share/doc/textbook-scanner/"
  done
  cp packaging/qt-linux-notice.txt "$RPM_TOP/root/usr/share/doc/textbook-scanner/"
  cp -R packaging/licenses/. "$RPM_TOP/root/usr/share/doc/textbook-scanner/"
  cat > "$RPM_TOP/SPECS/textbook-scanner.spec" <<EOF
%global debug_package %{nil}
%global __os_install_post %{nil}
Name: textbook-scanner
Version: ${VERSION}
Release: 1
Summary: Local-first textbook scanner with offline OCR and PDF export
License: CC-BY-NC-SA-4.0
BuildArch: x86_64
AutoReqProv: no
Requires: glibc, nss, nspr, alsa-lib, libxkbcommon-x11, libxcb, mesa-libEGL, mesa-libGL, xcb-util-cursor, xcb-util-image, xcb-util-keysyms, xcb-util-renderutil, xcb-util-wm, libXcomposite, libXdamage, libXrandr, libXtst, libxkbfile

%description
Turns camera photos of textbook pages into corrected, searchable,
bookmarked PDFs using bundled neural OCR/layout/dewarp models.

%install
rm -rf %{buildroot}
mkdir -p %{buildroot}/opt/textbook-scanner %{buildroot}/usr/bin %{buildroot}/usr/share/applications %{buildroot}/usr/share/icons/hicolor/256x256/apps %{buildroot}/usr/share/doc/textbook-scanner
cp -a "${RPM_TOP}/root/opt/textbook-scanner/." %{buildroot}/opt/textbook-scanner/
ln -s /opt/textbook-scanner/textbook-scanner %{buildroot}/usr/bin/textbook-scanner
cp "${RPM_TOP}/root/usr/share/applications/textbook-scanner.desktop" %{buildroot}/usr/share/applications/textbook-scanner.desktop
cp "${RPM_TOP}/root/usr/share/icons/hicolor/256x256/apps/textbook-scanner.png" %{buildroot}/usr/share/icons/hicolor/256x256/apps/textbook-scanner.png
cp -a "${RPM_TOP}/root/usr/share/doc/textbook-scanner/." %{buildroot}/usr/share/doc/textbook-scanner/

%files
/opt/textbook-scanner
/usr/bin/textbook-scanner
/usr/share/applications/textbook-scanner.desktop
/usr/share/icons/hicolor/256x256/apps/textbook-scanner.png
/usr/share/doc/textbook-scanner

%changelog
* Mon Dec 14 2026 Panagiotis Smponias <panagiotis98@outlook.de> - ${VERSION}-1
- Textbook Scanner ${VERSION}
EOF
  rpmbuild --define "_topdir $RPM_TOP" -bb "$RPM_TOP/SPECS/textbook-scanner.spec" >"$WORK/rpmbuild.log" 2>&1 || {
    cat "$WORK/rpmbuild.log" >&2
    exit 1
  }
  RPM_BUILT="$RPM_TOP/RPMS/x86_64/textbook-scanner-${VERSION}-1.x86_64.rpm"
  RPM_PKG="$ROOT/dist/release/TextbookScanner-${VERSION}-1.x86_64.rpm"
  cp "$RPM_BUILT" "$RPM_PKG"
else
  echo "Warning: rpmbuild not installed; skipping .rpm package." >&2
fi

# ---- Checksums ------------------------------------------------------------
ASSETS=("$(basename "$TARBALL")" "$(basename "$DEB")" "$(basename "$APPIMAGE")")
if [[ -n "$RPM_PKG" ]]; then
  ASSETS+=("$(basename "$RPM_PKG")")
fi
(
  cd dist/release
  sha256sum "${ASSETS[@]}" > "SHA256SUMS-linux-${ARCH}.txt"
)

echo ""
echo "Built Linux packages:"
for asset in "${ASSETS[@]}"; do
  echo "  dist/release/${asset}"
done
echo "Checksums: dist/release/SHA256SUMS-linux-${ARCH}.txt"
