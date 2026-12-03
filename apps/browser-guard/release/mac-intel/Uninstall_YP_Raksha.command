#!/bin/bash
# Employee laptop: FULL uninstall of YP Raksha Guard (macOS counterpart of Uninstall_YP_Raksha.bat).
#
#   ./Uninstall_YP_Raksha.command            -> key dialog (company / this Mac's Guard key)
#   ./Uninstall_YP_Raksha.command "KEY"      -> non-interactive
#
# The Guard binary verifies the key (baked/cached hash, then backend) and, only on success,
# clears system Auto Proxy, Chromium proxy policies, the CA, LaunchAgents, and removes the
# .app / Safari companion / data directory. A wrong key leaves Guard installed and active.
#
# Exit codes (from the Guard binary): 0 = uninstalled, 1 = could not verify, 2 = bad key,
# 3 = cancelled.
set -uo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
USER_DATA="$HOME/Library/Application Support/Gateway/Guard"
uid="$(id -u)"

find_guard_bin() {
  local base bin
  for base in \
    "/Applications/YP_Raksha.app" \
    "$HOME/Applications/YP_Raksha.app" \
    "$DIR/YP_Raksha.app" \
    "/Applications/Gateway_Guard.app" \
    "$HOME/Applications/Gateway_Guard.app" \
    "$DIR/Gateway_Guard.app"
  do
    for bin in "$base/Contents/MacOS/YP_Raksha" "$base/Contents/MacOS/Gateway_Guard"; do
      if [[ -x "$bin" ]]; then
        echo "$bin"
        return 0
      fi
    done
  done
  return 1
}

# Leftovers only: used when the app is already gone (never when Guard is still installed).
cleanup_leftovers() {
  if command -v networksetup >/dev/null 2>&1; then
    while IFS= read -r svc; do
      [[ -z "$svc" || "$svc" == *"*"* ]] && continue
      networksetup -setautoproxystate "$svc" off >/dev/null 2>&1 || true
    done < <(networksetup -listallnetworkservices 2>/dev/null | tail -n +2)
  fi
  local label plist
  for label in com.yespanchi.raksha com.yespanchi.raksha.caenv com.gateway.guard; do
    launchctl bootout "gui/${uid}/${label}" 2>/dev/null || true
    plist="$HOME/Library/LaunchAgents/${label}.plist"
    if [[ -f "$plist" ]]; then
      launchctl unload "$plist" 2>/dev/null || true
      rm -f "$plist" 2>/dev/null || true
    fi
  done
  local v
  for v in HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy \
           NODE_EXTRA_CA_CERTS REQUESTS_CA_BUNDLE SSL_CERT_FILE CURL_CA_BUNDLE; do
    launchctl unsetenv "$v" 2>/dev/null || true
  done
  local app_support="$HOME/Library/Application Support" root
  for root in \
    "$app_support/Google/Chrome/policies/managed" \
    "$app_support/Google/Chrome Canary/policies/managed" \
    "$app_support/Microsoft Edge/policies/managed" \
    "$app_support/BraveSoftware/Brave-Browser/policies/managed" \
    "$app_support/Chromium/policies/managed"
  do
    rm -f "$root/gateway_guard.json" 2>/dev/null || true
  done
}

notify() {
  osascript -e "display dialog \"$1\" with title \"YP Raksha\" buttons {\"OK\"} default button 1 with icon $2" >/dev/null 2>&1 || true
}

BIN="$(find_guard_bin || true)"
if [[ -z "$BIN" ]]; then
  echo "YP Raksha app not found - removing leftover proxy settings only."
  cleanup_leftovers
  notify "YP Raksha is not installed.\nLeftover proxy settings were cleared." note
  exit 0
fi

echo "Using Guard: $BIN"
if [[ $# -ge 1 && -n "${1:-}" ]]; then
  "$BIN" --uninstall "$1"
else
  "$BIN" --uninstall-prompt
fi
code=$?

case "$code" in
  0)
    echo "YP Raksha uninstalled. Quit and reopen Safari / Chrome / Edge / Firefox / Brave."
    ;;
  2)
    echo "Invalid uninstall key. YP Raksha remains installed and active."
    ;;
  3)
    echo "Uninstall cancelled. YP Raksha remains installed and active."
    ;;
  *)
    echo "Uninstall failed (code $code). YP Raksha remains active. Check your network and try again."
    ;;
esac
exit "$code"
