#!/bin/bash
# Install mitmproxy / YP Raksha CA into System keychain (Windows Trusted Root equivalent).
# ONE admin password only — purge + trust in a single elevated shell (fast).
# Set GATEWAY_GUARD_QUIET=1 during Install_YP_Raksha.command to skip OK/fail dialogs.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
QUIET="${GATEWAY_GUARD_QUIET:-0}"
APP="/Applications/YP_Raksha.app"
BIN=""
if [[ -x "$APP/Contents/MacOS/YP_Raksha" ]]; then
  BIN="$APP/Contents/MacOS/YP_Raksha"
elif [[ -x "$APP/Contents/MacOS/Gateway_Guard" ]]; then
  BIN="$APP/Contents/MacOS/Gateway_Guard"
elif [[ -x "$DIR/YP_Raksha.app/Contents/MacOS/YP_Raksha" ]]; then
  APP="$DIR/YP_Raksha.app"
  BIN="$APP/Contents/MacOS/YP_Raksha"
elif [[ -x "$HOME/Applications/YP_Raksha.app/Contents/MacOS/YP_Raksha" ]]; then
  APP="$HOME/Applications/YP_Raksha.app"
  BIN="$APP/Contents/MacOS/YP_Raksha"
fi

USER_DATA="$HOME/Library/Application Support/Gateway/Guard"
mkdir -p "$USER_DATA" "$HOME/.mitmproxy" 2>/dev/null || true

_as_quote() {
  # AppleScript string literal (NOT shell %q — that breaks display dialog).
  local s=${1-}
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  printf '"%s"' "$s"
}

_dialog() {
  local msg="$1" title="${2:-YP Raksha}" icon="${3:-note}"
  [[ "$QUIET" == "1" || "$QUIET" == "true" || "$QUIET" == "yes" ]] && return 0
  osascript -e "display dialog $(_as_quote "$msg") with title $(_as_quote "$title") buttons {\"OK\"} default button 1 with icon $icon" >/dev/null 2>&1 || true
}

# Generate CA if missing (no full Guard UI)
if [[ -n "$BIN" ]]; then
  export GATEWAY_GUARD_SILENT_CA=1
  "$BIN" --ensure-ca >/dev/null 2>&1 || true
fi

CERT=""
for c in \
  "$HOME/.mitmproxy/mitmproxy-ca-cert.pem" \
  "$USER_DATA/mitmproxy-ca-cert.pem" \
  "$APP/Contents/Resources/mitmproxy-ca-cert.pem" \
  "$DIR/mitmproxy-ca-cert.pem"
do
  if [[ -f "$c" ]]; then
    CERT="$c"
    break
  fi
done

if [[ -z "$CERT" || ! -f "$CERT" ]]; then
  if [[ -n "$BIN" ]]; then
    open -g -j -a "$APP" 2>/dev/null || true
    sleep 2
    "$BIN" --ensure-ca >/dev/null 2>&1 || true
  fi
  for c in "$HOME/.mitmproxy/mitmproxy-ca-cert.pem" "$USER_DATA/mitmproxy-ca-cert.pem"; do
    if [[ -f "$c" ]]; then CERT="$c"; break; fi
  done
fi

if [[ -z "$CERT" || ! -f "$CERT" ]]; then
  _dialog "YP Raksha CA not found yet.\nOpen YP_Raksha.app once, wait a few seconds, then run Trust_Certificate.command again." "YP Raksha" stop
  exit 1
fi

cp -f "$CERT" "$USER_DATA/mitmproxy-ca-cert.pem" 2>/dev/null || true

_apply_node_ca_env() {
  local c="$1"
  for name in NODE_EXTRA_CA_CERTS REQUESTS_CA_BUNDLE SSL_CERT_FILE CURL_CA_BUNDLE; do
    launchctl setenv "$name" "$c" 2>/dev/null || true
    export "$name=$c"
  done
  for name in HTTP_PROXY HTTPS_PROXY ALL_PROXY; do
    launchctl unsetenv "$name" 2>/dev/null || true
    unset "$name" 2>/dev/null || true
  done
  if [[ -n "$BIN" ]]; then
    GATEWAY_GUARD_SILENT_CA=1 "$BIN" --trust-ca >/dev/null 2>&1 || true
  fi
}


