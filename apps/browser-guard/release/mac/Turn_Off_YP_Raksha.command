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
      host="$(python3 -c "import json,sys; j=json.load(open(sys.argv[1])); print((j.get('pac_http_host') or j.get('listen_host') or '127.0.0.1').strip())" "$cfg" 2>/dev/null || true)"
      port="$(python3 -c "import json,sys; j=json.load(open(sys.argv[1])); print(str(j.get('pac_http_port') or '').strip())" "$cfg" 2>/dev/null || true)"
      if [[ -n "${port:-}" ]]; then
        echo "http://${host:-127.0.0.1}:${port}"
        return 0
      fi
    fi
  done
  echo "http://127.0.0.1:${PAC_HTTP_PORT_FALLBACK:-18195}"
}

GUARD_BASE="$(resolve_guard_base)"

# Tell extension: intentional OFF (not "searching")
curl -fsS --max-time 2 "${GUARD_BASE}/extension/agent-off" >/dev/null 2>&1 || true
sleep 0.3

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
echo "YP Raksha is OFF. Extension status → OFF. Health: ${GUARD_BASE}/"
exit 0
