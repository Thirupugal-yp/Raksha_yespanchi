#!/usr/bin/env bash
# Build YP Raksha for macOS (.app + release ZIP). Run on a Mac.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Prefer Python 3.11+ (mitmproxy 10+). Override with: PYTHON=/path/to/python ./installer/build_macos.sh
if [[ -z "${PYTHON:-}" ]]; then
  if [[ -x "$ROOT/.venv-guard/bin/python" ]]; then
    PYTHON="$ROOT/.venv-guard/bin/python"
  else
    for c in python3.13 python3.12 python3.11 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 /usr/local/bin/python3.12 /usr/local/bin/python3.11 python3; do
      if command -v "$c" >/dev/null 2>&1; then
        PYTHON="$(command -v "$c")"
        break
      fi
    done
  fi
fi
if [[ -z "${PYTHON:-}" ]]; then
  echo "ERROR: Python 3.11+ required (mitmproxy 10)."
  exit 1
fi

PY_VER="$("$PYTHON" -c "import sys; print('%d.%d' % sys.version_info[:2])")"
PY_MAJOR="$("$PYTHON" -c "import sys; print(sys.version_info[0])")"
PY_MINOR="$("$PYTHON" -c "import sys; print(sys.version_info[1])")"
if [[ "$PY_MAJOR" -lt 3 || ( "$PY_MAJOR" -eq 3 && "$PY_MINOR" -lt 11 ) ]]; then
  echo "ERROR: $PYTHON is $PY_VER - need Python 3.11+ for Guard packaging."
  echo "Install: brew install python@3.12"
  echo "Then:    PYTHON=/opt/homebrew/bin/python3.12 ./installer/build_macos.sh"
  exit 1
fi

