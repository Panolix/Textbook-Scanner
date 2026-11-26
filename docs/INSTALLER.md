# Windows installer and release assets

Release **v0.2.1** provides:

- `TextbookScanner-0.2.1-Setup.exe`: per-user Inno Setup installer.
- `TextbookScanner-0.2.1-Windows-x64.zip`: portable app and installation/release notes.
- `SHA256SUMS.txt`: SHA-256 checksums of both downloads.

The app payload is the tested 240,975,714-byte single-file exe:
`ade670d008ddcfe0a9bc551df25983e3d8461e298e4bbe453de51ca64c9ea5b5`.
Installer SHA-256:
`bcc576bddb5db8a0146f689cc523f6e48cdc7ea325d9eec5d4bd73d44aacd38a`;
portable ZIP SHA-256:
`c8cb3dfa34f108d4d2a017013f64f3bb2644df4f592dd56c78a70861091a5936`.
No user book photos, models copied from a user project, or application database
are added by the installer/ZIP packaging step.

## Install, upgrade and uninstall

The default is `%LOCALAPPDATA%\Programs\Textbook Scanner`. No administrator
rights are requested for the app. The directory selection page allows another
writable folder on a local Windows drive. Close the scanner before upgrading;
the installer does not force-close running jobs.

For an existing portable app, choose its existing directory to continue using
its `data/` and `projects/`. Alternatively, export backups and restore them in a
fresh installation. Setup does not guess an old portable location or migrate
books silently. Existing files not owned by Setup are left alone.

Only app files are upgraded. User-data directories have `uninsneveruninstall`
and there are no wildcard uninstall-deletion rules. Uninstall removes the app
and its installer-owned shortcuts/docs but leaves books and state. Keep a real
external backup; retained files on the same drive are not disaster recovery.

.NET Framework 4.8+ is checked. WebView2 presence is checked at Microsoft's
documented HKLM32/HKCU32 EdgeUpdate Runtime registry keys. If absent, Setup runs
the included Microsoft-signed Evergreen bootstrapper with `/silent /install`
and verifies Runtime presence afterwards. That step requires internet access;
the Runtime is shared and never removed by this uninstaller. Tesseract is not
automatically installed: RapidOCR works without it, while automatic orientation
currently requires Tesseract or manual review.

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

```powershell
uv run --locked python scripts\build_installer.py `
  --exe 'Textbook Scanner.exe' `
  --compiler 'C:\tools\Inno Setup 6\ISCC.exe' `
  --webview2-bootstrapper 'C:\tools\MicrosoftEdgeWebview2Setup.exe' `
  --output dist\release
```

The app hash and source version must match `packaging/release-manifest.json`.
On a future app release, rebuild/regression-test the payload before changing
that verified manifest. Both release archives contain only an explicit list of
app/docs files; there is no recursive copy of `data/` or `projects/`.

## GitHub Actions release workflow

`.github/workflows/release.yml` publishes a release from an existing tag:

```text
git tag v0.2.1
git push origin v0.2.1
```

The workflow:

1. checks the tag against `pyproject.toml`;
2. installs the locked environment and pinned model assets;
3. runs the source regressions;
4. builds the single-file payload with PyInstaller;
5. refreshes `packaging/release-manifest.json` with the CI payload hash;
6. installs pinned Inno Setup 6.7.3 and the Microsoft WebView2 bootstrapper;
7. builds the installer and portable ZIP;
8. runs the silent install/upgrade/uninstall smoke without the native window;
9. uploads the installer, portable ZIP and `SHA256SUMS.txt` to the GitHub
   release, appending the actual CI checksums to the release notes.

`workflow_dispatch` can rebuild an existing tag, but the tag must exist. The
hashes in this document describe the locally verified build; use the release's
`SHA256SUMS.txt` for the exact CI-built assets. The native-window launch is
verified locally rather than on the hosted runner.

## Isolated installer test

The release installer was tested with the prior portable app payload present.
Install, repeated same-folder upgrade, native installed-app startup and uninstall
all passed; seeded database/original-photo markers remained intact. Production
shortcuts were untouched. 0.2.1 setup SHA-256:
`bcc576bddb5db8a0146f689cc523f6e48cdc7ea325d9eec5d4bd73d44aacd38a`.
The 0.2.1 test used the 0.2.0 exe as the previous payload:

```powershell
uv run --locked python scripts\test_installer.py `
  --installer 'dist\release\TextbookScanner-0.2.1-Setup.exe' `
  --previous-exe 'C:\Users\panag\AppData\Local\Temp\opencode\textbook-scanner-before-0.2.1-20261126\Textbook Scanner-0.2.0.exe'
```

The test uses a new approved temp folder and a unique test AppId. Production
shortcuts are disabled in test mode. It seeds an existing SQLite database,
state file and original-photo marker, runs install and same-folder upgrade,
checks payload/data hashes, starts the installed native app, then uninstalls
and checks that the migrated database and original markers are retained.
`--previous-exe` can seed the prior portable exe for an actual payload upgrade.

The missing-WebView2 download branch is not tested by removing a user's shared
Runtime. Registry detection and Microsoft signature checks remain in the setup.
Test mode is selected explicitly with `/TESTMODE=1 /TESTID=<unique-id>`; normal
installs use a stable AppId for future upgrades.

## Signing and privacy

The app/setup currently have no paid Windows code-signing certificate, so
SmartScreen may report an unknown publisher. No trust stores or security
settings are changed to suppress that warning. Release hashes provide integrity
checks, not an Authenticode publisher identity.

GitHub releases inherit the repository's private visibility. The private camera
fixtures and personal app data are excluded from Git and all release assets.
