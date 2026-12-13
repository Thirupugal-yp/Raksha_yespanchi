#!/bin/bash
# Double-click or run in Terminal to install YP Raksha on this Mac.
# Parity with Windows Setup.exe: copy app, LaunchAgent KeepAlive, Safari + Chromium extension, start agent.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
APP_SRC="$DIR/YP_Raksha.app"
DEST="/Applications/YP_Raksha.app"

echo "============================================================"
echo " YP Raksha — macOS install"
echo "============================================================"

if [[ ! -d "$APP_SRC" ]]; then
  if [[ -d "$DIR/Gateway_Guard.app" ]]; then
    APP_SRC="$DIR/Gateway_Guard.app"
  else
    osascript -e 'display dialog "YP_Raksha.app not found next to this installer.\nUnzip YP_Raksha_macOS.zip fully, then run Install_YP_Raksha.command again." with title "YP Raksha" buttons {"OK"} default button 1 with icon stop' || true
    echo "ERROR: Missing $APP_SRC"
    exit 1
  fi
fi

# Clean previous legacy builds (UnifAI Guard / Gateway Guard)
remove_previous_build() {
  local OLD_PLIST="$HOME/Library/LaunchAgents/com.unifai.guard.plist"
  if [[ -f "$OLD_PLIST" ]]; then
    launchctl unload "$OLD_PLIST" 2>/dev/null || true
    rm -f "$OLD_PLIST"
  fi
  local OLD_PLIST2="$HOME/Library/LaunchAgents/com.gateway.guard.plist"
  if [[ -f "$OLD_PLIST2" ]]; then
    launchctl unload "$OLD_PLIST2" 2>/dev/null || true
    rm -f "$OLD_PLIST2"
  fi
  pkill -f "UnifAI_Guard.app/Contents/MacOS/UnifAI_Guard" 2>/dev/null || true
  pkill -f "/MacOS/UnifAI_Guard" 2>/dev/null || true
  pkill -f "Gateway_Guard.app/Contents/MacOS/Gateway_Guard" 2>/dev/null || true
  pkill -f "/MacOS/Gateway_Guard" 2>/dev/null || true

  local OLD_APP
  for OLD_APP in "/Applications/UnifAI_Guard.app" "$HOME/Applications/UnifAI_Guard.app" "/Applications/Gateway_Guard.app" "$HOME/Applications/Gateway_Guard.app"; do
    if [[ -d "$OLD_APP" ]]; then
      echo "Removing previous build $OLD_APP"
      rm -rf "$OLD_APP" 2>/dev/null || true
    fi
  done
}

# Clear quarantine so Gatekeeper does not block unsigned / first-run apps from ZIP
xattr -dr com.apple.quarantine "$APP_SRC" 2>/dev/null || true

remove_previous_build

# Stop existing running YP Raksha instances and unload LaunchAgent
PLIST="$HOME/Library/LaunchAgents/com.yespanchi.raksha.plist"
uid="$(id -u)"
if [[ -f "$PLIST" ]]; then
  launchctl bootout "gui/${uid}/com.yespanchi.raksha" 2>/dev/null || true
  launchctl unload "$PLIST" 2>/dev/null || true
fi
# Exact Guard binaries only — a bare "YP_Raksha" pattern also killed builds (PyInstaller
# YP_Raksha.macos.spec, notarytool), editors and Terminal sessions with the name in argv.
pkill -f "YP_Raksha.app/Contents/MacOS/YP_Raksha" 2>/dev/null || true
pkill -f "/MacOS/YP_Raksha --" 2>/dev/null || true
sleep 1

# Try /Applications first; if permission denied, fallback to ~/Applications
echo "Copying to /Applications ..."
if [[ -d "$DEST" ]]; then
  chflags -R nouchg "$DEST" 2>/dev/null || true
  rm -rf "$DEST" 2>/dev/null || true
fi

