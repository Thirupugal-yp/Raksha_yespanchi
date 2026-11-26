#!/usr/bin/env python3
"""Prepare a Safari-compatible copy of the Chromium MV3 extension.

Chrome `key` is stripped. Same JS/HTML/icons — Safari Web Extension Converter
on macOS turns this folder into an Xcode project + .appex.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "extension"
OUT = ROOT / "extension-safari"


def main() -> int:
    if not SRC.is_dir():
        print(f"ERROR: missing {SRC}", file=sys.stderr)
        return 1

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    for item in SRC.iterdir():
        if item.name.startswith(".") or item.suffix in {".pem", ".crx", ".zip", ".xpi"}:
            continue
        dest = OUT / item.name
        if item.is_file():
            shutil.copy2(item, dest)
        elif item.is_dir():
            shutil.copytree(item, dest)

    manifest_path = OUT / "manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data.pop("key", None)

    # Safari does not support these Chromium keys (converter warns / may reject).
    data.pop("incognito", None)
    perms = data.get("permissions")
    if isinstance(perms, list):
        data["permissions"] = [p for p in perms if p != "downloads"]

    # Keep gecko block for Firefox; add Safari hint for converter tooling.
    bss = data.get("browser_specific_settings")
    if not isinstance(bss, dict):
        bss = {}
    bss["safari"] = {
        "strict_min_version": "17.0",
    }
    data["browser_specific_settings"] = bss
    data["name"] = data.get("name") or "YP-Raksha"
    data["description"] = data.get("description") or "YP-Raksha Enterprise AI Security Guard"

    manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"[safari-prep] Prepared {OUT} (v{data.get('version')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
