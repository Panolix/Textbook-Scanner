# Textbook Scanner v1.1.10

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Patch notes - faster splash appearance and macOS duplicate-launch focus

This release shows the desktop splash before loading the server application and brings duplicate-launch focus to macOS. Models, OCR, layout, dewarp, preprocessing, PDF output, detection thresholds, quality settings, the web UI and the fuji-tether engine are unchanged from v1.1.9.

- **Splash window first, server import behind it.** `desktop.py` now creates the native window with the splash HTML before importing `textbook_scanner.main` (FastAPI app, routes and pipeline) and starting uvicorn. The splash therefore paints without waiting for the heavy server import (measured at ~0.3 s warm to ~0.9 s cold from source on Apple Silicon before this change). `requests` and `uvicorn` are imported only on the paths that use them, so duplicate launches also exit faster. The server app is imported in the webview boot thread, the pre-acquired data-folder lock behavior is unchanged, and browser-mode/browser-fallback still start the same server path.
- **macOS duplicate launch focuses the existing app.** On macOS the first desktop instance writes its PID to `desktop.pid` next to `app.lock`. A duplicate launch reads it and activates that exact process through AppKit's `NSRunningApplication` (an `osascript` JXA call; no Accessibility or Apple Events permission needed), retrying briefly while the first instance is still showing its splash. Windows keeps its existing `FindWindowW` focus behavior; Linux exits quietly.
- **No processing, model, UI or quality changes.** No models, OCR/layout/preprocessing settings, output formats, dependencies, pins or eager model verification changed. Nothing is deferred except module-import ordering on the desktop startup path; every feature and check runs exactly as before.
- **Tests and checks:** source suite 303 tests OK (skipped=5) on macOS arm64, `uv tool run ruff check src tests desktop.py` clean, and a browser-mode startup smoke run passed. New regression tests cover the macOS PID activation/cleanup and verify the splash window is created before the server app import. Packaged installers are built by the tag workflows.

## Installers

- Windows x64: `TextbookScanner-1.1.10-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.1.10_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.1.10_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.

## Upgrade notes

No configuration or data migration is required. Existing books, `data/` and `projects/` are preserved by install and uninstall.
