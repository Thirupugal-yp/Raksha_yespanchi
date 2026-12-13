#!/usr/bin/env bash
# Build YP Raksha for Intel Mac (x86_64) on Apple Silicon via Rosetta.
# Does NOT overwrite release/mac (arm64). Output → release/mac-intel/
#
# Prereq (once):
#   ~/miniconda3-x86_64 with env guard312 (python 3.12 x86_64)
#   Or set INTEL_PYTHON to an x86_64 python3.12+
#
# Usage:
#   ./build_macos_intel.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: Intel Mac build must run on macOS (Rosetta)."
  exit 1
fi

INTEL_PYTHON="${INTEL_PYTHON:-}"
if [[ -z "$INTEL_PYTHON" ]]; then
  for c in \
    "$HOME/miniconda3-x86_64/envs/guard312/bin/python" \
    "$HOME/miniconda3-x86_64/bin/python" \
    /usr/local/opt/python@3.12/bin/python3.12 \
    /usr/local/bin/python3.12
  do
    if [[ -x "$c" ]] && arch -x86_64 "$c" -c 'import platform; assert platform.machine()=="x86_64"' 2>/dev/null; then
      INTEL_PYTHON="$c"
      break
    fi
  done
fi

if [[ -z "${INTEL_PYTHON}" ]]; then
  echo "ERROR: No x86_64 Python found."
  echo "Install Miniconda x86_64 then:"
  echo "  arch -x86_64 ~/miniconda3-x86_64/bin/conda create -y -n guard312 python=3.12 pip"
  echo "  INTEL_PYTHON=\$HOME/miniconda3-x86_64/envs/guard312/bin/python ./build_macos_intel.sh"
  exit 1
fi

PY_VER="$(arch -x86_64 "$INTEL_PYTHON" -c "import sys; print('%d.%d' % sys.version_info[:2])")"
PY_ARCH="$(arch -x86_64 "$INTEL_PYTHON" -c 'import platform; print(platform.machine())')"
if [[ "$PY_ARCH" != "x86_64" ]]; then
  echo "ERROR: $INTEL_PYTHON reports arch=$PY_ARCH (need x86_64 under Rosetta)"
  exit 1
fi
PY_MAJOR="${PY_VER%%.*}"
PY_MINOR="${PY_VER#*.}"
if [[ "$PY_MAJOR" -lt 3 || ( "$PY_MAJOR" -eq 3 && "$PY_MINOR" -lt 11 ) ]]; then
  echo "ERROR: need Python 3.11+ x86_64, got $PY_VER"
  exit 1
fi

echo "============================================================"
echo " YP Raksha Intel (x86_64) macOS build"
echo " Python: $INTEL_PYTHON ($PY_VER / $PY_ARCH)"
echo " Out:    build/mac-mirrors/mac-intel/  (not duplicated under release/)"
echo "============================================================"

# Separate venv so arm64 .venv-guard stays untouched
VENV="$ROOT/.venv-guard-x86"
need_venv=0
if [[ ! -x "$VENV/bin/python" ]]; then
  need_venv=1
elif ! arch -x86_64 "$VENV/bin/python" -c 'import platform; assert platform.machine()=="x86_64"' 2>/dev/null; then
  need_venv=1
elif ! arch -x86_64 "$VENV/bin/python" -c 'import pip' 2>/dev/null; then
  need_venv=1
fi
if [[ "$need_venv" -eq 1 ]]; then
  echo "Creating x86_64 venv at $VENV"
  rm -rf "$VENV"
  arch -x86_64 "$INTEL_PYTHON" -m venv --upgrade-deps "$VENV"
fi

PYTHON="$VENV/bin/python"
if ! arch -x86_64 "$PYTHON" -c 'import platform; assert platform.machine()=="x86_64"'; then
  echo "ERROR: venv python is not x86_64"
  exit 1
fi
# Conda-based venvs sometimes omit pip — bootstrap if needed
if ! arch -x86_64 "$PYTHON" -c 'import pip' 2>/dev/null; then
  echo "Bootstrapping pip into venv..."
  arch -x86_64 "$PYTHON" -m ensurepip --upgrade
fi

echo "Upgrading pip + installing requirements-guard.txt (x86_64 wheels)..."
arch -x86_64 "$PYTHON" -m pip install --upgrade pip setuptools wheel
# Recent pymupdf 2.x / cryptography 49+ dropped macOS x86_64 (and often universal2)
# wheels; pip then tries multi-hour sdist compiles under Rosetta. Pin to last
# known good Intel-Mac binary releases.
arch -x86_64 "$PYTHON" -m pip install --prefer-binary -r requirements-guard.txt \
  'pymupdf>=1.28.2,<2' \
  'cryptography>=48.0.1,<49'

# Sync config (same as arm64 build)
arch -x86_64 "$PYTHON" scripts/sync_config_from_env.py || true

# Point build_agent / PyInstaller output at mac-mirrors (keep release/ free of Intel duplicates)
export GATEWAY_RELEASE_MAC_DIR="$ROOT/build/mac-mirrors/mac-intel"
mkdir -p "$GATEWAY_RELEASE_MAC_DIR"

# Temporarily patch RELEASE_MAC via env-aware build_agent if supported;
# fallback: run build then move dist app into mac-intel.
echo ""
echo "1) PyInstaller → YP_Raksha.app (x86_64)"
arch -x86_64 "$PYTHON" installer/build_agent.py

APP_REL=""
if [[ -d "$GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app" ]]; then
  APP_REL="$GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app"
