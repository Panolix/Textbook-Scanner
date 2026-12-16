# Release 1.4.4 — December 2026 Audit Fixes & Hardening

This release fixes the confirmed bug/error findings from the December 2026
full-codebase audit while leaving the validated image/OCR pipeline algorithms
unchanged. Deferred/risky items and their investigation are documented in
[`docs/FUTURE_AUDIT.md`](../FUTURE_AUDIT.md).

## Highlights

### 1. Reliability & platform fixes
- **Linux CUDA detection:** `gpu._cuda_runtime_usable()` no longer calls the
  Windows-only `ctypes.WinDLL` on Linux (which raised `AttributeError` and
  permanently disabled CUDA).
- **Graceful desktop shutdown:** the desktop server now runs via
  `uvicorn.Server`; closing the window (and all error/browser exit paths) sets
  `should_exit`, so FastAPI lifespan cleanup runs (`camera_routes.shutdown_camera()`,
  `manager.cancel_all()`, `AppLock` release).
- **Windows log rotation:** `_ensure_streams()` no longer opens a second append
  handle on `desktop.log`; `RotatingFileHandler` is the sole owner, avoiding the
  `PermissionError` on rollover.
- **macOS close confirmation:** parses `button returned:Close`; pressing
  **Close** now actually closes, and pressing **Cancel** (AppleScript error
  -128) no longer closes the app while a job is running.
- **Worker CLI / port validation:** `--ocr-worker` without a request path and
  invalid/out-of-range `TEXTBOOK_SCANNER_PORT` now fail cleanly (with the native
  startup dialog for the port).
- **Save As suffix:** `Physics.Vol2` is saved as `Physics.Vol2.pdf` (appends
  rather than replacing the suffix). Folder launcher processes on POSIX are
  detached and reaped instead of remaining zombies.
- **Frozen tessdata / model dirs:** `ensure_tessdata()` treats bundled
  `_MEIPASS/data/tessdata` as self-contained instead of copying into an
  ephemeral/read-only bundle; `ensure_dirs()` includes `UVDOC_DIR`/`LAYOUT_DIR`;
  `tesseract_languages()` is cached keyed on the Tesseract path and tessdata
  directory mtime.

### 2. Job, database & provenance integrity
- **Stuck preprocessing status:** an unexpected job error while project status
  is `preprocessing` resets it to `needs_preprocess`; interrupted jobs at startup
  (`db.fail_running_jobs()`) reset only `preprocessing` projects to
  `needs_preprocess`.
- **Manifest integrity:** `save_manifest()` guards a deleted project and raises
  instead of silently omitting files that keep changing during hashing.
- **Project creation cleanup:** `db.create_project()` removes the freshly
  created book folder if the database insert fails.
- **Boolean type confusion in backup restore:** `crop_override`, quad/aspect
  metadata, custom dimensions, and split overrides reject `bool` values
  (`type(x) in (int, float)` instead of `isinstance`).
- **Intermediate cleanup:** `generations/*` age checks use the newest nested
  mtime rather than only the directory mtime.
- **Misc hardening:** `model_identity()` caching; locked/monotonic
  `FileProgress.update()`; atomic `compare-{engine}.pdf/.txt` writes; blank
  phrases excluded from `phrase_check()` recall; `doctor_status()` calls
  `gpu.acceleration_summary()` once; `ocr_worker` direct-run arg guard;
  single-call `RapidOCR` orientation fallback logging.
- **Pipeline guards (no algorithm changes):** import disk-space estimate counts
  only supported image/RAW files; blank `source_dir` no longer resolves to CWD;
  `prepare.ensure_import()` guards missing projects and unreadable camera
  catalogs; calibration temp file uses a UUID name; comparison guards empty page
  lists; manual quad validation rejects collapsed duplicate vertices
  deterministically.

### 3. API & security hardening
- **Backup export is now `POST /projects/{id}/backup`** (CSRF-safe; templates
  updated to forms with matching CSS, tests updated). `GET` returns 405.
- **Same-origin middleware** rejects `Sec-Fetch-Site: cross-site` on
  state-changing methods (in addition to `Origin` validation) while allowing
  normal cross-site top-level GET navigation.
- **Restore lock:** `POST /projects/restore` no longer holds `manager._lock`
  during multi-GB ZIP extraction (restore only inserts a new unique-slug
  project).
- **Camera routes:** invalid JSON bodies, non-object bodies, and invalid/boolean
  `project_id` values return 400 instead of 500; `/capture/new-book` requires an
  absolute camera folder outside `PROJECTS_DIR` and reports filesystem errors
  cleanly.
- **Job logs:** `/projects/{id}/logs/{job}` and `/api/jobs/{id}` log tails only
  serve files resolving inside `PROJECTS_DIR`.
- **Page images:** camera thumbnail decode failures return 404 rather than 500.

### 4. Frontend & CI
- Added `blur` to the client-side attention-flag regex so editing a blurry page
  does not clear its flag until reload.
- Job completion/cancel reload is deferred while the page review modal is open
  and runs when the modal closes (no more reload stealing an open review).
- `pip-audit` now also runs in the Linux/macOS CI jobs using each platform's
  `.venv` site-packages path.
- Added `tests/test_followup_audit_fixes.py` (11 regression tests) and updated
  backup endpoint tests for `POST`.

## Verification
- Full regression suite with `TEXTBOOK_SCANNER_CORPUS=1`: **223 tests OK**
  (4 platform/corpus skips). `ruff`-compatible style maintained; `node --check
  src/textbook_scanner/static/app.js` passes.
- **Real-photo pipeline regression:** 24 newest SD-card Fuji JPGs (German
  textbook spreads) were copied and contact-sheet checked; the 3 newest spreads
  (6 pages) went through the full pipeline with the fixes and with the pre-fix
  `HEAD` code. Result: **0 differences** in processed work JPEGs, thumbnails,
  page flags/status, `book.txt`, and per-page extracted PDF text (only PDF
  `CreationDate`/`ModDate` differ). Visual inspection of the processed pages
  confirmed correct split/orientation/rectification, even lighting, sharp text
  and retained margins.
- Deferred items (UVDoc memory, RapidOCR `small` tier/manifest, SQLite/log
  throttling, backup pruning, global GPU fallback, script reorganisation, etc.)
  with measurements and recommendations are recorded in
  [`docs/FUTURE_AUDIT.md`](../FUTURE_AUDIT.md).
