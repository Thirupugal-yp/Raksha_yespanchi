#!/usr/bin/env bash
# Hot-deploy encrypted MitM bundle + restart Guard MitM worker.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/proxy/gateway_guard_code.enc"
PARTS="$ROOT/proxy/gateway_proxy_parts/gateway_proxy_parts.enc"
DST="${HOME}/Library/Application Support/Gateway/Guard"

if [[ ! -f "$SRC" || ! -f "$PARTS" ]]; then
  echo "Missing enc files. Run: .venv/bin/python installer/encrypt_proxy_bundle.py"
  exit 1
fi

mkdir -p "$DST"
chflags nouchg "$DST/gateway_guard_code.enc" 2>/dev/null || true
chflags nouchg "$DST/gateway_proxy_parts.enc" 2>/dev/null || true
cp -f "$SRC" "$DST/gateway_guard_code.enc"
cp -f "$PARTS" "$DST/gateway_proxy_parts.enc"

if ls -d "$DST/proxy_bundle"/*/ >/dev/null 2>&1; then
  for d in "$DST/proxy_bundle"/*/; do
    chflags nouchg "$d/gateway_guard_code.enc" 2>/dev/null || true
    chflags nouchg "$d/gateway_proxy_parts.enc" 2>/dev/null || true
    cp -f "$SRC" "$d/gateway_guard_code.enc" 2>/dev/null || true
    cp -f "$PARTS" "$d/gateway_proxy_parts.enc" 2>/dev/null || true
  done
fi

echo "Deployed:"
ls -la "$DST/gateway_proxy_parts.enc" "$DST/gateway_guard_code.enc"

MITM_PID="$(ps aux | grep 'YP_Raksha.*--mitm-worker' | grep -v grep | awk '{print $2}' | head -1 || true)"
echo "old mitm=${MITM_PID:-none}"
if [[ -n "${MITM_PID:-}" ]]; then
  kill "$MITM_PID" || true
fi

for i in $(seq 1 12); do
  sleep 1
  NEW="$(ps aux | grep 'YP_Raksha.*--mitm-worker' | grep -v grep | awk '{print $2}' | head -1 || true)"
  if [[ -n "${NEW:-}" && "${NEW}" != "${MITM_PID:-}" ]]; then
    echo "new mitm=$NEW"
    exit 0
  fi
  echo "wait $i"
done
echo "WARN: MitM did not respawn — toggle Guard or relaunch YP_Raksha"
exit 0
