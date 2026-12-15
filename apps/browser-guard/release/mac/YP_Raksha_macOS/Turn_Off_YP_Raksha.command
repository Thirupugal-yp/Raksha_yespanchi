#!/bin/bash
# Employee laptop: turn Guard OFF (same role as Turn_Off_YP_Raksha.bat on Windows).
# 1) Signal extension via /extension/agent-off → popup shows clear OFF
# 2) Clear system Auto Proxy (PAC)
# 3) Unload LaunchAgent (KeepAlive will not restart)
# 4) Stop YP_Raksha process
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
USER_DATA="$HOME/Library/Application Support/Gateway/Guard"
PLIST="$HOME/Library/LaunchAgents/com.yespanchi.raksha.plist"
LEGACY_PLIST="$HOME/Library/LaunchAgents/com.gateway.guard.plist"

# Host / port are NEVER hardcoded: they come from gateway_guard_config.json, which
# configure_env.py / sync_config_from_env.py generate from the root .env
# (PAC_HTTP_HOST / PAC_HTTP_PORT). Plain sed — no python3 / Xcode CLT needed.
_cfg_val() {  # $1 = json file, $2 = key
  sed -n -E "s/.*\"$2\"[[:space:]]*:[[:space:]]*\"?([^\",}[:space:]]+)\"?.*/\1/p" "$1" 2>/dev/null | head -n 1 || true
}

resolve_guard_base() {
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
        echo "http://${host}:${port}"
        return 0
      fi
    fi
  done
  return 1
}

# Turn Off must still work without a config (best effort): then only the extension signal is skipped.
GUARD_BASE="$(resolve_guard_base || true)"

# Tell extension: intentional OFF (not "searching")
if [[ -n "${GUARD_BASE:-}" ]]; then
  curl -fsS --max-time 2 "${GUARD_BASE}/extension/agent-off" >/dev/null 2>&1 || true
  sleep 0.3
else
  echo "NOTE: no pac_http_host / pac_http_port in gateway_guard_config.json — skipping extension agent-off signal."
fi

# Clear system Auto Proxy on all network services (Windows Turn Off clears WinINET)
if command -v networksetup >/dev/null 2>&1; then
  while IFS= read -r svc; do
    [[ -z "$svc" || "$svc" == *"*"* ]] && continue
    networksetup -setautoproxystate "$svc" off >/dev/null 2>&1 || true
  done < <(networksetup -listallnetworkservices 2>/dev/null | tail -n +2)
fi

# Drop dead proxy env that breaks desktop AI apps when MitM is down
for v in HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy \
         NODE_EXTRA_CA_CERTS REQUESTS_CA_BUNDLE SSL_CERT_FILE CURL_CA_BUNDLE; do
  launchctl unsetenv "$v" 2>/dev/null || true
  unset "$v" 2>/dev/null || true
done

# Unload LaunchAgent so KeepAlive does not revive the agent (leave plist for Turn On)
uid="$(id -u)"
launchctl bootout "gui/${uid}/com.yespanchi.raksha" 2>/dev/null || true
launchctl bootout "gui/${uid}/com.gateway.guard" 2>/dev/null || true
# CA env re-arm agent (NODE_EXTRA_CA_CERTS for Claude Code) — stop with Guard
CAENV_PLIST="$HOME/Library/LaunchAgents/com.yespanchi.raksha.caenv.plist"
launchctl bootout "gui/${uid}/com.yespanchi.raksha.caenv" 2>/dev/null || true
[[ -f "$CAENV_PLIST" ]] && launchctl unload "$CAENV_PLIST" 2>/dev/null || true
rm -f "$CAENV_PLIST" 2>/dev/null || true
[[ -f "$PLIST" ]] && launchctl unload "$PLIST" 2>/dev/null || true
[[ -f "$LEGACY_PLIST" ]] && launchctl unload "$LEGACY_PLIST" 2>/dev/null || true

# Stop processes (after agent-off so extension latches OFF)
pkill -f "YP_Raksha.app/Contents/MacOS/YP_Raksha" 2>/dev/null || true
pkill -f "/MacOS/YP_Raksha" 2>/dev/null || true
pkill -f "Gateway_Guard.app/Contents/MacOS/Gateway_Guard" 2>/dev/null || true
pkill -f "/MacOS/Gateway_Guard" 2>/dev/null || true
sleep 0.5

# Clear local caches (same idea as Windows Turn Off)
rm -f "$USER_DATA/chrome_storage_cache.json" \
      "$USER_DATA/targets_cache.json" \
      "$USER_DATA/rules_cache.json" \
      "$USER_DATA/recent_extension_evals.json" \
      "$USER_DATA/proxy.pac" 2>/dev/null || true

# Clear Chromium managed proxy policies (Windows Turn Off deletes registry ProxyPacUrl)
APP_SUPPORT="$HOME/Library/Application Support"
for root in \
  "$APP_SUPPORT/Google/Chrome/policies/managed" \
  "$APP_SUPPORT/Google/Chrome Canary/policies/managed" \
  "$APP_SUPPORT/Microsoft Edge/policies/managed" \
  "$APP_SUPPORT/BraveSoftware/Brave-Browser/policies/managed" \
  "$APP_SUPPORT/Chromium/policies/managed"
do
  rm -f "$root/gateway_guard.json" 2>/dev/null || true
done

osascript -e 'display dialog "YP Raksha Guard is OFF.\nBrowsers connect directly (no proxy).\n\nExtension should show OFF.\nTurn On: double-click Turn_On_YP_Raksha.command" with title "YP Raksha" buttons {"OK"} default button 1 with icon note' >/dev/null 2>&1 || true
echo "YP Raksha is OFF. Extension status → OFF.${GUARD_BASE:+ Health: ${GUARD_BASE}/}"
exit 0
