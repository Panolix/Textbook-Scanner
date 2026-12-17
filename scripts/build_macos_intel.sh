#!/usr/bin/env bash
# Build the Intel (x86_64) macOS payload for the universal DMG.
# Runs on an Intel macOS 15 runner (macos-15-intel).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PATH="$HOME/.local/bin:$PATH"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "The macOS build must run on macOS." >&2
  exit 1
fi
if [[ "$(uname -m)" != "x86_64" ]]; then
  echo "build_macos_intel.sh must run on Intel (x86_64) macOS; current arch: $(uname -m)." >&2
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required (install with: curl -LsSf https://astral.sh/uv/install.sh | sh)" >&2
  exit 1
fi

# Intel Macs need Python 3.13 with the last macOS x86_64 wheels for
# onnxruntime/pikepdf/cryptography; the pinned versions are in
# packaging/macos-intel/requirements.txt.
uv venv --python 3.13 --python-preference only-managed .venv-intel
# requirements.txt is a fully pinned, already-resolved Intel set; --no-deps keeps
# uv from re-resolving ocrmypdf's newer pikepdf floor (no Intel wheel exists).
# Run it outside the repo so uv does not also try to resolve pyproject.toml's
# unpinned onnxruntime>=1.32 requirement (which has no Intel macOS wheel).
(
  cd "${TMPDIR:-/tmp}"
  uv pip install --python "$ROOT/.venv-intel/bin/python" --no-deps \
    -r "$ROOT/packaging/macos-intel/requirements.txt"
)
uv pip install --python .venv-intel/bin/python --no-deps -e .
uv pip install --python .venv-intel/bin/python --no-deps "$ROOT/packaging/tether/fuji_tether-0.3.5-py3-none-any.whl"

.venv-intel/bin/python scripts/models.py --download

VERSION="$(.venv-intel/bin/python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"

.venv-intel/bin/python -m PyInstaller --noconfirm --clean TextbookScannerMac.spec

APP="dist/Textbook Scanner.app"
if [[ ! -d "$APP" ]]; then
  echo "Build failed: $APP was not created." >&2
  exit 1
fi

codesign --verify --deep --strict "$APP" || true

mkdir -p dist/release
ZIP="dist/release/TextbookScanner-${VERSION}-macOS-x86_64.zip"
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
(
  cd dist/release
  shasum -a 256 "$(basename "$ZIP")" > "SHA256SUMS-macos-x86_64.txt"
)

echo ""
echo "Built Intel payload: $ZIP"
