#!/usr/bin/env bash
# Build Safari Web Extension from extension/ (must run on macOS with Xcode).
# Produces:
#   release/safari/YP-Raksha Safari.app  (converter host app + appex)
#   release/Safari_Extension_README.txt
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: Safari extension build requires macOS + Xcode."
  exit 1
fi

# Safari converter lives in full Xcode — not Command Line Tools.
# Parent Guard build may have set DEVELOPER_DIR=CLT for lipo; override here.
if [[ -d /Applications/Xcode.app/Contents/Developer ]]; then
  export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
  export PATH="/Applications/Xcode.app/Contents/Developer/usr/bin:$PATH"
fi

if ! command -v xcrun >/dev/null 2>&1; then
  echo "ERROR: Xcode CLT missing. Run: xcode-select --install"
  exit 1
fi
if ! xcrun --find safari-web-extension-converter >/dev/null 2>&1; then
  echo "ERROR: safari-web-extension-converter not found. Install full Xcode from App Store."
  echo "  Then accept license: sudo xcodebuild -license accept"
  exit 1
fi
# Fail early with a clear message if license not accepted
if ! xcodebuild -version >/dev/null 2>&1; then
  echo "ERROR: Xcode license not accepted (or xcodebuild broken)."
  echo "  Fix: sudo xcodebuild -license accept"
  echo "  Then re-run: ./installer/build_safari_extension.sh"
  exit 1
fi

PYTHON="${PYTHON:-python3}"
"$PYTHON" scripts/prepare_safari_extension.py

SRC="$ROOT/extension-safari"
BUILD="$ROOT/build/safari-xcode"
OUT="$ROOT/build/safari-out"
rm -rf "$BUILD" "$OUT"
mkdir -p "$BUILD" "$OUT"
mkdir -p "$ROOT/release/mac" "$ROOT/release/extension"

APP_NAME="YP-Raksha Safari"
BUNDLE_ID="com.yespanchi.raksha.safari"

echo "============================================================"
echo " Converting Chromium extension → Safari Web Extension"
echo "============================================================"
xcrun safari-web-extension-converter "$SRC" \
  --project-location "$BUILD" \
  --app-name "$APP_NAME" \
  --bundle-identifier "$BUNDLE_ID" \
  --macos-only \
  --force \
  --no-open \
  --no-prompt

# Finder for generated .xcodeproj
PROJ="$(find "$BUILD" -name '*.xcodeproj' -maxdepth 3 | head -n 1 || true)"
if [[ -z "$PROJ" ]]; then
  echo "ERROR: converter did not produce an Xcode project under $BUILD"
  ls -laR "$BUILD" || true
  exit 1
fi
PROJ_DIR="$(dirname "$PROJ")"
SCHEME="$APP_NAME"

# Converter often sets app ID to com…YP-Raksha-Safari while extension is
# com…safari.Extension — ValidateEmbeddedBinary requires extension ID to be
# prefixed by the parent app ID. Force both to a matching pair.
"$PYTHON" - "$PROJ" "$BUNDLE_ID" <<'PY'
import pathlib, re, sys
proj = pathlib.Path(sys.argv[1])
base = sys.argv[2]
app_id = base
ext_id = f"{base}.Extension"
# Prefer project.xcproj (Xcode 16+/26+) then classic project.pbxproj
candidates = [
    proj / "project.xcproj",
    proj / "project.pbxproj",
]
text_path = next((p for p in candidates if p.is_file()), None)
if text_path is None:
    print(f"WARNING: no project.xcproj/pbxproj under {proj}", file=sys.stderr)
    raise SystemExit(0)
