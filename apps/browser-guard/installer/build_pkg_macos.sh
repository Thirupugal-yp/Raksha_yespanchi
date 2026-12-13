#!/usr/bin/env bash
# Build YP_Raksha_Setup.pkg — macOS equivalent of Windows YP_Raksha_Setup.exe
# Double-click Installer.app-style wizard via productbuild / macOS Installer.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: .pkg build requires macOS"
  exit 1
fi

# Fail closed: never ship stale PAC/backend baked into endpoint.js / config.
PYTHON="${PYTHON:-}"
if [[ -z "$PYTHON" ]]; then
  if [[ -x "$ROOT/.venv-guard/bin/python" ]]; then
    PYTHON="$ROOT/.venv-guard/bin/python"
  else
    PYTHON="$(command -v python3 || command -v python || true)"
  fi
fi
if [[ -z "$PYTHON" ]]; then
  echo "ERROR: python3 required for sync/verify before .pkg build"
  exit 1
fi
echo "Preflight: sync + verify Guard artifacts vs .env"
"$PYTHON" scripts/sync_config_from_env.py
"$PYTHON" scripts/verify_guard_env_sync.py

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

WORK="$ROOT/build/pkg"
PAYLOAD="$WORK/payload"
SCRIPTS="$WORK/scripts"
RES="$WORK/resources"
COMPONENTS="$WORK/components"
rm -rf "$WORK"
mkdir -p "$PAYLOAD/Applications" "$SCRIPTS" "$RES" "$COMPONENTS"

echo "============================================================"
echo " Building YP_Raksha_Setup.pkg  v${VERSION}"
echo "============================================================"

# Payload: Guard + Safari companion (when built)
cp -R "$APP_REL" "$PAYLOAD/Applications/YP_Raksha.app"
if [[ -d "release/mac/YP-Raksha Safari.app" ]]; then
  cp -R "release/mac/YP-Raksha Safari.app" "$PAYLOAD/Applications/YP-Raksha Safari.app"
  echo "Included: YP-Raksha Safari.app"
elif [[ -d "release/YP-Raksha Safari.app" ]]; then
  cp -R "release/YP-Raksha Safari.app" "$PAYLOAD/Applications/YP-Raksha Safari.app"
  echo "Included: YP-Raksha Safari.app"
fi

# Embed current config into the app Resources (same as Windows staging)
mkdir -p "$PAYLOAD/Applications/YP_Raksha.app/Contents/Resources"
if [[ -f "config/gateway_guard_config.json" ]]; then
  cp -f "config/gateway_guard_config.json" \
    "$PAYLOAD/Applications/YP_Raksha.app/Contents/Resources/gateway_guard_config.json"
fi
printf '%s\n' "$VERSION" > "$PAYLOAD/Applications/YP_Raksha.app/Contents/Resources/VERSION.txt"

# Embed Chromium extension so .pkg postinstall can stage it automatically
EXT_EMBED=""
for cand in extension release/extension/yp-raksha release/yp-raksha installer/staging-mac/extension; do
  if [[ -d "$cand" && -f "$cand/manifest.json" ]]; then
    EXT_EMBED="$cand"
    break
  fi
done
if [[ -n "$EXT_EMBED" ]]; then
  rm -rf "$PAYLOAD/Applications/YP_Raksha.app/Contents/Resources/extension"
  mkdir -p "$PAYLOAD/Applications/YP_Raksha.app/Contents/Resources/extension"
  cp -R "$EXT_EMBED"/. "$PAYLOAD/Applications/YP_Raksha.app/Contents/Resources/extension/"
  echo "Embedded Chromium extension from $EXT_EMBED"
fi

# Config/VERSION/extension were written into the payload copy -> re-seal (stable identity when available)
PAYLOAD_APP="$PAYLOAD/Applications/YP_Raksha.app"
# shellcheck source=installer/codesign_identity.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/codesign_identity.sh"
raksha_sign_app "$PAYLOAD_APP"

# preinstall clears delete-locks so updates can replace the .app; postinstall re-locks after start
for _scr in preinstall postinstall; do
  cp -f "installer/pkg-scripts/$_scr" "$SCRIPTS/$_scr"
  python3 -c "from pathlib import Path; p=Path(r'''$SCRIPTS/$_scr'''); p.write_bytes(p.read_bytes().replace(b'\r\n', b'\n').replace(b'\r', b'\n'))"
  chmod +x "$SCRIPTS/$_scr"
done

# Health URL from env / synced config (never hardcode PAC port)
PAC_HOST="${PAC_HTTP_HOST:-}"
PAC_PORT="${PAC_HTTP_PORT:-}"
if [[ -z "$PAC_PORT" && -f config/gateway_guard_config.json ]]; then
  PAC_PORT="$(python3 -c "import json; j=json.load(open('config/gateway_guard_config.json')); print(j.get('pac_http_port') or '')" 2>/dev/null || true)"
  PAC_HOST="$(python3 -c "import json; j=json.load(open('config/gateway_guard_config.json')); print((j.get('pac_http_host') or j.get('listen_host') or '').strip())" 2>/dev/null || true)"
