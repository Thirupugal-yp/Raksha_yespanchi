#!/usr/bin/env python3
"""Verify every shipped YP-Raksha extension copy matches extension/ (the single source).

Checked copies (missing ones are reported, not failed, unless --strict):
  extension-safari/, installer/staging/extension/, installer/staging-mac/extension/,
  the Chromium extension inside YP_Raksha.app (release/mac + staging-mac),
  the Safari .appex Resources (release/mac + staging-mac),
  release/extension/yp-raksha/ and the yp-raksha.zip / .crx / Unpacked zip payloads.

Allowed differences:
  endpoint.js   — values (server host / base URL) are baked per build; the variable set must match.
  manifest.json — key / version (build-managed) and the Safari-only edits made by
                  prepare_safari_extension.py (no key, incognito, downloads; safari block).

Exit code 0 = all present copies in sync, 1 = drift found.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "extension"
SKIP_SUFFIXES = {".pem", ".crx", ".zip", ".xpi"}
SKIP_NAMES = {".DS_Store"}
_ENDPOINT_VAR_RE = re.compile(r"(?m)^\s*var\s+([A-Z_][A-Z0-9_]*)\s*=")
_SAFARI_APPEX = "YP-Raksha Safari.app/Contents/PlugIns/YP-Raksha Safari Extension.appex/Contents/Resources"

DIR_COPIES = {
    "extension-safari": ROOT / "extension-safari",
    "installer/staging/extension": ROOT / "installer" / "staging" / "extension",
    "installer/staging-mac/extension": ROOT / "installer" / "staging-mac" / "extension",
    "release/extension/yp-raksha": ROOT / "release" / "extension" / "yp-raksha",
    "release/mac YP_Raksha.app": ROOT / "release" / "mac" / "YP_Raksha.app" / "Contents" / "Resources" / "extension",
    "staging-mac YP_Raksha.app": ROOT / "installer" / "staging-mac" / "YP_Raksha.app" / "Contents" / "Resources" / "extension",
    "release/mac Safari.appex": ROOT / "release" / "mac" / _SAFARI_APPEX,
    "staging-mac Safari.appex": ROOT / "installer" / "staging-mac" / _SAFARI_APPEX,
}
ARCHIVE_COPIES = {
    "release/extension/yp-raksha.zip": ROOT / "release" / "extension" / "yp-raksha.zip",
    "release/extension/yp-raksha.crx": ROOT / "release" / "extension" / "yp-raksha.crx",
    "release/extension/Unpacked_Extension_Chrome_Edge_Brave.zip": ROOT / "release" / "extension" / "Unpacked_Extension_Chrome_Edge_Brave.zip",
}


def _source_files() -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for p in sorted(SRC.rglob("*")):
        if not p.is_file() or p.name in SKIP_NAMES or p.suffix in SKIP_SUFFIXES:
            continue
        out[p.relative_to(SRC).as_posix()] = p.read_bytes()
    return out


def _dir_files(root: Path, wanted: set[str]) -> dict[str, bytes]:
    return {rel: (root / rel).read_bytes() for rel in wanted if (root / rel).is_file()}


def _zip_files(raw: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        return {n: zf.read(n) for n in zf.namelist() if not n.endswith("/")}


def _archive_files(path: Path) -> dict[str, bytes]:
    raw = path.read_bytes()
    if raw[:4] == b"Cr24":
        _fmt, header_len = struct.unpack_from("<II", raw, 4)
        raw = raw[12 + header_len:]
    return _zip_files(raw)


def _norm_endpoint(data: bytes) -> list[str]:
    # endpoint.js is generated per build (base URL / server host values, header comment);
    # the set of settings it defines must match.
    return sorted(m.group(1) for m in _ENDPOINT_VAR_RE.finditer(data.decode("utf-8", "replace")))


def _norm_manifest(data: bytes) -> dict:
    m = json.loads(data.decode("utf-8"))
    for k in ("key", "version", "incognito"):
        m.pop(k, None)
    perms = m.get("permissions")
    if isinstance(perms, list):
        m["permissions"] = [p for p in perms if p != "downloads"]
    bss = m.get("browser_specific_settings")
    if isinstance(bss, dict):
        bss.pop("safari", None)
        if not bss:
            m.pop("browser_specific_settings", None)
    return m


def _same(rel: str, want: bytes, got: bytes) -> bool:
    if rel == "endpoint.js":
        return _norm_endpoint(want) == _norm_endpoint(got)
    if rel == "manifest.json":
        try:
            return _norm_manifest(want) == _norm_manifest(got)
        except ValueError:
            return False
    return want == got


def _compare(label: str, src: dict[str, bytes], copy: dict[str, bytes]) -> list[str]:
    problems = []
    for rel, want in src.items():
        if rel not in copy:
            problems.append(f"{label}: missing {rel}")
        elif not _same(rel, want, copy[rel]):
            problems.append(f"{label}: {rel} differs from extension/{rel}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--strict", action="store_true", help="fail when an expected copy is missing")
    args = ap.parse_args()

    if not SRC.is_dir():
        print(f"ERROR: missing {SRC}")
        return 1
    src = _source_files()
    wanted = set(src)
    problems: list[str] = []
    missing: list[str] = []
    checked = 0

    for label, root in DIR_COPIES.items():
        if not root.is_dir():
            missing.append(label)
            continue
        problems += _compare(label, src, _dir_files(root, wanted))
        checked += 1

    for label, path in ARCHIVE_COPIES.items():
        if not path.is_file():
            missing.append(label)
            continue
        try:
            files = _archive_files(path)
        except (zipfile.BadZipFile, struct.error) as exc:
            problems.append(f"{label}: unreadable archive ({exc})")
            continue
        # Store / CRX payloads carry only top-level files (no sub-folders).
        top_level = {k: v for k, v in src.items() if "/" not in k}
        problems += _compare(label, top_level, files)
        checked += 1

    versions = set()
    for root in [SRC, *DIR_COPIES.values()]:
        mf = root / "manifest.json"
        if mf.is_file():
            try:
                versions.add(str(json.loads(mf.read_text(encoding="utf-8")).get("version") or ""))
            except ValueError:
                pass

    print(f"[sync] source: {SRC.relative_to(ROOT)} ({len(src)} files)")
    print(f"[sync] checked {checked} copies; manifest versions seen: {', '.join(sorted(v for v in versions if v)) or '-'}")
    for label in missing:
        print(f"[sync] not built yet: {label}")
    for p in problems:
        print(f"[sync] DRIFT {p}")
    if problems or (args.strict and missing):
        print("[sync] FAILED")
        return 1
    print("[sync] OK — every present copy matches extension/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
