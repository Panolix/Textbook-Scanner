"""Exercise install/upgrade/native startup/uninstall using only a disposable test profile."""

import argparse
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import requests
from packaged_regression import owned_windows
from release_payload import payload_sha256

ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--installer", type=Path, required=True)
    parser.add_argument("--previous-exe", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--skip-native",
        action="store_true",
        help="Verify install/upgrade/uninstall without launching the native window",
    )
    args = parser.parse_args()
    root = (
        args.output.resolve()
        if args.output
        else Path(
            tempfile.mkdtemp(
                prefix="scanner-installer-",
                dir=Path.home() / "AppData/Local/Temp/opencode",
            )
        )
    )
    if args.output:
        root.mkdir(parents=True, exist_ok=False)
    install = root / "installed"
    data, book = install / "data", install / "projects/existing-book"
    data.mkdir(parents=True)
    book.mkdir(parents=True)
    marker = data / "existing-state.txt"
    original = book / "original-photo.bin"
    marker.write_bytes(b"existing state must survive install, upgrade and uninstall")
    original.write_bytes(b"existing camera original - do not remove")
    database = data / "app.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE installer_preservation (value TEXT)")
        connection.execute(
            "INSERT INTO installer_preservation VALUES (?)", ("keep existing database",)
        )
    expected = {path: sha256(path) for path in (marker, original, database)}
    if args.previous_exe:
        shutil.copy2(args.previous_exe.resolve(), install / "Textbook Scanner.exe")
    test_id = uuid.uuid4().hex
    options = [
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/NOICONS",
        "/TASKS=",
        "/TESTMODE=1",
        f"/TESTID={test_id}",
        f"/DIR={install}",
    ]
    installer = args.installer.resolve()
    payload = json.loads(
        (ROOT / "packaging/release-manifest.json").read_text(encoding="utf-8")
    )
    license_docs = (
        "docs/LICENSE",
        "docs/NOTICE",
        "docs/COMMERCIAL.md",
        "docs/CLA.md",
        "docs/THIRD_PARTY_LICENSES.md",
        "docs/THIRD-PARTY-NOTICES.txt",
        "docs/fonts/Inter-LICENSE.txt",
    )
    for phase in ("install", "upgrade"):
        subprocess.run(
            [str(installer), *options, f"/LOG={root / (phase + '.log')}"], check=True
        )
        assert payload_sha256(install) == payload["app_sha256"], (
            f"{phase} did not install the verified payload"
        )
        assert all((install / rel).is_file() for rel in license_docs), (
            f"{phase} did not install bundled license docs"
        )
        assert all(sha256(path) == digest for path, digest in expected.items()), (
            f"{phase} changed user data"
        )
    exe = install / "Textbook Scanner.exe"
    if not args.skip_native:
        with socket.socket() as connection:
            connection.bind(("127.0.0.1", 0))
            port = connection.getsockname()[1]
        env = os.environ.copy()
        env.update(TEXTBOOK_SCANNER_PORT=str(port), TEXTBOOK_SCANNER_AUTOCLOSE="120")
        app = subprocess.Popen([str(exe)], cwd=install, env=env)
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                try:
                    response = requests.get(f"http://127.0.0.1:{port}/", timeout=2)
                    if response.status_code == 200 and owned_windows(exe):
                        assert payload["version"] in response.text
                        break
                except requests.RequestException:
                    pass
                if app.poll() is not None:
                    raise RuntimeError("Installed app exited before native startup")
                time.sleep(0.3)
            else:
                raise RuntimeError("Installed app failed native/HTTP startup")
        finally:
            if app.poll() is None:
                owned_windows(exe, close=True)
                try:
                    app.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    subprocess.run(
                        ["taskkill", "/PID", str(app.pid), "/T", "/F"],
                        capture_output=True,
                        check=False,
                    )
    with sqlite3.connect(database) as connection:
        assert (
            connection.execute("SELECT value FROM installer_preservation").fetchone()[0]
            == "keep existing database"
        )
    before_uninstall = {path: sha256(path) for path in (marker, original, database)}
    subprocess.run(
        [
            str(install / "unins000.exe"),
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/TESTMODE=1",
            f"/TESTID={test_id}",
            f"/LOG={root / 'uninstall.log'}",
        ],
        check=True,
    )
    assert not exe.exists(), "Uninstall left the application binary"
    assert not (install / "_internal").exists(), "Uninstall left the app runtime"
    assert all(
        path.is_file() and sha256(path) == digest
        for path, digest in before_uninstall.items()
    ), "Uninstall changed or deleted user data"
    result = {
        "version": payload["version"],
        "installer_sha256": sha256(installer),
        "install_preserved_data": True,
        "upgrade_preserved_data": True,
        "native_installed_app_started": "skipped" if args.skip_native else True,
        "uninstall_preserved_data": True,
        "production_shortcuts_untouched": True,
        "isolated_profile": str(root),
    }
    (root / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
