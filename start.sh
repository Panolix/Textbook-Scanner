#!/usr/bin/env bash
# Start Textbook Scanner on macOS/Linux from a source checkout.
set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PATH="$HOME/.local/bin:$PATH"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

if [[ "${1:-}" == "--browser" ]]; then
  export TEXTBOOK_SCANNER_BROWSER=1
  shift
fi

if [[ "$(uname -s)" == "Linux" ]]; then
  # Linux native window uses the optional linux-native (PySide6 Qt WebEngine) extra.
  if uv sync --locked --extra linux-native >/dev/null 2>&1; then
    exec uv run --locked --extra linux-native python desktop.py "$@"
  fi
  echo "Note: linux-native Qt extra unavailable on this system; starting with the base environment." >&2
fi

exec uv run --locked python desktop.py "$@"
