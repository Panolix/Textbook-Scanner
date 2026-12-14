# Windows installer and release assets

Release **v1.1.2** provides:

- `TextbookScanner-1.1.2-Setup.exe`: per-user Inno Setup installer.
- `TextbookScanner-1.1.2-Windows-x64.zip`: portable app and installation/release notes.
- `SHA256SUMS.txt`: SHA-256 checksums of both downloads.

The locally built and packaged-tested app payload is the 429,106,678-byte
single-file exe:
`30b48e62c5188065fdbaf1007d9c2af7b44384480aa24218a1d340f6b02befc5`.
Local installer SHA-256:
`7ed53286a44eebb38be5e0ca0bbd5872766569fdaaf0635270077d35befc5b2d`;
portable ZIP SHA-256:
`3c9ea4998941ac24ae7d83373356a2a596cc44cdc7e8c32d4c7a858fb41191aa`.
The release assets were built locally and verified with the isolated installer
smoke test (including native installed-app startup) and the packaged app
regression; authoritative checksums are attached in `SHA256SUMS.txt`.
No user book photos, models copied from a user project, or application database
are added by the installer/ZIP packaging step.

## Install, upgrade and uninstall

The default is `%LOCALAPPDATA%\Programs\Textbook Scanner`. No administrator
rights are requested for the app. The directory selection page allows another
writable folder on a local Windows drive. Close the scanner before upgrading; Setup also prompts to close running instances (`CloseApplications=yes`) and checks `HKCU`/`HKLM` uninstall entries to remove an earlier install when installing into a different directory.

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
`SHA256SUMS.txt` for the exact published assets. The native-window launch is
verified locally rather than on the hosted runner.

## Isolated installer test

The 0.2.2 installer passed an isolated install, same-folder upgrade and uninstall
with seeded database/original-photo markers intact and production shortcuts
untouched. Native installed-app startup was skipped locally; the same payload
passed the native-window packaged regression before packaging. Local 0.2.2 setup
SHA-256:
`02763f2b6b261158f232a61f9a8954034acb11d31ddf0e1741bf11648eb8fd10`.

```powershell
uv run --locked python scripts\test_installer.py `
  --installer 'dist\release\TextbookScanner-0.2.2-Setup.exe' `
  --skip-native
```

The test uses a new approved temp folder and a unique test AppId. Production
shortcuts are disabled in test mode. It seeds an existing SQLite database,
state file and original-photo marker, runs install and same-folder upgrade,
checks payload/data hashes, optionally starts the installed native app, then
uninstalls and checks that the migrated database and original markers are
retained. `--previous-exe` can seed the prior portable exe for an actual payload
upgrade; the CI workflow runs its own silent installer smoke.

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
