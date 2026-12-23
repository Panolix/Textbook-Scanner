"""Verify or download the pinned model set for source/CI/build environments."""

import argparse
import sys
import time

import requests

from textbook_scanner.models import manifest, ensure_file, status


def download_model(folder: str, name: str) -> None:
    """Retry transient setup/CI failures without delaying interactive jobs."""
    for attempt in range(3):
        try:
            # Each attempt owns a new partial file and verifies the pinned digest.
            ensure_file(folder, name)
            return
        except requests.RequestException as exc:
            status_code = exc.response.status_code if exc.response is not None else None
            transient = isinstance(exc, (
                requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError
            )) and not isinstance(exc, requests.exceptions.SSLError)
            if attempt == 2 or (not transient and status_code not in (408, 429, 500, 502, 503, 504)):
                raise
            delay = 2 ** (attempt + 1)
            print(f"{name}: {type(exc).__name__}; retrying in {delay}s", file=sys.stderr)
            time.sleep(delay)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    if args.download:
        for entry in manifest()["files"]:
            download_model(entry["folder"], entry["name"])
    results = status()
    for result in results:
        print(f"{'verified' if result['ok'] else 'missing/damaged'}: {result['name']}")
    if not all(result["ok"] for result in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
