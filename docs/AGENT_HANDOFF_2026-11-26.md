# Agent handoff — audit fixes (2026-11-26)

> **Implementation status (2026-11-26):** the fixes are implemented in the working
> tree and covered by `tests/test_audit_fixes.py`; see the current `HANDOFF.md`.
> A9/A10/A12 remain intentional behaviours. The original plan below is retained
> as the implementation record.

**Audience:** the next AI coding agent working in this repository.
**Companion document:** [`docs/AUDIT_2026-11-26.md`](AUDIT_2026-11-26.md) — read it before changing code.

---

## 1. Mission

Implement the confirmed fixes from the audit **without changing the content or quality of the generated searchable PDF**.

Priority order:

1. Manifest hash cache (A1) — biggest UX win, no pipeline changes.
2. Backup export validation (A3) — restores trust in backups.
3. Reference-safe intermediate GC (A2) — disk lifecycle.
4. JSON robustness (A4) and non-fatal manifest saves (A5).
5. Small fixes: `output_file` boundary (A6), `flatfield_page` parsing (A7).
6. Optional: doctor caching (A11).

Leave the intentional behaviours in §6 alone.

---

## 2. Repository state

- Path: `C:\Users\panag\Documents\GitHub\textbook-scanner`
- Commit: `33b4fd9` — `Release v0.2.0: reliable scanning, native review and Windows installer`
- Version: 0.2.0
- Working tree at handoff: clean.
- Platform: Windows, Python 3.14.10, `uv` locked environment.
- Baseline tests:

```powershell
uv run --locked python -m unittest discover -s tests -q
# Ran 79 tests ... OK (skipped=3)
```

PowerShell may show a non-zero exit code because `uv` writes to stderr; trust the Python `OK`.

---

## 3. Read first

1. `README.md` — user-facing behaviour.
2. `HANDOFF.md` — current architecture summary (do not overwrite it).
3. `docs/RELEASE_0.2.0.md` — what shipped and what was verified.
4. `docs/AUDIT_2026-11-26.md` — findings, evidence, and the intentional/overstated classification.
5. `src/textbook_scanner/provenance.py` — manifest, `file_hash`, `prep_key`, `write_json`.
6. `src/textbook_scanner/backups.py` — export/restore validation.
7. `src/textbook_scanner/jobs.py` — single-worker job manager.
8. `src/textbook_scanner/main.py` — routes, `guarded_edit`, settings, output serving.
9. `src/textbook_scanner/pipeline/import_images.py`, `preprocess.py`, `build_pdf.py`, `ocr.py` — where artifacts and hashes are produced.

---

## 4. Hard constraints

These are not stylistic preferences. Violating them can silently change the PDF.

1. **Do not change image processing, OCR settings, page geometry, dewarp, crop, or rotation algorithms.** This task is bookkeeping, lifecycle, and robustness only.
2. **Do not add a global cache under `file_hash`.** `prep_key` (`provenance.py:100-122`), the preprocess cache check (`preprocess.py:267-274`), `build_pdf.py:41-42,57`, and `import_images.py:164-165` rely on exact hashes to decide whether a work image is current. A stale hash there can reuse an old image and put the wrong page in the PDF. Cache only inside `save_manifest`, or add a separate `cached_file_hash` used only by the manifest.
3. **Do not weaken the publication gate.** `build_pdf.py:34-47` refuses incomplete books; `preprocess.py:544-561` marks failed pages and raises. Keep both.
4. **Do not change `approved` semantics.** It is a review marker; flagged pages are intentionally included in the PDF. Making approval a gate would silently remove pages.
5. **Do not weaken restore validation.** `backups.py:107-124` must keep rejecting missing/unsafe/checksum-mismatched archives. Fix the export side instead.
6. **Do not delete user data automatically.** `originals/`, `history/pdf/`, `backups/`, and calibration `.original` files are rollback/provenance. Only delete unreferenced intermediates (`generations/`, `work/`, `thumbs/`) and only after a reference scan.
7. **Keep `project.json` schema_version 1.** A sidecar cache is preferred; if you add fields, restore must ignore them and old manifests must still load.
8. **No new dependencies unless unavoidable.** Prefer stdlib (`hashlib`, `json`, `os.stat`, `threading`, `shutil`).
9. **Keep the app Windows-first and single-user.** Atomic writes, no long blocking of the request thread, no multi-user assumptions.
10. **All existing tests must pass.** Add regression tests for every fix.

---

## 5. Work plan

### Task 1 — Manifest hash cache (A1)

**Goal:** one page approval should not re-read every image and PDF in the book.

**Files:** `src/textbook_scanner/provenance.py`, `src/textbook_scanner/backups.py`, `tests/`.

**Approach**

- Add a sidecar at the book root, e.g. `.manifest-cache.json`:
  ```json
  {"schema": 1, "files": {"work/page_0001_....jpg": {"size": 123, "mtime_ns": 456, "sha256": "..."}}}
  ```
