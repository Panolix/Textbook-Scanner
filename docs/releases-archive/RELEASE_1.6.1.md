# Release 1.6.1 - SDK-free macOS raw tethering

Textbook Scanner 1.6.1 removes the remaining Fujifilm SDK dependency from the
macOS camera path and refreshes the bundled `fuji-tether` runtime.

## Changes

- **SDK-free macOS USB/Wi-Fi:** camera control now relies exclusively on
  host-side raw PTP transports - ImageCaptureCore USB (`usb_raw`) and raw
  Wi-Fi (`wifi_raw_local` / `wifi_raw_ip`). The macOS SDK runtime bridge,
  host-bundle launcher and SDK worker were removed; CLI/GUI/desktop entry
  points start directly without any Fujifilm Tether App or SDK install.
- **Bundled fuji-tether 0.3.8:** legacy `usb` / `wifi_local` / `wifi_ip`
  selectors resolve to raw USB/Wi-Fi on macOS, `raw_usb_worker` hosts raw USB
  on the main thread (frozen apps use `FUJI_TETHER_RAW_USB_WORKER=1`), and
  `doctor`/`wifi` report raw transports only. Raw USB needs only the optional
  PyObjC extra.
- **Unchanged:** decision/capture quality, full-frame originals, detection
  thresholds, Windows/Linux packaging, and Apple Silicon-only macOS support.
  Windows/Linux legacy SDK selectors remain optional for explicit use.

## Verification

- fuji-tether: macOS `pytest -q` **352 passed**, Ruff and compileall clean;
  CLI doctor/wifi run standalone without SDK host re-exec, live raw-USB
  direct/worker tests verified frames, full-res JPEG capture, immediate
  stop→start, and exact camera property restore, and live raw-Wi-Fi verified
  local discovery + legacy-mapped camera-IP engine paths with capture/sidecar
  and exact property restore (no autofocus calls; temp captures deleted).
- Textbook-Scanner: full test suite passes; the bundled wheel contains
  `raw_usb_worker.py` and no macOS SDK bridge/worker modules.
- Tagged release automation builds the Windows installer + portable ZIP,
  Linux `.deb` / `.AppImage` / `.rpm` / tarball, and Apple Silicon arm64 DMG.
