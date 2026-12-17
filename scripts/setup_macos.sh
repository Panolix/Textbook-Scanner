#!/usr/bin/env bash
# Set up Textbook Scanner from source on macOS (Apple Silicon, macOS 15+).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PATH="$HOME/.local/bin:$PATH"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This script is for macOS. Use scripts/setup_linux.sh or scripts/setup.ps1." >&2
  exit 1
fi
if [[ "$(uname -m)" != "arm64" ]]; then
  echo "macOS support requires Apple Silicon (arm64); Intel Macs are no longer supported (current: $(uname -m))." >&2
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

echo "Installing Python dependencies (including ONNX Runtime with CoreML)..."
uv sync --locked

mkdir -p data/tessdata projects

# Copy shared Tesseract assets (configs/tessconfigs/pdf.ttf) and optional language
# data from Homebrew/MacPorts/system tessdata if not already present locally.
copy_tessdata_from() {
  local src="$1"
  [[ -d "$src" ]] || return 0
  local name
  for name in pdf.ttf deu.traineddata eng.traineddata osd.traineddata; do
    if [[ -f "$src/$name" && ! -e "data/tessdata/$name" ]]; then
      cp "$src/$name" "data/tessdata/$name"
    fi
  done
  for name in configs tessconfigs; do
    if [[ -d "$src/$name" && ! -e "data/tessdata/$name" ]]; then
      cp -R "$src/$name" "data/tessdata/$name"
    fi
  done
}

BREW_PREFIX=""
if command -v brew >/dev/null 2>&1; then
  BREW_PREFIX="$(brew --prefix 2>/dev/null || true)"
fi
if command -v tesseract >/dev/null 2>&1; then
  TESS_BIN="$(command -v tesseract)"
  copy_tessdata_from "$(dirname "$TESS_BIN")/tessdata"
  copy_tessdata_from "$(dirname "$(dirname "$TESS_BIN")")/share/tessdata"
  copy_tessdata_from "$(dirname "$(dirname "$TESS_BIN")")/share/tesseract-ocr/tessdata"
else
  echo "Optional Classic OCR: Tesseract not found. Install with: brew install tesseract"
fi
copy_tessdata_from "/opt/homebrew/share/tessdata"
copy_tessdata_from "/usr/local/share/tessdata"
copy_tessdata_from "/opt/local/share/tessdata"
if [[ -n "$BREW_PREFIX" ]]; then
  copy_tessdata_from "$BREW_PREFIX/share/tessdata"
fi

echo "Verifying/downloading the pinned model set..."
uv run --locked python scripts/models.py --download

echo ""
echo "Checking imports..."
uv run --locked python -c "from textbook_scanner.main import app; from textbook_scanner import gpu; print('OK:', app.title); print('ONNX providers:', gpu.available_onnx_providers())"

echo ""
echo "Setup complete. Start with: ./start.sh"
echo "(CoreML acceleration is selected automatically on Apple Silicon; see docs/PLATFORMS.md.)"
