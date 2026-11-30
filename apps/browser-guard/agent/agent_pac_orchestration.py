"""PAC apply/restore orchestration and background sync loop."""

from __future__ import annotations

import os
import threading
import time

import agent_config
import agent_policy_sync
import agent_state
from agent_config import PROXY_ADDR
from agent_pac_content import build_pac_from_targets, fetch_proxy_pac, local_pac_path, write_local_pac
from agent_pac_server import pac_http_url
from guard_platform import clear_autostart


def apply_pac_with_bust(silent: bool = False, force_new: bool = False) -> bool:
    """Enable PAC. Change AutoConfigURL only when PAC content changes or force_new=True.

    Frequent ?v= rotation (old 30s time-slice) forced browsers to rebind proxy and
    dropped live ChatGPT/Claude tunnels — felt like random connection cuts.
    """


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
    """Keep browsers AND desktop apps online while the local proxy restarts.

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
        _fail_open_clear_hard_proxy_paths()
        return
    try:
        from agent_pac_content import _targets_fail_closed, build_pac_from_targets

        if _targets_fail_closed():
            # macOS: Target AI hosts stay PROXY-only even while the engine restarts —
            # a DIRECT window here is exactly when desktop Claude/ChatGPT escaped DLP
            # and kept direct HTTP/2 connections. Every other site still fails open.
            strict = build_pac_from_targets(proxy_addr)
            if strict:
                write_local_pac(strict)
                _fail_open_clear_hard_proxy_paths()
                apply_pac_with_bust(silent=True, force_new=True)
                print(f"[Gateway Guard] PAC fail-open for non-target sites only ({note}); Target AI hosts stay via Guard.")
                return
    except Exception as exc:
        print(f"[Gateway Guard WARNING] strict target PAC during restart: {exc}")
    write_local_pac(
        f"// Gateway Guard — {note} (fail-open via PROXY; DIRECT fallback)\n"
        "function FindProxyForURL(url, host) {\n"
        '    if (isPlainHostName(host) || host === "127.0.0.1" || host === "localhost") return "DIRECT";\n'
        f'    return "PROXY {proxy_addr}; DIRECT";\n'
        "}\n"
    )
    _fail_open_clear_hard_proxy_paths()
    apply_pac_with_bust(silent=True, force_new=True)
    print(f"[Gateway Guard] PAC fail-open DIRECT ({note})")


def pac_restore_strict_proxy() -> None:
    pac = fetch_proxy_pac()
    if pac:
        write_local_pac(pac)
    else:
        built = build_pac_from_targets(PROXY_ADDR)
        if built:
            write_local_pac(built)
    apply_pac_with_bust(silent=True, force_new=True)
    _restore_hard_proxy_paths_when_healthy()
    print("[Gateway Guard] PAC restored to strict PROXY (monitored hosts).")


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
        pac = fetch_proxy_pac()
        if pac and pac != last:
            write_local_pac(pac)
            # First load or real domain-list change only.
            apply_pac_with_bust(silent=False, force_new=(last != ""))
            last = pac
            n = pac.count('",') if "aiHosts" in pac else 0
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
