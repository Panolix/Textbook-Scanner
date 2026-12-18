# Textbook Scanner v1.0.1

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - processing pipeline quality fixes

- **Dark full-bleed page edges are no longer cut off.** On spreads where a page's outer edge meets dark full-bleed photo content (for example water or dark artwork reaching the bottom or top of the photo), the outer-edge scan could skip the real desk-to-page transition and stop at a brighter change inside the photo, cropping away a large part of the page. The scanner now also records the first background-to-content transition whose inward content is dark but clearly distinct from the background, and refits that outer side from those points when - and only when - the primary fit leaves non-background content outside the fitted edge. Already-consistent fits are untouched: in the 131-photo textbook validation set, only the affected photo changed; every other detected boundary and page aspect is identical.
- **Neural unwarp (UVDoc) can no longer trade curled lines for tilted lines.** The guarded fallback now measures text-baseline tilt before and after each candidate with a width-weighted chord-angle check and rejects any candidate that would worsen baseline tilt (`line_alignment_worse`), in addition to the existing straightness, geometry and readability checks. Pages whose only neural candidate tilted the text now keep the original image and are flagged for review. Before/after tilt values are recorded in the page's dewarp report.
- **Gentler outer-rim clarity.** Lens sharpness drops toward the camera-facing rim of each page. The clarity pass now adds a mild, soft-masked luminance-only unsharp term that ramps in smoothly over the outer 22% of the page width on the outer side only (left side of left pages, right side of right pages, both sides of single pages). The inner gutter side stays untouched, smooth paper grain is not amplified, and normal text/illustrations keep the existing clarity behaviour. Measured on the textbook set, outermost-band text acutance rises about 3-7% with no measurable noise increase.
- **New live pipeline evaluation harness.** `scripts/pipeline_live_eval.py` adds reproducible `analyze` (whole-book metrics, boundary overlays, contact sheets, PDF checks and pass/fail live checks), `ab` (side-by-side preprocessing variant comparisons) and `live-run` (isolated end-to-end run on a photo folder) commands, with automated checks for page aspect outliers, spine consistency, accepted-page evidence, curl and text-line tilt, effective DPI and PDF integrity.
- **Note for existing books:** detected page boundaries are stored at import time. To rebuild pages produced by the earlier boundary scan (for example a spread cut short at the bottom), re-import the original photos into the book and process it again. Original photos are never modified, so nothing is lost.

## Installers

- Windows x64: `TextbookScanner-1.0.1-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.0.1_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.0.1_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.
