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
pkill -f "YP_Raksha" 2>/dev/null || true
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
if [[ -f "$DIR/gateway_guard_config.json" ]]; then
  cp -f "$DIR/gateway_guard_config.json" "$DEST/Contents/Resources/gateway_guard_config.json"
  cp -f "$DIR/gateway_guard_config.json" "$USER_DATA/gateway_guard_config.json"
fi
if [[ -f "$DIR/VERSION.txt" ]]; then
  cp -f "$DIR/VERSION.txt" "$DEST/Contents/Resources/VERSION.txt"
  cp -f "$DIR/VERSION.txt" "$USER_DATA/VERSION.txt"
fi
# Hot-deploy encrypted Guard code from this package (one-run updates everything)
for _enc in gateway_guard_code.enc gateway_proxy_parts.enc; do
  if [[ -f "$DIR/$_enc" ]]; then
    cp -f "$DIR/$_enc" "$USER_DATA/$_enc" 2>/dev/null || true
    cp -f "$DIR/$_enc" "$DEST/Contents/Resources/$_enc" 2>/dev/null || true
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
  if ! cp -R "$SAFARI_SRC" "$SAFARI_DEST" 2>/dev/null; then
    SAFARI_DEST="$HOME/Applications/YP-Raksha Safari.app"
    mkdir -p "$HOME/Applications"
    chflags -R nouchg "$SAFARI_DEST" 2>/dev/null || true
    rm -rf "$SAFARI_DEST" 2>/dev/null || true
    cp -R "$SAFARI_SRC" "$SAFARI_DEST"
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
  sleep 4
  "$BIN" --ensure-ca >/dev/null 2>&1 || true
  for c in "$HOME/.mitmproxy/mitmproxy-ca-cert.pem" "$USER_DATA/mitmproxy-ca-cert.pem"; do
    if [[ -f "$c" ]]; then CERT="$c"; break; fi
  done
fi
if [[ -n "$CERT" && -f "$CERT" ]]; then
  cp -f "$CERT" "$USER_DATA/mitmproxy-ca-cert.pem" 2>/dev/null || true
  cp -f "$CERT" "$DEST/Contents/Resources/mitmproxy-ca-cert.pem" 2>/dev/null || true
  if ! security verify-cert -c "$CERT" -p ssl >/dev/null 2>&1; then
    echo "Trusting YP Raksha CA in System keychain (admin password once)..."
    osascript <<EOF || true
do shell script "security add-trusted-cert -d -r trustRoot -p ssl -p basic -k /Library/Keychains/System.keychain $(printf %q "$CERT")" with administrator privileges
EOF
  fi
  # Node/Claude Code / Cursor need session CA env (System keychain alone is not enough).
  for _n in NODE_EXTRA_CA_CERTS REQUESTS_CA_BUNDLE SSL_CERT_FILE CURL_CA_BUNDLE; do
    launchctl setenv "$_n" "$CERT" 2>/dev/null || true
  done
  if security verify-cert -c "$CERT" -p ssl >/dev/null 2>&1; then
    echo "OK: SSL certificate trusted — browsers will not show MITM cert warnings."
    echo "OK" > "$USER_DATA/ca_install_status.txt" 2>/dev/null || true
    echo "NOTE: Fully Quit Claude Code / Claude.app / Cursor (Cmd+Q) then reopen so Node trusts the CA."
  else
    echo "WARNING: SSL trust not verified. Run Trust_Certificate.command once, then Cmd+Q reopen Claude Code/browsers."
    # Still continue install — Guard will retry on start
  fi
else
  echo "WARNING: CA file not ready yet; Guard will finish trust on first start."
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
echo "Done. Updated silently. Health: http://127.0.0.1:18195/"
echo "Extension folder: $USER_DATA/extension"
