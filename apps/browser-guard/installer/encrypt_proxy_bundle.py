#!/usr/bin/env python3
"""Pre-build tool: Encrypts Gateway proxy parts into a secure AES-256-GCM bundle.

This runs automatically before PyInstaller / Inno Setup builds to ensure
ZERO plain text Python code is shipped to client endpoints.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS_DIR = ROOT / "proxy" / "gateway_proxy_parts"
if (PARTS_DIR / "gateway_proxy_parts").is_dir():
    PARTS_DIR = PARTS_DIR / "gateway_proxy_parts"
OUTPUT_ENC = PARTS_DIR / "gateway_proxy_parts.enc"

sys.path.insert(0, str(PARTS_DIR))
import bundle_crypto


def main() -> int:
    print("=" * 60)
    print(" Gateway Guard — Encrypting Proxy Engine Bundle")
    print("=" * 60)
    if not PARTS_DIR.is_dir():
        print(f"ERROR: Missing {PARTS_DIR}", file=sys.stderr)
        return 1

    stats = bundle_crypto.encrypt_parts_bundle(PARTS_DIR, OUTPUT_ENC)
    print(f"Encrypted {len(stats)} proxy parts:")
    for name, size in stats.items():
        print(f"  • {name} -> {size} bytes (bytecode)")

    code_enc = ROOT / "proxy" / "gateway_guard_code.enc"
    code_stats = bundle_crypto.encrypt_guard_code_bundle(ROOT, code_enc)
    print(f"Encrypted {len(code_stats)} Guard code files into {code_enc.name}")

    total_kb = OUTPUT_ENC.stat().st_size / 1024
    code_kb = code_enc.stat().st_size / 1024
    print(f"\nSUCCESS: {OUTPUT_ENC.name} ({total_kb:.1f} KB), {code_enc.name} ({code_kb:.1f} KB)")

    # Mirror to all runtime & installed Guard destinations
    import os
    import shutil
    parent_enc = ROOT / "proxy" / "gateway_proxy_parts" / "gateway_proxy_parts.enc"
    if parent_enc != OUTPUT_ENC:
        try:
            shutil.copy2(OUTPUT_ENC, parent_enc)
            print(f"  -> Mirrored to {parent_enc}")
        except Exception as e:
            print(f"  -> Mirror parent failed: {e}")
    home = Path(os.path.expanduser("~"))
    local_app_data = Path(os.environ.get("LOCALAPPDATA") or str(home))
    deploy_dirs = [
        local_app_data / "Programs" / "Gateway" / "Guard",
        local_app_data / "Programs" / "YP" / "Raksha",
        local_app_data / "Gateway" / "Guard",
        local_app_data / "YP" / "Raksha",
        local_app_data / "Programs" / "YP Raksha",
        # macOS live Guard data dir (hot-deploy without full rebuild)
        home / "Library" / "Application Support" / "Gateway" / "Guard",
        ROOT / "release",
        ROOT / "release" / "mac",
        ROOT / "release" / "mac-intel",
        ROOT / "release" / "macos",  # legacy
        ROOT / "release" / "windows",
    ]
    def _unlock_and_copy(src: Path, dst: Path) -> None:
        if sys.platform == "darwin" and dst.is_file():
            import subprocess
            subprocess.run(["chflags", "nouchg", str(dst)], capture_output=True, check=False)
        shutil.copy2(src, dst)

    for installed_guard_dir in deploy_dirs:
        if not installed_guard_dir.is_dir():
            continue
        try:
            _unlock_and_copy(code_enc, installed_guard_dir / "gateway_guard_code.enc")
            print(f"  -> Deployed to {installed_guard_dir / 'gateway_guard_code.enc'}")
        except Exception as e:
            print(f"  -> Deploy to {installed_guard_dir} failed: {e}")
        try:
            _unlock_and_copy(OUTPUT_ENC, installed_guard_dir / "gateway_proxy_parts.enc")
            print(f"  -> Deployed to {installed_guard_dir / 'gateway_proxy_parts.enc'}")
            # Same nested path mitm loads (Mac Resources/…/gateway_proxy_parts + Windows release).
            nested = installed_guard_dir / "gateway_proxy_parts"
            if nested.is_dir() or installed_guard_dir.name in ("Guard", "windows", "mac", "release"):
                nested.mkdir(parents=True, exist_ok=True)
                _unlock_and_copy(OUTPUT_ENC, nested / "gateway_proxy_parts.enc")
        except Exception:
            pass
        # Hot-update the active proxy_bundle so a running Guard picks up the new .enc
        # after restart (active.json points at proxy_bundle/<sha16>/...).
        # Must also refresh per-file SHA-256 in active.json or Guard falls back to built-in.
        try:
            active_json = installed_guard_dir / "proxy_bundle" / "active.json"
            if active_json.is_file():
                import hashlib
                import json as _json
                import time as _time
                meta = _json.loads(active_json.read_text(encoding="utf-8") or "{}")
                sha = str((meta or {}).get("sha256") or "").strip()
                if sha:
                    active_dir = installed_guard_dir / "proxy_bundle" / sha[:16]
                    parts_dir = active_dir / "gateway_proxy_parts"
                    if active_dir.is_dir():
                        shutil.copy2(code_enc, active_dir / "gateway_guard_code.enc")
                        parts_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(OUTPUT_ENC, parts_dir / "gateway_proxy_parts.enc")
                        files = meta.get("files") if isinstance(meta.get("files"), dict) else {}
                        new_files = {}
                        for rel in files:
                            fp = active_dir.joinpath(*str(rel).split("/"))
                            if fp.is_file():
                                new_files[rel] = hashlib.sha256(fp.read_bytes()).hexdigest()
                            else:
                                new_files[rel] = files[rel]
                        meta["files"] = new_files
                        meta["applied_at"] = int(_time.time())
                        active_json.write_text(_json.dumps(meta, indent=2), encoding="utf-8")
                        boot_json = installed_guard_dir / "proxy_bundle" / "boot.json"
                        boot_json.write_text(
                            _json.dumps({"sha256": sha, "attempts": 0, "at": int(_time.time())}),
                            encoding="utf-8",
                        )
                        print(f"  -> Hot-deployed into active proxy_bundle {active_dir.name} (hashes refreshed)")
        except Exception as e:
            print(f"  -> proxy_bundle hot-deploy skipped: {e}")
        # Also refresh bundled .app Resources when present next to release/
        for app_res in (
            installed_guard_dir / "YP_Raksha.app" / "Contents" / "Resources",
            installed_guard_dir / "Contents" / "Resources",
        ):
            if app_res.is_dir():
                try:
                    import subprocess

                    # uchg on live .app Resources blocks hot-deploy mid-run.
                    _unlock_and_copy(code_enc, app_res / "gateway_guard_code.enc")
                    _unlock_and_copy(OUTPUT_ENC, app_res / "gateway_proxy_parts.enc")
                    # browser_ai_proxy._load_parts() reads parts/gateway_proxy_parts.enc
                    # FIRST — refreshing only the Resources root left the old engine live.
                    nested_parts = app_res / "gateway_proxy_parts"
                    if nested_parts.is_dir():
                        _unlock_and_copy(OUTPUT_ENC, nested_parts / "gateway_proxy_parts.enc")
                    print(f"  -> Deployed into {app_res}")
                    # Changing files inside a signed .app breaks its seal ("a sealed
                    # resource is missing or invalid") → re-sign it (macOS only).
                    if sys.platform == "darwin":
                        app_bundle = app_res.parent.parent
                        ident = os.environ.get("RAKSHA_CODESIGN_ID", "").strip()
                        if not ident:
                            # Same stable identity as build_macos.sh — ad-hoc here would
                            # void Accessibility/Input Monitoring grants on every encrypt.
                            helper = Path(__file__).resolve().parent / "codesign_identity.sh"
                            try:
                                ident = subprocess.run(
                                    ["bash", "-c", f'source "{helper}" && raksha_codesign_identity'],
                                    capture_output=True, text=True, check=False, timeout=20,
                                ).stdout.strip()
                            except Exception:
                                ident = ""
                        ident = ident or "-"
                        r = subprocess.run(
                            ["codesign", "--force", "--deep", "--sign", ident, str(app_bundle)],
                            capture_output=True, text=True, check=False,
                        )
                        print(f"  -> Re-signed {app_bundle.name} ({'ad-hoc' if ident == '-' else ident})"
                              + ("" if r.returncode == 0 else f" FAILED: {r.stderr.strip()[:160]}"))
                except Exception as e:
                    print(f"  -> App Resources deploy failed ({app_res}): {e}")

    print("Encryption: AES-256-GCM + Hardware Acceleration + In-Memory Decryption")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
