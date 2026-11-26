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
        ROOT / "release" / "macos",  # legacy
        ROOT / "release" / "windows",
    ]
    for installed_guard_dir in deploy_dirs:
        if not installed_guard_dir.is_dir():
            continue
        try:
            shutil.copy2(code_enc, installed_guard_dir / "gateway_guard_code.enc")
            print(f"  -> Deployed to {installed_guard_dir / 'gateway_guard_code.enc'}")
        except Exception as e:
            print(f"  -> Deploy to {installed_guard_dir} failed: {e}")
        try:
            shutil.copy2(OUTPUT_ENC, installed_guard_dir / "gateway_proxy_parts.enc")
            print(f"  -> Deployed to {installed_guard_dir / 'gateway_proxy_parts.enc'}")
        except Exception:
            pass
        # Also refresh bundled .app Resources when present next to release/
        for app_res in (
            installed_guard_dir / "YP_Raksha.app" / "Contents" / "Resources",
            installed_guard_dir / "Contents" / "Resources",
        ):
            if app_res.is_dir():
                try:
                    shutil.copy2(code_enc, app_res / "gateway_guard_code.enc")
                    shutil.copy2(OUTPUT_ENC, app_res / "gateway_proxy_parts.enc")
                    print(f"  -> Deployed into {app_res}")
                except Exception as e:
                    print(f"  -> App Resources deploy failed ({app_res}): {e}")

    print("Encryption: AES-256-GCM + Hardware Acceleration + In-Memory Decryption")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
