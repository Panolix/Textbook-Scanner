# Release 1.1.4 — Processing-tools UI cleanup, preview scroll lock & cancellation fixes

Released 2026-12-14. Patch release on `1.1.3` improving book-page workflow clarity, modal behavior and job cancellation.

## Changes

- **Processing tools moved & clarified (`templates/project.html`, `static/style.css`, `static/app.js`):** Moved the reprocess/rebuild/OCR panel from below the page grid to the top of **2. Process & Review pages** (below the job panel, above the page filters/cards). Organized actions into **Single stages** (`Reprocess pages only`, `Rebuild PDF only`, `Run OCR only`), **Full rebuild** (`Reprocess all pages from scratch`), and **Compare OCR engines**. Replaced the hidden “ignore cache” checkbox with an explicit full-rebuild button so there is no lingering option state; full rebuild still passes `?force=true` and leaves originals untouched.
- **Preview dialog scroll lock (`static/app.js`, `static/style.css`):** Opening the page review or delete-confirmation dialog now locks background document scrolling (`html.modal-open { overflow: hidden }`), contains overscroll inside dialogs, and restores scrolling on close/Escape so the mouse wheel no longer moves the page behind the preview.
- **Cancellation hardening (`jobs.py`, `static/app.js`):** Cancelling a job during preprocessing now resets the project from transient `preprocessing` to `needs_preprocess`; the UI refreshes after a cancelled job just like after completion so partially saved pages, controls and cancelled status are accurate. Added a regression test cancelling a genuinely running preprocessing job through the public API.
- **Documentation/tests:** Updated README processing-tool instructions and added regression coverage for the new tools layout, explicit full-rebuild action, modal scroll lock and cancelled-job behavior.

## Verification

- `uv lock`, `uv sync --locked`, `node --check src/textbook_scanner/static/app.js`, `uv tool run ruff check src tests desktop.py`: **All checks passed**.
- `uv run --locked python -m unittest discover -s tests -q` with `TEXTBOOK_SCANNER_CORPUS=1`: **163 tests ran** (`161` passed, `2` opt-in private-fixture tests skipped).
- Rebuilt single-file payload with PyInstaller; built installer and portable ZIP locally with Inno Setup 6.7.3 and verified Microsoft WebView2 bootstrapper; isolated installer test passed install, same-folder upgrade, native installed-app startup, license-doc checks and uninstall; packaged app regression passed.
