#!/bin/bash
# Install mitmproxy / YP Raksha CA into System keychain (Windows Trusted Root equivalent).
# One admin password — same idea as elevating certutil on Windows.
# Prefer running this only if install-time trust somehow failed.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
APP="/Applications/YP_Raksha.app"
BIN=""
if [[ -x "$APP/Contents/MacOS/YP_Raksha" ]]; then
  BIN="$APP/Contents/MacOS/YP_Raksha"
elif [[ -x "$APP/Contents/MacOS/Gateway_Guard" ]]; then
  BIN="$APP/Contents/MacOS/Gateway_Guard"
elif [[ -x "$DIR/YP_Raksha.app/Contents/MacOS/YP_Raksha" ]]; then
  APP="$DIR/YP_Raksha.app"
  BIN="$APP/Contents/MacOS/YP_Raksha"
fi

USER_DATA="$HOME/Library/Application Support/Gateway/Guard"
mkdir -p "$USER_DATA" "$HOME/.mitmproxy" 2>/dev/null || true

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
    sleep 4
    "$BIN" --ensure-ca >/dev/null 2>&1 || true
  fi
  for c in "$HOME/.mitmproxy/mitmproxy-ca-cert.pem" "$USER_DATA/mitmproxy-ca-cert.pem"; do
    if [[ -f "$c" ]]; then CERT="$c"; break; fi
  done
fi

if [[ -z "$CERT" || ! -f "$CERT" ]]; then
  osascript -e 'display dialog "YP Raksha CA not found yet.\nOpen YP_Raksha.app once, wait a few seconds, then run Trust_Certificate.command again." with title "YP Raksha" buttons {"OK"} default button 1 with icon stop' || true
  exit 1
fi

cp -f "$CERT" "$USER_DATA/mitmproxy-ca-cert.pem" 2>/dev/null || true

_apply_node_ca_env() {
  local c="$1"
  # Session-wide so NEW Claude Code / Cursor / Electron processes trust MitM CA.
  for name in NODE_EXTRA_CA_CERTS REQUESTS_CA_BUNDLE SSL_CERT_FILE CURL_CA_BUNDLE; do
    launchctl setenv "$name" "$c" 2>/dev/null || true
    export "$name=$c"
  done
  for name in HTTP_PROXY HTTPS_PROXY ALL_PROXY; do
    launchctl unsetenv "$name" 2>/dev/null || true
    unset "$name" 2>/dev/null || true
  done
  # Ask Guard to persist login LaunchAgent when available
  if [[ -n "$BIN" ]]; then
    GATEWAY_GUARD_SILENT_CA=1 "$BIN" --trust-ca >/dev/null 2>&1 || true
  fi
}

# Already trusted → still refresh Node CA env, then remind relaunch
if security verify-cert -c "$CERT" -p ssl >/dev/null 2>&1; then
  echo "OK" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
  _apply_node_ca_env "$CERT"
  osascript -e 'display dialog "SSL certificate is already trusted in System keychain.\n\nIMPORTANT for Claude Code / Cursor / Claude.app:\n1) Fully Quit them (Cmd+Q — not just close the window)\n2) Reopen\n\nWithout relaunch, Node keeps the old CA list and shows UNABLE_TO_VERIFY_LEAF_SIGNATURE." with title "YP Raksha" buttons {"OK"} default button 1 with icon note' || true
  echo "OK: already SSL trusted — relaunch Claude Code / Claude.app / Cursor"
  exit 0
fi

echo "Trusting CA: $CERT"
# Purge stale mitmproxy / Guard CAs first (wrong CA → Chrome privacy / leaf errors).
_purge_stale_cas() {
  local keep=""
  if command -v openssl >/dev/null 2>&1 && [[ -f "$CERT" ]]; then
    keep="$(openssl x509 -in "$CERT" -outform DER 2>/dev/null | openssl dgst -sha1 -hex 2>/dev/null | awk '{print toupper($NF)}' | tr -d ':')"
  fi
  local kc
  for kc in "$HOME/Library/Keychains/login.keychain-db" "$HOME/Library/Keychains/login.keychain" "/Library/Keychains/System.keychain" ""; do
    for cn in mitmproxy "mitmproxy CA" "Gateway Guard" "YP Raksha"; do
      local hashes
      if [[ -n "$kc" ]]; then
        hashes="$(security find-certificate -a -c "$cn" -Z "$kc" 2>/dev/null | awk -F': ' '/SHA-1 hash:/{print toupper($2)}' | tr -d ' ')"
      else
        hashes="$(security find-certificate -a -c "$cn" -Z 2>/dev/null | awk -F': ' '/SHA-1 hash:/{print toupper($2)}' | tr -d ' ')"
      fi
      while IFS= read -r h; do
        [[ -z "$h" ]] && continue
        [[ -n "$keep" && "$h" == "$keep" ]] && continue
        if [[ -n "$kc" && "$kc" == /Library/Keychains/System.keychain ]]; then
          osascript -e "do shell script \"security delete-certificate -Z $h -k /Library/Keychains/System.keychain\" with administrator privileges" >/dev/null 2>&1 || true
        elif [[ -n "$kc" ]]; then
          security delete-certificate -Z "$h" -k "$kc" >/dev/null 2>&1 || true
        else
          security delete-certificate -Z "$h" >/dev/null 2>&1 || true
        fi
      done <<< "$hashes"
    done
  done
}
_purge_stale_cas || true

osascript <<EOF
do shell script "security add-trusted-cert -d -r trustRoot -p ssl -p basic -k /Library/Keychains/System.keychain $(printf %q "$CERT")" with administrator privileges
EOF

if security verify-cert -c "$CERT" -p ssl >/dev/null 2>&1; then
  echo "OK" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
  _apply_node_ca_env "$CERT"
  osascript -e 'display dialog "Certificate trusted for SSL (System keychain).\n\nREQUIRED next step:\nFully Quit Claude Code, Claude.app, Cursor, ChatGPT (Cmd+Q), then reopen.\n\nBrowsers: also Quit and reopen Safari/Chrome/Edge.\n\nWithout relaunch, Claude Code keeps showing certificate errors." with title "YP Raksha" buttons {"OK"} default button 1 with icon note' || true
  echo "OK: SSL trust verified — relaunch Claude Code / Claude.app / Cursor"
  exit 0
fi

osascript -e 'display dialog "Admin trust ran, but SSL verify still failed.\nOpen Keychain Access → search mitmproxy → Trust → Always Trust (SSL)." with title "YP Raksha" buttons {"OK"} default button 1 with icon caution' || true
exit 1
