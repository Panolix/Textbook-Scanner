# Third-Party Components & Licenses

Textbook Scanner itself is licensed under CC BY-NC-SA 4.0 (see `LICENSE` and
`NOTICE`). The following third-party components are used at runtime or are
bundled in release builds. They remain under their respective upstream
licenses and notices.

## Fonts

### Inter
- Copyright © 2016 The Inter Project Authors (https://github.com/rsms/inter)
- License: SIL Open Font License 1.1 — <https://openfontlicense.org>
- Bundled file: `src/textbook_scanner/static/fonts/InterVariable.woff2`
- Full license text: `src/textbook_scanner/static/fonts/LICENSE.txt`

## Models and Data

### RapidOCR / PP-OCRv6
- Project: RapidOCR — <https://github.com/RapidAI/RapidOCR>
- License: Apache License 2.0 — <https://www.apache.org/licenses/LICENSE-2.0>
- Bundled models:
  - `PP-OCRv6_det_small.onnx`
  - `PP-OCRv6_rec_medium.onnx`
- Source: RapidOCR ModelScope v3.10.0 repository pinned in
  `src/textbook_scanner/models.json`. The PP-OCR model family is published by
  PaddlePaddle/PaddleOCR under Apache License 2.0.

### PP-DocLayoutV4
- Model: `PP-DocLayoutV4.onnx`
- Project: PaddlePaddle — <https://huggingface.co/PaddlePaddle/PP-DocLayoutV4_onnx>
- License: Apache License 2.0 — <https://www.apache.org/licenses/LICENSE-2.0>
- Pinned by SHA-256 in `src/textbook_scanner/models.json`.

### fuji-tether Camera-tab live-vision models (optional live framing aids)
- Models (bundled in packaged release builds, pinned by SHA-256 in `src/textbook_scanner/models.json`):
  - `palm_detection_mediapipe_2023feb.onnx` (BlazePalm palm detector, ~3.9 MB)
  - `handpose_estimation_mediapipe_2023feb.onnx` (MediaPipe 21-landmark HandPose, ~4.1 MB)
  - `docquadnet256-entropia-v4.onnx` (DocQuadNet-256 EntropIA v4 page-corner fallback, ~13.3 MB)
- Sources: OpenCV Zoo MediaPipe models (`https://huggingface.co/opencv/palm_detection_mediapipe`, `https://huggingface.co/opencv/handpose_estimation_mediapipe`) and DocQuadNet-256 EntropIA (`https://huggingface.co/agusnieto77/docquadnet-256-entropia`, original MakeACopy `https://github.com/egdels/makeacopy`).
- License: Apache License 2.0 — <https://www.apache.org/licenses/LICENSE-2.0>
- Used only for live Camera-tab guidance/gating; absent models fall back to the heuristic hand guard and classical page segmentation.

### SyntheticDoc high-resolution dewarping model
- Upstream project: SyntheticDoc - <https://igl.ethz.ch/projects/SyntheticDoc/>
- Upstream license: MIT License (project repository and checkpoint release as published by ETH Zurich / SyntheticDoc authors).
- Bundled export: `SyntheticDoc_highres_121x177.onnx`, exported to ONNX from the MIT-licensed
  `highres_121x177.ckpt` checkpoint for 2D backward-grid page unwarping. Pinned by SHA-256 in
  `src/textbook_scanner/models.json` and distributed as a pinned model asset release.

### UVDoc / grid ONNX export
- Upstream project: UVDoc — <https://github.com/tanguymagne/UVDoc>
- Upstream license: MIT License — <https://github.com/tanguymagne/UVDoc/blob/main/LICENSE>
- Bundled export: `UVDoc_grid.onnx` + `UVDoc_grid.onnx.data` from
  <https://huggingface.co/fredcallagan/uvdoc-grid-onnx> (pinned commit in
  `src/textbook_scanner/models.json`).
- Note: the upstream UVDoc project is MIT-licensed; the third-party ONNX export
  card labels the export Apache-2.0. Retain the upstream MIT notice and verify
  artifact provenance before redistributing modified builds.

