# Windows, macOS and Linux installers and release assets

Release **v1.3.0** provides:

- **Windows:** `TextbookScanner-1.3.0-windows-x64-setup.exe` (per-user Inno
  Setup installer) and `TextbookScanner-1.3.0-Windows-x64.zip` (portable app and
  documentation, kept as a Textbook Scanner-specific extra).
- **macOS 15+ (universal Intel + Apple Silicon):**
  `TextbookScanner_1.3.0_universal.dmg` — drag `Textbook Scanner.app` to
  Applications; one bundle with native arm64 (CoreML) and x86_64 (CPU) payloads.
- **Linux x86_64:** `TextbookScanner_1.3.0_amd64.deb`,
  `TextbookScanner_1.3.0_amd64.AppImage`,
  `TextbookScanner-1.3.0-1.x86_64.rpm`, and portable
  `TextbookScanner-1.3.0-Linux-x86_64.tar.gz`.
- **Checksums:** `SHA256SUMS.txt` (all downloads),
  `SHA256SUMS-macos-universal.txt`, `SHA256SUMS-linux-x86_64.txt`.

Windows assets were built and published by the tag-triggered
`.github/workflows/release.yml` workflow (run `49321584008`: payload build,
manifest refresh, Inno Setup packaging, isolated installer smoke, asset
verification and release upload):

- `TextbookScanner-1.3.0-windows-x64-setup.exe` — 433,196,099 bytes,
  SHA-256 `ba70f3894350f7cdf7b95bee1200173720ac0c5e488852dc2b36f44fc281f442`.
- `TextbookScanner-1.3.0-Windows-x64.zip` — 454,220,720 bytes,
  SHA-256 `2a47db3de5843bf9402179bde87d303799d0845537a8a2beb928a3fda471755b`.

macOS and Linux assets were built and published by
`.github/workflows/release-unix.yml` run `49330844380` on `v1.3.0`
(`macos-15-intel` Intel payload, `macos-15` arm64 payload, `macos-15` universal
DMG merge, `ubuntu-22.04` Linux packages):

- `TextbookScanner_1.3.0_universal.dmg` — 834,103,698 bytes,
  SHA-256 `7adb7c005084713c3660d6f4e9117809d503a5bbc3593e34ba5c5e04c7768b35`.
- `TextbookScanner_1.3.0_amd64.AppImage` — 639,461,880 bytes,
  SHA-256 `e4b05ef82f21fbe35044ca4eb84fb3f7244e40fd74620a7e645d441261fd6f98`.
- `TextbookScanner_1.3.0_amd64.deb` — 589,766,410 bytes,
  SHA-256 `9b3f4f4836ebacba776439b30be152600527af63d3f100a6f8283cd6cdfc64c9`.
- `TextbookScanner-1.3.0-1.x86_64.rpm` — 680,592,736 bytes,
  SHA-256 `6915b9599f8d430fa6cc5751e0ac1dfb00a6954f7dbfecf62c8bd66b9309e883`.
- `TextbookScanner-1.3.0-Linux-x86_64.tar.gz` — 682,531,997 bytes,
  SHA-256 `affbc6fc457888b7437a4fd2348e9ba95f03d2a64687da6dbdb103ac73123e67`.

The published release `SHA256SUMS.txt` lists all seven downloads and is
authoritative. The `packaging/release-manifest.json` hash is refreshed by the
Windows workflow for its own payload. The 1.2.0 assets were built locally with
the same scripts and verified with the packaged app regression and an isolated
installer install/upgrade/native-startup/uninstall smoke. No user book photos,
models copied from a user project, or application database are added by the
installer/packaging steps.

The installer displays the CC BY-NC-SA 4.0 license page and installs `LICENSE`,
`NOTICE`, `COMMERCIAL.md`, `CLA.md`, `THIRD_PARTY_LICENSES.md`,
`THIRD-PARTY-NOTICES.txt`, `RELEASE_NOTES.md` and `fonts/Inter-LICENSE.txt`
under `{app}\docs\`. The same legal/notice files are included in the portable
ZIP, and the key documents are embedded in PyInstaller `docs/` resources.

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

# Build the single-file payload and refresh the verified manifest hash
uv run --locked pyinstaller --noconfirm --clean TextbookScannerOneFile.spec
uv run --locked python scripts\refresh_release_manifest.py `
  --exe 'dist\Textbook Scanner.exe'
uv run --locked python scripts\packaged_regression.py `
  --exe 'dist\Textbook Scanner.exe'

# Build the Inno Setup installer + portable ZIP + SHA256SUMS.txt
uv run --locked python scripts\build_installer.py `
  --exe 'dist\Textbook Scanner.exe' `
  --compiler 'C:\Users\panag\AppData\Local\Programs\Inno Setup 6\ISCC.exe' `
  --webview2-bootstrapper 'C:\Users\panag\AppData\Local\Temp\opencode\MicrosoftEdgeWebview2Setup.exe' `
  --output dist\release

# Isolated install/upgrade/native startup/uninstall smoke
uv run --locked python scripts\test_installer.py `
  --installer 'dist\release\TextbookScanner-1.3.0-windows-x64-setup.exe'
```

The app hash and source version must match `packaging/release-manifest.json`.
Both release archives contain only an explicit list of app/docs/legal files;
there is no recursive copy of `data/` or `projects/`. The installer output name
is `TextbookScanner-<version>-windows-x64-setup.exe`; the portable ZIP is an
explicit extra.

## GitHub Actions release workflow

`.github/workflows/release.yml` publishes a release from an existing tag:

```text
git tag v1.3.0
git push origin v1.3.0
```

The workflow:

1. checks the tag against `pyproject.toml`;
2. installs the locked environment and pinned model assets;
3. runs the source regressions;
4. builds the single-file payload with PyInstaller;
5. refreshes `packaging/release-manifest.json` with the CI payload hash;
6. installs pinned Inno Setup 6.7.3 and the Microsoft WebView2 bootstrapper;
7. builds `TextbookScanner-<version>-windows-x64-setup.exe`, the portable ZIP
   and `SHA256SUMS.txt`;
8. runs the silent install/upgrade/uninstall smoke without the native window;
9. uploads the installer, portable ZIP and `SHA256SUMS.txt` to the GitHub
   release titled `Textbook Scanner v<version>`, appending the actual CI
   checksums to the release notes.

`workflow_dispatch` can rebuild an existing tag, but the tag must exist. The
hashes in this document describe the locally verified build; use the release's
`SHA256SUMS.txt` for the exact published assets. The native-window launch is
verified locally rather than on the hosted runner. The current release can also
be built and published locally with the sequence above plus `gh release upload`.

## Isolated installer test

The 1.2.0 installer passed an isolated install, same-folder upgrade, native
installed-app startup, and uninstall with seeded database/original-photo
markers intact and production shortcuts untouched. For 1.3.0 the workflow runs
the silent isolated install/upgrade/uninstall smoke (with `--skip-native`) and
the locally verified packaged app regression/native startup remains unchanged
in the Windows payload.

```powershell
uv run --locked python scripts\test_installer.py `
  --installer 'dist\release\TextbookScanner-1.3.0-windows-x64-setup.exe'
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

