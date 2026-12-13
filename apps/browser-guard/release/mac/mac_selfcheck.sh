#!/bin/bash
# YP Raksha - macOS self-check. Read-only: changes nothing on the Mac.
#
#   ./mac_selfcheck.sh            human readable PASS / WARN / FAIL report
#   ./mac_selfcheck.sh --json     one JSON line (for MDM / Jamf / Intune extension attributes)
#
# Exit code: 0 = no FAIL, 1 = at least one FAIL. Run it after install, after reboot, and after uninstall
# (after uninstall every "installed" check must be gone: use --expect-uninstalled).
set -uo pipefail

MODE="text"
EXPECT_GONE=0
for a in "$@"; do
  case "$a" in
    --json) MODE="json" ;;
    --expect-uninstalled) EXPECT_GONE=1 ;;
  esac
done

APP="/Applications/YP_Raksha.app"
SAFARI_APP="/Applications/YP-Raksha Safari.app"
DATA="$HOME/Library/Application Support/Gateway/Guard"
PLIST="$HOME/Library/LaunchAgents/com.yespanchi.raksha.plist"
CAENV="$HOME/Library/LaunchAgents/com.yespanchi.raksha.caenv.plist"
SYSTEM_KC="/Library/Keychains/System.keychain"

# Guard host:port is never hardcoded: it comes from gateway_guard_config.json,
# which configure_env.py / sync_config_from_env.py generate from the root .env
# (PAC_HTTP_HOST / PAC_HTTP_PORT).
_cfg_val() {  # $1 = json file, $2 = key
  sed -n -E "s/.*\"$2\"[[:space:]]*:[[:space:]]*\"?([^\",}[:space:]]+)\"?.*/\1/p" "$1" 2>/dev/null | head -n 1 || true
}
HEALTH_URL=""
for _c in "$DATA/gateway_guard_config.json" \
          "$APP/Contents/Resources/gateway_guard_config.json" \
          "$HOME/Applications/YP_Raksha.app/Contents/Resources/gateway_guard_config.json" \
          "$(cd "$(dirname "$0")" && pwd)/gateway_guard_config.json"; do
  [[ -f "$_c" ]] || continue
  _h="$(_cfg_val "$_c" pac_http_host)"; [[ -n "$_h" ]] || _h="$(_cfg_val "$_c" listen_host)"
  _p="$(_cfg_val "$_c" pac_http_port)"
  if [[ -n "$_h" && -n "$_p" ]]; then HEALTH_URL="http://${_h}:${_p}"; break; fi
done

PASS=0; WARN=0; FAIL=0
RESULTS=()

emit() { # level name detail
  local level="$1" name="$2" detail="${3:-}"
  case "$level" in PASS) PASS=$((PASS+1));; WARN) WARN=$((WARN+1));; FAIL) FAIL=$((FAIL+1));; esac
  RESULTS+=("$level|$name|$detail")
  if [[ "$MODE" == "text" ]]; then printf '  [%s] %s%s\n' "$level" "$name" "${detail:+ - $detail}"; fi
}
section() { [[ "$MODE" == "text" ]] && printf '\n%s\n' "$1"; return 0; }

cert_sha1() { openssl x509 -noout -fingerprint -sha1 -in "$1" 2>/dev/null | sed 's/.*=//; s/://g'; }

