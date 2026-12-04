#!/usr/bin/env bash
# Wrapper — see merge_universal_macos_app.py
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 "$ROOT/installer/merge_universal_macos_app.py" "$@"
