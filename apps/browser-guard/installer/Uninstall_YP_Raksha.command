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

# ORDER MATTERS: stop Guard FIRST, clear proxy/env AFTER.
# A still-running Guard re-arms the PAC (every 60s) and the CA env vars (every 5 min).
# Clearing before the kill let it switch them back on, then die — leaving every
# connection waiting on a dead 127.0.0.1 PAC (slow) and SSL_CERT_FILE pointing at
# a deleted CA (TLS "network error" in curl / Python / Node / Electron apps).

uid="$(id -u)"

# 1) Unload LaunchAgents (no KeepAlive respawn) — Guard + login-time CA env agent
for label in com.yespanchi.raksha com.gateway.guard com.yespanchi.raksha.caenv; do
  launchctl bootout "gui/${uid}/${label}" 2>/dev/null || true
  PLIST="$HOME/Library/LaunchAgents/${label}.plist"
  if [[ -f "$PLIST" ]]; then
    launchctl unload "$PLIST" 2>/dev/null || true
    rm -f "$PLIST"
  fi
done

# 2) Stop Guard (main + --mitm-worker). Match the app BINARY path only —
#    `pkill -f YP_Raksha` also matched this script (Uninstall_YP_Raksha.command)
#    and killed it mid-cleanup.
GUARD_PATTERN='(YP_Raksha|Gateway_Guard)\.app/Contents/MacOS/'
pkill -TERM -f "$GUARD_PATTERN" 2>/dev/null || true
for _ in 1 2 3 4 5 6 7 8 9 10; do
  pgrep -f "$GUARD_PATTERN" >/dev/null 2>&1 || break
  sleep 0.5
done
pkill -KILL -f "$GUARD_PATTERN" 2>/dev/null || true
sleep 0.5

# 3) Clear system Auto Proxy / PAC on all services (Guard can no longer re-arm it)
clear_pac() {
  command -v networksetup >/dev/null 2>&1 || return 0
  while IFS= read -r svc; do
    [[ -z "$svc" || "$svc" == *"*"* ]] && continue
    networksetup -setautoproxystate "$svc" off >/dev/null 2>&1 || true
    networksetup -setautoproxyurl "$svc" "" >/dev/null 2>&1 || true
  done < <(networksetup -listallnetworkservices 2>/dev/null | tail -n +2)
}
clear_pac

# 4) Clear session env Guard injected (CA bundle overrides + any proxy vars)
for v in NODE_EXTRA_CA_CERTS REQUESTS_CA_BUNDLE SSL_CERT_FILE CURL_CA_BUNDLE \
         HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy; do
  launchctl unsetenv "$v" 2>/dev/null || true
done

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

# 5) Verify nothing re-armed the PAC; clear again if it did.
if scutil --proxy 2>/dev/null | grep -q "ProxyAutoConfigURLString : http://127.0.0.1"; then
  echo "PAC still set — clearing again."
  clear_pac
fi
if scutil --proxy 2>/dev/null | grep -q "ProxyAutoConfigEnable : 1"; then
  echo "WARNING: an Auto Proxy (PAC) is still enabled — check System Settings → Network → Proxies."
fi

# Browsers / Electron apps keep the old fail-closed PAC cached (AI sites → ERR_PROXY_CONNECTION_FAILED)
# until they are fully quit (Cmd+Q), not just the window closed.
osascript -e 'display dialog "YP Raksha is OFF and uninstalled.\n\nApp, PAC, proxy / CA environment, key cache, and Keychain CA cleanup done.\n\nIMPORTANT: fully QUIT (Cmd+Q) and reopen your browsers and AI apps (Chrome, Safari, ChatGPT, Claude…) — they keep the old proxy setting cached until restarted." with title "YP Raksha" buttons {"OK"} default button 1 with icon note' >/dev/null 2>&1 || true

echo "Done. YP Raksha stopped; PAC, proxy/CA env, key cache, and Keychain CA cleaned."
echo "Fully quit (Cmd+Q) and reopen browsers and AI apps."
exit 0
