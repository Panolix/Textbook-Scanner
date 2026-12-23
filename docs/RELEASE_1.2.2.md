# Textbook Scanner v1.2.2

The Camera tab now uses Fuji Tether 1.1.1. This update improves camera settings restoration, preview responsiveness and protection against duplicate shots after transfer errors.

- If the shutter may have fired, capture pauses. Check the camera and the folder shown in the Camera tab. When a completed transfer is available, **Recover last photo** retries saving the original without firing the shutter. The retained copy stays in its recovery folder.
- Recovery is tied to the original book, folder and exposure. Switch back to that book before retrying. A recovered page marks the book for import.
- If the transfer was incomplete, inspect the camera and retained files manually. After verifying them, **Clear hold without recovery** allows another shot. Auto-capture stays off until you enable it again. Resolve the hold before quitting the app; the retry controls are session-specific.
- Full-resolution JPEG and JPEG+RAF capture, live document checks, OCR, dewarping and PDF quality settings are unchanged.
