#!/bin/bash
# Double-click or run in Terminal to turn OFF + uninstall YP Raksha on this Mac.
# Asks for the company uninstall key (same as Windows), then clears PAC / LaunchAgent / app.
# Never abort mid-cleanup on a single helper failure — always finish PAC/app wipe after auth.
set -uo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"

find_guard_bin() {
  local candidates=(
    "/Applications/YP_Raksha.app/Contents/MacOS/YP_Raksha"
    "/Applications/YP_Raksha.app/Contents/MacOS/Gateway_Guard"
    "$DIR/YP_Raksha.app/Contents/MacOS/YP_Raksha"
    "$DIR/YP_Raksha.app/Contents/MacOS/Gateway_Guard"
    "$HOME/Applications/YP_Raksha.app/Contents/MacOS/YP_Raksha"
    "$HOME/Applications/YP_Raksha.app/Contents/MacOS/Gateway_Guard"
    "/Applications/Gateway_Guard.app/Contents/MacOS/Gateway_Guard"
    "$DIR/Gateway_Guard.app/Contents/MacOS/Gateway_Guard"
    "$HOME/Applications/Gateway_Guard.app/Contents/MacOS/Gateway_Guard"
  )
  local c
  for c in "${candidates[@]}"; do
    if [[ -x "$c" ]]; then
      echo "$c"
      return 0
    fi
  done
  return 1
}

echo "============================================================"
echo " YP Raksha — macOS uninstall / turn OFF"
echo "============================================================"
echo "This will:"
echo "  1) Verify company uninstall key with Gateway backend"
echo "  2) Clear system Auto Proxy (PAC) + browser helper state"
echo "  3) Remove LaunchAgent (no more start at login)"
echo "  4) Stop YP Raksha process and delete application"
echo ""

BIN="$(find_guard_bin || true)"
if [[ -z "${BIN}" ]]; then
  osascript -e 'display dialog "YP_Raksha.app not found.\nWill still try to clear LaunchAgent and leftover proxy settings if possible." with title "YP Raksha" buttons {"OK"} default button 1 with icon caution' || true
fi

# Latch extension OFF before kill/uninstall (same as Windows Turn_Off agent-off)
GUARD_BASE="http://127.0.0.1:${PAC_HTTP_PORT_FALLBACK:-18195}"
for cfg in \
  "$HOME/Library/Application Support/Gateway/Guard/gateway_guard_config.json" \
  "/Applications/YP_Raksha.app/Contents/Resources/gateway_guard_config.json" \
  "$DIR/gateway_guard_config.json"
do
  if [[ -f "$cfg" ]]; then
    _port="$(python3 -c "import json,sys; j=json.load(open(sys.argv[1])); print(str(j.get('pac_http_port') or '').strip())" "$cfg" 2>/dev/null || true)"
    _host="$(python3 -c "import json,sys; j=json.load(open(sys.argv[1])); print((j.get('pac_http_host') or j.get('listen_host') or '127.0.0.1').strip())" "$cfg" 2>/dev/null || true)"
    if [[ -n "${_port:-}" ]]; then
      GUARD_BASE="http://${_host:-127.0.0.1}:${_port}"
      break
    fi
  fi
done
curl -fsS --max-time 2 "${GUARD_BASE}/extension/agent-off" >/dev/null 2>&1 || true

CODE=0
if [[ -n "${BIN}" ]]; then
  set +e
  if [[ -n "${1:-}" ]]; then
    "$BIN" --uninstall "$1"
  else
    "$BIN" --uninstall-prompt
  fi
  CODE=$?
  set -e
else
  CODE=0
fi

if [[ "$CODE" -eq 3 ]]; then
  echo "Cancelled by user."
  osascript -e 'display dialog "Uninstall cancelled." with title "YP Raksha" buttons {"OK"} default button 1' || true
  exit 3
fi
if [[ "$CODE" -eq 2 ]]; then
  echo "Invalid uninstall key."
  osascript -e 'display dialog "Invalid company uninstall key.\nGet the key from Browser AI → Setup (IT)." with title "YP Raksha" buttons {"OK"} default button 1 with icon stop' || true
  exit 2
fi
if [[ "$CODE" -ne 0 ]]; then
  echo "Uninstall rejected (exit $CODE). PAC left on."
  osascript -e "display dialog \"Uninstall failed (code $CODE).\nBackend may be unreachable or key rejected.\nProxy settings were NOT cleared.\" with title \"YP Raksha\" buttons {\"OK\"} default button 1 with icon stop" || true
  exit "$CODE"
fi

# Authorized — finish cleanup even if one step fails (no partial leftover Guard).
set +e

# Clear system Auto Proxy / PAC on all services (error-tolerant)
if command -v networksetup >/dev/null 2>&1; then
  while IFS= read -r svc; do
    [[ -z "$svc" || "$svc" == *"*"* ]] && continue
    networksetup -setautoproxystate "$svc" off >/dev/null 2>&1 || true
    networksetup -setautoproxyurl "$svc" "" >/dev/null 2>&1 || true
  done < <(networksetup -listallnetworkservices 2>/dev/null | tail -n +2)
fi

# Stop any running instance
for PLIST in "$HOME/Library/LaunchAgents/com.yespanchi.raksha.plist" "$HOME/Library/LaunchAgents/com.gateway.guard.plist"; do
  if [[ -f "$PLIST" ]]; then
    uid="$(id -u)"
    launchctl bootout "gui/${uid}/com.yespanchi.raksha" 2>/dev/null || true
    launchctl bootout "gui/${uid}/com.gateway.guard" 2>/dev/null || true
    launchctl unload "$PLIST" 2>/dev/null || true
    rm -f "$PLIST"
  fi
done

pkill -f "YP_Raksha" 2>/dev/null || true
pkill -f "Gateway_Guard" 2>/dev/null || true
sleep 1

# Remove installed app copies (Guard + Safari extension companion)
for APP in \
  "/Applications/YP_Raksha.app" \
  "$HOME/Applications/YP_Raksha.app" \
  "$DIR/YP_Raksha.app" \
  "/Applications/YP-Raksha Safari.app" \
  "$HOME/Applications/YP-Raksha Safari.app" \
  "$DIR/YP-Raksha Safari.app" \
  "/Applications/Gateway_Guard.app" \
  "$HOME/Applications/Gateway_Guard.app" \
  "$DIR/Gateway_Guard.app"
do
  if [[ -d "$APP" ]]; then
    echo "Removing $APP"
    chflags -R nouchg "$APP" 2>/dev/null || true
    rm -rf "$APP" 2>/dev/null || true
  fi
done

# Clear local Guard data + mitmproxy store (uninstall key cache, etc.)
rm -rf "$HOME/Library/Application Support/Gateway" 2>/dev/null || true
rm -rf "$HOME/.mitmproxy" 2>/dev/null || true
# Best-effort Keychain CA removal (same names Guard installs)
for cn in mitmproxy "Gateway Guard" "YP Raksha"; do
  security delete-certificate -c "$cn" 2>/dev/null || true
done

osascript -e 'display dialog "YP Raksha is OFF and uninstalled.\n\nApp, Safari companion, PAC, key cache, and Keychain CA cleanup done.\nFully quit and reopen browsers." with title "YP Raksha" buttons {"OK"} default button 1 with icon note' >/dev/null 2>&1 || true

echo "Done. YP Raksha stopped; PAC, key cache, and Keychain CA cleaned."
exit 0
