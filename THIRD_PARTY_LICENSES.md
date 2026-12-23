# Third-Party Components & Licenses

Textbook Scanner itself is licensed under CC BY-NC-SA 4.0 (see `LICENSE` and
`NOTICE`). The following third-party components are used at runtime or are
bundled in release builds. They remain under their respective upstream
licenses and notices.

Full license texts for the bundled third-party components are in
[`packaging/licenses/`](packaging/licenses/) and are copied into
`docs/licenses/` in every release build. At build time
`scripts/bundle_inputs.py` also collects each installed Python distribution's
license metadata and license files into `docs/licenses/python/` and writes
`python-stack-lock.txt`.

## Fonts

### Inter
- Copyright © 2016 The Inter Project Authors (https://github.com/rsms/inter)
- License: SIL Open Font License 1.1 — <https://openfontlicense.org>
- Bundled file: `src/textbook_scanner/static/fonts/InterVariable.woff2`
- Full license text: `src/textbook_scanner/static/fonts/LICENSE.txt`

## Models and Data

### RapidOCR / PP-OCRv6
- Project: RapidOCR — <https://github.com/RapidAI/RapidOCR>
- License: Apache License 2.0 — `packaging/licenses/Apache-2.0.txt`
- Upstream model copyright: Baidu and/or the PaddleOCR rights holders
- Bundled models:
  - `PP-OCRv6_det_small.onnx`
  - `PP-OCRv6_rec_medium.onnx`
- Source: RapidOCR ModelScope v3.10.0 repository pinned in
  `src/textbook_scanner/models.json`. The PP-OCR model family is published by
  PaddlePaddle/PaddleOCR under Apache License 2.0.

### PP-DocLayoutV4
- Model: `PP-DocLayoutV4.onnx`
- Project: PaddlePaddle — <https://huggingface.co/PaddlePaddle/PP-DocLayoutV4_onnx>
- License: Apache License 2.0 — `packaging/licenses/Apache-2.0.txt`
- Pinned by SHA-256 in `src/textbook_scanner/models.json`.

### fuji-tether Camera-tab live-vision models (optional live framing aids)
- Models (bundled in packaged release builds, pinned by SHA-256 in `src/textbook_scanner/models.json`):
  - `palm_detection_mediapipe_2023feb.onnx` (BlazePalm palm detector, ~3.9 MB)
  - `handpose_estimation_mediapipe_2023feb.onnx` (MediaPipe 21-landmark HandPose, ~4.1 MB)
  - `docquadnet256-entropia-v4.onnx` (DocQuadNet-256 EntropIA v4 page-corner fallback, ~13.3 MB)
- Sources: OpenCV Zoo MediaPipe models (`https://huggingface.co/opencv/palm_detection_mediapipe`, `https://huggingface.co/opencv/handpose_estimation_mediapipe`) and DocQuadNet-256 EntropIA (`https://huggingface.co/agusnieto77/docquadnet-256-entropia`, original MakeACopy `https://github.com/egdels/makeacopy` — Apache-2.0).
- License: Apache License 2.0 — `packaging/licenses/Apache-2.0.txt`
- Used only for live Camera-tab guidance/gating; absent models fall back to the heuristic hand guard and classical page segmentation.

### SyntheticDoc high-resolution dewarping model
- Upstream project: SyntheticDoc — <https://igl.ethz.ch/projects/SyntheticDoc/>,
  <https://github.com/tanguymagne/SyntheticDoc>
- Upstream license: MIT License, Copyright (c) 2026 Tanguy MAGNE —
  `packaging/licenses/MIT-SyntheticDoc.txt`
- Bundled export: `SyntheticDoc_highres_121x177.onnx`, exported to ONNX from the
  `highres_121x177.ckpt` checkpoint for 2D backward-grid page unwarping. Pinned
  by SHA-256 in `src/textbook_scanner/models.json` and distributed as a pinned
  model asset release. The upstream copyright and MIT notice are included with
  the bundled model.

### UVDoc / grid ONNX export
- Upstream project: UVDoc — <https://github.com/tanguymagne/UVDoc>
- Upstream license: MIT License, Copyright (c) 2023 Tanguy MAGNE —
  `packaging/licenses/MIT-UVDoc.txt`
- Bundled export: `UVDoc_grid.onnx` + `UVDoc_grid.onnx.data` from
  <https://huggingface.co/fredcallagan/uvdoc-grid-onnx> (pinned commit in
  `src/textbook_scanner/models.json`). The export repository is tagged
  Apache-2.0; both upstream MIT and the export's Apache-2.0 terms are
  permissive, and the upstream MIT notice is retained.

### Tesseract language data
- Project: Tesseract OCR — <https://github.com/tesseract-ocr/tesseract>
- License: Apache License 2.0 — `packaging/licenses/Apache-2.0.txt`
- Bundled data:
  - `deu.traineddata` and `osd.traineddata` from tessdata_best
  - `eng.traineddata` from tessdata_fast
- Tesseract the executable is not bundled and is an optional external install.

## Engines and Libraries

