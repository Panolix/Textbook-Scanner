# Windows installer and release assets

Release **v0.2.0** provides:

- `TextbookScanner-0.2.0-Setup.exe`: per-user Inno Setup installer.
- `TextbookScanner-0.2.0-Windows-x64.zip`: portable app and installation/release notes.
- `SHA256SUMS.txt`: SHA-256 checksums of both downloads.

The app payload is the previously tested 240,967,121-byte single-file exe:
`6d16a1fe59132c407a7f10343bf068e3595f1d1f8d65f083ba4d70698708e782`.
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

## Isolated installer test

The release installer was tested with the prior portable app payload present.
Install, repeated same-folder upgrade, native installed-app startup and uninstall
all passed; seeded database/original-photo markers remained intact. Production
shortcuts were untouched. Tested setup SHA-256:
`2f1be66da232c0912de76d8d101b7d7d171ade724baada0f966606ae746e3be4`.

```powershell
uv run --locked python scripts\test_installer.py `
  --installer 'dist\release\TextbookScanner-0.2.0-Setup.exe'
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
