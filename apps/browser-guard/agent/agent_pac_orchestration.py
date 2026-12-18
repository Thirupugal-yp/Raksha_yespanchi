"""PAC apply/restore orchestration and background sync loop."""

from __future__ import annotations

import os
import threading
import time

import agent_config
import agent_policy_sync
import agent_state
from agent_config import PROXY_ADDR
from agent_pac_content import (
    build_pac_from_targets,
    fetch_proxy_pac,
    local_pac_path,
    set_search_mitm_healthy,
    write_local_pac,
)
from agent_pac_server import pac_http_url
from guard_platform import clear_autostart, data_dir

# While True, MitM is down / Guard unhealthy — sync_pac_loop must NOT overwrite the
# fail-open PAC with a fail-closed Target PAC (that broke chatgpt/claude for users).
_AVAILABILITY_FAIL_OPEN = False
_AVAILABILITY_LOCK = threading.Lock()


def set_availability_fail_open(active: bool) -> None:
    global _AVAILABILITY_FAIL_OPEN
    with _AVAILABILITY_LOCK:
        _AVAILABILITY_FAIL_OPEN = bool(active)


def availability_fail_open_active() -> bool:
    with _AVAILABILITY_LOCK:
        return bool(_AVAILABILITY_FAIL_OPEN)


def monitoring_suppressed() -> bool:
    """True when Guard must stay DIRECT (admin pause or license-expired standby).

    Blocks PAC re-arm so MitM-up + sync_pac_loop cannot bring PROXY back after
    pause_guard cleared it (that caused 502 / destination-unknown on sites/apps).
    """
    try:
        from agent_heartbeat import is_guard_paused

        if is_guard_paused():
            return True
    except Exception:
        pass
    try:
        if os.path.isfile(os.path.join(data_dir(), "license_expired.flag")):
            return True
    except Exception:
        pass
    return False


def _mitm_proxy_listening() -> bool:
    """True when local Guard MitM port accepts connections."""
    try:
        from agent_config import proxy_listen_port
        import socket

        port = int(proxy_listen_port())
        if not (1 <= port <= 65535):
            return False
        with socket.create_connection(("127.0.0.1", port), timeout=0.35):
            return True
    except Exception:
        return False


def flush_pending_search_logs_from_disk() -> int:
    """POST any disk-queued Search Logs (agent-safe; no mitmproxy / responses_addon import).

    MitM owns in-memory coalesce; the agent only drains pending_search_logs.json left
    after a prior POST failure so PAC restore / shutdown never warn about missing modules.
    """
    import json
    import ssl
    import time as _t
    import urllib.request

    path = os.path.join(data_dir(), "pending_search_logs.json")
    if not os.path.isfile(path):
        return 0
    backend = (
        (getattr(agent_config, "GATEWAY_BACKEND_URL", None) or os.environ.get("SERVER_DOMAIN") or "")
        .strip()
        .rstrip("/")
    )
    if not backend:
        return 0
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        rows = list(data.get("posts") or []) if isinstance(data, dict) else []
    except Exception:
        return 0
    if not rows:
        return 0

    def _headers() -> dict:
        try:
            from agent_http import _guard_headers

            return _guard_headers({"Content-Type": "application/json"})
        except Exception:
            h = {"Content-Type": "application/json"}
            try:
                from agent_identity import get_or_create_agent_id

                aid = (get_or_create_agent_id() or "").strip()
                if aid:
                    h["X-Gateway-Agent-Id"] = aid
            except Exception:
                pass
            return h

    kept: list = []
    n = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        payload = row.get("payload")
        if not isinstance(payload, dict):
            continue
        ok = False
        for attempt in range(3):
            try:
                ssl_ctx = ssl.create_default_context()
                ssl_ctx.check_hostname = False
                ssl_ctx.verify_mode = ssl.CERT_NONE
                req = urllib.request.Request(
                    f"{backend}/api/browser-ai/search-logs",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=_headers(),
                    method="POST",
                )
                with urllib.request.urlopen(req, context=ssl_ctx, timeout=8) as resp:
                    if getattr(resp, "status", 200) >= 400:
                        raise RuntimeError(f"search-log HTTP {resp.status}")
                ok = True
                n += 1
                break
            except Exception:
                _t.sleep(0.25 * (attempt + 1))
        if not ok:
            kept.append(row)
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"posts": kept}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass
    return n