text = text_path.read_text(encoding="utf-8")
# Replace any PRODUCT_BUNDLE_IDENTIFIER assignments for host vs extension
# Host often becomes com….YP-Raksha-Safari; extension already …safari.Extension
text2 = text
# Force every PRODUCT_BUNDLE_IDENTIFIER containing YP-Raksha-Safari → app_id
text2 = re.sub(
    r'(PRODUCT_BUNDLE_IDENTIFIER["\s:=]+)[^"\s,;]+YP-Raksha-Safari[^"\s,;]*',
    rf'\g<1>{app_id}',
    text2,
)
# Also set explicit JSON-style keys if present
text2 = re.sub(
    r'("PRODUCT_BUNDLE_IDENTIFIER"\s*:\s*")[^"]*YP-Raksha-Safari[^"]*(")',
    rf'\g<1>{app_id}\g<2>',
    text2,
)
# Ensure extension id is under app prefix
text2 = re.sub(
    r'("PRODUCT_BUNDLE_IDENTIFIER"\s*:\s*")[^"]*\.Extension(")',
    rf'\g<1>{ext_id}\g<2>',
    text2,
)
text2 = re.sub(
    r'(PRODUCT_BUNDLE_IDENTIFIER["\s:=]+)[^"\s,;]*\.Extension\b',
    rf'\g<1>{ext_id}',
    text2,
)
if text2 != text:
    text_path.write_text(text2, encoding="utf-8")
    print(f"Patched bundle IDs → app={app_id} ext={ext_id} ({text_path.name})")
else:
    # Fallback: replace the known mismatched app id literally
    lit = text.replace("com.yespanchi.raksha.YP-Raksha-Safari", app_id)
    if lit != text:
        text_path.write_text(lit, encoding="utf-8")
        print(f"Patched app bundle ID → {app_id} ({text_path.name})")
    else:
        print(f"NOTE: bundle IDs already OK or unrecognized format in {text_path.name}")
PY

echo ""
echo "Building Safari extension app (Release)…"
# DerivedData local to repo so CI/dev machines stay clean
DERIVED="$BUILD/DerivedData"
mkdir -p "$DERIVED"
xcodebuild \
  -project "$PROJ" \
  -scheme "$SCHEME" \
  -configuration Release \
  -derivedDataPath "$DERIVED" \
  -destination 'generic/platform=macOS' \
  MACOSX_DEPLOYMENT_TARGET="${SAFARI_MIN_MACOS:-12.0}" \
  ARCHS="arm64 x86_64" \
  ONLY_ACTIVE_ARCH=NO \
  CODE_SIGN_IDENTITY="-" \
  CODE_SIGNING_ALLOWED=YES \
  CODE_SIGNING_REQUIRED=NO \
  AD_HOC_CODE_SIGNING_ALLOWED=YES \
  build

APP_BUILT="$(find "$DERIVED" -type d -name "${APP_NAME}.app" | head -n 1 || true)"
if [[ -z "$APP_BUILT" ]]; then
  # Some Xcode versions nest differently
  APP_BUILT="$(find "$DERIVED/Build/Products" -type d -name '*.app' | head -n 1 || true)"
fi
if [[ -z "$APP_BUILT" || ! -d "$APP_BUILT" ]]; then
  echo "ERROR: Safari .app not found after xcodebuild"
  find "$DERIVED" -name '*.app' 2>/dev/null | head -n 20 || true
  exit 1
fi

cp -R "$APP_BUILT" "$OUT/"
# Also stage next to release root for ZIP packaging
STAGE_APP="$OUT/$(basename "$APP_BUILT")"
mkdir -p "$ROOT/release/mac"
rm -rf "$ROOT/release/mac/${APP_NAME}.app"
cp -R "$STAGE_APP" "$ROOT/release/mac/${APP_NAME}.app"