### Tesseract language data
- Project: Tesseract OCR — <https://github.com/tesseract-ocr/tesseract>
- License: Apache License 2.0 — <https://www.apache.org/licenses/LICENSE-2.0>
- Bundled data:
  - `deu.traineddata` and `osd.traineddata` from tessdata_best
  - `eng.traineddata` from tessdata_fast
- Tesseract the executable is not bundled and is an optional external install.

## Engines and Libraries

| Component | License | Source |
| --- | --- | --- |
| Python | PSF License | <https://www.python.org/> |
| `fuji-tether` (bundled Camera-tab engine wheel, 0.3.4) | CC-BY-NC-SA-4.0 (same author); pinned Apache-2.0 live-vision models bundled in apps | See bundled wheel `licenses/` (LICENSE, NOTICE, THIRD_PARTY_LICENSES.md) |
| OpenCV (`opencv-python-headless`) | Apache-2.0 | <https://opencv.org/> |
| OCRmyPDF | MPL-2.0 | <https://github.com/ocrmypdf/OCRmyPDF> |
| ONNX Runtime (`onnxruntime-directml` / `onnxruntime`) | MIT | <https://github.com/microsoft/onnxruntime> |
| Pillow | MIT-CMU | <https://python-pillow.org/> |
| img2pdf | LGPL-3.0 | <https://gitlab.mister-muffin.de/josch/img2pdf> |
| pypdf | BSD-3-Clause | <https://github.com/py-pdf/pypdf> |
| pypdfium2 / PDFium | BSD-3-Clause / Apache-2.0 and dependency licenses | <https://github.com/pypdfium2-team/pypdfium2> |
| pikepdf | MPL-2.0 | <https://github.com/pikepdf/pikepdf> |
| pywebview | BSD-3-Clause | <https://github.com/r0x0r/pywebview> |
| pyobjc (macOS, optional platform dependency) | MIT | <https://github.com/ronaldoussoren/pyobjc> |
| QtPy (Linux native-window extra) | MIT | <https://github.com/spyder-ide/qtpy> |
| PySide6 / Qt 6 / Qt WebEngine (Linux native-window extra) | LGPL-3.0 (or GPL-3.0 / commercial) | <https://doc.qt.io/qtforpython-6/> |
| FastAPI | MIT | <https://fastapi.tiangolo.com/> |
| Uvicorn | BSD-3-Clause | <https://www.uvicorn.org/> |
| Jinja2 | BSD-3-Clause | <https://jinja.palletsprojects.com/> |
| NumPy | BSD-3-Clause and dependency licenses | <https://numpy.org/> |
| Pydantic | MIT | <https://docs.pydantic.dev/> |
| pythonnet | MIT | <https://github.com/pythonnet/pythonnet> |
| Requests | Apache-2.0 | <https://requests.readthedocs.io/> |
| python-multipart | Apache-2.0 | <https://github.com/Kludex/python-multipart> |

All Python dependency versions are pinned in `uv.lock`; their license metadata
and applicable license files are collected into the PyInstaller build where
available.

## Qt / PySide6 (Linux native window)

The optional Linux `linux-native` extra and Linux native-window builds use
PySide6, Qt 6 and Qt WebEngine under the GNU Lesser General Public License v3
(LGPL-3.0; also available from The Qt Company under GPL-3.0 or commercial
terms). See `packaging/qt-linux-notice.txt` for copyright/source references.
A copy of the LGPL-3.0 text is in `packaging/licenses/LGPL-3.0.txt` and is
bundled as `docs/licenses/LGPL-3.0.txt` in Linux builds. Qt libraries are
bundled as replaceable shared libraries. Windows and macOS builds do not
bundle PySide6/Qt; they use the system WebView2 / WKWebView frameworks.

## Microsoft WebView2

The installer includes Microsoft's signed WebView2 Evergreen bootstrapper.
The Runtime is distributed and serviced by Microsoft under its own terms:
<https://developer.microsoft.com/microsoft-edge/webview2/>

## Release Contents

No user textbook images, project database, scans, or personal data are bundled
in release assets.