def apply_pac_with_bust(silent: bool = False, force_new: bool = False) -> bool:
    """Enable PAC. Change AutoConfigURL only when PAC content changes or force_new=True.

    Frequent ?v= rotation (old 30s time-slice) forced browsers to rebind proxy and
    dropped live ChatGPT/Claude tunnels — felt like random connection cuts.
    """
    if monitoring_suppressed():
        return False

    from agent_browser_policy import set_system_proxy_pac_and_browsers

    try:
        content = ""
        path = local_pac_path()
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        content_hash = abs(hash(content or PROXY_ADDR)) % 1000000007
        if force_new:
            bust = (content_hash + int(time.time() * 1000)) % 1000000007
        else:
            bust = content_hash
        pac_url = f"{pac_http_url()}?v={bust}"
        if not force_new and agent_state._LAST_PAC_BUST == pac_url:
            return ensure_pac_still_on(silent=silent)
        agent_state._LAST_PAC_BUST = pac_url
        return set_system_proxy_pac_and_browsers(enable=True, pac_url=pac_url, silent=silent)
    except Exception as e:
        print(f"[Gateway Guard WARNING] PAC apply failed: {e}")
        return set_system_proxy_pac_and_browsers(enable=True, pac_url=pac_http_url(), silent=silent)


def ensure_pac_still_on(silent: bool = True) -> bool:
    """Keep PAC enabled with the last URL — no cache-bust churn."""
    try:
        if agent_policy_sync.is_uninstalling():
            return False
    except Exception:
        pass
    if monitoring_suppressed():
        return False
    from agent_browser_policy import set_system_proxy_pac_and_browsers

    url = agent_state._LAST_PAC_BUST or pac_http_url()
    try:
        return set_system_proxy_pac_and_browsers(enable=True, pac_url=url, silent=silent)
    except Exception as e:
        print(f"[Gateway Guard WARNING] PAC re-assert failed: {e}")
        return False


def _fail_open_clear_hard_proxy_paths() -> None:
    """Strip sticky hard-proxy pointers that have no DIRECT fallback.

    PAC "PROXY; DIRECT" keeps browsers online, but HTTP_PROXY env + desktop
    firewall 443 blocks + leftover ProxyServer still break Cursor/Claude/apps.
    """
    try:
        from guard_platform import set_desktop_http_proxy_env

        set_desktop_http_proxy_env(False)
    except Exception as e:
        print(f"[Gateway Guard WARNING] clear desktop HTTP_PROXY on fail-open: {e}")
    try:
        from agent_desktop_apps import clear_desktop_proxy_path

        clear_desktop_proxy_path()
    except Exception as e:
        print(f"[Gateway Guard WARNING] clear desktop firewall on fail-open: {e}")
    # Belt-and-braces: wipe leftover WinINET ProxyServer from older builds.
    # Do NOT call full strip_dead_proxy_policies (would clear AutoConfigURL/PAC).
    try:
        from guard_platform import IS_WIN
        import subprocess
        import sys

        if IS_WIN:
            flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            for cmd in (
                'reg add "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyServer /f',
            ):
                subprocess.run(
                    cmd,
                    shell=True,
                    check=False,
                    capture_output=True,
                    timeout=2,
                    stdin=subprocess.DEVNULL,
                    creationflags=flags if sys.platform == "win32" else 0,
                )
    except Exception:
        pass


def _restore_hard_proxy_paths_when_healthy() -> None:
    """Re-arm desktop HTTP_PROXY after MitM is listening again."""
    try:
        from guard_platform import set_desktop_http_proxy_env

        set_desktop_http_proxy_env(True)
    except Exception as e:
        print(f"[Gateway Guard WARNING] restore desktop HTTP_PROXY: {e}")


