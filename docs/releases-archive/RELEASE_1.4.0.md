# Release 1.4.0 — Optional Fujifilm Camera Capture & Upgraded Spine Detection

## Highlights

### 1. Optional Fujifilm Camera Capture (`Camera` tab)
- Added a native **Camera Capture** view (`/capture`) powered by [`fuji-tether`](https://github.com/Panolix/fuji-tether), matching Textbook Scanner's dark theme, Inter typography, and card layout.
- Supports a unified **Connection** selector (**USB-C Tether**, **Wi-Fi Tether**, **HDMI Capture**, and **Auto**), **Refocus before every capture** toggle, and **JPG Fine**, **RAW (.RAF)**, and **RAW + JPG Fine** capture formats.
- Live preview canvas overlay renders detected page borders and spread spine lines in real time alongside 6 live checks (**Page**, **Focus**, **Light**, **Steady**, **Hands**, **Glare**), **Focus**, **Capture Page**, and **Auto-Capture**.
- Explicit **Create new book** / **Add to existing book** workflow saves untouched full-frame originals directly into the book's photo folder (`source_dir`), then **Import & Process** launches the canonical full-resolution Textbook Scanner pipeline.
- Cross-platform: bundled in Windows, macOS (Universal arm64 + x86_64), and Linux (`.deb`, `.AppImage`, `.rpm`, `.tar.gz`) builds, with graceful fallback if `fuji-tether` is omitted.

### 2. Upgraded Spread Spine Detection (`page_boundary.py`)
- `_fit_gutter_line` now delegates weak-valley flat/bright spreads to `fuji_tether.analysis._spine_detect` (`ink_gap` whitespace-balance + multi-height band scoring).
- Eliminates text-column tilt errors (up to 4.4%) on bright spreads while keeping Textbook Scanner's curved `BoundaryCurves` precision on curved and illustrated pages (benchmark MAE `0.0061` -> `0.0032` across 19 real spreads).

### 3. UI & Accessibility Polish
- Switched input/button focus outlines to `:focus-visible` so mouse clicks on buttons and checkboxes no longer leave persistent focus rings.
- Fixed checkbox sizing in `.capture-auto-pill` and `#chk-spreads`, and added safe JSON/text error reporting in the capture view.
