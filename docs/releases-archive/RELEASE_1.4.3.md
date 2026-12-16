# Release 1.4.3 — Camera Capture Fixes & `fuji-tether` 0.2.2

## Highlights

### 1. Camera New-Book Parsing
- Fixed `POST /capture/new-book` treating mixed-case or padded spread flags (for example `"False"` or `" OFF "`) as enabled; `split_spreads` values are now trimmed and lower-cased before the off-values check (`""`, `"0"`, `"false"`, `"off"`).

### 2. `fuji-tether` 0.2.2
- Updated the bundled wheel to `0.2.2`: stale ONNX corner `last_detect_error` is now cleared at the start of each detection attempt, and the palm-model decay regression test now verifies `PALM_MODEL_DECAY_S` wiring with a distinct value.
- No changes to capture, detection, or processing behavior.

### 3. Tests & Documentation
- Added split-spread parsing regression coverage for empty, `"0"`, `"False"`, and padded `" OFF "` values.
- Updated `README.md`, `HANDOFF.md`, and the Intel macOS build script for 0.2.2.
