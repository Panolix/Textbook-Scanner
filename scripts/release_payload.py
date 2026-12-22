"""Deterministic identity for the Windows one-folder release payload.

The payload folder holds ``Textbook Scanner.exe`` and its ``_internal`` runtime
(next to user-owned ``data/``, ``projects/`` and ``docs/`` once installed).
Hashing every payload file by relative path keeps release verification as
strict as the previous single-file checksum while allowing the installer to
ship an unpacked one-folder app (no per-launch extraction to %TEMP%).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

APP_EXE_NAME = "Textbook Scanner.exe"
INTERNAL_DIR = "_internal"


def sha256(path: Path) -> str:
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def payload_files(root: Path) -> list[tuple[str, Path]]:
    """Return sorted (relative POSIX path, absolute path) app payload files.

    Only ``Textbook Scanner.exe`` and ``_internal/**`` belong to the payload.
    In an installed folder, user-owned ``data/``, ``projects/`` plus installer
    ``docs/``, ``INSTALLATION.txt`` and ``unins*`` files are ignored.
    """
    root = Path(root)
    files: list[tuple[str, Path]] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if len(rel.parts) == 1 and rel.name != APP_EXE_NAME:
            continue
        if len(rel.parts) > 1 and rel.parts[0] != INTERNAL_DIR:
            continue
        files.append((rel.as_posix(), path))
    files.sort(key=lambda item: item[0])
    return files


def payload_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    for rel, path in payload_files(root):
        digest.update(f"{rel}\0{sha256(path)}\n".encode("utf-8"))
    return digest.hexdigest()


def payload_file_count(root: Path) -> int:
    return len(payload_files(root))


def validate_payload_dir(root: Path) -> Path:
    """Validate a freshly built one-folder payload and return its executable."""
    root = Path(root)
    exe = root / APP_EXE_NAME
    if not exe.is_file():
        raise ValueError(f"Missing app executable: {exe}")
    internal = root / INTERNAL_DIR
    if not internal.is_dir():
        raise ValueError(f"Missing one-folder runtime directory: {internal}")
    allowed = {APP_EXE_NAME, INTERNAL_DIR}
    unexpected = sorted(
        entry.name for entry in root.iterdir() if entry.name not in allowed
    )
    if unexpected:
        raise ValueError(
            "Unexpected top-level entries in payload folder: " + ", ".join(unexpected)
        )
    return exe
