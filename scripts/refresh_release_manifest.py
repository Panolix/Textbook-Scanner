"""Refresh verified payload metadata after a release build.

This is intended for the release workflow, where the freshly built payload
cannot match the previously committed local-build hash. The installer build
still verifies the manifest hash after this script runs.
"""

from __future__ import annotations

import argparse
import json
import tomllib
from pathlib import Path

from release_payload import (
    APP_EXE_NAME,
    payload_file_count,
    payload_sha256,
    validate_payload_dir,
)

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dir",
        dest="app_dir",
        type=Path,
        required=True,
        help="PyInstaller one-folder output directory (contains the exe and _internal)",
    )
    parser.add_argument(
        "--manifest", type=Path, default=ROOT / "packaging/release-manifest.json"
    )
    args = parser.parse_args()

    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    app_dir = args.app_dir.resolve()
    try:
        validate_payload_dir(app_dir)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    manifest["version"] = version
    manifest["payload_status"] = "verified-release-payload"
    manifest["layout"] = "one-folder"
    manifest["app_filename"] = APP_EXE_NAME
    manifest["app_sha256"] = payload_sha256(app_dir)
    manifest["app_files"] = payload_file_count(app_dir)
    args.manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "version": version,
                "app_filename": manifest["app_filename"],
                "app_sha256": manifest["app_sha256"],
                "app_files": manifest["app_files"],
                "manifest": str(args.manifest),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
