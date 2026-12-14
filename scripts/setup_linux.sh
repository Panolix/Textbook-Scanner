#!/usr/bin/env bash
# Set up Textbook Scanner from source on Linux.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PATH="$HOME/.local/bin:$PATH"

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "This script is for Linux. Use scripts/setup_macos.sh or scripts/setup.ps1." >&2
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

echo "Installing Python dependencies (including Qt WebEngine for the native window)..."
if ! uv sync --locked --extra linux-native; then
  echo "Note: linux-native (PySide6 Qt WebEngine) is unavailable on this system" >&2
  echo "(x86_64 needs glibc 2.34+; aarch64 needs glibc 2.39+). Installing the base environment;" >&2
  echo "the app will use the browser fallback if no native webview backend is available." >&2
  uv sync --locked
fi

mkdir -p data/tessdata projects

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

if command -v tesseract >/dev/null 2>&1; then
  TESS_BIN="$(command -v tesseract)"
  copy_tessdata_from "$(dirname "$TESS_BIN")/tessdata"
  copy_tessdata_from "$(dirname "$(dirname "$TESS_BIN")")/share/tessdata"
  copy_tessdata_from "$(dirname "$(dirname "$TESS_BIN")")/share/tesseract-ocr/tessdata"
fi
copy_tessdata_from "/usr/share/tesseract-ocr/5/tessdata"
copy_tessdata_from "/usr/share/tesseract-ocr/4.00/tessdata"
copy_tessdata_from "/usr/share/tessdata"
copy_tessdata_from "/usr/local/share/tessdata"

if ! command -v tesseract >/dev/null 2>&1; then
  echo ""
  echo "Optional Classic OCR: Tesseract not found. Install it with your package manager, e.g.:"
  echo "  Debian/Ubuntu: sudo apt-get install -y tesseract-ocr tesseract-ocr-deu"
  echo "  Fedora:        sudo dnf install -y tesseract tesseract-langpack-deu"
  echo "  Arch:          sudo pacman -S --needed tesseract tesseract-data-deu"
  echo "Neural OCR (RapidOCR) works without Tesseract."
fi

echo ""
echo "Verifying/downloading the pinned model set..."
uv run --locked python scripts/models.py --download

echo ""
echo "Checking imports..."
uv run --locked python -c "from textbook_scanner.main import app; from textbook_scanner import gpu; print('OK:', app.title); print('ONNX providers:', gpu.available_onnx_providers())"

echo ""
echo "If the native window does not start, install the usual Qt/WebEngine system libraries, e.g.:"
echo "  Debian/Ubuntu: sudo apt-get install -y libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libnss3 libnspr4 libgbm1 libasound2t64 fonts-liberation"
echo "  Fedora:        sudo dnf install -y mesa-libEGL mesa-libGL libxkbcommon-x11 xcb-util-cursor nss nspr gbm alsa-lib"
echo "  Arch:          sudo pacman -S --needed libgl libxkbcommon-x11 xcb-util-cursor nss nspr gbm alsa-lib"
echo ""
echo "Setup complete. Start with: ./start.sh"
echo "  - Opens a native Qt WebEngine window by default."
echo "  - Press Ctrl+C or use ./start.sh --browser for the browser fallback."
