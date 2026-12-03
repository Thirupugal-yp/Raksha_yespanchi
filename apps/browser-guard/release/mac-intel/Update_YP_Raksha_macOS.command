#!/bin/bash
# One-run Mac update: same package folder → replace app + enc + extension + LaunchAgent + start.
# Silent — no mid dialogs. Errors only if package files are missing.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
INSTALLER="$DIR/Install_YP_Raksha.command"

echo "============================================================"
echo " YP Raksha — macOS silent update (one package)"
echo "============================================================"

if [[ ! -f "$INSTALLER" ]]; then
  echo "ERROR: Missing $INSTALLER — keep the full unzipped package together."
  exit 1
fi

# Prefer .pkg when present in the same folder (double-click package path).
# Otherwise run Install_YP_Raksha.command which replaces everything silently.
PKG=""
for cand in "$DIR/YP_Raksha_Setup.pkg" "$DIR/YP_Raksha_macOS.pkg"; do
  if [[ -f "$cand" ]]; then
    PKG="$cand"
    break
  fi
done

if [[ -n "$PKG" ]]; then
  echo "Updating via package: $PKG"
  # Non-interactive installer — no Installer.app UI prompts mid-way when possible
  if installer -pkg "$PKG" -target / 2>/dev/null; then
    echo "Done. Package applied silently."
    echo "Health: http://127.0.0.1:18196/"
    exit 0
  fi
  echo "NOTE: installer(1) needs admin — falling back to Install_YP_Raksha.command"
fi

exec bash "$INSTALLER"
