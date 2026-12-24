# Textbook Scanner v1.2.4

- Fixed a bug where clicking **Continue to setup →** with both **Camera photo folder** and **Book title** empty navigated to a raw JSON error (`{"detail":"Title or source folder is required"}`). The form now shows a friendly inline validation message and focuses the folder input, and the server route redirects cleanly to `/` with an error banner as a fallback.
- Replaced `filter: brightness(1.08)` on primary button hover/focus with a solid `#52c0f2` hover color for consistent crisp text rendering across Windows, macOS, and Linux.
