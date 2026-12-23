# Windows, macOS and Linux installers and release assets

Each tagged release publishes installers and packages for Windows, macOS and Linux
(see [Releases](https://github.com/Panolix/Textbook-Scanner/releases)). Asset names
follow the version being released:

- **Windows:** `TextbookScanner-<version>-windows-x64-setup.exe` (per-user Inno Setup
  wizard), built by `.github/workflows/release.yml`.
- **macOS 15+ (Apple Silicon / arm64):** `TextbookScanner-<version>-macos-arm64.dmg`
  — drag `Textbook Scanner.app` to Applications; a single native arm64 (CoreML)
  app bundle, built by `.github/workflows/release-unix.yml`. Intel Macs are not
  supported.
- **Linux x86_64 (Debian/Ubuntu):** `TextbookScanner-<version>-linux-amd64.deb`, built by
  the same workflow. Local builds can also produce AppImage, RPM and tarball
  packages with `scripts/build_linux.sh`.

The Windows workflow refreshes the `packaging/release-manifest.json` payload hash,
runs the packaged OCR smoke in frozen browser mode, then runs the installer
install/upgrade/uninstall smoke (without a native window in hosted CI) and
uploads the setup executable. The checked-in manifest is historical local-build
metadata until the release workflow refreshes it. No user book photos, private
models or application databases are added by the installer or packaging steps.

The installer displays the CC BY-NC-SA 4.0 license page and installs `LICENSE`,
`NOTICE`, `COMMERCIAL.md`, `CLA.md`, `THIRD_PARTY_LICENSES.md`,
`THIRD-PARTY-NOTICES.txt`, `RELEASE_NOTES.md` and `fonts/Inter-LICENSE.txt`
under `{app}\docs\`. The `docs\licenses\` folder carries the full LGPL-3.0,
GPL-3.0, Apache-2.0, MPL-2.0 and model license texts plus the Python package
notices collected at build time. The same legal/notice files are included in
the portable ZIP, and the key documents are embedded in PyInstaller `docs/`
resources.

`fpdf` (`fpdf2`) and `img2pdf` (LGPL-3.0) are collected as loose `.py` modules
in the one-folder `_internal` directory (PyInstaller `module_collection_mode`
`pyz+py`) instead of only inside the PYZ archive, so they remain replaceable as
required by the LGPL. On Linux native-window builds the Qt/PySide6 shared
libraries are likewise separate replaceable shared objects. No processing
code or data changes are involved.

## Install, upgrade and uninstall

The default is `%LOCALAPPDATA%\Programs\Textbook Scanner`. Setup is per-user
(`PrivilegesRequired=lowest`) and does not request administrator rights; the
directory selection page allows another writable folder on a local Windows
drive. Close the scanner before upgrading; Setup also prompts to close running
instances (`CloseApplications=yes`, filter `Textbook Scanner.exe`, which also
covers frozen OCR worker processes) and checks `HKCU`/`HKLM` uninstall entries
to remove an earlier install when installing into a different directory.

The Start Menu folder is `Programs\Textbook Scanner\` with **Textbook Scanner**
and **Uninstall Textbook Scanner** shortcuts; the Desktop shortcut is optional.
The Add/Remove Programs entry shows publisher **Panagiotis Smponias**, with
project/support/release URLs, copyright `© 2025-2026 Panagiotis Smponias`, and
the installer/uninstaller and application use `assets\TextbookScanner.ico`.

For an existing portable app, choose its existing directory to continue using
its `data/` and `projects/`. Alternatively, export backups and restore them in a
fresh installation. Setup does not guess an old portable location or migrate
books silently. Existing files not owned by Setup are left alone. The stable
`AppId` is `Panolix.TextbookScanner` across releases (test mode uses a unique
temporary ID), so future publisher display changes do not create a duplicate
Windows Apps & Features entry; only explicit test mode uses a temporary AppId.

Only app files are upgraded. User-data directories have `uninsneveruninstall`
and there are no wildcard uninstall-deletion rules. Uninstall removes the app
and its installer-owned shortcuts/docs but leaves books and state. Keep a real
external backup; retained files on the same drive are not disaster recovery.

.NET Framework 4.8+ is checked. WebView2 presence is checked at Microsoft's
documented HKLM32/HKCU32 EdgeUpdate Runtime registry keys. If absent, Setup runs
the included Microsoft-signed Evergreen bootstrapper with `/silent /install`
and verifies Runtime presence afterwards. That step requires internet access;
the Runtime is shared and never removed by this uninstaller. RapidOCR is bundled
and handles OCR and automatic page orientation by default; Tesseract is optional
for OCR and as an orientation fallback when bundled orientation models are
unavailable. Tesseract is not installed by this setup.

## Reproduce the packaging

Use **Inno Setup 6.7.3** from its official release:
<https://github.com/jrsoftware/issrc/releases/tag/is-6_7_3>.
Compiler installer SHA-256:
`9c73c3bae7ed48d44112a0f48e66742c00090bdb5bef71d9d3c056c66e97b732`.
Its `/CURRENTUSER /PORTABLE=1` mode allows tools-only extraction without file
associations or production shortcuts.

Obtain Microsoft's Evergreen bootstrapper from
<https://go.microsoft.com/fwlink/p/?LinkId=2124703> and verify its Authenticode
signature. `build_installer.py` requires a valid Microsoft Corporation signer;
the link is mutable, so the resulting bootstrapper hash is printed in the build
record rather than assumed to be fixed forever.

Full local release sequence:

```powershell
uv sync --locked
uv run --locked python scripts\models.py --download
uv run --locked python -m unittest discover -s tests -v

# Build the one-folder payload (fast native startup: nothing is unpacked to %TEMP%
# on launch) and refresh the verified manifest hash
uv run --locked pyinstaller --noconfirm --clean TextbookScanner.spec
uv run --locked python scripts\refresh_release_manifest.py `
  --dir 'dist\Textbook Scanner'
uv run --locked python scripts\packaged_regression.py `
  --exe 'dist\Textbook Scanner\Textbook Scanner.exe'

# Build the Inno Setup installer + portable ZIP + SHA256SUMS.txt
uv run --locked python scripts\build_installer.py `
  --dir 'dist\Textbook Scanner' `
  --compiler "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" `
  --webview2-bootstrapper "$env:TEMP\MicrosoftEdgeWebview2Setup.exe" `
  --output dist\release

# Isolated install/upgrade/native startup/uninstall smoke
uv run --locked python scripts\test_installer.py `
  --installer 'dist\release\TextbookScanner-<version>-windows-x64-setup.exe'
```

The app hash and source version must match `packaging/release-manifest.json`.
Both release archives contain only an explicit list of app/docs/legal files;
there is no recursive copy of `data/` or `projects/`. The installer output name
is `TextbookScanner-<version>-windows-x64-setup.exe`; the portable ZIP is an
explicit extra.

## GitHub Actions release workflow

`.github/workflows/release.yml` publishes a release from an existing tag:

```text
git tag v<version>
git push origin v<version>
```

The workflow:

1. checks the tag against `pyproject.toml`;
2. installs the locked environment and pinned model assets;
3. runs the source regressions;
4. builds the one-folder payload with PyInstaller;
5. refreshes `packaging/release-manifest.json` with the CI payload hash;
6. runs `scripts/packaged_ocr_smoke.py` against the frozen payload in browser
   mode (version, bundled model integrity, tiny-book import, frozen RapidOCR
   worker and PDF text, clean shutdown);
7. installs pinned Inno Setup 6.7.3 and the Microsoft WebView2 bootstrapper;
8. builds `TextbookScanner-<version>-windows-x64-setup.exe` (plus a local portable
   ZIP for smoke testing);
9. runs the silent install/upgrade/uninstall smoke without the native window
   (`--skip-native`);
10. uploads only the installer to the GitHub release titled
    `Textbook Scanner v<version>`.

`release-unix.yml` runs the same frozen browser-mode OCR smoke for the macOS
arm64 app and Linux x64 executable after freezing and before publishing.
`workflow_dispatch` can rebuild an existing tag, but the tag must exist. The
hashes in this document describe the locally verified build. The native-window
launch remains a platform-specific local/manual verification rather than a hosted
runner check. The current release can also be built and published locally with
the sequence above plus `gh release upload`.

## Isolated installer test

The installer smoke checks an isolated install, same-folder upgrade,
and uninstall with seeded database/original-photo markers intact and production
shortcuts untouched. The workflow runs the silent isolated smoke (with
`--skip-native`); the frozen browser-mode OCR smoke runs separately on Windows,
macOS and Linux, and native window startup can be run locally with
`scripts/packaged_regression.py` or by omitting `--skip-native`.

```powershell
uv run --locked python scripts\test_installer.py `
  --installer 'dist\release\TextbookScanner-<version>-windows-x64-setup.exe'
```

The test uses a new approved temp folder and a unique test AppId. Production
shortcuts are disabled in test mode. It seeds an existing SQLite database,
state file and original-photo marker, runs install and same-folder upgrade,
checks payload/data hashes and bundled license docs, optionally starts the
installed native app (omit `--skip-native`; the script also accepts
`--skip-native` for headless CI), then uninstalls and checks that the migrated
database and original markers are retained. `--previous-exe` can seed the prior
portable exe for an actual payload upgrade; the CI workflow runs its own silent
installer smoke.

The missing-WebView2 download branch is not tested by removing a user's shared
Runtime. Registry detection and Microsoft signature checks remain in the setup.
Test mode is selected explicitly with `/TESTMODE=1 /TESTID=<unique-id>`; normal
installs use a stable AppId for future upgrades.

## Signing and privacy

The app/setup currently have no paid Windows code-signing certificate, so
SmartScreen may report an unknown publisher. No trust stores or security
settings are changed to suppress that warning. Release hashes provide integrity
checks, not an Authenticode publisher identity.

The source repository and GitHub releases are public. Private camera fixtures,
personal book projects and app data remain excluded from Git and from all
release assets.

