# Release 0.3.2 — Higher-accuracy PP-OCRv6_rec_medium recognition model

Released 2026-12-11. Builds on `0.3.1` by upgrading bundled text recognition across the OCR pipeline, orientation scorer, and curl readability guard from `PP-OCRv6_rec_small` to `PP-OCRv6_rec_medium`.

## Highlights

- **Flagship `PP-OCRv6_rec_medium` recognition across the pipeline (`models.json`, `ocr_layout.py`, `pipeline/ocr.py`, `pipeline/orientation.py`, `pipeline/smart_dewarp.py`).**
  - Replaced bundled `PP-OCRv6_rec_small.onnx` (`~24 MB`) with pinned `PP-OCRv6_rec_medium.onnx` (`76.6 MB`, SHA-256 `eef444829dbbe18d7fea59a3f6eb75647518d2b3a9568d27c92e42940204894b`) paired with `PP-OCRv6_det_small.onnx`.
  - Added shared `bundled_rapidocr_rec_type()` resolution in `models.py` so OCRmyPDF's RapidOCR engine config, RapidOCR orientation scoring, and `smart_dewarp` readability guard all use `PP-OCRv6_rec_medium` offline cleanly (while preserving graceful `rec_small` compatibility if an older model directory is present).
  - Improves recognition confidence on dense 6pt bibliographies, tight German umlauts (`äöüÄÖÜß`), and textbook typography without changing PDF word bounding boxes or requiring a heavyweight PyTorch runtime.

## Verification

- **Static & full test suite:** `uv lock`, `ruff check src tests desktop.py`, and `134/134` unit, corpus, layout, calibration, and spread-regression tests pass (`TEXTBOOK_SCANNER_CORPUS=1`, `TEXTBOOK_SCANNER_REGRESSION=1`, `67.716s`) with only `PP-OCRv6_det_small.onnx` and `PP-OCRv6_rec_medium.onnx` installed.
- **5-page difficult Cornelsen benchmark (DirectML GPU):** `98.82%–99.65%` average recognition confidence (`+0.27%` over `rec_small`), `21,692` extracted chars, and all `211/211` umlauts exact.
