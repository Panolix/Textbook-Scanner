# Release 0.2.0 — reliability and review

Installed single-file Windows release: **240,967,121 bytes**.
SHA-256: `6D16A1FE59132C407A7F10343BF068E3595F1D1F8D65F083BA4D70698708E782`.
The working exe matches the separately tested build; the previous release and
read-only application DB snapshot were preserved before replacement.

Distribution includes a per-user Windows installer, a portable ZIP, and
`SHA256SUMS.txt`. Installation supports a custom writable folder, detects/sets
up WebView2 only when absent, and retains book/state directories on uninstall.
See [INSTALLER.md](../INSTALLER.md) for prerequisites, data migration and verification.

The scanner remains a local, native Windows book-to-PDF tool. Image folders may
be anywhere on the machine. The location of the validation photos has no role
in the product; there is no ownCloud service, API or configuration.

## Changes

**Safety:** complete-page checks, staged imports, immutable original captures,
portable manifests, settings snapshots, duplicate-job guards, stale-output
tracking, explicit exclusions, safe PDF promotion and previous-output retention.

**Review:** native folder selection, flagged-only navigation, accessible native
dialog and keyboard controls, zoom, original/rectified/processed/curl comparison,
approval, rotation, crop, fold overrides, ordering and expected OCR phrases.

**OCR:** bounded worker counts retained, isolated cancellable worker, real progress,
non-fatal progress IPC, page-count/text validation and expected-phrase veto.
Selected-page engine comparisons keep the published PDF untouched. Text counts
and selected-word recall are not represented as overall accuracy.

**Performance:** validated per-page/assembly/OCR reuse, interrupted-job recovery,
orientation checked once per imported spread, bounded log reads, and versioned
image files that can remain open during a new run. No quality threshold was
relaxed to obtain speedups; unvalidated GPU/detector/parallelism experiments were
not forced into the release.

**Portability/maintenance:** verified ZIP restore creates a new project; data-folder
instance locking and same-origin edits; pinned model checksums/revisions;
shared PyInstaller assets for both distributions; generated release manifest;
synthetic OCR ground truth and Windows CI without private textbook photos.

## Real-folder evidence

Five double-page photos plus a separate phone HDR/MPO white-sheet image were
tested in isolated state. The resulting PDF had 10 pages, correct left/right
ordering, and no calibration sheet. Source-file hashes were unchanged.

- First processing run: **122.901 s**; unchanged rerun: **1.731 s**.
- Cached work-image timestamps and final PDF hash were unchanged.
- Tesseract retained **13/13 selected words**; RapidOCR retained **7/13** at
  400 dpi on the sampled introductions. Tesseract is preferable for this sample,
  not universally superior on every book/layout.
- The missing-phrase gate prevented the weaker run from replacing the last
  successful book. Comparison itself also left the published PDF unchanged.
- Export/restore retained the book and exact original captures.

The run exposed a Windows progress-file replacement/read-lock race; a dedicated
regression now verifies that it cannot abort OCR. Separate tests cover a locked
sidecar, failed pages/re-imports, malformed restore metadata and a second server.

## Validation and limits

The full source run passed **79/79 tests**, including both private camera
regressions and the redistributable OCR corpus. The one-folder packaged build
also passed its native-window and full-pipeline fixture check (2 pages,
5,578 text characters).
The single-file release passed the full real-photo/white-sheet test in isolated
state: **10 searchable pages, 29,218 characters, all expected phrases retained**,
and every source-image hash unchanged.

The full source suite exercises real camera fixtures plus original synthetic
prose, columns/sidebar/caption and table/map-label pages. The local packaged
smoke tool checks native startup and the public workflow with isolated state.
The GitHub workflow runs on push/pull requests using the redistributable corpus;
private textbook camera fixtures remain local-only.

OCR errors and complex reading-order issues remain possible. The phrase check
can only detect omissions in supplied ground truth. Curl correction cannot
recover unseen or blurred text, and arbitrary captures still need review.
Original image processing is not claimed lossless; PDF embedding remains
lossless and original camera files are retained.
