"""Build release assets from a verified app payload, never from a user data folder."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--webview2-bootstrapper", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/release")
    args = parser.parse_args()
    manifest = json.loads(
        (ROOT / "packaging/release-manifest.json").read_text(encoding="utf-8")
    )
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    if version != manifest["version"] or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit("Source version and verified release manifest must agree")
    exe, bootstrapper = args.exe.resolve(), args.webview2_bootstrapper.resolve()
    if sha256(exe) != manifest["app_sha256"]:
        raise SystemExit(
            "App executable does not match the tested release checksum "
            "(run scripts/refresh_release_manifest.py --exe <built exe> first)"
        )
    # Verify Authenticode as well as the independently pinned app checksum.
    # Pass the path through the environment instead of PowerShell command interpolation.
    env = os.environ.copy()
    env["SCANNER_WEBVIEW_BOOTSTRAPPER"] = str(bootstrapper)
    verify_script = "$s=Get-AuthenticodeSignature -LiteralPath $env:SCANNER_WEBVIEW_BOOTSTRAPPER; if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'Microsoft Corporation') { exit 1 }"
    # Windows PowerShell 5.1 can fail to autoload the Security module on some
    # hosted Windows images; PowerShell 7 is present locally and on CI.
    shell = shutil.which("pwsh") or "powershell.exe"
    subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-Command", verify_script],
        env=env,
        check=True,
    )
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            str(args.compiler.resolve()),
            f"/DAppVersion={version}",
            f"/DAppExe={exe}",
            f"/DBootstrapper={bootstrapper}",
            f"/DOutputDirectory={output}",
            str(ROOT / "packaging/windows.iss"),
        ],
        check=True,
    )
    portable = output / f"TextbookScanner-{version}-Windows-x64.zip"
    with zipfile.ZipFile(
        portable, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1
    ) as archive:
        archive.write(exe, "Textbook Scanner.exe")
        for name in ("INSTALLATION.txt", "THIRD-PARTY-NOTICES.txt"):
            archive.write(ROOT / "packaging" / name, name)
        for name in (
            "LICENSE",
            "NOTICE",
            "COMMERCIAL.md",
            "CLA.md",
            "THIRD_PARTY_LICENSES.md",
        ):
            archive.write(ROOT / name, name)
        archive.write(
            ROOT / "src/textbook_scanner/static/fonts/LICENSE.txt",
            "Inter-LICENSE.txt",
        )
        archive.write(ROOT / f"docs/RELEASE_{version}.md", "RELEASE_NOTES.md")
    installer = output / f"TextbookScanner-{version}-windows-x64-setup.exe"
    sums = output / "SHA256SUMS.txt"
    sums.write_text(
        "".join(f"{sha256(path)}  {path.name}\n" for path in (installer, portable)),
        encoding="ascii",
    )
    print(
        json.dumps(
            {
                "version": version,
                "installer": str(installer),
                "portable": str(portable),
                "checksums": str(sums),
                "app_sha256": manifest["app_sha256"],
                "webview2_bootstrapper_sha256": sha256(bootstrapper),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
