#!/usr/bin/env bash
# Build / refresh the ALL-Mac employee package:
#   1) Merge arm64 + x86_64 → universal YP_Raksha.app
#   2) Rebuild YP_Raksha_Setup.pkg (hostArchitectures already x86_64,arm64)
#   3) Rebuild YP_Raksha_macOS.zip
#
# Prereq: both apps already built
#   release/mac/YP_Raksha.app       (Silicon)
#   build/mac-mirrors/mac-intel/YP_Raksha.app (Intel — ./build_macos_intel.sh)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: requires macOS"
  exit 1
fi

echo "============================================================"
echo " Package universal macOS (all Mac models)"
echo "============================================================"

python3 installer/merge_universal_macos_app.py

# Refresh employee docs
COMPAT_BLOCK='Supported Macs (ONE package)
---------------------------
- Apple Silicon (M1 / M2 / M3 / M4 …) — native arm64 slice
- Intel Mac — native x86_64 slice
- macOS 12 Monterey or newer
- All Mac models / years that run macOS 12+ (brand does not matter)
- NOT supported: macOS 11 and older
'

for doc in release/mac/INSTALL_MACOS.txt installer/INSTALL_MACOS.txt; do
  [[ -f "$doc" ]] || continue
  if ! grep -q 'Supported Macs (ONE package)' "$doc" 2>/dev/null; then
    # Insert after title block
    python3 - <<PY
from pathlib import Path
p = Path(r"""$doc""")
text = p.read_text(encoding="utf-8")
block = """$COMPAT_BLOCK"""
if "Supported Macs (ONE package)" not in text:
    lines = text.splitlines(True)
    # after first blank line following title
    out = []
    inserted = False
    blanks = 0
    for i, line in enumerate(lines):
        out.append(line)
        if not inserted and line.strip() == "":
            blanks += 1
            if blanks >= 1 and i > 2:
                out.append(block)
                if not block.endswith("\n"):
                    out.append("\n")
                out.append("\n")
                inserted = True
    if not inserted:
        out.insert(3, "\n" + block + "\n")
    p.write_text("".join(out), encoding="utf-8")
print("updated", p)
PY
  fi
done

# PKG
if [[ -x installer/build_pkg_macos.sh ]]; then
  echo ""
  echo "[*] Building YP_Raksha_Setup.pkg…"
  bash installer/build_pkg_macos.sh
fi

# DMG (includes .app + Applications link + Setup.pkg when present)
if [[ -x installer/build_dmg_macos.sh ]]; then
  echo ""
  echo "[*] Building YP_Raksha.dmg…"
  bash installer/build_dmg_macos.sh
fi

# Employee zip (universal app + helpers)
VERSION="$(tr -d '[:space:]\ufeff' < release/VERSION.txt 2>/dev/null || true)"
VERSION="${VERSION:-1.5}"
printf '%s\n' "$VERSION" > release/mac/VERSION.txt

ZIP_STAGE="$ROOT/build/mac-zip-universal"
rm -rf "$ZIP_STAGE"
mkdir -p "$ZIP_STAGE"
cp -a release/mac/YP_Raksha.app "$ZIP_STAGE/"
# Prefer Safari companion when present (universal from Xcode build)
if [[ -d release/mac/YP-Raksha\ Safari.app ]]; then
  cp -a "release/mac/YP-Raksha Safari.app" "$ZIP_STAGE/"
fi
for f in \
  Install_YP_Raksha.command Turn_On_YP_Raksha.command Turn_Off_YP_Raksha.command \
  Uninstall_YP_Raksha.command Update_YP_Raksha_macOS.command Trust_Certificate.command \
  INSTALL_MACOS.txt EMPLOYEE_README_MAC.txt UNINSTALL_MACOS.txt Safari_Extension_README.txt \
  VERSION.txt gateway_guard_config.json gateway_guard_code.enc gateway_proxy_parts.enc \
  YP_Raksha_Setup.pkg
do
  [[ -e "release/mac/$f" ]] && cp -a "release/mac/$f" "$ZIP_STAGE/"
done
if [[ -d release/mac/gateway_proxy_parts ]]; then
  cp -a release/mac/gateway_proxy_parts "$ZIP_STAGE/"
fi

OUT_ZIP="$ROOT/release/mac/YP_Raksha_macOS.zip"
rm -f "$OUT_ZIP"
(
  cd "$ZIP_STAGE"
  zip -qr "$OUT_ZIP" .
)

echo ""
echo "============================================================"
echo " SUCCESS — all-Mac package ready"
echo "  App:  release/mac/YP_Raksha.app   ($(lipo -info release/mac/YP_Raksha.app/Contents/MacOS/YP_Raksha 2>/dev/null | tr -d '\n'))"
echo "  PKG:  release/mac/YP_Raksha_Setup.pkg"
echo "  DMG:  release/mac/YP_Raksha.dmg"
echo "  ZIP:  release/mac/YP_Raksha_macOS.zip"
echo "============================================================"
