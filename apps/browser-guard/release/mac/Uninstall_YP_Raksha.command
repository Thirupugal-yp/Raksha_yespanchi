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
uid="$(id -u)"

find_guard_bin() {
  local base bin
  for base in \
    "/Applications/YP_Raksha.app" \
    "$HOME/Applications/YP_Raksha.app" \
    "$DIR/YP_Raksha.app" \
    "/Applications/Gateway_Guard.app" \
    "$HOME/Applications/Gateway_Guard.app" \
    "$DIR/Gateway_Guard.app" \
    "/Applications/UnifAI_Guard.app" \
    "$HOME/Applications/UnifAI_Guard.app"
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

# Full leftover wipe when the app is already gone (or as post-success belt-and-suspenders).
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
    "$app_support/Chromium/policies/managed" \
    "$app_support/Vivaldi/policies/managed" \
    "/Library/Application Support/Google/Chrome/policies/managed" \
    "/Library/Application Support/Microsoft Edge/policies/managed" \
    "/Library/Application Support/BraveSoftware/Brave-Browser/policies/managed"
  do
    rm -f "$root/gateway_guard.json" "$root/yp-raksha.json" 2>/dev/null || true
  done

  defaults delete com.gateway.guard 2>/dev/null || true
  rm -f "$HOME/Library/Preferences/com.gateway.guard.plist" 2>/dev/null || true

  local apps=(
    "/Applications/YP_Raksha.app"
    "$HOME/Applications/YP_Raksha.app"
    "/Applications/YP-Raksha Safari.app"
    "$HOME/Applications/YP-Raksha Safari.app"
    "/Applications/Gateway_Guard.app"
    "$HOME/Applications/Gateway_Guard.app"
    "/Applications/UnifAI_Guard.app"
    "$HOME/Applications/UnifAI_Guard.app"
  )
  local a need_admin=()
  for a in "${apps[@]}"; do
    chflags -R nouchg "$a" 2>/dev/null || true
    rm -rf "$a" 2>/dev/null || true
    [[ -e "$a" ]] && need_admin+=("$a")
  done
  rm -rf "$HOME/Library/Application Support/Gateway" "$HOME/Gateway" "$HOME/.mitmproxy" 2>/dev/null || true
  rm -rf "/Library/Application Support/Gateway" 2>/dev/null || true
  [[ -e "/Library/Application Support/Gateway" ]] && need_admin+=("/Library/Application Support/Gateway")

  if [[ ${#need_admin[@]} -gt 0 ]]; then
    local helper="/tmp/yp_raksha_wrapper_admin_rm_$$.sh"
    cat > "$helper" <<'ADMIN_EOF'
#!/bin/bash
chflags -R nouchg "$@" 2>/dev/null || true
rm -rf "$@"
ADMIN_EOF
    chmod 700 "$helper"
    local helper_q args_q=""
    helper_q=$(printf %q "$helper")
    for a in "${need_admin[@]}"; do args_q="$args_q $(printf %q "$a")"; done
    osascript -e "do shell script \"$helper_q$args_q\" with administrator privileges" >/dev/null 2>&1 || true
    rm -f "$helper" 2>/dev/null || true
  fi

  for cn in mitmproxy "Gateway Guard" "YP Raksha"; do
    security delete-certificate -c "$cn" 2>/dev/null || true
  done
}

notify() {
  osascript -e "display dialog \"$1\" with title \"YP Raksha\" buttons {\"OK\"} default button 1 with icon $2" >/dev/null 2>&1 || true
}

BIN="$(find_guard_bin || true)"
if [[ -z "$BIN" ]]; then
  echo "YP Raksha app not found - removing leftover traces."
  cleanup_leftovers
  notify "YP Raksha is not installed.\nLeftover app/proxy/data traces were cleared." note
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
    # Belt-and-suspenders: agent schedules deferred delete; wipe anything still visible.
    sleep 4
    cleanup_leftovers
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
