# Release 1.2.0 — Curved page geometry, stronger dewarping & manual camera re-crop

Released 2026-12-14. Feature release on `1.1.4` improving badly photographed
curved pages, spread splitting/cropping and manual repair tools across many
book formats, page sizes and backgrounds.

## Highlights

- **Curved page & spread boundary reconstruction (`pipeline/page_boundary.py`,
  `pipeline/spread.py`, `pipeline/page_geometry.py`, `pipeline/import_images.py`, `pipeline/calibration.py`).**
  - Replaced straight-edge-only page/spread assumptions with robust boundary
    curve fitting: desk-colour segmentation with brightness fallback, outward
    gradient snapping to the real paper edge, curved top/bottom/outer edges and
    a curved fold/shadow-valley spine detector (including V-cradle folds).
  - Rectifies each page with a projective homography followed by a Coons mesh
    patch, preserving full outer margins and excluding strips of the facing
    page. Straight-edged pages still use the exact legacy homography path.
  - Stores curved boundary metadata in camera geometry so white-sheet light
    references follow the same warp; older backups and straight-quad imports
    remain compatible.
- **Stronger, still-guarded dewarping (`pipeline/smart_dewarp.py`, `pipeline/dewarp.py`, `pipeline/preprocess.py`).**
  - Added a cubic vertical deformation mode for pages that bend differently at
    the top, middle and bottom, plus relaxed line-group filters so strongly
    curled text lines remain measurable.
  - Large warps can now be corrected over successive guarded passes; each pass
    still obeys the existing 3.5% mesh, regular-geometry, straightness,
    readability and native-resolution gates.
  - UVDoc is now applied to rectified pages with edge-preserving canvas
    normalization instead of zooming/cropping margins, and only after
    geometry, straightness and readability checks at analysis and native
    resolution. Strong sparse-baseline/curled pages use it automatically as a
    guarded fallback; book-level **Deep neural unwarp** and the new per-page
    **Deep neural unwarp for this page** option request it explicitly.
  - Neural candidates are computed from the pre-tone raster and the normal
    white-balance/lighting/glare steps are re-applied afterwards.
- **Four-corner camera re-crop & manual review polish (`templates/base.html`,
  `static/app.js`, `static/style.css`, `routes/pages.py`, `db.py`, `provenance.py`, `backups.py`).**
  - New **Re-crop page from camera photo** panel with four draggable, convexity-
    checked corner handles and coordinate readout. Saving rebuilds that page
    from the archived upright camera photo, clears stale trim crops, participates
    in cache identities and is preserved/validated by backups. **Use automatic
    corners** removes the override.
  - Trim percentages now apply after geometry rectification rather than
    disabling page-edge detection; the crop panel switches to the rectified
    source preview for accurate editing.
  - Review panels are mutually exclusive, the preview stage has padding so edge
    handles are not clipped, the dialog scrolls reliably on short screens, and
    the **Reset crop, corners & rotation** action clears all three overrides.
- **Tests & documentation:** Added `tests/test_curved_geometry_and_dewarp.py`
  covering curved spreads/single pages across portrait/landscape/square
  formats, cubic and multi-pass large warps, guarded synthetic neural grids,
  manual camera-corner API/preprocessing/UI hooks and reference mapping. Updated
  README, HANDOFF, HISTORY and fixture regression proportions for the full
  curved outer margins.

## Verification

- `uv lock`, `uv sync --locked`, `node --check src/textbook_scanner/static/app.js`,
  `uv run --locked ruff check src tests desktop.py`: **All checks passed**.
- `uv run --locked python -m unittest discover -s tests` with
  `TEXTBOOK_SCANNER_REGRESSION=1` and `TEXTBOOK_SCANNER_CORPUS=1`: **176 tests
  ran and passed**.
- Browser-exercised review UI in headless Chromium (open page, drag/save/reset
  corners, trim crop, split override, mutual exclusion, Escape): **no console
  or page errors**.
- Side-by-side 1.1.4 vs 1.2.0 comparison on seven real camera photos from two
  different books (coloured desk and dark mat backgrounds): curved spreads
  restored complete margins, removed facing-page strips and restored cut
  titles/inner text; left-page post-dewarp curl improved on the heavily warped
  spreads (e.g. 1.86→0.92 and 2.04→1.11 analysis px) and page 102 moved from
  skipped to guarded neural unwarp. The dark-background book was visually
  equivalent with one difficult page still conservatively flagged for review.
- Rebuilt single-file payload with PyInstaller; refreshed verified manifest;
  passed `packaged_regression.py`; built installer and portable ZIP locally
  with Inno Setup 6.7.3 and Microsoft-signed WebView2 bootstrapper; passed
  isolated installer install/upgrade/native-startup/uninstall smoke.
