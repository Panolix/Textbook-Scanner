# Textbook Scanner v1.2.1

## Import and review

- Adding missing spreads keeps left and right pages together. Reimport preserves manual ordering and carries edits across unambiguous photo renames.
- When you add photos to the same folder, earlier captures missing from that folder stay in the book using their archived originals. To intentionally remove absent pages, select **Replace active pages from the source folder** and use **Import photos only**. Choosing a different source folder also replaces the active selection.
- Camera preview respects the book’s split setting. A white-sheet reference selected after import is excluded from the PDF.
- Multi-page TIFFs now stop import with an explanation. Export each frame as a separate image before importing.
- Retrying a failed page or resetting manual corners preserves import geometry. **Skip curl correction** also applies to UVDoc. Review flags now highlight unresolved edge clipping and clear stale approvals when images change or new issues appear.

## OCR and exports

- OCR recovery fits the pre-correction image into the original PDF page dimensions without stretching it.
- **Compare OCR** saves pending options and calibration before running and uses the same expected-phrase checks as publication.
- Improved German and English line-break handling in plain text and Markdown, including coordinated expressions and compounds. Page preview recognizes standard form-feed separators.
- Automatic exports preserve competing files and warn when the saved copy has changed or disappeared.

## Backups, performance and upgrades

- Backup export checks geometry, supported files and restore limits before publishing the ZIP. Other books can remain in use while the archive is created.
- Bulk approval uses one database transaction. SyntheticDoc avoids an extra full-resolution grid copy. Shutdown waits for tracked processing workers before releasing the application lock.
- Existing PDFs remain available. The first processing run after upgrading may rebuild cached pages and refresh older text exports to apply the fixes and record checksums.

## Quality checks

On a 22-page photographic sample processed on Apple Silicon, all 300 DPI PDF renders, extracted PDF text, page dimensions, labels and 90 bookmarks matched v1.2.0. The comparison covered dense columns, illustrations, rotated layouts and lifted pages.
