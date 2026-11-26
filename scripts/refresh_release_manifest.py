"""Refresh verified payload metadata after a release build.

This is intended for the release workflow, where the freshly built exe cannot
match the previously committed local-build hash. The installer build still
verifies the manifest hash after this script runs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument(
        "--manifest", type=Path, default=ROOT / "packaging/release-manifest.json"
    )
    args = parser.parse_args()

    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    exe = args.exe.resolve()
    if not exe.is_file():
        raise SystemExit(f"Built payload not found: {exe}")
    manifest["version"] = version
    manifest["app_filename"] = exe.name
    manifest["app_sha256"] = sha256(exe)
    args.manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "version": version,
                "app_filename": manifest["app_filename"],
                "app_sha256": manifest["app_sha256"],
                "manifest": str(args.manifest),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
