# Release 1.6.3 - Deep-audit fixes, fuji-tether 0.3.10, packaging hardening

Textbook Scanner 1.6.3 applies the December 2026 deep-audit fixes across the
local app and the bundled `fuji-tether` runtime, refreshes dependencies, and
hardens packaging and installer builds. OCR, layout, dewarp, preprocessing
thresholds, spine detection, and full-frame capture behavior are unchanged.

## Changes

- **Bundled `fuji-tether` 0.3.10:** pure-Python wheel `fuji_tether-0.3.10-py3-none-any.whl` (SHA-256 `9ac559ae4d754e4839913cc089ed8a3669f7da3a33daf4a71255550575058d16`) includes local HTTP API CSRF/Origin/Host validation, model download path + doctor fixes, capture-folder/gap/error handling fixes, bounded recovery loops, global camera-loop error handling, and packaging/build hardening. Document/book detection and raw transport protocols remain unchanged.
- **Data and state integrity:** status updates no longer downgrade higher-priority pending states (`needs_import` / `needs_preprocess`); source-folder changes with identical filenames trigger re-import; re-imports do not carry stale processed/approval flags across import-config changes; manual page-corner flags are cleaned up correctly on reprocess/reset.
- **Shutdown safety:** active jobs stay in a running state until manifest finalization completes, and the app lock waits for actual worker completion before release.
- **Security:** restored backups reject unexpected files (e.g. HTML under `out/`); output and page-image routes restrict media types; malformed backup manifests return HTTP 400; security headers (`X-Frame-Options: DENY`, CSP `frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`) are sent; `/healthz` provides a lightweight startup probe.
- **OCR/export robustness:** failed OCR publication rollback restores the previous Markdown export; damaged layout models are re-verified/repaired; neural-unwarp pages participate in pre-curl OCR retry; figure-title Markdown whitespace is normalized; comparison inputs are validated before heavy stages; single-region semantic labels are preserved for bookmarks/Markdown.
- **Camera/UI:** leaving the Capture tab stops the camera session; snap captures serialize with job edits; auto-capture folder state is cleared when no book is selected; white-sheet calibration failures are surfaced before starting a job.
- **Other fixes:** URL-safe/Windows-reserved filenames; safer mesh edge guard; installed-wheel data path fallback; `pytest` collection scoped to `tests/`; script modules no longer execute on import; bundle inputs explicitly include dynamic runtime dependencies; macOS app signing/plist and AppImage SHA-256 verification; release workflow write permissions scoped to publishing jobs.
- **Dependencies:** `fastapi 0.168.3`, `ocrmypdf 17.15.1`, `rapidocr 3.10.1`, `pypdf 7.4.1`, `python-multipart 0.0.36`, `uvicorn 0.58.0`, `httpx2 2.18.1`, `pikepdf 10.18.4`, `uv_build 0.14.0`; CI uv updated to 0.14.0.
- **Unchanged:** OCR/layout/dewarp/preprocess algorithms and thresholds, spine detector, raw Wi-Fi/USB/WPD transport protocols, no Fujifilm SDK runtime used, and untouched full-frame camera originals.

## Verification

- **fuji-tether:** `pytest -q` **367 passed**; `ruff check src tests scripts` clean.
- **Textbook-Scanner:** full suite with the rebuilt bundled `fuji_tether-0.3.10` wheel → **244 tests OK, 5 skipped**; `ruff check src tests scripts desktop.py` clean; `uv lock --check` passes and the bundled wheel hash matches `uv.lock`.
- **Release automation:** pushing tag `v1.6.3` runs the Windows installer/portable ZIP workflow and the macOS arm64 DMG + Linux `.deb`/`.AppImage`/`.rpm`/tarball workflow; they attach assets to the published `v1.6.3` GitHub release when builds complete.
