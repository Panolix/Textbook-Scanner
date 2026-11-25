"""Verify or download the pinned model set for source/CI/build environments."""

import argparse
from textbook_scanner.models import manifest, ensure_file, status


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    if args.download:
        for entry in manifest()["files"]:
            ensure_file(entry["folder"], entry["name"])
    results = status()
    for result in results:
        print(f"{'verified' if result['ok'] else 'missing/damaged'}: {result['name']}")
    if not all(result["ok"] for result in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
