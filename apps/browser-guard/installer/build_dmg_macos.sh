#!/usr/bin/env bash
# Build YP_Raksha.dmg — world-standard Mac download disk image
# (drag .app → Applications; Setup.pkg included when available).
# Prereq: release/mac/YP_Raksha.app (run installer/build_macos.sh first).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: .dmg build requires macOS"
  exit 1
fi

VERSION="$(tr -d '[:space:]\ufeff' < release/VERSION.txt 2>/dev/null || true)"
VERSION="${VERSION//$'\xef\xbb\xbf'/}"
if [[ -z "${VERSION}" ]]; then
  VERSION="1.5"
fi

APP_REL="release/mac/YP_Raksha.app"
if [[ ! -d "$APP_REL" ]]; then
  if [[ -d "release/mac/Gateway_Guard.app" ]]; then
    APP_REL="release/mac/Gateway_Guard.app"
  elif [[ -d "release/YP_Raksha.app" ]]; then
    APP_REL="release/YP_Raksha.app"
  elif [[ -d "release/Gateway_Guard.app" ]]; then
    APP_REL="release/Gateway_Guard.app"
  else
    echo "ERROR: $APP_REL missing — run installer/build_macos.sh first"
    exit 1
  fi
fi

# shellcheck source=installer/codesign_identity.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/codesign_identity.sh"

WORK="$ROOT/build/dmg"
STAGE="$WORK/stage"
rm -rf "$WORK"
mkdir -p "$STAGE"

echo "============================================================"
echo " Building YP_Raksha.dmg  v${VERSION}"
echo "============================================================"

# Classic layout: .app + Applications symlink
ditto --norsrc --noextattr "$APP_REL" "$STAGE/YP_Raksha.app"
ln -s /Applications "$STAGE/Applications"

# Full enterprise installer (LaunchAgent / extension staging) when already built
PKG_REL=""
for cand in release/mac/YP_Raksha_Setup.pkg release/YP_Raksha_Setup.pkg; do
  if [[ -f "$cand" ]]; then
    PKG_REL="$cand"
    break
  fi
done
if [[ -n "$PKG_REL" ]]; then
  cp -f "$PKG_REL" "$STAGE/YP_Raksha_Setup.pkg"
  echo "Included: YP_Raksha_Setup.pkg"
fi

# Short open-me note for employees
cat > "$STAGE/README.txt" <<EOF
YP Raksha ${VERSION} — macOS

Recommended (full install, like Windows Setup.exe):
  Double-click YP_Raksha_Setup.pkg

Quick copy only (no LaunchAgent / postinstall):
  Drag YP_Raksha.app onto Applications

After install: enable Safari extension if prompted; load Chromium extension once if needed.
EOF

# Keep the already-signed .app from release/ (no re-seal — contents unchanged)

mkdir -p release/mac
OUT_DMG="$ROOT/release/mac/YP_Raksha.dmg"
rm -f "$OUT_DMG"

VOL_NAME="YP Raksha ${VERSION}"
echo "Creating disk image…"
# Single-pass compressed image (no detach/mount — works in CI / restricted hosts)
hdiutil create \
  -volname "$VOL_NAME" \
  -srcfolder "$STAGE" \
  -ov \
  -format UDZO \
  -imagekey zlib-level=9 \
  "$OUT_DMG"

# Sign the .dmg when Developer ID Application is available (helps Gatekeeper)
SIGN_ID="$(raksha_codesign_identity)"
if [[ "$SIGN_ID" != "-" ]] && security find-identity -p codesigning 2>/dev/null | grep -F "$SIGN_ID" | grep -q 'Developer ID Application'; then
  echo "Signing DMG with Developer ID Application…"
  if codesign --force --sign "$SIGN_ID" --timestamp "$OUT_DMG" 2>/dev/null; then
    codesign --verify --verbose=2 "$OUT_DMG" || true
    raksha_notarize "$OUT_DMG"
  else
    echo "WARNING: DMG codesign failed (often Apple timestamp). Shipping unsigned $OUT_DMG"
  fi
else
  echo "NOTE: unsigned .dmg (no Developer ID Application). Other Macs may need Right-click → Open."
fi

ls -lh "$OUT_DMG"
echo "SUCCESS — $OUT_DMG"
echo "  Open → drag .app to Applications, or double-click YP_Raksha_Setup.pkg"
