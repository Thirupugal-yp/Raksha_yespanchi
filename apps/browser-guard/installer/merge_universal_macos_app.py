#!/usr/bin/env python3
"""Merge arm64 + x86_64 YP_Raksha.app into one universal app for all Macs.

Requires:
  release/mac/YP_Raksha.app                        (Apple Silicon)
  build/mac-mirrors/mac-intel/YP_Raksha.app        (Intel; legacy: release/mac-intel/)

Writes:
  release/mac/YP_Raksha.app                        (universal)
  build/mac-mirrors/mac-universal/YP_Raksha.app    (mirror; not a release duplicate)
"""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _is_macho(path: Path) -> bool:
    try:
        out = subprocess.check_output(["file", "-b", str(path)], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return False
    return "Mach-O" in out


def _list_machos(app: Path) -> list[str]:
    rels: list[str] = []
    for p in app.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(app).as_posix()
        if rel.startswith("Contents/_CodeSignature/"):
            continue
        if _is_macho(p):
            rels.append(rel)
    return sorted(set(rels))


def _lipo_create(arm: Path, intel: Path, dest: Path) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".lipo_tmp")
    try:
        subprocess.check_call(
            ["lipo", "-create", "-output", str(tmp), str(arm), str(intel)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        tmp.replace(dest)
        try:
            dest.chmod(dest.stat().st_mode | 0o111)
        except OSError:
            pass
        return True
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        return False


def _ensure_min_os(plist_path: Path, version: str = "12.0") -> None:
    if not plist_path.is_file():
        return
    try:
        with plist_path.open("rb") as f:
            data = plistlib.load(f)
    except Exception:
        return
    data["LSMinimumSystemVersion"] = version
    with plist_path.open("wb") as f:
        plistlib.dump(data, f)


def _sign_app(app: Path) -> None:
    """Best-effort sign. Never fail the universal merge on notarize/timestamp flakiness."""
    sign_sh = Path(__file__).resolve().parent / "codesign_identity.sh"
    if not sign_sh.is_file():
        return
    # Prefer deep ad-hoc if Developer ID timestamp fails — fleet still runs; IT can re-sign.
    script = (
        f'source "{sign_sh}"; '
        f'raksha_sign_app "{app}" || codesign --force --deep -s - "{app}" || true'
    )
    subprocess.call(["/bin/bash", "-lc", script])


def _rmtree_force(path: Path) -> None:
    """Remove a signed .app tree. CodeResources / uchg often blocks plain shutil.rmtree."""
    if not path.exists():
        return
    subprocess.call(["chflags", "-R", "nouchg,noschg", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        shutil.rmtree(path)
        return
    except OSError:
        pass
    # Last resort: /bin/rm ignores some macOS sealed-resource quirks better than shutil.
    subprocess.check_call(["rm", "-rf", str(path)])


def main() -> int:
    if sys.platform != "darwin":
        print("ERROR: universal merge requires macOS", file=sys.stderr)
        return 1

    root = _repo_root()
    arm_app = Path(os.environ.get("ARM_APP") or root / "release" / "mac" / "YP_Raksha.app")
    intel_default = root / "build" / "mac-mirrors" / "mac-intel" / "YP_Raksha.app"
    if not (intel_default / "Contents" / "MacOS").is_dir():
        intel_default = root / "release" / "mac-intel" / "YP_Raksha.app"
    intel_app = Path(os.environ.get("INTEL_APP") or intel_default)
    out_app = Path(os.environ.get("OUT_APP") or root / "release" / "mac" / "YP_Raksha.app")
    work = root / "build" / "universal-app"
    merged = work / "YP_Raksha.app"
    uni_mirror = root / "build" / "mac-mirrors" / "mac-universal" / "YP_Raksha.app"

    if not (arm_app / "Contents" / "MacOS").is_dir():
        print(f"ERROR: missing arm64 app: {arm_app}", file=sys.stderr)
        print("  Build Silicon: ./installer/build_macos.sh", file=sys.stderr)
        return 1
    if not (intel_app / "Contents" / "MacOS").is_dir():
        print(f"ERROR: missing Intel app: {intel_app}", file=sys.stderr)
        print("  Build Intel: ./build_macos_intel.sh", file=sys.stderr)
        return 1

    arm_bin = arm_app / "Contents" / "MacOS" / "YP_Raksha"
    intel_bin = intel_app / "Contents" / "MacOS" / "YP_Raksha"
    arm_file = subprocess.check_output(["file", str(arm_bin)], text=True)
    intel_file = subprocess.check_output(["file", str(intel_bin)], text=True)
    if "arm64" not in arm_file:
        print(f"ERROR: expected arm64 at {arm_bin}: {arm_file}", file=sys.stderr)
        return 1
    if "x86_64" not in intel_file:
        print(f"ERROR: expected x86_64 at {intel_bin}: {intel_file}", file=sys.stderr)
        return 1

    print("=" * 60)
    print(" Merge universal YP_Raksha.app (arm64 + x86_64)")
    print(f"  ARM:   {arm_app}")
    print(f"  Intel: {intel_app}")
    print(f"  Out:   {out_app}")
    print("=" * 60)

    if work.exists():
        _rmtree_force(work)
    work.mkdir(parents=True)
    # If OUT==ARM (normal case), snapshot arm first so we can replace out_app later
    # without depending on a sealed tree that macOS won't let shutil delete.
    arm_src = arm_app
    if arm_app.resolve() == out_app.resolve():
        arm_snap = work / "_arm_snap.app"
        shutil.copytree(arm_app, arm_snap, symlinks=True)
        arm_src = arm_snap
    shutil.copytree(arm_src, merged, symlinks=True)

    print("[*] Indexing Mach-O files...")
    arm_set = set(_list_machos(arm_src))
    intel_set = set(_list_machos(intel_app))
    all_rels = sorted(arm_set | intel_set)
    print(f"  arm64 Mach-Os: {len(arm_set)}  intel: {len(intel_set)}  union: {len(all_rels)}")

    lipo_count = copy_intel = arm_kept = lipo_fail = 0
    for i, rel in enumerate(all_rels, 1):
        if i % 40 == 0 or i == len(all_rels):
            print(f"  … {i} / {len(all_rels)}")
        a = arm_src / rel
        b = intel_app / rel
        o = merged / rel
        if a.is_file() and b.is_file():
            if _lipo_create(a, b, o):
                lipo_count += 1
            else:
                shutil.copy2(a, o)
                lipo_fail += 1
                print(f"  WARN: lipo failed, kept arm64: {rel}")
        elif b.is_file():
            o.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(b, o)
            copy_intel += 1
        else:
            arm_kept += 1

    _ensure_min_os(merged / "Contents" / "Info.plist", "12.0")
    _sign_app(merged)

    out_app.parent.mkdir(parents=True, exist_ok=True)
    _rmtree_force(out_app)
    shutil.copytree(merged, out_app, symlinks=True)

    mirror = uni_mirror
    mirror.parent.mkdir(parents=True, exist_ok=True)
    _rmtree_force(mirror)
    shutil.copytree(merged, mirror, symlinks=True)

    main = out_app / "Contents" / "MacOS" / "YP_Raksha"
    info = subprocess.check_output(["lipo", "-info", str(main)], text=True)
    print("\nMain binary:")
    print(subprocess.check_output(["file", str(main)], text=True).strip())
    print(info.strip())
    if "arm64" not in info or "x86_64" not in info:
        print("ERROR: merged main binary is not universal", file=sys.stderr)
        return 1

    print()
    print("=" * 60)
    print(" SUCCESS — universal YP_Raksha.app")
    print(f"  lipo merged : {lipo_count}")
    print(f"  intel-only  : {copy_intel}")
    print(f"  arm-kept    : {arm_kept}")
    print(f"  lipo warns  : {lipo_fail}")
    print(f"  → {out_app}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
