# Release 0.2.1 — reliability and backup safety

Released 2026-11-26. This is a maintenance release; the searchable PDF produced
for a successful run is unchanged.

## Fixes

- **Faster review edits:** project manifests now cache file hashes by size and
  modification time. Page approvals no longer re-read the whole book, and
  manifest writes are serialized so a late job save cannot overwrite a newer
  edit.
- **Safer backups:** export refuses to create a ZIP when a required source,
  original, processed page or output file is missing or unreadable. Restore also
  rejects an incomplete original-camera catalog with a clear `400` response
  instead of a server error.
- **Bounded intermediate storage:** after a successful import or preprocessing
  run, unreferenced `generations/`, `work/` and `thumbs/` files older than one
  hour are removed. Original camera files, `history/pdf/`, backups and
  calibration originals are never removed this way. Re-imports now use the new
  generation thumbnail instead of preserving an old-generation path.
- **Corrupt-sidecar resilience:** malformed comparison, dewarp and progress JSON
  no longer produces 500 pages or aborts otherwise valid OCR. Geometry and
  dewarp sidecars are written atomically.
- **No false job failures:** a failed manifest update no longer turns a committed
  page edit or a completed import/preprocess/PDF/OCR stage into an error. The
  job stays successful and reports a metadata warning.
- **Path and settings hardening:** output downloads are confined to `out/`;
  malformed, non-positive or nonexistent `flatfield_page` settings are rejected
  with a clear message.
- **Doctor caching:** installed Tesseract and OCRmyPDF versions are cached for
  the app process. Restart the app after installing or changing Tesseract.

These changes are bookkeeping, lifecycle, validation and failure-handling fixes.
Image processing, OCR settings, page geometry and page order were not changed.

## Verification

- `95` source tests pass (`3` optional private/corpus tests skipped).
- Syntax-critical Ruff checks pass.
- New regressions cover manifest caching/serialization, missing backup files,
  restore validation, reference-safe cleanup, corrupt sidecars, output path
  containment, `flatfield_page` parsing and safe manifest failures.

The installer and portable ZIP preserve existing `data/` and `projects/`
directories on upgrade and uninstall, as before.

## Release assets

The GitHub release attaches the setup, portable ZIP and `SHA256SUMS.txt`.
Use the checksums in that release asset for the exact CI-built files.

