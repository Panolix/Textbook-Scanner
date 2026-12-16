# Release 1.4.1 — Unified Wi-Fi Connection, Refocus Toggle & Faster Capture Analysis

## Highlights

### 1. Unified Camera Connection Selector (with Wi-Fi)
- Replaced separate source/transport controls in `/capture` with a single **Connection** dropdown supporting **Auto**, **HDMI + USB**, **USB-C**, **Wi-Fi (local scan)**, and **Wi-Fi (camera IP)**.
- Hardware-verified over 5 GHz Wi-Fi (`wifi_local`) with Fujifilm X-T5 live preview, AF, and full-resolution JPG Fine / RAW+JPG transfers.

### 2. Optional Refocus Toggle
- Added a **Refocus before every capture** checkbox (enabled by default for reliability).
- Unchecking it skips redundant autofocus before shutter release when camera-to-book distance is fixed, speeding up multi-page capture sessions.

### 3. Faster Frame Analysis & Refined Edge Detection
- Updated the bundled `fuji-tether` engine (`0.2.0` from `e83bdc7`) with `np.cumsum` / `np.partition` / 3-channel `cv2.remap` optimizations (`~2x` faster live frame analysis) and refined outward colored-bar page-edge sensitivity.
- Updated `README.md`, `HANDOFF.md`, and release documentation.
