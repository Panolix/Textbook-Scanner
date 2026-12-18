# Textbook Scanner v1.0.0

Textbook Scanner turns photos of textbook pages into clean, searchable PDFs offline on Windows, macOS and Linux.

## Highlights

- Book workflow from setup and processing through review to a searchable PDF with clickable bookmarks, a text sidecar and optional Markdown.
- Review tools for flagged pages, rotation, side-by-side OCR comparison, margin/corner re-cropping and spread-split overrides.
- Built-in camera capture powered by the bundled `fuji-tether` engine, with connection modes, live readiness checks and optional auto-capture.
- Geometry and cleanup tools for curved pages, gutters, curl, uneven lighting, glare and orientation.
- Offline OCR with RapidOCR (PP-OCRv6), platform acceleration where available and optional Tesseract 5.
- Original photos are never modified or deleted, cached pages survive restarts, and backups are checksum-verified.

## Patch notes — camera detection, hand guard, packaging

- **Automatic single-page vs. spread detection.** The live document analyzer now recognises a centered single page or cover versus a wide two-page spread from what the camera sees, running spine detection automatically for open books. The manual **Spread mode** checkbox has been removed from the Camera tab; capture sessions always use automatic detection, and new camera books default to split-spread processing that still keeps centered single covers unsplit.
- **Overlays and checks only when a page is really there.** Live page/spine overlays and readiness checks appear only while the target page is confidently detected. Setting up, moving the camera or pointing it at a non-book scene stays clear, with neutral checks and a “Point the camera at the open book” hint. A document presence gate (DocQuadNet confidence, area/coverage checks, 3-frame confirmation, 2-frame release and quad-jump reset) runs inside the detection plugin.
- **Fewer false hand warnings.** The bundled document detection plugin now ignores tiny, high-texture skin-range patches confined to the outer page margin (such as punched binder holes or plastic-sleeve/desk edges) while continuing to detect real fingers and hands. This fixes the false **Hand: Hand in frame** warning on a single sheet inside a punched sleeve.
- **VPN-safe Wi-Fi discovery.** Raw Wi-Fi discovery now prefers the host’s local LAN address over a VPN/tunnel default route, so Fujifilm cameras on the local network are still found while a VPN is active.
- **macOS Local Network permission.** The macOS app bundle now declares `NSLocalNetworkUsageDescription` in its Info.plist, so macOS prompts for Local Network access when the app uses Wi-Fi camera discovery; click **Allow** on first Wi-Fi use (or enable Textbook Scanner under System Settings → Privacy & Security → Local Network).
- **More robust macOS DMG packaging.** DMG builds retry `hdiutil detach` and fall back to a forced detach if Finder or Spotlight briefly holds the mounted volume, avoiding intermittent “Resource busy” release failures. The DMG keeps the custom volume icon, adaptive dark/light background and drag-to-Applications layout; macOS builds remain Apple Silicon-only.
- Updated the bundled `fuji-tether` 1.0.0 wheel with the generic overlay presence contract, document presence gating, margin hand-guard fix and VPN-safe Wi-Fi discovery.

## Installers

- Windows x64: `TextbookScanner-1.0.0-windows-x64-setup.exe`
- macOS (Apple Silicon): `TextbookScanner_1.0.0_arm64.dmg`
- Linux x64 (Debian/Ubuntu): `TextbookScanner_1.0.0_amd64.deb`

Builds are unsigned or ad-hoc signed, so Windows SmartScreen and macOS Gatekeeper may ask for confirmation on first launch. See the README for platform notes.
