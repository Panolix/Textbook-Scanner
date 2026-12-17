from __future__ import annotations

import os
import sys

import uvicorn


def _configured_port() -> int:
    raw = os.environ.get("TEXTBOOK_SCANNER_PORT", "").strip()
    if not raw:
        return 8000
    try:
        port = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"TEXTBOOK_SCANNER_PORT must be a number between 1 and 65535 (got {raw!r})"
        ) from exc
    if not 1 <= port <= 65535:
        raise ValueError(
            f"TEXTBOOK_SCANNER_PORT must be between 1 and 65535 (got {port})"
        )
    return port


def main() -> None:
    try:
        port = _configured_port()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    uvicorn.run(
        "textbook_scanner.main:app",
        host="127.0.0.1",
        port=port,
        reload=False,
    )


if __name__ == "__main__":
    main()