# ---------------------------------------------------------------------------------------------------
if [[ $EXPECT_GONE -eq 1 ]]; then
  section "After-uninstall check (everything below must be gone)"
  [[ ! -e "$APP" ]] && emit PASS "app removed" || emit FAIL "app still present" "$APP"
  [[ ! -e "$SAFARI_APP" ]] && emit PASS "Safari companion removed" || emit FAIL "Safari companion present" "$SAFARI_APP"
  [[ ! -e "$PLIST" ]] && emit PASS "LaunchAgent removed" || emit FAIL "LaunchAgent still present" "$PLIST"
  [[ ! -e "$CAENV" ]] && emit PASS "CA-env LaunchAgent removed" || emit FAIL "CA-env LaunchAgent still present" "$CAENV"
  [[ ! -d "$DATA" ]] && emit PASS "data folder removed" || emit FAIL "data folder still present" "$DATA"
  pgrep -f "/MacOS/(YP_Raksha|Gateway_Guard)" >/dev/null 2>&1 && emit FAIL "Guard process still running" || emit PASS "no Guard process"
  bad=0
  while IFS= read -r svc; do
    [[ -z "$svc" || "$svc" == *"*"* ]] && continue
    if networksetup -getautoproxyurl "$svc" 2>/dev/null | grep -q "Enabled: Yes"; then
      url=$(networksetup -getautoproxyurl "$svc" 2>/dev/null | sed -n 's/^URL: //p')
      [[ "$url" =~ ^https?://(127\.0\.0\.1|localhost|\[::1\]):[0-9]+/proxy\.pac ]] && { emit FAIL "system Auto Proxy still points at Guard" "$svc $url"; bad=1; }
    fi
  done < <(networksetup -listallnetworkservices 2>/dev/null | tail -n +2)
  [[ $bad -eq 0 ]] && emit PASS "system Auto Proxy is clear"
  if security find-certificate -a -c "mitmproxy" "$SYSTEM_KC" >/dev/null 2>&1 || \
     security find-certificate -a -c "YP Raksha" "$SYSTEM_KC" >/dev/null 2>&1; then
    emit FAIL "Guard CA still in System keychain" "remove with admin: sudo security delete-certificate -c mitmproxy -t $SYSTEM_KC"
  else
    emit PASS "Guard CA not in System keychain"
  fi
  left=0
  for root in "$HOME/Library/Application Support/Google/Chrome/policies/managed" \
              "$HOME/Library/Application Support/Microsoft Edge/policies/managed" \
              "$HOME/Library/Application Support/BraveSoftware/Brave-Browser/policies/managed"; do
    [[ -e "$root/gateway_guard.json" || -e "$root/yp-raksha.json" ]] && { emit FAIL "browser policy left" "$root"; left=1; }
  done
  [[ $left -eq 0 ]] && emit PASS "browser policies removed"
  [[ "$MODE" == "text" ]] && printf '\nSummary: %d pass, %d warn, %d fail\n' "$PASS" "$WARN" "$FAIL"
  [[ "$MODE" == "json" ]] && printf '{"pass":%d,"warn":%d,"fail":%d}\n' "$PASS" "$WARN" "$FAIL"
  [[ $FAIL -eq 0 ]]; exit $?
fi

# ---------------------------------------------------------------------------------------------------
section "1. Install"
if [[ -d "$APP" ]]; then
  emit PASS "app installed" "$APP"
  if codesign --verify --deep --strict "$APP" >/dev/null 2>&1; then
    emit PASS "code signature valid"
    if spctl --assess --type execute "$APP" >/dev/null 2>&1; then
      emit PASS "Gatekeeper accepts the app (signed + notarized)"
    else
      emit WARN "Gatekeeper rejects the app" "not Developer-ID signed / notarized: MDM-managed Macs will prompt or block"
    fi
  else
    emit FAIL "code signature invalid or app modified" "$APP"
  fi
  if ls -ldO "$APP" 2>/dev/null | grep -q "uchg"; then
    emit PASS "delete-lock (uchg) active"
  else
    emit WARN "delete-lock (uchg) not set" "pkg postinstall / Guard start should set this; Trash must fail without uninstall key"
  fi
  if ls -led "$APP" 2>/dev/null | grep -qi "deny delete"; then
    emit PASS "delete-lock (ACL deny) active"
  else
    emit WARN "delete-lock (ACL deny) not set" "applied by .pkg postinstall as root; reinstall .pkg if missing"
  fi
else
  emit WARN "app not in /Applications" "Guard may be running from source / another location (developer Mac)"
fi
[[ -d "$SAFARI_APP" ]] && emit PASS "Safari companion installed" || emit WARN "Safari companion not installed" "needed only for Safari"

section "2. Process and auto-start"
n=$(pgrep -f "/MacOS/(YP_Raksha|Gateway_Guard)|gateway_agent.py" 2>/dev/null | wc -l | tr -d ' ')
if [[ "$n" -ge 1 ]]; then emit PASS "Guard process running" "$n process(es)"; else emit FAIL "Guard is not running"; fi
if [[ -f "$PLIST" ]]; then
  bin=$(/usr/libexec/PlistBuddy -c "Print :ProgramArguments:0" "$PLIST" 2>/dev/null || true)
  if [[ -n "$bin" && -x "$bin" ]]; then emit PASS "LaunchAgent points to an existing binary" "$bin"; else emit FAIL "LaunchAgent points to a missing binary" "$bin"; fi
  if launchctl print "gui/$(id -u)/com.yespanchi.raksha" >/dev/null 2>&1; then emit PASS "LaunchAgent loaded"; else emit FAIL "LaunchAgent not loaded"; fi
else
  emit WARN "LaunchAgent plist missing" "Guard will not start at login"
fi

section "3. Health"
if [[ -z "$HEALTH_URL" ]]; then
  H=""
  emit FAIL "Guard host/port unknown" "no pac_http_host/pac_http_port in gateway_guard_config.json - run configure_env.py (.env) and reinstall"
else
  H=$(curl -s -m 4 "$HEALTH_URL/" 2>/dev/null || true)
fi
if [[ -z "$HEALTH_URL" ]]; then
  :
elif [[ -z "$H" ]]; then
  emit FAIL "health endpoint not reachable" "$HEALTH_URL"
else
  echo "$H" | grep -q 'class="ok">ok' && emit PASS "Guard status ok" || {
    st=$(echo "$H" | sed -n 's/.*Status: <strong class="[a-z]*">\([a-z_ ]*\)<.*/\1/p' | head -1)
    if [[ "$st" == "tampered" ]]; then
      emit FAIL "Guard status is tampered" "stale tamper.flag? Reset the agent from Browser AI -> Agents (admin), next heartbeat clears it"
    else
      emit WARN "Guard status is '${st:-unknown}'"
    fi
  }
  for chk in backend_targets local_pac proxy_port ca_trusted proxy_script pac_strict; do
    echo "$H" | grep -q "<td>$chk</td><td>OK</td>" && emit PASS "check $chk" || emit FAIL "check $chk"
  done
fi
[[ -f "$DATA/tamper.flag" ]] && emit FAIL "tamper.flag present" "$(head -c 80 "$DATA/tamper.flag")" || emit PASS "no tamper flag"

section "4. System proxy (PAC)"
active=0; bad=0
while IFS= read -r svc; do
  [[ -z "$svc" || "$svc" == *"*"* ]] && continue
  out=$(networksetup -getautoproxyurl "$svc" 2>/dev/null || true)
  if echo "$out" | grep -q "Enabled: Yes"; then
    active=$((active+1))
    url=$(echo "$out" | sed -n 's/^URL: //p')
    if [[ -n "$HEALTH_URL" && "$url" == "$HEALTH_URL/proxy.pac"* ]]; then emit PASS "PAC set on '$svc'"; else emit WARN "'$svc' uses another PAC" "$url"; bad=$((bad+1)); fi
  fi
done < <(networksetup -listallnetworkservices 2>/dev/null | tail -n +2)
[[ $active -eq 0 ]] && emit FAIL "no network service has the Guard PAC enabled"
if [[ -n "$HEALTH_URL" ]]; then
  code=$(curl -s -m 4 -o /dev/null -w '%{http_code}' "$HEALTH_URL/proxy.pac" 2>/dev/null || echo 000)
  [[ "$code" == "200" ]] && emit PASS "PAC file is served" || emit FAIL "PAC file not served" "HTTP $code"
fi

section "5. HTTPS certificate"
CA="$DATA/mitmproxy-ca-cert.pem"
if [[ -f "$CA" ]]; then
  sha=$(cert_sha1 "$CA")
  if security find-certificate -a -Z "$SYSTEM_KC" 2>/dev/null | grep -qi "$sha"; then
    emit PASS "Guard CA in System keychain"
  elif security find-certificate -a -Z 2>/dev/null | grep -qi "$sha"; then
    emit WARN "Guard CA only in login keychain" "install via .pkg / Trust_Certificate.command for all users"
  else
    emit FAIL "Guard CA not trusted" "run Trust_Certificate.command"
  fi
  if security verify-cert -c "$CA" -p ssl >/dev/null 2>&1; then emit PASS "Guard CA verifies for SSL"; else emit WARN "Guard CA does not verify for SSL"; fi
else
  emit FAIL "CA file missing" "$CA"
fi

# Exactly ONE Guard CA may exist on the Mac (current one). Old ones pile up when reinstall cannot purge them.
guard_ca_hashes() {
  local kc="$1" cn
  for cn in mitmproxy "mitmproxy CA" "Gateway Guard" "YP Raksha"; do
    security find-certificate -a -c "$cn" -Z "$kc" 2>/dev/null | awk -F': ' '/SHA-1 hash:/{print toupper($2)}' | tr -d ' '
  done | sort -u
}
LOGIN_KC="$HOME/Library/Keychains/login.keychain-db"; [[ -e "$LOGIN_KC" ]] || LOGIN_KC="$HOME/Library/Keychains/login.keychain"
sys_n=$(guard_ca_hashes "$SYSTEM_KC" | grep -c . || true)
login_n=$(guard_ca_hashes "$LOGIN_KC" | grep -c . || true)
total=$((sys_n + login_n))
if [[ -f "$CA" ]]; then
  cur=$(cert_sha1 "$CA")
  stale=$(( $(guard_ca_hashes "$SYSTEM_KC" | grep -vc "^${cur}$" || true) + $(guard_ca_hashes "$LOGIN_KC" | grep -vc "^${cur}$" || true) ))
  if [[ "$total" -eq 1 && "$stale" -eq 0 ]]; then
    emit PASS "exactly one Guard CA installed"
  elif [[ "$stale" -gt 0 ]]; then
    emit FAIL "$stale old / extra Guard CA(s) in the keychains" "run Trust_Certificate.command (one admin password) to clean up"
  else
    emit WARN "current Guard CA stored $total times (System $sys_n, login $login_n)" "run Trust_Certificate.command to keep one copy"
  fi
fi

if [[ -f "$CA" ]]; then
  _ts=$(mktemp /tmp/yp_ts.XXXXXX)
  if security trust-settings-export -d "$_ts" >/dev/null 2>&1 && grep -qi "$cur" "$_ts" 2>/dev/null; then
    emit PASS "Guard CA is trusted machine-wide (admin trust)"
  else
    emit WARN "Guard CA has no machine-wide trust yet" "run Trust_Certificate.command and approve the trust dialog (pkg install does this silently as root)"
  fi
  rm -f "$_ts"
fi

section "6. Browsers and extension"
[[ -d "$DATA/guard_extension" || -d "$DATA/extension" ]] && emit PASS "extension staged" || emit WARN "extension folder missing"
found=0
for root in "$HOME/Library/Application Support/Google/Chrome/policies/managed" \
            "$HOME/Library/Application Support/Microsoft Edge/policies/managed" \
            "$HOME/Library/Application Support/BraveSoftware/Brave-Browser/policies/managed"; do
  [[ -e "$root/gateway_guard.json" || -e "$root/yp-raksha.json" ]] && found=$((found+1))
done
[[ $found -ge 1 ]] && emit PASS "Chromium policy installed" "$found browser(s)" || emit WARN "no Chromium policy file" "browsers may need the extension loaded manually"
defaults read com.apple.networkextension >/dev/null 2>&1 || true

section "7. Desktop AI apps (ChatGPT / Claude / Gemini / Copilot)"
for app in "ChatGPT" "Claude" "Gemini" "Microsoft Copilot"; do
  [[ -d "/Applications/$app.app" ]] && emit PASS "$app installed" "must be fully quit (Cmd+Q) and reopened after the CA was trusted"
done
[[ -f "$CAENV" ]] && emit PASS "CA-env LaunchAgent present" || emit WARN "CA-env LaunchAgent missing" "Node/Electron apps will not trust the Guard CA"
v=$(launchctl getenv NODE_EXTRA_CA_CERTS 2>/dev/null || true)
[[ -n "$v" && -f "$v" ]] && emit PASS "NODE_EXTRA_CA_CERTS set" "$v" || emit WARN "NODE_EXTRA_CA_CERTS not set for GUI apps"

section "8. Recent log errors (last 400 lines)"
LOG="$DATA/gateway_guard.log"
if [[ -f "$LOG" ]]; then
  tail -400 "$LOG" > /tmp/yp_selfcheck_log.$$ 2>/dev/null || true
  hs=$(grep -c "Client TLS handshake failed" /tmp/yp_selfcheck_log.$$ 2>/dev/null || true)
  tb=$(grep -c "Traceback" /tmp/yp_selfcheck_log.$$ 2>/dev/null || true)
  er=$(grep -c "\[Gateway [A-Za-z ]* ERROR\]" /tmp/yp_selfcheck_log.$$ 2>/dev/null || true)
  hs=${hs:-0}; tb=${tb:-0}; er=${er:-0}
  [[ "$tb" -eq 0 ]] && emit PASS "no Python tracebacks" || emit FAIL "$tb traceback(s) in log"
  [[ "$er" -eq 0 ]] && emit PASS "no ERROR lines" || emit FAIL "$er ERROR line(s) in log"
  if [[ "$hs" -eq 0 ]]; then
    emit PASS "no TLS handshake failures"
  else
    hosts=$(grep "Client TLS handshake failed" /tmp/yp_selfcheck_log.$$ | sed -n 's/.*certificate for \([^ ]*\) .*/\1/p' | sort | uniq -c | sort -rn | head -3 | tr '\n' ' ')
    emit WARN "$hs TLS handshake failure(s)" "$hosts (app does not trust the Guard CA: quit and reopen it)"
  fi
  rm -f /tmp/yp_selfcheck_log.$$
else
  emit WARN "log file not found" "$LOG"
fi

# ---------------------------------------------------------------------------------------------------
if [[ "$MODE" == "json" ]]; then
  printf '{"pass":%d,"warn":%d,"fail":%d,"failed":[' "$PASS" "$WARN" "$FAIL"
  first=1
  for r in "${RESULTS[@]}"; do
    [[ "${r%%|*}" == "FAIL" ]] || continue
    nm=${r#*|}; nm=${nm%%|*}
    [[ $first -eq 0 ]] && printf ','
    printf '"%s"' "${nm//\"/\'}"
    first=0
  done
  printf ']}\n'
else
  printf '\nSummary: %d pass, %d warn, %d fail\n' "$PASS" "$WARN" "$FAIL"
fi
[[ $FAIL -eq 0 ]]