elif [[ -d "release/mac/YP_Raksha.app" ]]; then
  # build_agent still wrote to release/mac — relocate without destroying a backup
  echo "Relocating release/mac → build/mac-mirrors/mac-intel (preserving prior arm64 if present)..."
  mkdir -p "$GATEWAY_RELEASE_MAC_DIR"
  if [[ -d "$GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app" ]]; then
    rm -rf "$GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app"
  fi
  # If arm64 app was overwritten, we still move whatever was built (x86 this run)
  mv "release/mac/YP_Raksha.app" "$GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app"
  APP_REL="$GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app"
elif [[ -d "dist/YP_Raksha.app" ]]; then
  rm -rf "$GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app"
  cp -R "dist/YP_Raksha.app" "$GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app"
  APP_REL="$GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app"
else
  echo "ERROR: YP_Raksha.app missing after Intel build"
  exit 1
fi

BIN="$APP_REL/Contents/MacOS/YP_Raksha"
if [[ ! -f "$BIN" ]]; then
  echo "ERROR: missing $BIN"
  exit 1
fi
chmod +x "$BIN"
ARCH_OUT="$(file "$BIN")"
echo "Binary: $ARCH_OUT"
if ! echo "$ARCH_OUT" | grep -q 'x86_64'; then
  echo "ERROR: expected x86_64 Mach-O, got: $ARCH_OUT"
  exit 1
fi

# Copy installer docs/commands into mac-intel (reuse arm64 staged docs)
for f in \
  Install_YP_Raksha.command Turn_On_YP_Raksha.command Turn_Off_YP_Raksha.command \
  Uninstall_YP_Raksha.command Update_YP_Raksha_macOS.command Trust_Certificate.command \
  INSTALL_MACOS.txt EMPLOYEE_README_MAC.txt UNINSTALL_MACOS.txt Safari_Extension_README.txt \
  BUILD_MAC_ON_MAC.txt VERSION.txt gateway_guard_config.json \
  gateway_guard_code.enc gateway_proxy_parts.enc
do
  if [[ -f "release/mac/$f" ]]; then
    cp -f "release/mac/$f" "$GATEWAY_RELEASE_MAC_DIR/$f"
  elif [[ -f "installer/$f" ]]; then
    cp -f "installer/$f" "$GATEWAY_RELEASE_MAC_DIR/$f"
  fi
done
mkdir -p "$GATEWAY_RELEASE_MAC_DIR/gateway_proxy_parts"
if [[ -f "release/mac/gateway_proxy_parts/gateway_proxy_parts.enc" ]]; then
  cp -f "release/mac/gateway_proxy_parts/gateway_proxy_parts.enc" \
    "$GATEWAY_RELEASE_MAC_DIR/gateway_proxy_parts/gateway_proxy_parts.enc"
elif [[ -f "proxy/gateway_proxy_parts/gateway_proxy_parts.enc" ]]; then
  cp -f "proxy/gateway_proxy_parts/gateway_proxy_parts.enc" \
    "$GATEWAY_RELEASE_MAC_DIR/gateway_proxy_parts/gateway_proxy_parts.enc"
fi
# Prefer enc from this Intel app Resources
if [[ -f "$APP_REL/Contents/Resources/gateway_proxy_parts.enc" ]]; then
  cp -f "$APP_REL/Contents/Resources/gateway_proxy_parts.enc" "$GATEWAY_RELEASE_MAC_DIR/gateway_proxy_parts.enc"
  cp -f "$APP_REL/Contents/Resources/gateway_proxy_parts.enc" \
    "$GATEWAY_RELEASE_MAC_DIR/gateway_proxy_parts/gateway_proxy_parts.enc"
fi
if [[ -f "$APP_REL/Contents/Resources/gateway_guard_code.enc" ]]; then
  cp -f "$APP_REL/Contents/Resources/gateway_guard_code.enc" "$GATEWAY_RELEASE_MAC_DIR/gateway_guard_code.enc"
fi

# Re-sign Intel app
# shellcheck source=installer/codesign_identity.sh
source "$ROOT/installer/codesign_identity.sh"
raksha_sign_app "$APP_REL" || true

# Zip employee package
cd "$GATEWAY_RELEASE_MAC_DIR"
rm -f YP_Raksha_macOS_intel.zip
zip -qr YP_Raksha_macOS_intel.zip \
  YP_Raksha.app \
  Install_YP_Raksha.command Turn_On_YP_Raksha.command Turn_Off_YP_Raksha.command \
  Uninstall_YP_Raksha.command Update_YP_Raksha_macOS.command Trust_Certificate.command \
  INSTALL_MACOS.txt EMPLOYEE_README_MAC.txt UNINSTALL_MACOS.txt Safari_Extension_README.txt \
  VERSION.txt gateway_guard_config.json \
  gateway_guard_code.enc gateway_proxy_parts.enc gateway_proxy_parts \
  2>/dev/null || zip -qr YP_Raksha_macOS_intel.zip YP_Raksha.app

ls -lh YP_Raksha_macOS_intel.zip YP_Raksha.app/Contents/MacOS/YP_Raksha
file YP_Raksha.app/Contents/MacOS/YP_Raksha

echo ""
echo "============================================================"
echo " SUCCESS: Intel Mac package"
echo "   $GATEWAY_RELEASE_MAC_DIR/YP_Raksha.app   (x86_64)"
echo "   $GATEWAY_RELEASE_MAC_DIR/YP_Raksha_macOS_intel.zip"
echo "============================================================"
