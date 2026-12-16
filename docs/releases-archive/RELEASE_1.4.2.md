# Release 1.4.2 — Camera New-Book Fix, UI Polish & `fuji-tether` 0.2.1

## Highlights

### 1. Camera Capture New-Book Fix & Dual-Mode Controls
- Fixed `POST /capture/new-book` crashing with `TypeError` (`create_project()` received an unexpected `split_spreads` keyword argument); books created from `/capture` now correctly save the **2-page spread mode** toggle and default to `auto` page proportions.
- Kept **Create new book** and **Add to existing book** always visible in `/capture` (disabling **Add to existing book** with a tooltip when the library is empty, instead of hiding both controls).

### 2. UI Congruence & Layout Polish
- Prevented `"Auto (detect)"` in the **Connection** selector from wrapping/clipping in the two-column desktop layout, and widened the sidebar slightly so **Books** placeholders and action buttons stay on a single line.
- Fixed the 6-check status grid truncation in `/capture`, replaced the `wait` cursor on disabled buttons with `not-allowed`, improved disabled primary button contrast, and aligned status badge capitalization and setup copy across `/`, `/capture`, and `/projects/<id>`.

### 3. `fuji-tether` 0.2.1 & Documentation Overhaul
- Updated the bundled `fuji-tether` wheel to `0.2.1` (honors `timeout` in `gphoto2` capture polling, preserves `wired`/`local` transport aliases in settings, wires `PALM_MODEL_DECAY_S` into hand-model tracking, records `last_error` in ONNX corner detection, and avoids spawning background threads when `pywebview` is missing).
- Overhauled `README.md` across both `Textbook-Scanner` and `fuji-tether` to reflect current capabilities concisely.