if ! cp -R "$APP_SRC" "$DEST" 2>/dev/null; then
  echo "/Applications write not permitted, falling back to $HOME/Applications ..."
  DEST="$HOME/Applications/YP_Raksha.app"
  mkdir -p "$HOME/Applications"
  chflags -R nouchg "$DEST" 2>/dev/null || true
  rm -rf "$DEST" 2>/dev/null || true
  cp -R "$APP_SRC" "$DEST"
fi

xattr -dr com.apple.quarantine "$DEST" 2>/dev/null || true
BIN=""
if [[ -f "$DEST/Contents/MacOS/YP_Raksha" ]]; then
  BIN="$DEST/Contents/MacOS/YP_Raksha"
  chmod +x "$BIN"
elif [[ -f "$DEST/Contents/MacOS/Gateway_Guard" ]]; then
  BIN="$DEST/Contents/MacOS/Gateway_Guard"
  chmod +x "$BIN"
fi
if [[ -z "$BIN" ]]; then
  osascript -e 'display dialog "YP_Raksha.app is incomplete (no MacOS binary).\nRebuild on a Mac with ./build_macos.sh, then reinstall." with title "YP Raksha" buttons {"OK"} default button 1 with icon stop' || true
  echo "ERROR: Missing Contents/MacOS binary inside $DEST"
  exit 1
fi

# Prefer config from package next to installer; place in both Resources and per-user data dir
USER_DATA="$HOME/Library/Application Support/Gateway/Guard"
mkdir -p "$USER_DATA"
# Mark update so PAC failsafe does not report Tampered while Guard is replaced
touch "$USER_DATA/update_in_progress.flag" 2>/dev/null || true
mkdir -p "$DEST/Contents/Resources"
# Writing into the signed .app breaks its code seal ("a sealed resource is missing or
# invalid"). Only touch the bundle when it lacks the file or holds different text;
# the per-user copy is always refreshed (config is read from USER_DATA before Resources).
_bundle_put() {  # kept for call sites: NEVER write into the signed .app (keeps Gatekeeper seal)
  return 0
}
if [[ -f "$DIR/gateway_guard_config.json" ]]; then
  _bundle_put "$DIR/gateway_guard_config.json" gateway_guard_config.json
  cp -f "$DIR/gateway_guard_config.json" "$USER_DATA/gateway_guard_config.json"
fi
if [[ -f "$DIR/VERSION.txt" ]]; then
  _bundle_put "$DIR/VERSION.txt" VERSION.txt
  cp -f "$DIR/VERSION.txt" "$USER_DATA/VERSION.txt"
fi
# Encrypted Guard code from this package → per-user copy. The bundle already ships the
# same build's gateway_guard_code.enc (proxy parts live in Frameworks/gateway_proxy_parts/);
# newer code arrives via the verified proxy_bundle hot-update channel, not here.
for _enc in gateway_guard_code.enc gateway_proxy_parts.enc; do
  if [[ -f "$DIR/$_enc" ]]; then
    cp -f "$DIR/$_enc" "$USER_DATA/$_enc" 2>/dev/null || true
    [[ "$_enc" == gateway_guard_code.enc ]] && _bundle_put "$DIR/$_enc" "$_enc" enc
    echo "Updated $_enc"
  fi
done

# Chromium extension (Chrome / Edge / Brave) — same files as Windows package
EXT_SRC=""
if [[ -d "$DIR/extension" ]]; then
  EXT_SRC="$DIR/extension"
elif [[ -d "$DEST/Contents/Resources/extension" ]]; then
  EXT_SRC="$DEST/Contents/Resources/extension"
fi
if [[ -n "$EXT_SRC" ]]; then
  EXT_DEST="$USER_DATA/extension"
  rm -rf "$EXT_DEST" 2>/dev/null || true
  mkdir -p "$EXT_DEST"
  cp -R "$EXT_SRC"/. "$EXT_DEST/"
  echo "Chromium extension staged at $EXT_DEST"
fi