# Developer ID + hardened runtime + notarize (Xcode built it ad-hoc → Gatekeeper rejects
# it on other Macs). Keeps the sandbox entitlements, drops get-task-allow (notary refuses it).
# shellcheck source=installer/codesign_identity.sh
source "$ROOT/installer/codesign_identity.sh"
SAF_APP="$ROOT/release/mac/${APP_NAME}.app"
SAF_ID="$(raksha_codesign_identity)"
if security find-identity -v -p codesigning 2>/dev/null | grep -F "$SAF_ID" | grep -q 'Developer ID Application'; then
  _ent_dir="$(mktemp -d)"
  _resign() {  # _resign <bundle> <name>
    local b="$1" e="$_ent_dir/$2.plist"
    codesign -d --entitlements - --xml "$b" > "$e" 2>/dev/null || true
    /usr/libexec/PlistBuddy -c "Delete :com.apple.security.get-task-allow" "$e" >/dev/null 2>&1 || true
    if [[ -s "$e" ]]; then
      codesign --force --options runtime --timestamp --entitlements "$e" --sign "$SAF_ID" "$b"
    else
      codesign --force --options runtime --timestamp --sign "$SAF_ID" "$b"
    fi
  }
  for _appex in "$SAF_APP"/Contents/PlugIns/*.appex; do
    [[ -d "$_appex" ]] && _resign "$_appex" appex
  done
  _resign "$SAF_APP" app
  echo "Signed ${APP_NAME}.app with Developer ID $SAF_ID"
  raksha_notarize_app "$SAF_APP"
else
  echo "NOTE: no Developer ID Application cert — ${APP_NAME}.app stays ad-hoc (Gatekeeper warns on other Macs)."
fi

# Critical: never edit Resources inside this .app after this point.
# Post-sign changes to manifest.json / page_hook.js / endpoint.js invalidate the seal.
echo ""
echo "Verifying code signature (must stay valid — do not patch Resources later)…"
if ! codesign -vv --deep "$ROOT/release/mac/${APP_NAME}.app" 2>&1; then
  echo "ERROR: Safari app signature invalid right after build."
  exit 1
fi
# Safari app lives under release/mac/ (single Mac folder layout)

# Guard base URL comes from extension/endpoint.js, which sync_config_from_env.py writes from .env
# (PAC_HTTP_HOST / PAC_HTTP_PORT) — never hardcode a port here.
GUARD_BASE="$(sed -n 's/.*GATEWAY_GUARD_BASE = "\(.*\)".*/\1/p' "$ROOT/extension/endpoint.js" 2>/dev/null | head -n 1)"
if [[ -z "$GUARD_BASE" ]]; then
  echo "ERROR: GATEWAY_GUARD_BASE missing in extension/endpoint.js — run: python configure_env.py --sync-only"
  exit 1
fi
cat > "$ROOT/release/mac/Safari_Extension_README.txt" <<EOF
YP-Raksha — Safari Extension (macOS)
====================================

1. Install Guard first: run Install_YP_Raksha.command (YP_Raksha.app → /Applications).
2. Open "YP-Raksha Safari.app" from this package (or /Applications if installed).
3. macOS may ask to enable the extension — click Open Safari Settings / Allow.
4. Safari → Settings → Extensions → enable "YP-Raksha".
5. Grant access to all websites when prompted (required for AI site DLP).
6. Turn OFF iCloud Private Relay (System Settings → Apple ID → iCloud → Private Relay).
7. Fully quit Safari (Cmd+Q) and reopen. Visit a monitored AI site.

Handshake: extension talks to Guard at ${GUARD_BASE}/
Health:    ${GUARD_BASE}/extension/status  → connected
EOF
cp -f "$ROOT/release/mac/Safari_Extension_README.txt" "$ROOT/installer/Safari_Extension_README.txt"
cp -f "$ROOT/release/mac/Safari_Extension_README.txt" "$ROOT/release/extension/Safari_Extension_README.txt" 2>/dev/null || mkdir -p "$ROOT/release/extension" && cp -f "$ROOT/release/mac/Safari_Extension_README.txt" "$ROOT/release/extension/Safari_Extension_README.txt"

echo ""
echo "SUCCESS — Safari extension app:"
echo "  $ROOT/release/mac/${APP_NAME}.app"
ls -la "$ROOT/release/mac/${APP_NAME}.app"