fi
if [[ -z "$PAC_PORT" ]]; then
  echo "ERROR: PAC_HTTP_PORT is not set in .env (and config/gateway_guard_config.json has no pac_http_port)." >&2
  echo "  Set PAC_HTTP_PORT in repo .env, then: make sync-guard-config" >&2
  exit 1
fi
PAC_HOST="${PAC_HOST:-127.0.0.1}"
HEALTH_URL="http://${PAC_HOST}:${PAC_PORT}/"

# Welcome / readme for Installer UI
cat > "$RES/welcome.html" <<EOF
<html><body style="font-family:-apple-system,Helvetica,Arial,sans-serif;font-size:13px;color:#222;padding:12px;">
<h2>YP Raksha Setup</h2>
<p>This installer installs <b>YP Raksha</b> (enterprise AI browser guard) — the macOS equivalent of <code>YP_Raksha_Setup.exe</code> on Windows.</p>
<ul>
  <li>Installs <code>YP_Raksha.app</code> into <code>/Applications</code></li>
  <li>Registers login autostart (LaunchAgent KeepAlive) and starts Guard</li>
  <li>Stages Chromium extension + installs Safari companion when packaged</li>
  <li>Connects to company website automatically when network is available</li>
</ul>
<p>Version: <b>${VERSION}</b></p>
<p>After install Guard stays running. Enable Safari extension (Settings → Extensions) and load Chromium extension once if prompted.</p>
<p>Health check: <code>${HEALTH_URL}</code></p>
</body></html>
EOF

README_SRC=""
for cand in release/mac/INSTALL_MACOS.txt release/INSTALL_MACOS.txt installer/INSTALL_MACOS.txt; do
  [[ -f "$cand" ]] && README_SRC="$cand" && break
done
if [[ -n "$README_SRC" ]]; then
  cp -f "$README_SRC" "$RES/readme.txt"
else
  echo "YP Raksha ${VERSION} — see Install_YP_Raksha.command docs." > "$RES/readme.txt"
fi

COMPONENT_PKG="$COMPONENTS/YP_Raksha.pkg"
pkgbuild \
  --root "$PAYLOAD" \
  --install-location "/" \
  --scripts "$SCRIPTS" \
  --identifier "com.yespanchi.raksha.pkg" \
  --version "$VERSION" \
  "$COMPONENT_PKG"

DIST_XML="$WORK/Distribution.xml"
cat > "$DIST_XML" <<EOF
<?xml version="1.0" encoding="utf-8"?>
<installer-gui-script minSpecVersion="2">
    <title>YP Raksha</title>
    <organization>com.yespanchi</organization>
    <domains enable_anywhere="false" enable_currentUserHome="false" enable_localSystem="true"/>
    <options customize="never" require-scripts="true" hostArchitectures="x86_64,arm64"/>
    <welcome file="welcome.html" mime-type="text/html"/>
    <readme file="readme.txt" mime-type="text/plain"/>
    <pkg-ref id="com.yespanchi.raksha.pkg"/>
    <choices-outline>
        <line choice="default"/>
    </choices-outline>
    <choice id="default" title="YP Raksha" description="Install YP Raksha Guard and Safari extension">
        <pkg-ref id="com.yespanchi.raksha.pkg"/>
    </choice>
    <pkg-ref id="com.yespanchi.raksha.pkg" version="${VERSION}" onConclusion="none">YP_Raksha.pkg</pkg-ref>
</installer-gui-script>
EOF

mkdir -p release
mkdir -p "$ROOT/release/mac"
OUT_PKG="$ROOT/release/mac/YP_Raksha_Setup.pkg"
rm -f "$OUT_PKG"

productbuild \
  --distribution "$DIST_XML" \
  --resources "$RES" \
  --package-path "$COMPONENTS" \
  "$OUT_PKG"

# Optional: sign if Developer ID Installer identity is available
SIGN_ID="${MAC_INSTALLER_SIGN_IDENTITY:-}"
if [[ -z "$SIGN_ID" ]]; then
  SIGN_ID="$(security find-identity -v 2>/dev/null | grep -F 'Developer ID Installer' | head -n1 | sed -E 's/.*"([^"]+)".*/\1/' || true)"
fi
if [[ -n "$SIGN_ID" ]]; then
  SIGNED="$ROOT/release/mac/YP_Raksha_Setup-signed.pkg"
  echo "Signing with: $SIGN_ID"
  if productsign --sign "$SIGN_ID" "$OUT_PKG" "$SIGNED" 2>/dev/null; then
    mv -f "$SIGNED" "$OUT_PKG"
    raksha_notarize "$OUT_PKG"
  else
    # Timestamp authority often fails offline — keep productbuild unsigned pkg (still installs).
    echo "WARNING: productsign failed (often Apple timestamp). Shipping unsigned $OUT_PKG"
    echo "  Employees: Right-click → Open. Re-sign later when timestamp server is reachable."
    rm -f "$SIGNED"
  fi
else
  echo "NOTE: unsigned .pkg (no Developer ID Installer cert). Employees may need Right-click → Open."
fi

ls -lh "$OUT_PKG"
echo "SUCCESS — $OUT_PKG"
echo "  Double-click like Windows YP_Raksha_Setup.exe"
