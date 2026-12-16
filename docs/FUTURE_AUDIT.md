# Deferred Audit Items & Future Improvements (2026-12-16)

This document tracks findings from the December 2026 audit that were **not**
changed in release 1.4.4, together with the investigation results, risk
assessment, and reasoning. Fixed items are listed in
[`docs/RELEASE_1.4.4.md`](releases-archive/RELEASE_1.4.4.md).

Guiding rule for the deferred items: the image/OCR pipeline has been validated
on real textbook photos, so algorithmic or numerical rewrites are only made
when they are proven output-identical and clearly worthwhile.

## 1. UVDoc grid interpolation peak memory (`pipeline/dewarp.py`)

**Audit finding:** `_interpolate_grid()` allocates several full-resolution
float32 buffers while upsampling the 45x31 UVDoc coordinate grid.

**Investigation (neutral/random grid, 4200x2800 float32 output):**

| Approach | Time | Peak NumPy memory | Output vs current |
| --- | --- | --- | --- |
| Current `_interpolate_grid()` | ~118 ms | ~283 MB | reference |
| Row-strip version (256-row strips) | ~145 ms | ~120 MB | **bit-identical** (`array_equal`) |
| `cv2.remap()` on the 45x31 grid | ~18 ms | ~188 MB | differs: max normalized error `0.0065` (~several output px) |
| `cv2.resize()` on the grid | fast | low | **not equivalent**: half-pixel/`align_corners=False` semantics, ~3% scale error and flattened edge rows |

**Why deferred:** `cv2.resize`/`cv2.remap` silently change geometry/interpolation
quality and must not be used. The strip version is exact and cuts peak memory
by ~160 MB per page, at a small (~20 ms/page) Python-loop cost, but UVDoc
dewarp is opt-in and the change still touches a tested numerical function.
**Recommendation:** only adopt the bit-exact strip version if peak RAM during
dewarp on very large pages becomes an issue; add a neutral-grid identity test
before merging.

## 2. RapidOCR `small` recognition tier vs `models.json`

**Audit finding:** `bundled_rapidocr_rec_type()` supports
`PP-OCRv6_rec_small.onnx` while `models.json` pins only
`PP-OCRv6_rec_medium.onnx` and `pipeline/ocr.py::ocr_document()` hardcodes
medium; a build containing only `small` would fail verification/OCR.

**Investigation:** all four PyInstaller specs obtain assets through
`scripts/bundle_inputs.py`, which bundles and hash-verifies only the files
listed in `models.json`. Every shipped build therefore contains medium and
never hits the `small` branch. The mismatch only affects a hypothetical custom
bundle or an offline source checkout that contains only `small`.

**Why deferred:** adding `small` to `models.json` is not a local fix — it would
add it to every build/download, require a pinned SHA-256 and mirror URL, and
make `models.status()` require both files. Supporting an alternative tier
properly needs `models.json` schema/`status()`/`ensure_file()`/`bundle_inputs`
changes. **Recommendation:** leave as-is unless `small` should become a real
supported bundle; alternatively remove the dead `small` fallback in a future
cleanup so there is one source of truth.

## 3. SQLite connection churn in `JobContext.log()` / job progress

**Audit finding:** every log line opens a new SQLite connection; suggested
200 ms throttling.

**Investigation (full real-photo run, 6 pages, 346 s total):**
- 79 log lines, 114 `update_job()` calls ⇒ **0.23 s** total.
- 796 `db.connect()` calls overall (including checkpoints/progress) ⇒ **0.78 s**
  total (<0.3% of runtime).
- Throttling risks dropping the last shown message unless carefully flushed at
  job end/error/cancel and across `StageContext` instances.

**Why deferred:** negligible payoff. **Recommendation:** if touched later,
merge `progress()` percent+message into one `UPDATE` and throttle only the
message update with an explicit flush, rather than throttling log lines blindly.

## 4. Backup accumulation and `backups/` pruning

**Audit finding:** repeated exports leave `book-<uuid>.zip` in
`projects/<slug>/backups/`.

**Investigation:** the HTTP export route serves the ZIP with a `BackgroundTask`
that deletes it after download (`test_backup_export_cleans_up_temp_zip_after_download`).
Zips accumulate only when a browser download is aborted before the response
completes, on crashes, or via direct `export_project()` calls. `maintenance.py`
documents backups as never removed, and `test_cleanup_keeps_referenced_files_and_user_history`
asserts a marker in `backups/` survives cleanup.

**Why deferred:** pruning inside `cleanup_intermediates()` would violate the
documented invariant and existing regression test, and deleting user backups
is destructive. **Recommendation:** if needed, remove only stale generated
`book-*.zip` files (never `keep`/user files and never while a download is
active) at export start or startup, with an explicit age threshold.

## 5. Global GPU → CPU fallback after one model fails

**Audit finding:** `gpu.create_inference_session()` sets `_RUNTIME_CPU_FALLBACK`
globally when one ONNX model fails to initialise on GPU.

**Investigation:** this is a deliberate safety valve. If a provider is broken
(CoreML compile failure, DirectML/CUDA init failure), retrying the same broken
EP for every subsequent model can be slow or crash-prone. A per-model/per-EP
failure cache would preserve GPU for healthy models, but requires tracking
failed provider+model pairs and still needs hardware-specific failure testing.

**Why deferred:** no evidence of this path triggering in normal runs; changing
it without failure hardware risks repeated slow failures or crashes.
**Recommendation:** leave until logs/doctor show a real single-model fallback;
then add a per-model failed-provider cache rather than removing the global gate.