| Component | License | Source |
| --- | --- | --- |
| Python | PSF License | <https://www.python.org/> |
| `fuji-tether` (bundled Camera-tab engine wheel, 1.1.0) | CC-BY-NC-SA-4.0 (same author); pinned Apache-2.0 live-vision models bundled in apps | See bundled wheel `licenses/` (LICENSE, NOTICE, THIRD_PARTY_LICENSES.md) |
| OpenCV (`opencv-python-headless`) | Apache-2.0 (OpenCV), MIT (packaging) | <https://opencv.org/> |
| OCRmyPDF | MPL-2.0 | <https://github.com/ocrmypdf/OCRmyPDF> |
| `fpdf2` (required by OCRmyPDF, 2.9.0) | LGPL-3.0-only | <https://github.com/py-pdf/fpdf2> |
| `img2pdf` (0.6.3) | LGPL-3.0 | <https://gitlab.mister-muffin.de/josch/img2pdf> |
| `uharfbuzz` | Apache-2.0 | <https://github.com/harfbuzz/uharfbuzz> |
| ONNX Runtime (`onnxruntime-directml` / `onnxruntime`) | MIT | <https://github.com/microsoft/onnxruntime> |
| Pillow | MIT-CMU | <https://python-pillow.org/> |
| pypdf | BSD-3-Clause | <https://github.com/py-pdf/pypdf> |
| pypdfium2 / PDFium | BSD-3-Clause / Apache-2.0 and dependency licenses | <https://github.com/pypdfium2-team/pypdfium2> |
| pikepdf | MPL-2.0 | <https://github.com/pikepdf/pikepdf> |
| pywebview | BSD-3-Clause | <https://github.com/r0x0r/pywebview> |
| pyobjc (macOS, optional platform dependency) | MIT | <https://github.com/ronaldoussoren/pyobjc> |
| QtPy (Linux native-window extra) | MIT | <https://github.com/spyder-ide/qtpy> |
| PySide6 / Qt 6 / Qt WebEngine (Linux native-window extra) | LGPL-3.0 (or GPL-3.0 / commercial) | <https://doc.qt.io/qtforpython-6/> |
| RapidOCR | Apache-2.0 | <https://github.com/RapidAI/RapidOCR> |
| FastAPI | MIT | <https://fastapi.tiangolo.com/> |
| Starlette / Uvicorn | BSD-3-Clause | <https://www.starlette.io/> |
| Jinja2 | BSD-3-Clause | <https://jinja.palletsprojects.com/> |
| NumPy | BSD-3-Clause and dependency licenses | <https://numpy.org/> |
| Pydantic / pydantic-core | MIT | <https://docs.pydantic.dev/> |
| pythonnet | MIT | <https://github.com/pythonnet/pythonnet> |
| Requests | Apache-2.0 | <https://requests.readthedocs.io/> |
| python-multipart | Apache-2.0 | <https://github.com/Kludex/python-multipart> |
| certifi / tqdm | MPL-2.0 (tqdm: MPL-2.0 AND MIT) | <https://github.com/certifi/python-certifi>, <https://tqdm.github.io/> |
| PyInstaller (build-time only) | GPL-2.0-or-later with bootloader exception | <https://pyinstaller.org/> |

All Python dependency versions are pinned in `uv.lock`; their license metadata
and applicable license files are collected into the PyInstaller build under
`docs/licenses/python/` (with the exact installed list in
`python-stack-lock.txt`).

## LGPL-3.0 components (**fpdf2**, **img2pdf**, Linux Qt/PySide6)

The LGPL components are distributed under **LGPL-3.0**, with the full
LGPL-3.0 and GPL-3.0 texts bundled at `docs/licenses/LGPL-3.0.txt` and
`docs/licenses/GPL-3.0.txt`. CC BY-NC-SA 4.0 applies to Textbook Scanner's own
code only; the LGPL/MPL components remain under their own licenses and are not
restricted by it.

The LGPL libraries are shipped in replaceable form in the one-folder builds:

- `fpdf` (`fpdf2`) and `img2pdf` are collected as plain `.py` files next to
  the frozen modules (PyInstaller `module_collection_mode` `pyz+py`), not only
  inside the PYZ archive, so a modified compatible version can be dropped into
  the `_internal` directory or the application can be rebuilt from the public
  source.
- PySide6/Qt libraries on Linux are bundled as separate shared objects under
  the application folder, as described in `packaging/qt-linux-notice.txt`.
- Source for Textbook Scanner and its build scripts is available in this
  repository; the complete third-party license texts are in
  `packaging/licenses/`.

## Qt / PySide6 (Linux native window)

The optional Linux `linux-native` extra and Linux native-window builds use
PySide6, Qt 6 and Qt WebEngine under the GNU Lesser General Public License v3
(LGPL-3.0; also available from The Qt Company under GPL-3.0 or commercial
terms). See `packaging/qt-linux-notice.txt` for copyright/source references.
The LGPL-3.0 and GPL-3.0 texts are bundled as `docs/licenses/LGPL-3.0.txt`
and `docs/licenses/GPL-3.0.txt` in the build, and Qt/PySide6 licence files
found in the wheel are collected into `docs/licenses/qt/` and
`docs/licenses/python/` at build time. Qt libraries are bundled as replaceable
shared libraries. Windows and macOS builds do not bundle PySide6/Qt; they use
the system WebView2 / WKWebView frameworks.

## Microsoft WebView2

The installer includes Microsoft's signed WebView2 Evergreen bootstrapper.
The Runtime is distributed and serviced by Microsoft under its own terms:
<https://developer.microsoft.com/microsoft-edge/webview2/>

## Release Contents

No user textbook images, project database, scans, or personal data are bundled
in release assets.