- In `save_manifest`, build the file set as today. For each file:
  - `stat()` it;
  - if `(size, mtime_ns)` matches the cache, reuse `sha256`;
  - otherwise hash and update the cache.
- Serialise `save_manifest` with a module-level `threading.Lock` (the job thread and request thread can call it concurrently). Atomic `write_json` prevents corruption but not lost cache updates.
- Handle unreadable files:
  - if the stat matches the cache, reuse the cached hash;
  - if it changed and is unreadable, record it as unreadable; do not fail an ordinary edit. Export must fail with a clear message if a required file cannot be hashed.
- Keep `file_hash` exact everywhere else.
- `export_project` may keep its strict verification pass (`backups.py:46-50`); a cheap manifest plus one strict pass is fine.
- If the sidecar is missing/corrupt, fall back to a full hash and rewrite it.

**Tests**

- Count `provenance.file_hash` calls around one page-approval POST: only changed files are hashed; on a clean 2-page book, ideally zero.
- Modify a source file with the same size but a new `mtime_ns`: `prep_revision` changes and the page reprocesses.
- Lock `out/book.pdf` exclusively: an approval still succeeds (or returns a clear warning), and a later export reports the problem.
- Valid backup still exports and restores; a file changed during export is still rejected.

**Acceptance**

- No image/OCR/geometry files changed by this task.
- `project.json` remains schema 1 and restorable.
- Existing tests green.

---

### Task 2 — Backup export validation (A3)

**Goal:** never produce a ZIP that `restore_project` will reject.

**Files:** `src/textbook_scanner/backups.py`, `tests/test_reliability.py`.

**Approach**

- Before zipping, collect required paths:
  - every non-empty `PATH_FIELDS` value from the project row and every page row;
  - every `original_catalog` path.
- If any is missing, raise `ValueError` with a clear, named list:
  `"Cannot export: source page_0007.jpg is missing; re-import or restore it first."`
- Do not weaken restore. Do not silently omit the file.
- Decide with the human whether to offer a later "partial export with warning" mode; default to fail-fast.

**Tests**

- Delete a source after import; `export_project` raises with the missing name and leaves no ZIP.
- Valid project: export/restore still works, including originals (`test_project_backup_restores_into_a_new_book_with_originals`).
- Existing unsafe-metadata restore test still passes.

**Acceptance**

- No silent unrestorable backups.
- No change to restore strictness.

---

### Task 3 — Reference-safe intermediate GC (A2)

**Goal:** stop unbounded growth of `generations/`, `work/`, `thumbs/` without breaking referenced files.

**Files:** `src/textbook_scanner/pipeline/import_images.py`, a new `maintenance.py` (or `provenance.py`), `src/textbook_scanner/main.py` (optional cleanup route/button), `tests/`.

**Approach**

1. Stop preserving `thumb_path` in `import_images.py:167-178`. A fresh thumb is already written at `353-354`; preserving the old one can point a new page row into the previous generation. If you prefer to keep preservation, rewrite it to the new thumb path.
2. Add a `cleanup_intermediates(project_id)` function:
   - collect referenced paths from the project, every page (`PATH_FIELDS`), `original_catalog`, geometry sidecars, and `dewarp_paths` (before/report);
   - delete `generations/<uuid>/` directories with no referenced path inside;
   - delete `work/` and `thumbs/` files not referenced, with an age grace period (e.g. older than one hour) to avoid racing an open review page;
   - exclude on-demand `thumbs/camera_*` files or let them regenerate;
   - never touch `originals/`, `history/pdf/`, `backups/`, or calibration `.original`.
3. Call it after a successful import commit and after preprocess. Do not run it from inside a page loop.
4. Prefer a user-visible "Storage" summary/cleanup action over surprising deletion. If automatic, log what was removed.

**Tests**

- Import → preprocess → re-import → preprocess: every page's `source_path`, `thumb_path`, `work_path` exists; only referenced generations remain.
- PDF page count and extracted text unchanged.
- No `history/pdf`, `backups`, or calibration original deleted.

**Acceptance**

- No referenced file is deleted.
- Re-import still preserves preprocessed work where valid (`work_path`/`work_hash`/`prep_revision`).
- Existing import/preprocess tests green.

---

### Task 4 — JSON robustness (A4) and non-fatal manifest saves (A5)

**Goal:** corrupt sidecars and provenance failures must not take down pages or mask successful work.

**Files:** `src/textbook_scanner/provenance.py` (or new `jsonio.py`), `src/textbook_scanner/main.py`, `src/textbook_scanner/pipeline/preprocess.py`, `src/textbook_scanner/pipeline/ocr.py`, `src/textbook_scanner/jobs.py`, `tests/`.

**Approach**

- Add `read_json(path, default=None)` catching `OSError`/`ValueError`.
- Use it at:
  - `main.py:267-271` (`ocr-comparison.json`)
  - `main.py:595` (`comparison_report`)
  - `main.py:630-634` (`page_metadata` dewarp report)
  - `main.py:779` (geometry rotation)
  - `main.py:832` (`dewarp_report`)
  - `ocr.py:178` (`progress.json`)