def pac_fail_open_direct(reason: str = "") -> None:
    """Keep browsers AND desktop apps online while the local proxy / server is down.

    CRITICAL: while Guard's MitM port is dead, Target AI hosts MUST also get
    ``PROXY; DIRECT``. A strict PROXY-only route (no DIRECT) is what made
    ChatGPT / Claude / Copilot websites fail when the EXE had network or
    proxy trouble. Availability wins until the proxy is listening again;
    Desktop Apps Monitor (Enter/Send hooks) still gates desktop apps without MitM.

    Never serve a DIRECT-only PAC: Chrome caches it (policy ProxyPacUrl is not
    re-read when the ?v= bust changes) and then bypasses the proxy for hours —
    website Prompt Logs / Search Logs stop until the user restarts Chrome.
    "PROXY x; DIRECT" already fails open: while the port is down the browser
    falls back to DIRECT, and it retries the proxy by itself once it is back.

    Also clear HTTP(S)_PROXY + desktop 443 firewall + hard ProxyServer so
    Cursor/Node/Electron never ECONNREFUSED against a dead 127.0.0.1:PORT.
    """
    note = reason or "local proxy restarting"
    proxy_addr = (PROXY_ADDR or os.environ.get("GATEWAY_PROXY_ADDR") or "").strip()
    if not proxy_addr:
        print("[Gateway Guard ERROR] GATEWAY_PROXY_ADDR / PROXY_ADDR missing — cannot write fail-open PAC")
        set_availability_fail_open(True)
        _fail_open_clear_hard_proxy_paths()
        return
    # Always PROXY; DIRECT for EVERY host while Guard itself is unhealthy.
    # Do not rebuild a fail-closed Target PAC here — that breaks sites when the
    # EXE/proxy/server path is down (user-facing outage on chatgpt.com / claude.ai / …).
    set_availability_fail_open(True)
    set_search_mitm_healthy(False)
    try:
        flush_pending_search_logs_from_disk()
    except Exception:
        pass
    write_local_pac(
        f"// Gateway Guard — {note} (fail-open via PROXY; DIRECT fallback for ALL hosts)\n"
        "function FindProxyForURL(url, host) {\n"
        '    if (isPlainHostName(host) || host === "127.0.0.1" || host === "localhost") return "DIRECT";\n'
        f'    return "PROXY {proxy_addr}; DIRECT";\n'
        "}\n"
    )
    _fail_open_clear_hard_proxy_paths()
    apply_pac_with_bust(silent=True, force_new=True)
    print(f"[Gateway Guard] PAC fail-open DIRECT for all hosts ({note})")


def pac_restore_strict_proxy() -> None:
    # Explicit restore after resume / MitM healthy — allow even if flag race; caller
    # must clear pause/license standby first (resume_guard / _clear_license_expired_standby).
    if monitoring_suppressed():
        print("[Gateway Guard] PAC restore skipped — Guard paused or license standby (stay DIRECT).")
        return
    # MitM is listening again — search hosts PROXY-only so browsers cannot sticky-bypass.
    set_availability_fail_open(False)
    set_search_mitm_healthy(True)
    pac = fetch_proxy_pac()
    if pac:
        write_local_pac(pac)
    else:
        built = build_pac_from_targets(PROXY_ADDR)
        if built:
            write_local_pac(built)
    # force_new busts AutoConfigURL so sticky DIRECT sockets from the downtime re-resolve.
    apply_pac_with_bust(silent=True, force_new=True)
    _restore_hard_proxy_paths_when_healthy()
    # Re-post any Search Logs that failed while MitM/backend was down (disk queue only —
    # agent EXE cannot import mitmproxy's responses_addon).
    try:
        n = flush_pending_search_logs_from_disk()
        if n:
            print(f"[Gateway Guard] Flushed {n} pending Search Log(s) after MitM restore.")
    except Exception as e:
        print(f"[Gateway Guard WARNING] pending Search Log flush skipped: {e}")
    print("[Gateway Guard] PAC restored to strict PROXY (monitored hosts + search PROXY-only).")


