# Release 0.2.4 — soft flatbed lighting

Released 2026-12-07. Local Windows, CPU, offline. Adds per-page soft illumination leveling so handheld book photos have clean, even paper lighting while keeping natural tones, illustrations, and full shadow detail.

## Highlights

- **Soft Flatbed lighting (`level_lighting`, on by default).** Estimates a smooth low-frequency paper surface from bright, low-saturation pixels and gently levels uneven room lighting and corner shading (`strength=0.75`, `target_white=242`, no black-point clipping) while preserving saturated color maps, diagrams, and photos.
- **White-sheet safe.** Automatically skipped whenever a full spatial white-sheet flatfield already ran (`flatfield` flag), and applied cleanly when no white sheet is used or when a handheld white sheet only provided global white balance (`reference_wb_only`).
- **Configurable per book.** Available as **Level uneven lighting (soft flatbed)** under **More processing & OCR options** and tracked in the preprocessing cache revision and project backups.

## Verification

- **108/108 source tests pass** (corpus + private camera fixture enabled), including unit and pipeline tests for illumination leveling, color/shadow preservation, flatfield skip precedence, and settings persistence.
- **Real five-spread benchmark (`ownCloud\Test` + white-sheet reference):** verified clean flatbed lighting, `10/10` `orientation_checked`, `13/13` expected-phrase retention, and untouched original SHA-256 hashes.
- **Checks:** `ruff check --select E9,F` passes on all modified modules.
