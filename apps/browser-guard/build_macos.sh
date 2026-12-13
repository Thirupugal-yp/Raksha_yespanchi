#!/usr/bin/env bash
# One command on Mac: Guard .app + Safari extension + ZIP (v1.5+)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

# Prefer Homebrew Python — /usr/bin/python3 is gated by Xcode license agreement.
if [[ -z "${PYTHON:-}" ]]; then
  if [[ -x "$ROOT/.venv-guard/bin/python" ]]; then
    PYTHON="$ROOT/.venv-guard/bin/python"
  else
    for c in /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.11 \
             /usr/local/bin/python3.12 /usr/local/bin/python3.11 python3.12 python3.11 python3; do
      if command -v "$c" >/dev/null 2>&1; then
        PYTHON="$(command -v "$c")"
        break
      fi
    done
  fi
fi
export PYTHON
echo "Using PYTHON=$PYTHON"

echo "============================================================"
echo " 1/2: Syncing configuration from root .env..."
echo "============================================================"
"$PYTHON" scripts/sync_config_from_env.py

echo ""
echo "============================================================"
echo " 2/2: Building macOS package (app + Safari + ZIP)..."
echo "============================================================"
chmod +x installer/build_macos.sh installer/build_safari_extension.sh installer/build_pkg_macos.sh installer/build_dmg_macos.sh 2>/dev/null || true
PYTHON="$PYTHON" bash installer/build_macos.sh

echo ""
echo "============================================================"
echo " SUCCESS: macOS package ready"
echo "   release/YP_Raksha.app"
echo "   release/YP-Raksha Safari.app"
echo "   release/YP_Raksha_macOS.zip"
echo "============================================================"
