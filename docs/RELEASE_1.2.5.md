# Textbook Scanner 1.2.5

- Fixed root `rem` inflation by setting `html { font-size: 14px; }`, bringing headings, hints, labels, and badges back to their intended scale.
- Unified button and input typography/heights: `.btn`, `input`, and `select` at `32px / 13px`; `.btn-sm` and `.topbar nav a` at `13px`; top bar at `50px`; scrollbars at `7px`.
- Raised sub-`11px` micro labels to the `11px` floor and switched `textarea` focus rings to clean border shifts.
- Unified modals (`14px` radius, `1px` border on `.review-dialog`), replaced `#preview-modal` text `Close` and `.flash-close` raw `×` with crisp vector SVG `×` icons, and updated inner preview panels to `10px` radius.
- Aligned `.badge` status pills (Option A: `22px / 999px / 11.5px / 500`, `6px` dot, `1px` tinted border) and `.pill` metadata chips (`22px / 5px / 11.5px / 500`).
- Normalized button casing in `capture.html` to sentence case (`Start preview`, `Capture page`, `Create & select`).
