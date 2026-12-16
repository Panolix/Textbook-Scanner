# Release 1.1.2 — Post-1.1.1 audit fixes: GPU inference lock, page text fast path, path containment & UI polish

Released 2026-12-14. Patch release on `1.1.1` fixing verified findings from the post-commit audit.

## Fixes

- **Serialized UVDoc DirectML inference (`pipeline/dewarp.py`):** `dewarp_page()` now runs `InferenceSession.run()` under the shared `gpu.execution_lock()` and removes unused model constants.
- **CUDA runtime version fingerprint (`versions.py`):** `runtime_versions()` now falls back from `onnxruntime` to `onnxruntime-directml` and then `onnxruntime-gpu`, restoring accurate provenance and cache keys on GPU Studio installs.
- **Faster page text previews (`routes/pages.py`):** Page metadata reads `out/book.txt` first (mapping output pages correctly across exclusions and legacy flat-field pages) and falls back to parsing `out/book.pdf` only when the text sidecar is missing or its page count mismatches.
- **Page edit and image-serving hardening (`routes/pages.py`):** `manual_pending` flags are deduplicated across repeated edits, and served page image paths are verified to stay inside the project root.
- **Comparison and log guards (`routes/jobs.py`):** The compare API rejects non-positive page numbers server-side, and the full-log route returns 404 instead of treating an empty log path as the current directory.
- **Review modal ordering and error handling (`static/app.js`):** Reordering a page now swaps the adjacent `.page-card` DOM nodes so previous/next navigation stays in sync, and `responseJSON()` handles non-JSON HTML errors with readable messages.
- **Flash toast level allowlist (`templates/base.html`):** Flash CSS levels are constrained to `ok` and `error`.

## Verification

- `uv lock`, `uv sync --locked`, `node --check src/textbook_scanner/static/app.js`, `uv tool run ruff check src tests desktop.py`: **All checks passed**.
- `uv run --locked python -m unittest discover -s tests -q` with `TEXTBOOK_SCANNER_CORPUS=1`: **157 tests ran** (`155` passed, `2` opt-in private-fixture tests skipped).
- Single-file payload built locally with PyInstaller; installer and portable ZIP built locally with Inno Setup 6.7.3 and a verified Microsoft WebView2 bootstrapper. Authoritative asset checksums are attached in `SHA256SUMS.txt`.
