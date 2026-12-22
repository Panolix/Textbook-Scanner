# Textbook Scanner v1.1.11

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - third-party license notices and LGPL compliance

This release is a licensing and packaging-notes release. Models, OCR, layout, dewarp, preprocessing, PDF output, detection thresholds, quality settings, the web UI and the fuji-tether engine are unchanged from v1.1.10.

- **Full third-party license texts in every build.** All installers now ship `docs/licenses/` with the LGPL-3.0 and GPL-3.0 texts, Apache-2.0, MPL-2.0, and the SyntheticDoc and UVDoc MIT notices, alongside the existing font and Inter notices. `THIRD_PARTY_LICENSES.md` and `THIRD-PARTY-NOTICES.txt` now cover `fpdf2` (LGPL-3.0-only, pulled in by OCRmyPDF), `uharfbuzz`, the PyInstaller bootloader exception, and the updated `fuji-tether` 1.0.2 wheel version.
- **LGPL libraries shipped as replaceable files.** `fpdf` (`fpdf2`) and `img2pdf` are collected as loose `.py` modules in the one-folder `_internal` directory (PyInstaller `module_collection_mode` `pyz+py`) instead of only inside the PYZ archive, so a modified compatible version can be replaced as the LGPL requires. The Linux native build continues to bundle Qt/PySide6 as separate shared objects and now includes the GPL-3.0 text alongside the LGPL-3.0 text.
- **Python package notices collected at build time.** `scripts/bundle_inputs.py` records every installed distribution's license metadata and license files into `docs/licenses/python/` with the exact installed package list, on all platforms.
- **Model notices.** SyntheticDoc (MIT, Copyright (c) 2026 Tanguy MAGNE) and UVDoc (MIT, Copyright (c) 2023 Tanguy MAGNE) notices and the Apache-2.0 text for PP-OCRv6, PP-DocLayoutV4, MediaPipe/OpenCV Zoo, DocQuadNet-EntropIA and Tesseract language data are now shipped with the bundled models.
- **No processing, model or UI changes.** Dependency versions are unchanged from v1.1.10; the OCR/PDF pipeline, models, settings and user data remain the same. Existing books, `data/` and `projects/` are preserved.

## Installers

- Windows x64: `TextbookScanner-1.1.11-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.11_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.11_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.

## Upgrade notes

No configuration or data migration is required. Existing books, `data/` and `projects/` are preserved by install and uninstall.
