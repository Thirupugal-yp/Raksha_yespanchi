"""Health probes, health.json, and the background health loop."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import threading
import time

import agent_state
from agent_browser_policy import set_browser_quic
from agent_certs import ca_trusted, install_ca_certificate
from agent_config import (
    AGENT_VERSION,
    HEALTH_SECONDS,
    PROXY_ADDR,
    GATEWAY_BACKEND_URL,
    _FIRST_RUN_FLAG,
    _HEALTH_WHEN_PROXY_DOWN_SECONDS,
    proxy_listen_port,
)
from agent_http import _http_get_text
from agent_identity import append_agent_governance_query
from agent_logging import get_resource_path
from agent_pac_content import fetch_proxy_pac, local_pac_path, write_local_pac
from agent_pac_orchestration import apply_pac_with_bust, ensure_pac_still_on
from agent_pac_server import pac_http_url
from guard_platform import IS_MAC, data_dir


def health_path() -> str:
    return os.path.join(data_dir(), "health.json")


def first_run_path() -> str:
    return os.path.join(data_dir(), _FIRST_RUN_FLAG)


def port_open(host: str, port: int, timeout: float = 0.6) -> bool:
    """True if TCP connect works. On Windows, also try ::1 when host is 127.0.0.1
    (mitm can briefly bind IPv6-only; PAC still uses 127.0.0.1 after listen-host fix)."""
    candidates = [host]
    if host in ("127.0.0.1", "localhost"):
        candidates.append("::1")
    for h in candidates:
        try:
            with socket.create_connection((h, port), timeout=timeout):
                return True
        except Exception:
            continue
    return False


def free_proxy_port(port: int) -> None:
    """Best-effort free TCP listen port before mitm rebind (avoids macOS Errno 48)."""
    if not IS_MAC:
        return
    try:
        my_pid = os.getpid()

        def _listener_pids() -> list[int]:
            completed = subprocess.run(
                ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=5,
                check=False,
            )
            out: list[int] = []
            for raw in (completed.stdout or "").split():
                pid_s = raw.strip()
                if pid_s.isdigit():
                    pid = int(pid_s)
                    if pid != my_pid:
                        out.append(pid)
            return out

        pids = _listener_pids()
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
                print(f"[Gateway Guard] Freed stale listener pid={pid} on :{port} (SIGTERM)")
            except Exception:
                pass
        time.sleep(0.5)
        # MitM child can ignore SIGTERM while event-loop is wedged — escalate.
        for pid in _listener_pids():
            try:
                os.kill(pid, signal.SIGKILL)
                print(f"[Gateway Guard] Freed stale listener pid={pid} on :{port} (SIGKILL)")
            except Exception:
                pass
        time.sleep(0.3)
    except Exception as e:
        print(f"[Gateway Guard WARNING] free_proxy_port: {e}")


def _detect_pac_mode() -> str:
    """strict_proxy | fail_open_direct | bypass_chain | unknown — from local PAC file."""
    try:
        with open(local_pac_path(), "r", encoding="utf-8", errors="replace") as f:
            body = f.read()
    except Exception:
        return "unknown"
    if not body or "FindProxyForURL" not in body:
        return "unknown"
    upper = body.upper()
    # Health-loop all-DIRECT while local MitM proxy is down or backend disconnected
    if 'RETURN "DIRECT"' in upper.replace(" ", "") and "PROXY " not in upper:
        return "fail_open_direct"
    if "PROXY " in upper:
        return "strict_proxy"
    return "unknown"


def time_iso() -> str:
    import datetime

    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_health_check(proxy_port: int | None = None) -> dict:
    """Probe backend, PAC, local proxy, CA — write health.json for support."""
    if proxy_port is None:
        proxy_port = proxy_listen_port()

    checks: dict[str, bool] = {}
    details: list[str] = []

    targets = _http_get_text(
        append_agent_governance_query(f"{GATEWAY_BACKEND_URL}/api/browser-ai/targets"),
        "application/json",
        timeout=15,
    )
    checks["backend_targets"] = bool(targets and "targets" in targets)
    if not checks["backend_targets"]:
        targets = _http_get_text(f"{GATEWAY_BACKEND_URL}/api/browser-ai/targets", "application/json", timeout=15)
        checks["backend_targets"] = bool(targets and "targets" in targets)
    if not checks["backend_targets"]:
        details.append("backend targets unreachable")

    pac_ok = False
    try:
        pac_body = _http_get_text(pac_http_url(), "application/x-ns-proxy-autoconfig,*/*", timeout=3)
        pac_ok = bool(pac_body and "FindProxyForURL" in pac_body)
    except Exception:
        pac_ok = False
    checks["local_pac"] = pac_ok
    if not pac_ok:
        details.append("local PAC HTTP not serving")

    checks["proxy_port"] = port_open("127.0.0.1", proxy_port)
    if not checks["proxy_port"]:
        details.append(f"proxy :{proxy_port} not listening")

    checks["ca_trusted"] = ca_trusted()
    if not checks["ca_trusted"]:
        details.append("CA trust missing or not OK")

    code_dir = os.environ.get("GATEWAY_GUARD_CODE_DIR") or ""
    addon = os.path.join(code_dir, "browser_ai_proxy.py") if code_dir else ""
    enc_addon = os.path.join(code_dir, "gateway_guard_code.enc") if code_dir else ""
    if enc_addon and os.path.isfile(enc_addon):
        addon = enc_addon
    elif not addon or not os.path.isfile(addon):
        addon = get_resource_path("browser_ai_proxy.py")
    if not os.path.exists(addon):
        addon = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "proxy", "browser_ai_proxy.py"))
    if not os.path.exists(addon):
        addon = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "browser_ai_proxy.py"))
    checks["proxy_script"] = os.path.isfile(addon)
    if not checks["proxy_script"]:
        details.append("browser_ai_proxy.py missing")

    pac_mode = _detect_pac_mode()
    checks["pac_strict"] = pac_mode == "strict_proxy" or (
        pac_mode == "fail_open_direct" and not checks.get("proxy_port")
    )
    if pac_mode == "bypass_chain":
        details.append("PAC still has PROXY;DIRECT bypass chain — traffic may skip Guard")
    elif pac_mode == "fail_open_direct" and checks.get("proxy_port"):
        details.append("PAC is all-DIRECT while proxy is up — browsers bypass Guard (Prompt Logs stay 0)")
        checks["pac_strict"] = False

    critical = ("local_pac", "proxy_script")
    if (
        all(checks.get(k) for k in critical)
        and checks.get("backend_targets")
        and checks.get("ca_trusted")
        and checks.get("proxy_port")
        and pac_mode == "strict_proxy"
    ):
        status = "ok"
    elif checks.get("proxy_port") and checks.get("local_pac"):
        # Local proxy and PAC are operational (offline cached mode)
        status = "degraded"
    elif checks.get("backend_targets") and checks.get("proxy_script"):
        status = "degraded"
    else:
        status = "error"

    tamper_flag = os.path.join(data_dir(), "tamper.flag")
    if os.path.isfile(tamper_flag):
        status = "tampered"
        tamper_msg = "Unauthorized tamper attempt detected on device"
        try:
            with open(tamper_flag, "r", encoding="utf-8") as tf:
                txt = tf.read().strip()
                if txt:
                    tamper_msg = txt
        except Exception:
            pass
        details.insert(0, tamper_msg)
        checks["tamper_detected"] = True

    report = {
        "status": status,
        "agent_version": AGENT_VERSION,
        "backend_url": GATEWAY_BACKEND_URL,
        "proxy_addr": PROXY_ADDR,
        "pac_mode": pac_mode,
        "checks": checks,
        "details": details,
        "updated_at": time_iso(),
    }
    prev = None
    with agent_state._HEALTH_LOCK:
        prev = agent_state._LAST_HEALTH
        agent_state._LAST_HEALTH = report
    try:
        with open(health_path(), "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
    except Exception as e:
        print(f"[Gateway Guard WARNING] Could not write health.json: {e}")
    # Steady-state Health=ok every few seconds was log noise — print on change only
    # (or when not ok, so problems stay visible).
    prev_status = (prev or {}).get("status") if isinstance(prev, dict) else None
    prev_checks = (prev or {}).get("checks") if isinstance(prev, dict) else None
    if status != "ok" or status != prev_status or checks != prev_checks:
        print(f"[Gateway Guard] Health={status} checks={checks}")
    return report


def health_loop(stop_event: threading.Event, proxy_port: int) -> None:
    # First check after proxy has had time to bind
    stop_event.wait(4)
    proxy_was_down = False
    fail_streak = 0
    offline_pac_applied = False  # cached-Target PAC written once per outage (no reload loop)
    while not stop_event.is_set():
        try:
            # Uninstall in progress — never re-arm PAC / ProxyServer (Cursor ECONNREFUSED).
            try:
                import agent_policy_sync

                if agent_policy_sync.is_uninstalling():
                    break
            except Exception:
                pass
            report = run_health_check(proxy_port)
            checks = report.get("checks") if isinstance(report, dict) else {}
            proxy_up = bool(checks.get("proxy_port"))
            backend_up = bool(checks.get("backend_targets"))
            # If server connection is cut or local proxy is down, fail open to DIRECT immediately so websites work normally!
            if not proxy_up or not backend_up:
                fail_streak += 1
                # Proxy down → fail open at once (PROXY; DIRECT keeps sites working).
                # Backend-only blip (e.g. Guard startup race) → wait 3 checks before an
                # all-DIRECT PAC: Chrome caches DIRECT-only and stays off the proxy.
                if (not proxy_up) or fail_streak >= 3:
                    if not proxy_up:
                        # Proxy port down: apply fail-open ONCE per outage (not every tick —
                        # repeated ?v= rebinds themselves flap ChatGPT/Claude tunnels).
                        if not offline_pac_applied:
                            from agent_pac_orchestration import pac_fail_open_direct

                            pac_fail_open_direct("local proxy down")
                            offline_pac_applied = True
                    elif not offline_pac_applied:
                        # Backend cut but Guard's own proxy is up: keep checking Target AI
                        # sites with the CACHED Target list + rules (local regex runs in the
                        # proxy). Every other site stays DIRECT, so browsing never breaks.
                        # Only with no cache at all do we fall back to all-DIRECT.
                        from agent_pac_orchestration import _fail_open_clear_hard_proxy_paths
                        import agent_config as _cfg
                        from agent_pac_content import build_pac_from_targets

                        cached_pac = None
                        try:
                            advertise = (_cfg.PAC_ADVERTISE_ADDR or _cfg.PROXY_ADDR or "").strip()
                            cached_pac = build_pac_from_targets(advertise or _cfg.PROXY_ADDR)
                        except Exception as build_ex:
                            print(f"[Gateway Guard WARNING] offline PAC from cache failed: {build_ex}")
                        if cached_pac and "PROXY" in cached_pac:
                            write_local_pac(cached_pac)
                            print("[Gateway Guard] Server connection cut (3 checks) — Target AI sites stay on Guard "
                                  "with cached targets + rules; other sites DIRECT.")
                        else:
                            write_local_pac(
                                "// Gateway Guard — server connection cut and no cached Target list; fail open.\n"
                                'function FindProxyForURL(url, host) { return "DIRECT"; }\n'
                            )
                            print("[Gateway Guard] Server connection cut (3 checks), no cached targets — PAC fail-open DIRECT.")
                        # Desktop tools (Cursor/Node) must not keep a sticky hard proxy pointer.
                        _fail_open_clear_hard_proxy_paths()
                        apply_pac_with_bust(silent=True, force_new=True)
                        offline_pac_applied = True
                    proxy_was_down = True
            else:
                # A failed check or two never changed the PAC, so there is nothing to restore.
                if proxy_was_down:
                    # Network/proxy back: refresh policy + PAC even if server PAC body is empty.
                    try:
                        from agent_pac_orchestration import pac_restore_strict_proxy

                        pac_restore_strict_proxy()
                    except Exception:
                        try:
                            import agent_policy_sync

                            agent_policy_sync.refresh_now()
                        except Exception as sync_ex:
                            print(f"[Gateway Guard WARNING] post-outage policy refresh: {sync_ex}")
                        pac = fetch_proxy_pac()
                        if not pac:
                            try:
                                import agent_config as _cfg
                                from agent_pac_content import build_pac_from_targets

                                advertise = (_cfg.PAC_ADVERTISE_ADDR or _cfg.PROXY_ADDR or "").strip()
                                pac = build_pac_from_targets(advertise or _cfg.PROXY_ADDR)
                            except Exception as build_ex:
                                print(f"[Gateway Guard WARNING] recovery PAC rebuild failed: {build_ex}")
                        if pac:
                            write_local_pac(pac)
                        apply_pac_with_bust(silent=True, force_new=True)
                        try:
                            from agent_pac_orchestration import (
                                _restore_hard_proxy_paths_when_healthy,
                                set_availability_fail_open,
                            )

                            set_availability_fail_open(False)
                            _restore_hard_proxy_paths_when_healthy()
                        except Exception as restore_ex:
                            print(f"[Gateway Guard WARNING] restore desktop proxy after health: {restore_ex}")
                    print("[Gateway Guard] Proxy healthy again — PAC restored (forced browser refetch).")
                    proxy_was_down = False
                    offline_pac_applied = False
                else:
                    # Healthy steady-state: do NOT rotate ?v= (avoids mid-session disconnects).
                    ensure_pac_still_on(silent=True)
                fail_streak = 0
                # Keep CA trust healthy without DB — silent retry only (never re-prompt).
                if not ca_trusted():
                    print("[Gateway Guard] CA not trusted — silent certificate retry…")
                    install_ca_certificate(allow_ui_prompt=False)
            set_browser_quic(enable_quic=False)

        except Exception as e:
            print(f"[Gateway Guard WARNING] Health loop: {e}")
        # Probe faster while proxy is down so MitM recovery is not stuck for 45s.
        wait_s = _HEALTH_WHEN_PROXY_DOWN_SECONDS if fail_streak > 0 else HEALTH_SECONDS
        stop_event.wait(wait_s)
