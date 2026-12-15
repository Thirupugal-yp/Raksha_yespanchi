#!/bin/bash
# Employee laptop: turn Guard ON (same role as Turn_On_YP_Raksha.bat on Windows).
# Re-enables LaunchAgent KeepAlive, starts YP_Raksha.app, extension reconnects automatically.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
USER_DATA="$HOME/Library/Application Support/Gateway/Guard"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST="$PLIST_DIR/com.yespanchi.raksha.plist"

find_app() {
  local candidates=(
    "/Applications/YP_Raksha.app"
    "$HOME/Applications/YP_Raksha.app"
    "$DIR/YP_Raksha.app"
    "/Applications/Gateway_Guard.app"
    "$HOME/Applications/Gateway_Guard.app"
    "$DIR/Gateway_Guard.app"
  )
  local c
  for c in "${candidates[@]}"; do
    if [[ -d "$c" ]]; then
      echo "$c"
      return 0
    fi
  done
  return 1
}

find_bin() {
  local app="$1"
  if [[ -x "$app/Contents/MacOS/YP_Raksha" ]]; then
    echo "$app/Contents/MacOS/YP_Raksha"
    return 0
  fi
  if [[ -x "$app/Contents/MacOS/Gateway_Guard" ]]; then
    echo "$app/Contents/MacOS/Gateway_Guard"
    return 0
  fi
  return 1
}

# Host / port are NEVER hardcoded: they come from gateway_guard_config.json, which
# configure_env.py / sync_config_from_env.py generate from the root .env
# (PAC_HTTP_HOST / PAC_HTTP_PORT). Plain sed — no python3 / Xcode CLT needed.
_cfg_val() {  # $1 = json file, $2 = key
  sed -n -E "s/.*\"$2\"[[:space:]]*:[[:space:]]*\"?([^\",}[:space:]]+)\"?.*/\1/p" "$1" 2>/dev/null | head -n 1 || true
}

resolve_pac_url() {
  local cfg host port
  for cfg in \
    "$USER_DATA/gateway_guard_config.json" \
    "/Applications/YP_Raksha.app/Contents/Resources/gateway_guard_config.json" \
    "$HOME/Applications/YP_Raksha.app/Contents/Resources/gateway_guard_config.json" \
    "$DIR/gateway_guard_config.json" \
    "$DIR/YP_Raksha.app/Contents/Resources/gateway_guard_config.json"
  do
    if [[ -f "$cfg" ]]; then
      host="$(_cfg_val "$cfg" pac_http_host)"
      [[ -n "$host" ]] || host="$(_cfg_val "$cfg" listen_host)"
      port="$(_cfg_val "$cfg" pac_http_port)"
      if [[ -n "$host" && -n "$port" ]]; then
        echo "http://${host}:${port}/proxy.pac"
        return 0
      fi
    fi
  done
  return 1
}

APP="$(find_app || true)"
if [[ -z "${APP:-}" ]]; then
  osascript -e 'display dialog "YP_Raksha.app not found.\nRun Install_YP_Raksha.command first (from the macOS ZIP)." with title "YP Raksha" buttons {"OK"} default button 1 with icon stop' >/dev/null 2>&1 || true
  echo "ERROR: YP_Raksha.app not installed"
  exit 1
fi

BIN="$(find_bin "$APP" || true)"
if [[ -z "${BIN:-}" ]]; then
  osascript -e 'display dialog "YP_Raksha.app is incomplete (no MacOS binary).\nReinstall from the company ZIP / pkg." with title "YP Raksha" buttons {"OK"} default button 1 with icon stop' >/dev/null 2>&1 || true
  echo "ERROR: missing Contents/MacOS binary"
  exit 1
fi
chmod +x "$BIN" 2>/dev/null || true

# Resolve the PAC URL from the .env-generated config BEFORE changing anything.
PAC_URL="$(resolve_pac_url || true)"
if [[ -z "${PAC_URL:-}" ]]; then
  osascript -e 'display dialog "gateway_guard_config.json has no pac_http_host / pac_http_port.\nRun configure_env.py (company .env) and reinstall YP Raksha." with title "YP Raksha" buttons {"OK"} default button 1 with icon stop' >/dev/null 2>&1 || true
  echo "ERROR: pac_http_host / pac_http_port missing in gateway_guard_config.json (generated from .env)"
  exit 1
fi

mkdir -p "$USER_DATA" "$PLIST_DIR"

# Ensure LaunchAgent exists (Windows: schtasks /Enable)
cat > "$PLIST" <<PLISTEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.yespanchi.raksha</string>
  <key>ProgramArguments</key>
  <array>
    <string>${BIN}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <!-- Same as Install_YP_Raksha.command: always restart -->
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>5</integer>
  <key>StandardOutPath</key>
  <string>${USER_DATA}/launchd.out.log</string>
  <key>StandardErrorPath</key>
  <string>${USER_DATA}/launchd.err.log</string>
</dict>
</plist>
PLISTEOF

uid="$(id -u)"
launchctl bootout "gui/${uid}/com.yespanchi.raksha" 2>/dev/null || true
launchctl unload "$PLIST" 2>/dev/null || true
if ! launchctl bootstrap "gui/${uid}" "$PLIST" 2>/dev/null; then
  launchctl load "$PLIST" 2>/dev/null || true
fi
launchctl kickstart -k "gui/${uid}/com.yespanchi.raksha" 2>/dev/null || true

# Also open the .app (menu bar / first-run UX)
open "$APP" 2>/dev/null || true

# Best-effort PAC arm (agent also arms PAC when healthy)
if command -v networksetup >/dev/null 2>&1; then
  while IFS= read -r svc; do
    [[ -z "$svc" || "$svc" == *"*"* ]] && continue
    networksetup -setautoproxyurl "$svc" "$PAC_URL" >/dev/null 2>&1 || true
    networksetup -setautoproxystate "$svc" on >/dev/null 2>&1 || true
  done < <(networksetup -listallnetworkservices 2>/dev/null | tail -n +2)
fi

osascript -e 'display dialog "YP Raksha Guard is ON.\nBrowsers and desktop AI apps are protected.\n\nExtension should show ACTIVE / Searching→Connected." with title "YP Raksha" buttons {"OK"} default button 1 with icon note' >/dev/null 2>&1 || true
HEALTH_BASE="${PAC_URL%/proxy.pac}"
echo "YP Raksha is ON. Health: ${HEALTH_BASE}/"
exit 0
