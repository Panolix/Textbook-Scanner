# Release 0.3.4 — Pincushion dewarp fix, supersampled sharpness, titled PDFs, output settings & book cleanup

Released 2026-12-11. Builds on `0.3.3` with a geometry overhaul eliminating multi-column dewarping pincushion distortion, supersampled curl correction with edge-selective typography clarity, book-titled PDF output names, a global output folder Settings view with native **Save PDF…**, and safe book project deletion.

## Highlights

- **Joint Schur-complement dewarping — no more multi-column pincushion (`pipeline/smart_dewarp.py`).**
  - Replaced per-line narrow-column quadratic extrapolation (`q2 * (gx^2 - 1)`) with a global joint surface solver over 4 unit-peak border-anchored horizontal bases (symmetric arch, antisymmetric cubic, and left/right localized gutter-fold modes), projecting out each line's own straight baseline (`[1, gx]`).
  - Eliminated the `-89 px` to `-116 px` center header pincushion arches on 2- and 3-column Cornelsen spreads while reducing residual baseline curl (`DSCF4540`: `1.92 -> 0.73`, `DSCF4510`: `3.26 -> 1.79`, `IMG_6582`: `5.09 -> 2.26`).
- **Supersampled dewarping & uniform typography crispness (`pipeline/preprocess.py`, `templates/project.html`).**
  - Moved `fit_to_page()` *after* `smart_dewarp_page()` so curled pages are unwarped at full native camera resolution (~`412–419 DPI`) before `INTER_AREA` downsampling to `300 DPI`.
  - Added `restore_text_crispness()` (soft-cored Y-channel edge clarity) so flat rectified pages match unwarped pages cleanly without amplifying halftone screens, paper grain, or color noise.
  - Added a `300 DPI standard · 400 DPI for fine print/maps` hint under **Resolution (DPI)**.
- **Book-title PDF filenames (`db.py`, `routes/projects.py`, `templates/project.html`).**
  - Added `safe_filename()` / `pdf_filename_for()` so finished outputs display and download as `<Book Title>.pdf` (alongside editable **Title** and **Author / publisher** fields in **1. Book setup & options**).
- **Global Output Settings & native `Save PDF…` (`templates/settings.html`, `desktop_bridge.py`, `pipeline/ocr.py`, `static/app.js`).**
  - Added a topbar **Settings** page (`/settings`) to configure a **Default finished PDF folder** (using the native folder picker). When set, finished OCR runs automatically copy `<Book Title>.pdf` there (`_export_finished_pdf()`).
  - Added a **Save PDF…** button (`DesktopAPI.save_pdf` native Windows Save As dialog in desktop mode; direct download fallback in browsers) and expanded `DesktopAPI.open_folder` to open either project folders or the configured export folder safely.
- **Delete old book projects (`routes/projects.py`, `db.py`, `templates/index.html`, `templates/project.html`).**
  - Added **Delete** actions on the Home list and inside **1. Book setup & options** (with confirmation prompts, active-job guards, and `PROJECTS_DIR`-scoped cleanup that never touches original camera folders).

## Verification

- `uv lock`, `uvx ruff check src tests desktop.py`: **All checks passed**.
- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`: **139/139 tests pass** (`3` hardware/optional skipped).