## 6. Duplicate `tether` optional dependencies in `pyproject.toml`

**Audit finding:** `fuji-tether` and `cv2-enumerate-cameras` appear in both
base dependencies and the `tether` extra.

**Investigation:** removing the duplicates changes package metadata that is
encoded in `uv.lock` (`optional-dependencies.tether` and `marker = "extra ==
'tether'"` requirement entries). Updating `uv.lock` requires `uv lock` with the
pinned `uv` 0.13.10 binary, which was not available in this environment; an
out-of-sync lock would fail CI's `uv sync --locked`.

**Why deferred:** harmless duplication; lockfile safety wins. **Recommendation:**
next time `uv` is available, make `tether = []` and refresh `uv.lock` in the
same commit (or keep the explicit extra if desired).

## 7. Pipeline micro-optimisations intentionally left untouched

- **`preprocess.read_bgr()` 80 MP cap:** all current callers are already bounded
  by `import_images.load_rgb()` (80 MP) and `store_reference()` (80 MP). Adding
  the cap is defense-in-depth only; skipped to avoid unnecessary pipeline churn.
- **`qa.edit_distance()` pure-Python O(n·m):** `error_rates()` is only called
  by tests; the app uses `phrase_check()`. Optimising (Myers bit-parallel or
  optional `rapidfuzz`) has zero current user payoff.
- **Double SHA-256 hashing across `build_pdf`/`run_ocr`:** measured 114 hash
  calls over ~450 MB in **0.35 s** for the 6-page real run (~0.1% of runtime).
  A stat-keyed hash cache adds invalidation risk (same-size edits) for tiny
  savings; skipped.
- **`ocr_layout.py` quadratic loops:** profiled on real 2679x3508 processed
  pages: `_analyze_page_elements` 0.17–0.18 s, `_recover_uncovered_text_blocks`
  0.001–0.003 s, `_split_xy` 0.002 s, while PP-DocLayout inference is 0.6–1.1 s
  and OCR stage ~20 s/page. Rewriting risks changing reading order for
  negligible gain.
- **`page_boundary.py` median refinement / fixed-point convergence:** small
  absolute cost and touching boundary numerics risks changing page crops that
  were validated on real books. Deferred.
- **`doclayout._split_vertical_overlaps()` sequential in-place updates:**
  propagation order is partly load-bearing; only change with golden layout
  comparisons.
- **`compare_ocr()` empty-book `IndexError`:** not reachable because
  `build_pdf()` raises "No preprocessed pages yet" earlier; a defensive guard
  was still added and output writes made atomic.
- **`page_metadata()` repeated `book.txt`/`report.json` reads:** low cost per
  click; caching needs OCR-revision invalidation. Deferred.
- **Redundant `has_active_job()` checks in `routes/projects.py`:** covered by
  `@guarded_edit`, but the explicit checks provide more specific user-facing
  messages; kept intentionally.

## 8. Camera API validation: strict Pydantic models vs lightweight guards

**Audit finding:** camera JSON endpoints can raise 500 on invalid JSON/ids.

**Decision:** implemented explicit JSON-object / project-id validation returning
400 with the existing messages and status codes, instead of migrating to strict
Pydantic request models. Strict models would change error response shapes
(422 validation detail arrays) and require updating frontend/test payload
contracts for partial bodies and nullable `project_id`. The lightweight guards
fix the crashes without changing the API contract.

## 9. Repository scripts organisation

**Audit finding:** 32 scripts mix release tooling with debug/one-off scripts.

**Investigation:** several non-release scripts are referenced by tests
(`tests/test_corpus.py` runs `scripts/make_corpus.py`), release tests check
specific script paths/content (`scripts/bundle_inputs.py`,
`scripts/build_installer.py`, `tests/test_cross_platform.py`), and scripts
commonly derive the repo root from `Path(__file__).parents[1]`, which breaks if
moved into `scripts/debug/`.

**Why deferred:** organisational only; moving requires path updates and test
changes. **Recommendation:** move only obviously unused debug scripts after
auditing references and root-path assumptions, keeping `make_corpus.py` and all
release/build/setup scripts in place.

## 10. Calibration original retention

`store_reference()` keeps `{sha256}.original` copies of uploaded white-sheet
photos and never deletes older ones. Left unchanged in 1.4.4 to avoid deleting
reference provenance during a bug-fix release. **Recommendation:** prune old
non-current hashes if disk usage becomes a concern (no other code references
them; `save_manifest` only re-hashes files in `calibration/`).

## 11. Manual platform QA still recommended after CI builds

Automated tests and source-level smoke cover the fixes, but these should be
confirmed on the built binaries from the release workflow:

- Windows installer: close window while a job is running; confirm shutdown and
  log rotation past 5 MB (`desktop.log.1/.2` created without errors).
- macOS `.app`: active-job close dialog — both **Close** and **Cancel** behave
  correctly.
- Linux source/AppImage with NVIDIA CUDA: doctor reports CUDA instead of CPU.

## Verification summary for 1.4.4

- Full regression suite: see release notes (`tests/` including
  `tests/test_followup_audit_fixes.py`, +11 tests).
- Real-photo check: 24 newest SD-card Fuji JPGs were copied/contact-sheeted;
  3 newest spread photos (6 pages) ran through the full pipeline before and
  after the fixes with **0 differences** in processed page JPEGs, thumbnails,
  flags/status, `book.txt`, and per-page extracted PDF text (only PDF
  `CreationDate`/`ModDate` differ). Visual inspection confirmed correct
  split/orientation/rectification, even lighting, sharp text and intact margins.