VERSION="$(tr -d '[:space:]\ufeff' < release/VERSION.txt 2>/dev/null || true)"
VERSION="${VERSION//$'\xef\xbb\xbf'/}"
if [[ -z "${VERSION}" ]]; then
  VERSION="$("$PYTHON" -c "import re, pathlib; t=pathlib.Path('agent/agent_config.py').read_text(encoding='utf-8'); m=re.search(r'AGENT_VERSION_BAKED\\s*=\\s*[\"\\']([^\"\\']+)[\"\\']', t) or re.search(r'AGENT_VERSION\\s*=\\s*[\"\\']([^\"\\']+)[\"\\']', t); print(m.group(1) if m else '0.0.0')")"
fi

echo "============================================================"
echo " YP Raksha macOS build  v${VERSION}"
echo " Python: $PYTHON ($PY_VER)"
echo "============================================================"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: Build macOS Guard on a Mac (PyInstaller cannot cross-compile Darwin)."
  echo "  On Mac:"
  echo "    cd apps/browser-guard && ./build_macos.sh"
  echo "  Or from repo root:"
  echo "    make build-guard-mac"
  exit 1
fi

# PyInstaller calls `lipo`. Full Xcode.app lipo is blocked until
# `sudo xcodebuild -license accept`. Prefer Command Line Tools for the
# Guard .app build; Safari converter still needs full Xcode separately.
if [[ -z "${DEVELOPER_DIR:-}" && -x /Library/Developer/CommandLineTools/usr/bin/lipo ]]; then
  export DEVELOPER_DIR=/Library/Developer/CommandLineTools
  export PATH="/Library/Developer/CommandLineTools/usr/bin:$PATH"
  echo "Using Command Line Tools for lipo/codesign (avoids Xcode license gate on Guard build)"
fi

for f in agent/gateway_agent.py proxy/browser_ai_proxy.py config/gateway_guard_config.json; do
  if [[ ! -f "$f" ]]; then
    echo "Missing $f"
    exit 1
  fi
done

# Generate macOS .icns from png if tools exist
for PNG in yp_raksha.png gateway_guard.png; do
  if [[ ! -f "yp_raksha.icns" && ! -f "gateway_guard.icns" && -f "$PNG" ]] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    echo "Generating icns from $PNG..."
    ICONSET="yp_raksha.iconset"
    mkdir -p "$ICONSET"
    sips -z 16 16     "$PNG" --out "$ICONSET/icon_16x16.png" >/dev/null 2>&1 || true
    sips -z 32 32     "$PNG" --out "$ICONSET/icon_16x16@2x.png" >/dev/null 2>&1 || true
    sips -z 32 32     "$PNG" --out "$ICONSET/icon_32x32.png" >/dev/null 2>&1 || true
    sips -z 64 64     "$PNG" --out "$ICONSET/icon_32x32@2x.png" >/dev/null 2>&1 || true
    sips -z 128 128   "$PNG" --out "$ICONSET/icon_128x128.png" >/dev/null 2>&1 || true
    sips -z 256 256   "$PNG" --out "$ICONSET/icon_128x128@2x.png" >/dev/null 2>&1 || true
    sips -z 256 256   "$PNG" --out "$ICONSET/icon_256x256.png" >/dev/null 2>&1 || true
    sips -z 512 512   "$PNG" --out "$ICONSET/icon_256x256@2x.png" >/dev/null 2>&1 || true
    sips -z 512 512   "$PNG" --out "$ICONSET/icon_512x512.png" >/dev/null 2>&1 || true
    iconutil -c icns "$ICONSET" -o yp_raksha.icns 2>/dev/null || true
    rm -rf "$ICONSET"
    break
  fi
done

# Preflight: modular agent + proxy parts
for f in \
  agent/agent_config.py \
  agent/agent_health.py \
  agent/agent_heartbeat.py \
  agent/agent_lifecycle.py \
  agent/agent_proxy_bundle.py \
  agent/guard_bootstrap.py \
  agent/guard_platform.py \
  proxy/gateway_proxy_parts/MANIFEST.txt \
  proxy/gateway_proxy_parts/responses_inject.py \
  proxy/gateway_proxy_parts/responses_addon.py
do
  if [[ ! -f "$f" ]]; then
    echo "Missing $f (Mac build needs latest split layout — sync repo from Windows first)"
    exit 1
  fi
done
while IFS= read -r part || [[ -n "$part" ]]; do
  part="${part#"${part%%[![:space:]]*}"}"
  part="${part%"${part##*[![:space:]]}"}"
  part="${part#$'\xef\xbb\xbf'}"
  [[ -z "$part" ]] && continue
  if [[ ! -f "proxy/gateway_proxy_parts/$part" ]]; then
    echo "Missing proxy part from MANIFEST: $part"
    exit 1
  fi
done < proxy/gateway_proxy_parts/MANIFEST.txt

# Keep Info.plist version in sync with VERSION / agent_config
SPEC=""
for cand in "$ROOT/YP_Raksha.macos.spec" "$ROOT/Gateway_Guard.macos.spec"; do
  if [[ -f "$cand" ]]; then
    SPEC="$cand"
    break
  fi
done
if [[ -n "$SPEC" ]]; then
  "$PYTHON" - "$SPEC" "$VERSION" <<'PY'
import pathlib, re, sys
spec, ver = pathlib.Path(sys.argv[1]), sys.argv[2]
text = spec.read_text(encoding="utf-8")
text2 = re.sub(
    r'("CFBundleShortVersionString":\s*")[^"]+(")',
    rf'\g<1>{ver}\g<2>',
    text,
)
text2 = re.sub(
    r'("CFBundleVersion":\s*")[^"]+(")',
    rf'\g<1>{ver}\g<2>',
    text2,
)
if text2 != text:
    spec.write_text(text2, encoding="utf-8")
    print(f"Updated {spec.name} bundle version → {ver}")
PY
fi

VENV="$ROOT/.venv-guard"
if [[ ! -d "$VENV" ]]; then
  echo "Creating venv at $VENV"
  "$PYTHON" -m venv "$VENV"
fi
# shellcheck disable=SC1091
source "$VENV/bin/activate"
PYTHON="$VENV/bin/python"

"$PYTHON" -m pip install -q --upgrade pip
"$PYTHON" -m pip install -q -r requirements-guard.txt

echo ""
echo "1) PyInstaller → YP_Raksha.app"
"$PYTHON" installer/build_agent.py

APP_REL="release/mac/YP_Raksha.app"
if [[ ! -d "$APP_REL" ]]; then
  if [[ -d "release/mac/Gateway_Guard.app" ]]; then
    APP_REL="release/mac/Gateway_Guard.app"
  elif [[ -d "release/YP_Raksha.app" ]]; then
    APP_REL="release/YP_Raksha.app"
  elif [[ -d "release/Gateway_Guard.app" ]]; then
    APP_REL="release/Gateway_Guard.app"
  else
    echo "ERROR: release/mac/YP_Raksha.app missing after build"
    exit 1
  fi
fi
if [[ -f "$APP_REL/Contents/MacOS/YP_Raksha" ]]; then
  chmod +x "$APP_REL/Contents/MacOS/YP_Raksha"
elif [[ -f "$APP_REL/Contents/MacOS/Gateway_Guard" ]]; then
  chmod +x "$APP_REL/Contents/MacOS/Gateway_Guard"
fi
mkdir -p "$APP_REL/Contents/Resources"
printf '%s\n' "$VERSION" > "$APP_REL/Contents/Resources/VERSION.txt"
printf '%s\n' "$VERSION" > release/VERSION.txt
# extension/ is the ONLY hand-edited source. Safari (extension-safari/) and the release
# copies (release/extension/yp-raksha, .crx, .zip) are regenerated from it on every build.
echo ""
echo "0) Regenerate extension variants from extension/"
"$PYTHON" scripts/prepare_safari_extension.py || { echo "ERROR: Safari extension prep failed"; exit 1; }
"$PYTHON" scripts/pack_all_extensions.py || { echo "ERROR: extension packing failed"; exit 1; }
# Chromium extension inside the app itself (not only the ZIP's staged copy): the
# installer stages <app>/Contents/Resources/extension, and extension_source_dir()
# reads manifest.json from there. Without it a release/mac install had only endpoint.js.
if [[ -d "extension" ]]; then
  rm -rf "$APP_REL/Contents/Resources/extension"
  mkdir -p "$APP_REL/Contents/Resources/extension"
  cp -R "extension"/. "$APP_REL/Contents/Resources/extension/"
  find "$APP_REL/Contents/Resources/extension" \( -name '.DS_Store' -o -name '._*' \) -delete 2>/dev/null || true
fi
# Writing VERSION.txt into the bundle breaks PyInstaller's seal -> re-sign (stable identity when available).
# shellcheck source=installer/codesign_identity.sh
source "$ROOT/installer/codesign_identity.sh"
resign_bundle() {
  raksha_sign_app "$1"
}
resign_bundle "$APP_REL"

echo ""
echo "2) Sync + verify config from repo .env (fail closed — no stale hardcodes)"
"$PYTHON" scripts/sync_config_from_env.py
"$PYTHON" scripts/verify_guard_env_sync.py

echo ""
echo "3) Build Safari Web Extension (Xcode converter)"
if [[ -f "$ROOT/installer/build_safari_extension.sh" ]]; then
  chmod +x "$ROOT/installer/build_safari_extension.sh"
  if ! "$ROOT/installer/build_safari_extension.sh"; then
    echo "WARNING: Safari extension build failed."
    echo "  Common fix: sudo xcodebuild -license accept"
    echo "  Then re-run: ./build_macos.sh"
    echo "  Continuing with Guard .app + Setup.pkg (Chrome/Edge extension still works via ZIP/CRX)."
  fi
else
  echo "WARNING: installer/build_safari_extension.sh missing — Safari extension skipped"
fi

echo ""
echo "4) Build macOS Installer Package (.pkg = Windows Setup.exe equivalent)"
if [[ -f "$ROOT/installer/build_pkg_macos.sh" ]]; then
  chmod +x "$ROOT/installer/build_pkg_macos.sh"
  if ! "$ROOT/installer/build_pkg_macos.sh"; then
    echo "WARNING: YP_Raksha_Setup.pkg failed — ZIP will still include Install_YP_Raksha.command"
  fi
else
  echo "WARNING: installer/build_pkg_macos.sh missing — .pkg skipped"
fi

echo ""
echo "4b) Build macOS Disk Image (.dmg = world-standard download)"
if [[ -f "$ROOT/installer/build_dmg_macos.sh" ]]; then
  chmod +x "$ROOT/installer/build_dmg_macos.sh"
  if ! "$ROOT/installer/build_dmg_macos.sh"; then
    echo "WARNING: YP_Raksha.dmg failed — .app / .pkg / ZIP still available"
  fi
else
  echo "WARNING: installer/build_dmg_macos.sh missing — .dmg skipped"
fi

echo ""
echo "5) Stage macOS employee package"
STAGE="installer/staging-mac"
chflags -R nouchg "$STAGE" 2>/dev/null || true
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$APP_REL" "$STAGE/YP_Raksha.app"
cp config/gateway_guard_config.json "$STAGE/gateway_guard_config.json"
if [[ -f "release/mac/YP_Raksha_Setup.pkg" ]]; then
  cp "release/mac/YP_Raksha_Setup.pkg" "$STAGE/YP_Raksha_Setup.pkg"
elif [[ -f "release/YP_Raksha_Setup.pkg" ]]; then
  cp "release/YP_Raksha_Setup.pkg" "$STAGE/YP_Raksha_Setup.pkg"
elif [[ -f "release/Gateway_Guard_Setup.pkg" ]]; then
  cp "release/Gateway_Guard_Setup.pkg" "$STAGE/YP_Raksha_Setup.pkg"
fi

copy_doc() {
  local name="$1"
  if [[ -f "release/mac/$name" ]]; then
    cp "release/mac/$name" "$STAGE/$name"
  elif [[ -f "release/extension/$name" ]]; then
    cp "release/extension/$name" "$STAGE/$name"
  elif [[ -f "release/$name" ]]; then
    cp "release/$name" "$STAGE/$name"
  elif [[ -f "installer/$name" ]]; then
    cp "installer/$name" "$STAGE/$name"
  fi
}
copy_doc "EMPLOYEE_README_MAC.txt"
copy_doc "INSTALL_MACOS.txt"
copy_doc "UNINSTALL_MACOS.txt"
copy_doc "Safari_Extension_README.txt"
copy_doc "Chromium_Extension_README.txt"

# Prefer YP_Raksha.command installers; fall back to legacy Gateway_Guard names
if [[ -f installer/Install_YP_Raksha.command ]]; then
  cp installer/Install_YP_Raksha.command "$STAGE/Install_YP_Raksha.command"
elif [[ -f installer/Install_Gateway_Guard.command ]]; then
  cp installer/Install_Gateway_Guard.command "$STAGE/Install_YP_Raksha.command"
fi
if [[ -f scripts/mac_selfcheck.sh ]]; then
  cp scripts/mac_selfcheck.sh "$STAGE/mac_selfcheck.sh"
  chmod 755 "$STAGE/mac_selfcheck.sh"
fi
if [[ -f installer/Uninstall_YP_Raksha.command ]]; then
  cp installer/Uninstall_YP_Raksha.command "$STAGE/Uninstall_YP_Raksha.command"
elif [[ -f installer/Uninstall_Gateway_Guard.command ]]; then
  cp installer/Uninstall_Gateway_Guard.command "$STAGE/Uninstall_YP_Raksha.command"
fi
if [[ -f installer/Turn_On_YP_Raksha.command ]]; then
  cp installer/Turn_On_YP_Raksha.command "$STAGE/Turn_On_YP_Raksha.command"
fi
if [[ -f installer/Turn_Off_YP_Raksha.command ]]; then
  cp installer/Turn_Off_YP_Raksha.command "$STAGE/Turn_Off_YP_Raksha.command"
fi
if [[ -f installer/Trust_Certificate.command ]]; then
  cp installer/Trust_Certificate.command "$STAGE/Trust_Certificate.command"
fi
if [[ -f release/mac/Update_YP_Raksha_macOS.command ]]; then
  cp release/mac/Update_YP_Raksha_macOS.command "$STAGE/Update_YP_Raksha_macOS.command"
elif [[ -f installer/Update_YP_Raksha_macOS.command ]]; then
  cp installer/Update_YP_Raksha_macOS.command "$STAGE/Update_YP_Raksha_macOS.command"
elif [[ -f release/Update_YP_Raksha_macOS.command ]]; then
  cp release/Update_YP_Raksha_macOS.command "$STAGE/Update_YP_Raksha_macOS.command"
elif [[ -f release/Update_Gateway_Guard_macOS.command ]]; then
  cp release/Update_Gateway_Guard_macOS.command "$STAGE/Update_YP_Raksha_macOS.command"
fi

# Safari companion app (built in step 3)
if [[ -d "release/mac/YP-Raksha Safari.app" ]]; then
  cp -R "release/mac/YP-Raksha Safari.app" "$STAGE/YP-Raksha Safari.app"
elif [[ -d "release/YP-Raksha Safari.app" ]]; then
  cp -R "release/YP-Raksha Safari.app" "$STAGE/YP-Raksha Safari.app"
else
  echo "WARNING: release/mac/YP-Raksha Safari.app missing — Safari extension will NOT be in the ZIP."
  echo "  Fix: sudo xcodebuild -license accept && ./installer/build_safari_extension.sh"
fi

# Chromium extension (Chrome/Edge/Brave) — same assets as Windows installer
if [[ -d "extension" ]]; then
  rm -rf "$STAGE/extension"
  cp -R "extension" "$STAGE/extension"
  mkdir -p "$STAGE/YP_Raksha.app/Contents/Resources/extension"
  cp -R "extension"/. "$STAGE/YP_Raksha.app/Contents/Resources/extension/"
  echo "Staged Chromium extension/ for Mac package"
else
  echo "WARNING: extension/ missing — Chrome/Edge Load unpacked path will not be in ZIP"
fi

# Strip Windows CRLF so Mac Terminal never hits: bad interpreter: /bin/bash^M
# Always force mode 755 — Finder "access privileges" error = missing +x
for _cmd in "$STAGE/Install_YP_Raksha.command" "$STAGE/Uninstall_YP_Raksha.command" \
            "$STAGE/Update_YP_Raksha_macOS.command" \
            "$STAGE/Turn_On_YP_Raksha.command" "$STAGE/Turn_Off_YP_Raksha.command" \
            "$STAGE/Trust_Certificate.command"; do
  if [[ -f "$_cmd" ]]; then
    "$PYTHON" -c "from pathlib import Path; p=Path(r'''$_cmd'''); p.write_bytes(p.read_bytes().replace(b'\r\n', b'\n').replace(b'\r', b'\n')); p.chmod(0o755)"
  fi
done
# Keep source installer scripts executable too (copy source often drops +x)
chmod 755 installer/Install_YP_Raksha.command installer/Uninstall_YP_Raksha.command installer/Update_YP_Raksha_macOS.command 2>/dev/null || true
chmod 755 installer/Turn_On_YP_Raksha.command installer/Turn_Off_YP_Raksha.command installer/Trust_Certificate.command 2>/dev/null || true
chmod 755 "$STAGE"/Install_YP_Raksha.command "$STAGE"/Uninstall_YP_Raksha.command 2>/dev/null || true
chmod 755 "$STAGE"/Turn_On_YP_Raksha.command "$STAGE"/Turn_Off_YP_Raksha.command 2>/dev/null || true
chmod 755 "$STAGE"/Trust_Certificate.command 2>/dev/null || true
chmod 755 "$STAGE"/Update_YP_Raksha_macOS.command 2>/dev/null || true
if [[ -f "$STAGE/YP_Raksha.app/Contents/MacOS/YP_Raksha" ]]; then
  chmod +x "$STAGE/YP_Raksha.app/Contents/MacOS/YP_Raksha"
elif [[ -f "$STAGE/YP_Raksha.app/Contents/MacOS/Gateway_Guard" ]]; then
  chmod +x "$STAGE/YP_Raksha.app/Contents/MacOS/Gateway_Guard"
fi

mkdir -p "$STAGE/YP_Raksha.app/Contents/Resources"
cp config/gateway_guard_config.json "$STAGE/YP_Raksha.app/Contents/Resources/gateway_guard_config.json"
printf '%s\n' "$VERSION" > "$STAGE/YP_Raksha.app/Contents/Resources/VERSION.txt"
printf '%s\n' "$VERSION" > "$STAGE/VERSION.txt"
resign_bundle "$STAGE/YP_Raksha.app"
raksha_notarize_app "$STAGE/YP_Raksha.app"

echo ""
echo "6) ZIP for Download Setup package"
mkdir -p release
mkdir -p "$ROOT/release/mac"
ZIP_OUT="$ROOT/release/mac/YP_Raksha_macOS.zip"
rm -f "$ZIP_OUT" release/YP_Raksha_macOS.zip release/Gateway_Guard_macOS.zip release/mac/Gateway_Guard_macOS.zip
(
  cd "$STAGE"
  ZIP_FILES=(
    YP_Raksha.app
    gateway_guard_config.json
    VERSION.txt
  )
  for opt in EMPLOYEE_README_MAC.txt INSTALL_MACOS.txt UNINSTALL_MACOS.txt Safari_Extension_README.txt \
             Chromium_Extension_README.txt \
             Install_YP_Raksha.command Uninstall_YP_Raksha.command Update_YP_Raksha_macOS.command \
             Turn_On_YP_Raksha.command Turn_Off_YP_Raksha.command Trust_Certificate.command \
             YP_Raksha_Setup.pkg "YP-Raksha Safari.app" extension; do
    [[ -e "$opt" ]] && ZIP_FILES+=("$opt")
  done
  zip -r -y "$ZIP_OUT" "${ZIP_FILES[@]}"
)

printf '%s\n' "$VERSION" > release/VERSION.txt
rm -f release/MAC_ZIP_STALE.txt

# Mirror installers into release/mac/
mkdir -p release/mac
[[ -f installer/Install_YP_Raksha.command ]] && cp -f installer/Install_YP_Raksha.command release/mac/Install_YP_Raksha.command
[[ -f installer/Uninstall_YP_Raksha.command ]] && cp -f installer/Uninstall_YP_Raksha.command release/mac/Uninstall_YP_Raksha.command
[[ -f scripts/mac_selfcheck.sh ]] && cp -f scripts/mac_selfcheck.sh release/mac/mac_selfcheck.sh && chmod 755 release/mac/mac_selfcheck.sh
[[ -f installer/Turn_On_YP_Raksha.command ]] && cp -f installer/Turn_On_YP_Raksha.command release/mac/Turn_On_YP_Raksha.command
[[ -f installer/Turn_Off_YP_Raksha.command ]] && cp -f installer/Turn_Off_YP_Raksha.command release/mac/Turn_Off_YP_Raksha.command
[[ -f installer/Trust_Certificate.command ]] && cp -f installer/Trust_Certificate.command release/mac/Trust_Certificate.command
[[ -f installer/Update_YP_Raksha_macOS.command ]] && cp -f installer/Update_YP_Raksha_macOS.command release/mac/Update_YP_Raksha_macOS.command
chmod +x release/mac/Install_YP_Raksha.command release/mac/Uninstall_YP_Raksha.command 2>/dev/null || true
chmod +x release/mac/Turn_On_YP_Raksha.command release/mac/Turn_Off_YP_Raksha.command 2>/dev/null || true
chmod +x release/mac/Trust_Certificate.command release/mac/Update_YP_Raksha_macOS.command 2>/dev/null || true

# If Intel app already exists, merge into ONE universal app + refresh zip/pkg for all Macs.
# Intel build lives under build/mac-mirrors/ (not duplicated inside release/).
INTEL_APP=""
for _intel in \
  "$ROOT/build/mac-mirrors/mac-intel/YP_Raksha.app" \
  "$ROOT/release/mac-intel/YP_Raksha.app"
do
  if [[ -d "$_intel/Contents/MacOS" ]]; then
    INTEL_APP="$_intel"
    break
  fi
done
if [[ -n "$INTEL_APP" ]]; then
  echo ""
  echo "7) Universal merge (arm64 + x86_64) for all Mac models…"
  export INTEL_APP
  if python3 "$ROOT/installer/merge_universal_macos_app.py"; then
    if [[ -x "$ROOT/installer/build_pkg_macos.sh" ]]; then
      bash "$ROOT/installer/build_pkg_macos.sh" || true
    fi
    if [[ -x "$ROOT/installer/build_dmg_macos.sh" ]]; then
      bash "$ROOT/installer/build_dmg_macos.sh" || true
    fi
    # Refresh zip so employees get universal binary
    if [[ -f "$ZIP_OUT" ]]; then
      echo "  (re-zip after universal merge — run: bash installer/package_universal_macos.sh)"
    fi
    echo "  Tip: bash installer/package_universal_macos.sh  → zip+pkg+dmg with universal app"
  else
    echo "WARNING: universal merge failed — Silicon-only app remains. Fix Intel/arm trees and re-run."
  fi
else
  echo ""
  echo "NOTE: Intel app missing under build/mac-mirrors/mac-intel — shipping Silicon-only."
  echo "  For all Macs: ./build_macos_intel.sh && bash installer/package_universal_macos.sh"
fi

echo ""
echo "============================================================"
echo " SUCCESS — YP Raksha ${VERSION} (macOS)"
echo "  App:     release/mac/YP_Raksha.app"
echo "  Safari:  release/mac/YP-Raksha Safari.app"
echo "  Ext:     extension/ (Chromium) in ZIP"
echo "  On/Off:  Turn_On / Turn_Off_YP_Raksha.command"
echo "  PKG:     release/mac/YP_Raksha_Setup.pkg"
echo "  DMG:     release/mac/YP_Raksha.dmg"
echo "  ZIP:     release/mac/YP_Raksha_macOS.zip"
echo "  Docs:    release/mac/INSTALL_MACOS.txt + Safari_Extension_README.txt"
echo "============================================================"
ls -la release/mac/YP_Raksha.app release/mac/YP_Raksha_macOS.zip 2>/dev/null || true
ls -la release/mac/YP_Raksha_Setup.pkg release/mac/YP_Raksha.dmg 2>/dev/null || true
ls -la "release/mac/YP-Raksha Safari.app" 2>/dev/null || true
file release/mac/YP_Raksha.app/Contents/MacOS/YP_Raksha 2>/dev/null || true
lipo -info release/mac/YP_Raksha.app/Contents/MacOS/YP_Raksha 2>/dev/null || true
