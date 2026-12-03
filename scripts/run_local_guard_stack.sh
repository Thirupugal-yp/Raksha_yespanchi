#!/usr/bin/env bash
# Local test stack: Gateway (:7000) + Guard agent from source (search-proxy changes live).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

set -a
# shellcheck disable=SC1091
source "$ROOT/.env"
set +a

USER_DATA="${HOME}/Library/Application Support/Gateway/Guard"
mkdir -p "$USER_DATA"
cp -f "$ROOT/apps/browser-guard/config/gateway_guard_config.json" "$USER_DATA/gateway_guard_config.json"
rm -f "$USER_DATA/gateway_guard_config.enc"
touch "$USER_DATA/update_in_progress.flag"

pkill -f "$ROOT/tmp/gateway-http" 2>/dev/null || true
pkill -f "agent/gateway_agent.py" 2>/dev/null || true
pkill -f "mitmdump" 2>/dev/null || true
sleep 1

if [[ ! -x "$ROOT/tmp/gateway-http" ]]; then
  echo "ERROR: missing $ROOT/tmp/gateway-http — build first"
  exit 1
fi
if [[ ! -x "$ROOT/apps/browser-guard/.venv-guard/bin/python" ]]; then
  echo "ERROR: missing Guard venv — create apps/browser-guard/.venv-guard first"
  exit 1
fi

nohup "$ROOT/tmp/gateway-http" -host 0.0.0.0 -port "${APP_PORT}" \
  > /tmp/raksha_gateway_local.log 2>&1 &
echo "gateway pid $!"

echo "Waiting for http://127.0.0.1:${APP_PORT}/health ..."
for _ in $(seq 1 60); do
  if curl -sf "http://127.0.0.1:${APP_PORT}/health" >/dev/null; then
    echo "gateway ready"
    break
  fi
  sleep 2
done
curl -sf "http://127.0.0.1:${APP_PORT}/health" | head -c 200 || {
  echo "gateway failed to start — see /tmp/raksha_gateway_local.log"
  exit 1
}
echo

cd "$ROOT/apps/browser-guard"
export PYTHONPATH="agent:proxy:proxy/gateway_proxy_parts"
nohup .venv-guard/bin/python -u agent/gateway_agent.py \
  > /tmp/raksha_guard_local.log 2>&1 &
echo "guard pid $!"
sleep 6
curl -sf -o /dev/null -w "pac:%{http_code}\n" "http://127.0.0.1:${PAC_HTTP_PORT}/proxy.pac" || true
nc -z 127.0.0.1 "${GATEWAY_PROXY_ADDR##*:}" && echo "mitm up" || echo "mitm down"
rm -f "$USER_DATA/update_in_progress.flag"
echo "OK — UI http://localhost:${APP_PORT}  PAC http://127.0.0.1:${PAC_HTTP_PORT}/proxy.pac"
echo "Fully quit browsers (Cmd+Q) then reopen to pick up PAC."
echo "Logs: /tmp/raksha_gateway_local.log  /tmp/raksha_guard_local.log"
