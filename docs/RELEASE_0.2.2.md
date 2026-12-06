# Release 0.2.2 — searchable-text safety

Released 2026-12-06. Local Windows, CPU, offline. The visible page images and
PDF dimensions are unchanged; this release protects and improves the searchable
text layer.

## Highlights

- **Curl corrections cannot silently drop supplied search phrases.** An accepted
  curl correction now preserves a verified copy of the page before correction.
  If final OCR misses expected phrases on that page, only that page is re-OCR'd
  from the pre-curl image. The replacement must keep the page dimensions;
  otherwise the previous published PDF is kept.
- **Auto OCR uses a measured comparison.** When a current **Compare OCR** exists
  for the same book revision and expected phrases, Auto follows its recommended
  engine instead of always preferring RapidOCR. Stale comparisons are labelled
  and ignored. This is sample-level evidence, not a whole-book accuracy claim.
- **Visible OCR gaps.** Pages with no text or much less text than the rest of the
  book appear as **Flagged**, with plain-language reasons in the review dialog.
  Publishing is not blocked by this advisory warning.
- **Printed page labels.** Set the printed number of the first imported page and
  the PDF opens at `10`, `11`, … even after reordering or excluding pages.
- **Per-page curl control.** Choose "Use book setting", "Check and correct if
  safe", or "Skip curl correction" for an individual page.

## Fixes

- Native-resolution curl verification scores the unmodified page once and stops
  when that evidence is unavailable, avoiding repeated full-resolution OCR.
- Single-JPEG passthrough records EXIF-upright dimensions, matching geometry,
  thumbnails and preprocessing.
- Legacy white-sheet pages are part of the work revision; replacing the reference
  invalidates stale corrections.
- UVDoc's grid interpolation is endpoint-aligned, so a neutral grid stays
  neutral. UVDoc remains off by default and is still skipped on rectified pages.
- POSIX OCR cancellation escalates from the process group to a group kill.
- Orientation fallback uses the project language and skips missing language data.
- ZIP restore opens the original `ZipInfo` member and enforces extracted byte
  limits.
- Duplicate import hashing, repeated reference logging and the redundant RAW copy
  inside generations were removed.
- Phrase checks match words wrapped across printed lines without changing the
  text layer or hiding a genuinely absent word.

## Upgrade notes

- Existing projects reprocess affected pages once because the work revision
  changed. Original photos and previously published PDFs are untouched until a
  new run succeeds.
- If you use expected phrases, the search-preserving retry costs one extra OCR
  pass, limited to pages whose phrases were lost.
- UVDoc and the Flattener alternative were not enabled: both failed the existing
  geometry/readability checks on the real five-spread test book.

## Verification

- **100 source tests pass** with the synthetic OCR corpus and the private camera
  fixture enabled. Syntax-critical Ruff checks and the JavaScript syntax check
  pass.
- The rebuilt single-file payload passed the packaged two-page native-window
  regression (2,759/2,819 characters, originals unchanged).
- The five-spread ownCloud test book still produces ten pages. A current
  comparison measured RapidOCR 4/13 vs Tesseract 13/13 on the previously
  inspected prose terms; Auto selected Tesseract. The revised PDF rendered
  pixel-identically to the previous PDF at 150 dpi, and printed labels 10–19
  were present.
- A controlled page-18 case confirmed the before-curl retry recovered all six
  supplied phrases that the stronger warp had lost.

## Release assets

The GitHub release attaches the setup, portable ZIP and `SHA256SUMS.txt`.
Use the checksums in that release asset for the exact CI-built files.