# Autostart at login (same role as Windows Setup / Task Scheduler) — KeepAlive like EXE
PLIST_DIR="$HOME/Library/LaunchAgents"
mkdir -p "$PLIST_DIR"
PLIST="$PLIST_DIR/com.yespanchi.raksha.plist"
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
  <!-- Always restart (parity with guard_platform.register_autostart / Windows KeepAlive) -->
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
launchctl bootout "gui/${uid}/com.yespanchi.raksha" 2>/dev/null || true
launchctl unload "$PLIST" 2>/dev/null || true
if ! launchctl bootstrap "gui/${uid}" "$PLIST" 2>/dev/null; then
  launchctl load "$PLIST" 2>/dev/null || true
fi
echo "Autostart registered: $PLIST"

# Install Safari Web Extension companion app (if packaged) — silent, do NOT open UI mid-update
SAFARI_SRC=""
if [[ -d "$DIR/YP-Raksha Safari.app" ]]; then
  SAFARI_SRC="$DIR/YP-Raksha Safari.app"
fi
if [[ -n "$SAFARI_SRC" ]]; then
  SAFARI_DEST="/Applications/YP-Raksha Safari.app"
  chflags -R nouchg "$SAFARI_DEST" 2>/dev/null || true
  # Replace, never nest: `cp -R src existing.app` copied INTO the old app, so updates never landed.
  rm -rf "$SAFARI_DEST" 2>/dev/null || true
  if ! ditto "$SAFARI_SRC" "$SAFARI_DEST" 2>/dev/null; then
    SAFARI_DEST="$HOME/Applications/YP-Raksha Safari.app"
    mkdir -p "$HOME/Applications"
    chflags -R nouchg "$SAFARI_DEST" 2>/dev/null || true
    rm -rf "$SAFARI_DEST" 2>/dev/null || true
    ditto "$SAFARI_SRC" "$SAFARI_DEST"
  fi
  xattr -dr com.apple.quarantine "$SAFARI_DEST" 2>/dev/null || true
  echo "Safari extension app installed at $SAFARI_DEST (silent — not opened)"
fi

# ---- SSL CA trust (must succeed at install — browsers must not show cert warnings) ----
# 1) Generate mitmproxy CA via the app binary
# 2) Trust into System keychain (one admin password during install = Windows certutil Root)
echo "Preparing HTTPS certificate trust..."
export GATEWAY_GUARD_SILENT_CA=1
"$BIN" --ensure-ca >/dev/null 2>&1 || true
CERT=""
for c in \
  "$HOME/.mitmproxy/mitmproxy-ca-cert.pem" \
  "$USER_DATA/mitmproxy-ca-cert.pem"
do
  if [[ -f "$c" ]]; then CERT="$c"; break; fi
done
if [[ -z "$CERT" ]]; then
  # Fallback: brief start so Guard creates ~/.mitmproxy, then ensure again
  open -g -j -a "$DEST" 2>/dev/null || true
  sleep 2
  "$BIN" --ensure-ca >/dev/null 2>&1 || true
  for c in "$HOME/.mitmproxy/mitmproxy-ca-cert.pem" "$USER_DATA/mitmproxy-ca-cert.pem"; do
    if [[ -f "$c" ]]; then CERT="$c"; break; fi
  done
fi
if [[ -n "$CERT" && -f "$CERT" ]]; then
  cp -f "$CERT" "$USER_DATA/mitmproxy-ca-cert.pem" 2>/dev/null || true
  # Do NOT write into the signed .app bundle (breaks codesign seal). CA lives in USER_DATA.
  # ONE admin password only (quiet Trust_Certificate) — no multi yes/no, no extra dialogs.
  echo "Trusting YP Raksha CA in System keychain (one admin password — fast)..."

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
  if security verify-cert -c "$CERT" -p ssl >/dev/null 2>&1 && _ca_is_single "$(_ca_thumb "$CERT")"; then
    echo "CA already trusted and it is the only Guard CA — skip admin prompt."
  elif [[ -x "$DIR/Trust_Certificate.command" ]]; then
    GATEWAY_GUARD_QUIET=1 GATEWAY_GUARD_SILENT_CA=1 bash "$DIR/Trust_Certificate.command" || true
  else
    osascript <<EOF || true
