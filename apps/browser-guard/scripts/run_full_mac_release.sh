#!/usr/bin/env bash
# Detached full macOS release: .app + Safari + .pkg + .dmg, all Developer-ID signed.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "$ROOT/../.." && pwd)"
LOG="${RAKSHA_BUILD_LOG:-/tmp/raksha-build/mac-build.log}"
mkdir -p "$(dirname "$LOG")"
exec > >(tee -a "$LOG") 2>&1

export PYTHON="${PYTHON:-$ROOT/.venv-guard/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
  PYTHON="$(command -v python3.12 || command -v python3)"
fi

echo "============================================================"
echo " FULL MAC RELEASE  $(date)"
echo " ROOT=$ROOT"
echo " PYTHON=$PYTHON"
echo "============================================================"

cd "$REPO"
export PYTHON
make build-guard-mac

echo ""
echo "============================================================"
echo " VERIFY SIGNATURES"
echo "============================================================"
APP="$ROOT/release/mac/YP_Raksha.app"
PKG="$ROOT/release/mac/YP_Raksha_Setup.pkg"
DMG="$ROOT/release/mac/YP_Raksha.dmg"
SAFARI="$ROOT/release/mac/YP-Raksha Safari.app"

for p in "$APP" "$SAFARI"; do
  if [[ -d "$p" ]]; then
    echo "--- codesign verify: $p"
    codesign --verify --deep --strict --verbose=2 "$p" || true
    codesign -dv --verbose=2 "$p" 2>&1 | rg -i 'Authority|Identifier|Signature|TeamIdentifier|flags' || true
  else
    echo "MISSING: $p"
  fi
done

if [[ -f "$PKG" ]]; then
  echo "--- pkgutil: $PKG"
  pkgutil --check-signature "$PKG" || true
  ls -lh "$PKG"
fi
if [[ -f "$DMG" ]]; then
  echo "--- dmg: $DMG"
  ls -lh "$DMG"
  codesign -dv --verbose=2 "$DMG" 2>&1 | head -20 || true
fi

echo "DONE_FULL_MAC_RELEASE $(date)"