- Change `preprocess.py:521` from `write_text` to `write_json`.
- Make stage-end `save_manifest` calls non-fatal: wrap in a helper that logs and continues. Keep real stage errors intact.
- In `guarded_edit`, if the edit committed but the manifest failed, redirect with a warning instead of a 500.
- At job end, keep `done` if the work succeeded but append a warning to the job message.

**Tests**

- Corrupt each sidecar: project page/page metadata returns 200; JSON endpoints return a deliberate 4xx, not 500.
- Corrupt `progress.json`: OCR continues.
- Patch `save_manifest` to raise `PermissionError`: page approval returns success/warning; a completed preprocess/OCR job is not marked `error`; the real error is still reported for a genuine stage failure.

**Acceptance**

- No 500 from corrupt sidecars.
- Successful work is not reported as failed because of provenance.

---

### Task 5 — Small fixes (A6, A7)

**Files:** `src/textbook_scanner/main.py`, `tests/`.

**A6 — output path**

```python
root = Path(project["root_dir"]).resolve()
out_dir = (root / "out").resolve()
path = (out_dir / filename).resolve()
if not path.is_relative_to(out_dir) or not path.is_file():
    raise HTTPException(status_code=404, detail="File not found")
```

Test: `..%5Cproject.json` → 404; `book.pdf` → 200.

**A7 — flatfield parsing**

Parse `flatfield_page` in a `try/except ValueError` and redirect with an error message. Optionally reject a page number that does not exist. Test: `flatfield_page=abc` → 303 with `level=error`, no 500.

**A11 — optional doctor cache**

If you touch it, cache `doctor_status()` or `tesseract_version()`/`ocrmypdf_version()` for the process lifetime. Document that a newly installed Tesseract requires an app restart. No PDF impact.

---

## 6. Do not do

- Do not put a global mtime cache under `file_hash`.
- Do not delete old generations without a reference scan; `thumb_path` can point into an old generation.
- Do not delete `history/pdf/`, `backups/`, or calibration `.original` files automatically.
- Do not change the approval gate, flagged-page inclusion, OCR settings, dewarp/crop/rotation, or page geometry.
- Do not convert `GET /backup` to POST unless the human explicitly asks; it is a deliberate download link.
- Do not rewrite the job state machine for the "manifest race"; it is convergence-safe (see A8).
- Do not weaken restore validation.
- Do not remove the per-page failure gate.
- Do not run `git clean`, delete user project folders, or modify `data/`.

---

## 7. Verification

Run after every task:

```powershell
uv run --locked python -m unittest discover -s tests -q
uv run --locked ruff check src tests --output-format concise
```

Optional deeper checks:

```powershell
# Opt-in synthetic OCR corpus, if the assets are present
$env:TEXTBOOK_SCANNER_CORPUS = "1"
uv run --locked python -m unittest tests.test_corpus -v

# Local spread regression, if the private fixture is present
$env:TEXTBOOK_SCANNER_REGRESSION = "1"
uv run --locked python -m unittest tests.test_spread_regression -v
```

**No-output-change check**

Process a small fixture before and after the change and compare:

- `prep_revision` for each page;
- `work_hash` / the work image bytes;
- `book_raw.pdf` page count;
- extracted text (if OCR is available).

Do not rely on raw PDF byte equality if the writer embeds timestamps. The work image hashes and page count/text are the meaningful comparison.

---

## 8. Suggested commits

Keep them small and independently revertible:

1. `manifest: cache hashes by size and mtime`
2. `backup: refuse exports with missing files`
3. `maintenance: reference-safe intermediate cleanup`
4. `json: tolerate corrupt sidecars; atomic dewarp reports`
5. `jobs: don't let manifest failures mask success`
6. `main: tighten output path and flatfield parsing`

Each commit should include its regression tests and keep the full suite green.

---

## 9. Open questions for the human

Ask before implementing these, because they change product behaviour:

1. **Backup with missing files:** fail export with a clear error (recommended), or allow a clearly-labelled partial export with a `missing_files` warning?
2. **Retention:** how many `history/pdf` and `backups` versions should be kept? Auto-prune, or a manual "Clean up" button?
3. **Manifest freshness:** keep an incremental manifest after every edit (better DB-loss portability), or only at job end/export (cheaper)?
4. **`approved`:** is it meant to gate publication in a future version? Current code and docs say no; changing it would change PDF content.
5. **`GET /backup`:** keep the download-link UX, or move to a background job/POST for very large books?

---

## 10. Environment notes

- Working directory: `C:\Users\panag\Documents\GitHub\textbook-scanner`.
- Use `uv run --locked`; do not create a separate venv or upgrade dependencies.
- PowerShell may surface native stderr as an error; check the Python output.
- Tests may skip corpus/spread cases without env vars/fixtures; that is expected.
- The app binds `127.0.0.1` (`__main__.py:9`) and is a local single-user Windows desktop app. Do not introduce server/multi-user assumptions.
- Temporary audit probes live outside the repo (`C:\Users\panag\AppData\Local\Temp\opencode`); do not commit them.