do shell script "security add-trusted-cert -d -r trustRoot -p ssl -p basic -k /Library/Keychains/System.keychain $(printf %q "$CERT")" with administrator privileges
EOF
  fi
  # Status / Node CA env only — never re-prompt (SILENT_CA + allow_ui path skipped when trusted).
  GATEWAY_GUARD_SILENT_CA=1 "$BIN" --trust-ca >/dev/null 2>&1 || true
  # Node/Claude Code / Cursor / ChatGPT Electron need session CA env.
  STABLE_CERT="$USER_DATA/mitmproxy-ca-cert.pem"
  [[ -f "$STABLE_CERT" ]] || STABLE_CERT="$CERT"
  for _n in NODE_EXTRA_CA_CERTS REQUESTS_CA_BUNDLE SSL_CERT_FILE CURL_CA_BUNDLE; do
    launchctl setenv "$_n" "$STABLE_CERT" 2>/dev/null || true
  done
  # Fleet hard-fail: OK only when SSL verify AND current CA thumbprint are present.
  _THUMB=""
  if command -v openssl >/dev/null 2>&1; then
    _THUMB="$(openssl x509 -in "$CERT" -outform DER 2>/dev/null | openssl dgst -sha1 -hex 2>/dev/null | awk '{print toupper($NF)}' | tr -d ':')"
  fi
  _THUMB_OK=0
  if [[ -n "$_THUMB" ]]; then
    if security find-certificate -a -Z /Library/Keychains/System.keychain 2>/dev/null | grep -qi "$_THUMB"; then
      _THUMB_OK=1
    elif security find-certificate -a -Z 2>/dev/null | grep -qi "$_THUMB"; then
      _THUMB_OK=1
    fi
  fi
  if security verify-cert -c "$CERT" -p ssl >/dev/null 2>&1 && { [[ -z "$_THUMB" ]] || [[ "$_THUMB_OK" -eq 1 ]]; }; then
    echo "OK: SSL certificate trusted — browsers/apps will not show MITM cert warnings."
    if [[ -n "$_THUMB" ]]; then
      echo "OK thumb=${_THUMB}" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
    else
      echo "OK" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
    fi
    echo "NOTE: Fully Quit ChatGPT / Claude / Gemini Ask / Cursor (Cmd+Q) then reopen so Electron trusts the CA."
  else
    echo "FAILED: SSL trust not verified after install — refusing soft-continue (fleet zero-cert-error)."
    echo "FAILED: SSL trust not verified — re-run Trust_Certificate.command" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
    osascript -e 'display dialog "YP Raksha install STOPPED: certificate is not trusted.\n\nRun Trust_Certificate.command (enter Mac password), then re-run Install.\n\nWithout System keychain trust, HTTPS errors will appear on every AI site/app." with title "YP Raksha — Certificate FAILED" buttons {"OK"} default button 1 with icon stop' || true
    exit 1
  fi
else
  echo "FAILED: CA file not ready — cannot soft-continue (fleet zero-cert-error)."
  echo "FAILED: mitmproxy CA missing after install" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
  osascript -e 'display dialog "YP Raksha install STOPPED: CA file was not created.\nOpen YP_Raksha.app once, run Trust_Certificate.command, then re-run Install." with title "YP Raksha — Certificate FAILED" buttons {"OK"} default button 1 with icon stop' || true
  exit 1
fi

# Chromium QUIC/DoH/PAC configuration profile (Search Logs must hit MitM on Mac).
# Live PAC URL is applied again by Guard at runtime; this seeds QuicAllowed=false.
MDM_PROFILE=""
for _p in \
  "$DIR/mdm/chromium_proxy_quic_off.mobileconfig" \
  "$DIR/chromium_proxy_quic_off.mobileconfig" \
  "$USER_DATA/yp_raksha_chromium_proxy.mobileconfig"