def refresh_pac_serp_soft_hosts_no_bust() -> None:
    """Rewrite local PAC with live SERP soft hosts without changing AutoConfigURL ?v=.

    Avoids dropping ChatGPT/Claude tunnels on every Google search. WinINET refresh
    + Cache-Control:no-store on the PAC HTTP server pick up the new hosts.
    """
    try:
        pac = fetch_proxy_pac()
        if not pac:
            return
        write_local_pac(pac)
        # Same bust URL — content changed on disk; nudge OS to re-read PAC.
        ensure_pac_still_on(silent=True)
        try:
            from agent_browser_policy import _notify_wininet

            _notify_wininet()
        except Exception:
            pass
    except Exception as e:
        print(f"[Gateway Guard WARNING] SERP soft-host PAC refresh failed: {e}")


def clear_guard_runtime(clear_startup: bool = True) -> None:
    from agent_browser_policy import set_browser_quic, set_system_proxy_pac_and_browsers
    from guard_platform import clean_desktop_ai_environment

    clean_desktop_ai_environment()
    set_system_proxy_pac_and_browsers(enable=False)
    set_browser_quic(enable_quic=True)
    # Fast WinINET wipe here; full browser/firewall strip is in uninstall bat / Turn Off.
    try:
        from agent_proxy_failsafe import strip_dead_proxy_policies_best_effort

        strip_dead_proxy_policies_best_effort(fast=True)
    except Exception as e:
        print(f"[Gateway Guard WARNING] strip_dead_proxy_policies: {e}")
    if clear_startup:
        clear_autostart()
    try:
        from agent_extension import remove_guard_extension_policy
        remove_guard_extension_policy()
    except Exception as e:
        print(f"[Gateway Guard WARNING] remove_guard_extension_policy: {e}")
    try:
        from agent_desktop_apps import stop_desktop_ai_guard
        stop_desktop_ai_guard()
    except Exception as e:
        print(f"[Gateway Guard WARNING] stop_desktop_ai_guard: {e}")


def sync_pac_loop(stop_event: threading.Event) -> None:
    """Pull Target Website PAC from backend. Only rebind browsers when content actually changes.

    Rebinding AutoConfigURL drops live HTTPS tunnels (ChatGPT/Claude) — never do it on a timer alone.
    """
    last = ""
    while not stop_event.is_set():
        try:
            if agent_policy_sync.is_uninstalling():
                break
        except Exception:
            pass
        # Never overwrite fail-open / dead-MitM PAC with a fail-closed Target list —
        # that is what made all Target sites + desktop die during network/proxy errors.
        # License standby / admin pause: stay DIRECT — do not re-arm PROXY.
        if (
            monitoring_suppressed()
            or availability_fail_open_active()
            or not _mitm_proxy_listening()
        ):
            agent_policy_sync.pac_nudge.wait(agent_config.PAC_SYNC_SECONDS)
            agent_policy_sync.pac_nudge.clear()
            continue
        pac = fetch_proxy_pac()
        if pac and pac != last:
            write_local_pac(pac)
            # First load or real domain-list change only.
            apply_pac_with_bust(silent=False, force_new=(last != ""))
            last = pac
            n = 0
            if "var aiMap" in pac or "aiMap =" in pac:
                n = sum(1 for line in pac.splitlines() if ': 1,' in line or ': 1}' in line)
            elif "aiHosts" in pac:
                n = pac.count('",')
            print(f"[Gateway Guard] PAC refreshed (~{n} domain entries).")
            # Domain-add must take effect now: re-apply desktop 443 blocks for the new Apps Monitor
            # hosts instead of waiting for the watcher's 60 s tick.
            try:
                from agent_desktop_apps import enforce_desktop_proxy_path

                enforce_desktop_proxy_path()
            except Exception as exc:
                print(f"[Gateway Guard WARNING] desktop 443 re-apply after PAC change failed: {exc}")
        # A server "policy" event wakes this early so Target Website edits apply in ~1s.
        agent_policy_sync.pac_nudge.wait(agent_config.PAC_SYNC_SECONDS)
        agent_policy_sync.pac_nudge.clear()
