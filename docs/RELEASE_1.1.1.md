# Release 1.1.1 — Lock-safe deletion, stricter orientation fallback, export collision guard & GPU fallback resilience

Released 2026-12-12. Patch release on `1.1.0` resolving all follow-up review findings (`REV-01`–`REV-04`) plus cross-page bookmark header deduplication.

## Fixes

- **Atomic lock-safe book deletion (`routes/projects.py`):** Renamed the project folder to a sibling `.deleting-*` staging directory before deleting database rows or files, so a Windows lock on `out/book.pdf` aborts immediately without half-deleting originals or page artifacts.
- **Stricter fast-path orientation gate (`pipeline/orientation.py`):** Tightened `quick_verify_rotation()` to require `chars >= 30` and `mean_conf >= 0.85` so short codes or rotated outlier spreads reliably fall back to full multi-angle `detect_rotation()`.
- **Auto-export title collision protection (`db.py`, `pipeline/ocr.py`, `routes/projects.py`, `templates/project.html`):** When separate books share the same sanitized filename in the auto-export folder, appends the book's short slug suffix (`<Title> (<suffix>).pdf` / `.md`) and displays an output notice instead of overwriting silently.
- **Accurate GPU fallback diagnostics & layout inference guard (`gpu.py`, `pipeline/doclayout.py`):** Tracks runtime GPU-to-CPU session fallback in `acceleration_summary()` and catches ONNX/DirectML runtime errors inside `detect_layout()` to fall back cleanly to the geometric XY-cut layout engine.
- **Repeated running-header bookmark filter (`pipeline/ocr.py`):** Suppresses heading candidates appearing on 3+ distinct pages so repeated page headers do not clutter PDF outlines.

## Verification

- `uv lock`, `uv sync --locked`, `node --check src/textbook_scanner/static/app.js`, `uvx ruff check src tests desktop.py`: **All checks passed**.
- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`: **148 tests ran** (`145` passed, `3` opt-in local fixture/corpus skipped).