do
  if [[ -f "$_p" ]]; then MDM_PROFILE="$_p"; break; fi
done
if [[ -n "$MDM_PROFILE" ]]; then
  echo "Installing Chromium proxy/QUIC-off profile (Search Logs)..."
  profiles install -path="$MDM_PROFILE" -type=configuration >/dev/null 2>&1 \
    || echo "NOTE: open $MDM_PROFILE once (or deploy via MDM) so Chrome/Edge/Brave/Opera disable QUIC."
  echo "Safari: keep iCloud Private Relay OFF so searches follow system PAC."
fi

# Lock app against Finder/rm delete before start — uninstall key required to remove.
# Windows icacls deny-delete parity: ACL deny + uchg. Heartbeat re-applies if cleared.
echo "Locking install against unauthorized delete..."
_lock_user="$(id -un 2>/dev/null || echo "")"
if [[ -n "$_lock_user" && "$_lock_user" != "root" ]]; then
  chmod -RN "$DEST" 2>/dev/null || true
  chmod -R +a "user:${_lock_user} deny delete,delete_child,writeattr,writeextattr,chown" "$DEST" 2>/dev/null || true
fi
chflags -R uchg "$DEST" 2>/dev/null || true
if [[ -n "${SAFARI_DEST:-}" && -d "$SAFARI_DEST" ]]; then
  if [[ -n "$_lock_user" && "$_lock_user" != "root" ]]; then
    chmod -RN "$SAFARI_DEST" 2>/dev/null || true
    chmod -R +a "user:${_lock_user} deny delete,delete_child,writeattr,writeextattr,chown" "$SAFARI_DEST" 2>/dev/null || true
  fi
  chflags -R uchg "$SAFARI_DEST" 2>/dev/null || true
fi

# Silent start: LaunchAgent KeepAlive only — no dialogs, no Safari/open mid-update
echo "Starting YP Raksha silently at $DEST ..."
if ! launchctl kickstart -k "gui/${uid}/com.yespanchi.raksha" 2>/dev/null; then
  open -g -j -a "$DEST" 2>/dev/null || open -g "$DEST" 2>/dev/null || open "$DEST" 2>/dev/null || true
  launchctl kickstart -k "gui/${uid}/com.yespanchi.raksha" 2>/dev/null || true
fi

# Stage Turn On / Off / Trust helpers next to installers when present
for _cmd in Turn_On_YP_Raksha.command Turn_Off_YP_Raksha.command Trust_Certificate.command; do
  if [[ -f "$DIR/$_cmd" ]]; then
    chmod 755 "$DIR/$_cmd" 2>/dev/null || true
  fi
done

# Clear update marker once new Guard is kicked; Guard also clears on start
rm -f "$USER_DATA/update_in_progress.flag" 2>/dev/null || true

# No mid/end dialogs — one package run updates everything silently (Windows EXE parity)
# Health URL comes from the .env-generated config (never hardcoded).
_cfg_val() {  # $1 = json file, $2 = key
  sed -n -E "s/.*\"$2\"[[:space:]]*:[[:space:]]*\"?([^\",}[:space:]]+)\"?.*/\1/p" "$1" 2>/dev/null | head -n 1 || true
}
_HEALTH=""
for _c in "$USER_DATA/gateway_guard_config.json" "$DIR/gateway_guard_config.json"; do
  [[ -f "$_c" ]] || continue
  _h="$(_cfg_val "$_c" pac_http_host)"; [[ -n "$_h" ]] || _h="$(_cfg_val "$_c" listen_host)"
  _p="$(_cfg_val "$_c" pac_http_port)"
  if [[ -n "$_h" && -n "$_p" ]]; then _HEALTH="http://${_h}:${_p}/"; break; fi
done
echo "Done. Updated silently.${_HEALTH:+ Health: ${_HEALTH}}"
echo "Extension folder: $USER_DATA/extension"