# ── Guard CA bookkeeping: exactly ONE Guard CA on this Mac (current one, System keychain only) ──
_ca_thumb() { openssl x509 -in "$1" -outform DER 2>/dev/null | openssl dgst -sha1 -hex 2>/dev/null | awk '{print toupper($NF)}' | tr -d ':'; }
_guard_ca_hashes() {  # $1 = keychain file
  local cn
  for cn in mitmproxy "mitmproxy CA" "Gateway Guard" "YP Raksha"; do
    security find-certificate -a -c "$cn" -Z "$1" 2>/dev/null | awk -F': ' '/SHA-1 hash:/{print toupper($2)}' | tr -d ' '
  done | sort -u
}
_login_kc() { local k="$HOME/Library/Keychains/login.keychain-db"; [[ -e "$k" ]] || k="$HOME/Library/Keychains/login.keychain"; echo "$k"; }
# True when the machine-wide (admin-domain) trust settings contain this thumbprint.
_admin_trusts() {
  local t; t="$(mktemp /tmp/yp_ts.XXXXXX)" || return 1
  if security trust-settings-export -d "$t" >/dev/null 2>&1 && grep -qi "$1" "$t" 2>/dev/null; then rm -f "$t"; return 0; fi
  rm -f "$t"; return 1
}
# Clean = System keychain holds ONLY the current CA (admin-trusted) and the login keychain holds no Guard CA.
_ca_is_single() {
  local keep="$1" sys login
  [[ -n "$keep" ]] || return 1
  sys="$(_guard_ca_hashes /Library/Keychains/System.keychain)"
  login="$(_guard_ca_hashes "$(_login_kc)")"
  [[ "$sys" == "$keep" && -z "$login" ]] && _admin_trusts "$keep"
}
# After the System keychain trusts the current CA machine-wide: drop every login-keychain copy (no admin needed).
# Never drops it while the admin trust is missing (e.g. the trust dialog was cancelled).
_drop_login_ca_copies() {
  local kc h; kc="$(_login_kc)"
  _admin_trusts "$1" || return 0
  while IFS= read -r h; do
    [[ -n "$h" ]] && { security delete-certificate -Z "$h" -t "$kc" || security delete-certificate -Z "$h" "$kc"; } >/dev/null 2>&1 || true
  done < <(_guard_ca_hashes "$kc")
}

KEEP_EARLY="$(_ca_thumb "$CERT")"
# Already trusted AND no duplicate / stale Guard CA → refresh env only (no admin prompt)
if security verify-cert -c "$CERT" -p ssl >/dev/null 2>&1 && _ca_is_single "$KEEP_EARLY"; then
  echo "OK" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
  _apply_node_ca_env "$CERT"
  _dialog "SSL certificate is already trusted.\n\nQuit ChatGPT / Claude / Cursor (Cmd+Q) and reopen so Electron picks up the CA." "YP Raksha" note
  echo "OK: already SSL trusted"
  exit 0
fi

KEEP=""
if command -v openssl >/dev/null 2>&1; then
  KEEP="$(openssl x509 -in "$CERT" -outform DER 2>/dev/null | openssl dgst -sha1 -hex 2>/dev/null | awk '{print toupper($NF)}' | tr -d ':')"
fi

# Login keychain purge: no admin (fast, no prompt).
for kc in "$HOME/Library/Keychains/login.keychain-db" "$HOME/Library/Keychains/login.keychain"; do
  [[ -e "$kc" ]] || continue
  for cn in mitmproxy "mitmproxy CA" "Gateway Guard" "YP Raksha"; do
    while IFS= read -r h; do
      [[ -z "$h" ]] && continue
      [[ -n "$KEEP" && "$h" == "$KEEP" ]] && continue
      { security delete-certificate -Z "$h" -t "$kc" || security delete-certificate -Z "$h" "$kc"; } >/dev/null 2>&1 || true
    done < <(security find-certificate -a -c "$cn" -Z "$kc" 2>/dev/null | awk -F': ' '/SHA-1 hash:/{print toupper($2)}' | tr -d ' ')
  done
done

# System keychain: ONE admin elevation — purge stale + add current CA.
SYS_PURGE=""
for cn in mitmproxy "mitmproxy CA" "Gateway Guard" "YP Raksha"; do
  while IFS= read -r h; do
    [[ -z "$h" ]] && continue
    [[ -n "$KEEP" && "$h" == "$KEEP" ]] && continue
    SYS_PURGE+="{ security delete-certificate -Z $h -t /Library/Keychains/System.keychain || security delete-certificate -Z $h /Library/Keychains/System.keychain; } >/dev/null 2>&1 || true; "
  done < <(security find-certificate -a -c "$cn" -Z /Library/Keychains/System.keychain 2>/dev/null | awk -F': ' '/SHA-1 hash:/{print toupper($2)}' | tr -d ' ')
done

TRUST_SH="$(mktemp /tmp/yp_raksha_trust.XXXXXX.sh)"
trap 'rm -f "$TRUST_SH"' EXIT
{
  echo "#!/bin/bash"
  echo "set +e"
  echo "$SYS_PURGE"
  printf 'security add-trusted-cert -d -r trustRoot -p ssl -p basic -k /Library/Keychains/System.keychain %q\n' "$CERT"
  echo "exit 0"
} > "$TRUST_SH"
chmod 700 "$TRUST_SH"

echo "Trusting CA (one admin password): $CERT"
osascript -e "do shell script \"/bin/bash $(printf %q "$TRUST_SH")\" with administrator privileges" >/dev/null

if security verify-cert -c "$CERT" -p ssl >/dev/null 2>&1; then
  # System keychain now trusts the current CA machine-wide: remove the duplicate login-keychain copy.
  [[ -n "$KEEP" ]] && _drop_login_ca_copies "$KEEP"
  if [[ -n "$KEEP" ]]; then
    echo "OK thumb=${KEEP}" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
  else
    echo "OK" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
  fi
  _apply_node_ca_env "$CERT"
  _dialog "Certificate trusted.\n\nQuit ChatGPT / Claude / Cursor (Cmd+Q) and reopen browsers/apps." "YP Raksha" note
  echo "OK: SSL trust verified"
  exit 0
fi

_dialog "Admin trust ran, but SSL verify still failed.\nOpen Keychain Access → search mitmproxy → Trust → Always Trust (SSL)." "YP Raksha" caution
exit 1
