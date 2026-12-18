#!/usr/bin/env python3
"""
Gateway Enterprise Security Guard Agent (Desktop)
================================================
Employee laptop agent for company deployments (Windows + macOS).

- Talks only to the Gateway backend HTTPS API (no direct DB).
- Enables system PAC proxy for monitored Target Websites only.
- Registers heartbeat + agent identity in Browser AI.
- Logs to per-user Gateway/Guard data dir.
- Autostart: Windows Run key / macOS LaunchAgent.
- Uninstall: Gateway_Guard --uninstall "KEY"
"""

from __future__ import annotations

import atexit
import os
import signal
import sys
import threading
import time

import agent_config
import agent_policy_sync
from agent_certs import install_ca_certificate
from agent_config import (
    AGENT_TYPE,
    AGENT_VERSION,
    LISTEN_HOST,
    PROXY_ADDR,
    SERVER_MODE,
    GATEWAY_BACKEND_URL,
    proxy_listen_port,
)
from agent_health import free_proxy_port, health_loop, port_open
from agent_heartbeat import (
    apply_admin_uninstall,
    command_wait_loop,
    heartbeat_loop,
    heartbeat_wants_uninstall,
    send_heartbeat,
)
from agent_identity import collect_agent_info, get_or_create_agent_id
from agent_lifecycle import (
    lock_install_dir_against_deletion,
    maybe_first_run_prompt,
    run_uninstall,
    run_uninstall_prompt,
    show_message_async,
)
from agent_autoupdate import check_and_update_if_needed
from agent_logging import ensure_single_instance, get_resource_path, setup_file_logging
from agent_pac_content import (
    build_pac_from_targets,
    check_backend,
    fetch_proxy_pac,
    local_pac_path,
    write_local_pac,
)
from agent_pac_orchestration import (
    apply_pac_with_bust,
    clear_guard_runtime,
    pac_fail_open_direct,
    pac_restore_strict_proxy,
    sync_pac_loop,
)
from agent_pac_server import start_local_pac_http_server
from agent_proxy_bundle import active_addon, mark_bundle_bad, relaunch_guard, running_bundle_sha
from agent_proxy_engine import run_proxy_server
from agent_browser_policy import set_browser_quic
from guard_platform import (
    IS_MAC,
    IS_WIN,
    data_dir,
    log_hint_path,
    register_autostart,
    register_windows_uninstall_entry,
)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _update_in_progress(max_age_sec: float = 180.0) -> bool:
    """installer/pkg-scripts/postinstall drops this right before stopping the old Guard."""
    try:
        p = os.path.join(data_dir(), "update_in_progress.flag")
        return os.path.isfile(p) and (time.time() - os.path.getmtime(p)) < max_age_sec
    except Exception:
        return False


def main() -> None:
    # CLI: Gateway_Guard.exe --uninstall "KEY"  |  --uninstall-prompt
    if len(sys.argv) >= 2 and sys.argv[1] in ("--uninstall", "/uninstall", "--uninstall-prompt"):
        # Employee laptop: never flash a black terminal during key uninstall.
        try:
            from guard_platform import hide_console_window

            hide_console_window()
        except Exception:
            pass
        setup_file_logging()
        if sys.argv[1] == "--uninstall-prompt":
            code = run_uninstall_prompt()
        else:
            key = sys.argv[2] if len(sys.argv) >= 3 else ""
            if not key.strip():
                code = run_uninstall_prompt()
            else:
                code = run_uninstall(key.strip(), schedule_cleanup=True)
                # Key-on-CLI path: MessageBox only (no console). Keep brief; cleanup is silent.
                if code == 2:
                    show_message_async(
                        "Invalid Uninstall Key",
                        "The uninstall key entered is incorrect.\n\nGateway Guard remains installed and active.\nContact your IT administrator for today's daily key or company key.",
                        flags=0x10,
                    )
                elif code == 1:
                    show_message_async(
                        "Uninstall Failed",
                        "Unable to verify uninstall key with the server.\n\nCheck your network connection and try again.\nGateway Guard remains active.",
                        flags=0x10,
                    )
                elif code == 0:
                    show_message_async(
                        "Gateway Guard Uninstalled",
                        "Gateway Guard has been successfully uninstalled.\n\nBrowser protection has been disabled and files have been removed.\nPlease restart your browsers.",
                    )
        if code == 0:
            # Proxy already cleared in finalize — now clear Task Manager and exit hard.
            try:
                from agent_lifecycle import exit_after_authorized_uninstall

                exit_after_authorized_uninstall()
            except Exception:
                pass
        sys.exit(code)

    # MitM worker child — must NOT take single-instance lock (parent holds it).
    if len(sys.argv) >= 2 and sys.argv[1] == "--mitm-worker":
        setup_file_logging()
        from agent_proxy_engine import run_mitm_worker_main

        sys.exit(run_mitm_worker_main(sys.argv[1:]))

    # Install helpers (no UI / no single-instance): generate + optionally trust CA.
    # Used by Install_YP_Raksha.command / pkg postinstall so SSL trust is ready
    # before browsers hit HTTPS MITM (no post-install cert warnings).
    if len(sys.argv) >= 2 and sys.argv[1] in ("--ensure-ca", "--trust-ca"):
        try:
            from guard_platform import hide_console_window

            hide_console_window()
        except Exception:
            pass
        setup_file_logging()
        # Use module-level install_ca_certificate — do NOT re-import it here.
        # A nested "from agent_certs import install_ca_certificate" makes that name
        # local for ALL of main() and crashes normal Guard start (no heartbeat →
        # website Agents list empty) with UnboundLocalError.
        from agent_certs import ensure_mitm_certs, ca_trusted
        from pathlib import Path
        import shutil

        ensure_mitm_certs()
        pem = Path(os.path.expanduser("~/.mitmproxy/mitmproxy-ca-cert.pem"))
        try:
            dest_dir = Path(data_dir())
            dest_dir.mkdir(parents=True, exist_ok=True)
            if pem.is_file():
                shutil.copy2(pem, dest_dir / "mitmproxy-ca-cert.pem")
        except Exception:
            pass
        if sys.argv[1] == "--ensure-ca":
            sys.exit(0 if pem.is_file() else 1)
        # --trust-ca: install into OS trust store (may prompt admin once on Mac at install)
        if ca_trusted():
            print("[Gateway Guard] CA already trusted — nothing to do.")
            sys.exit(0)
        ok = install_ca_certificate(allow_ui_prompt=True)
        sys.exit(0 if ok else 1)

    log_path = setup_file_logging()
    # Seed offline uninstall cache from EXE-baked common/daily key hashes (no network).
    try:
        from agent_heartbeat import seed_baked_uninstall_keys

        seed_baked_uninstall_keys()
    except Exception:
        pass
    # Stale authorized_uninstall.flag (from a prior key uninstall / partial cleanup) must
    # NEVER survive a live Guard start — otherwise taskkill/folder remove would skip
    # Tampered and the admin site would stay clean after unauthorized removal.
    try:
        _auth_flag = os.path.join(data_dir(), "authorized_uninstall.flag")
        if os.path.isfile(_auth_flag):
            os.remove(_auth_flag)
            print("[Gateway Guard] Cleared stale authorized_uninstall.flag (live Guard = arm Tamper again).")
    except Exception:
        pass
    # Autoupdate left this flag so orphan failsafe wouldn't strip PAC; clear once live.
    try:
        _upd_flag = os.path.join(data_dir(), "update_in_progress.flag")
        if os.path.isfile(_upd_flag):
            os.remove(_upd_flag)
            print("[Gateway Guard] Cleared update_in_progress.flag (Guard running after update).")
    except Exception:
        pass
    if not ensure_single_instance():
        # macOS LaunchAgent copy (KeepAlive=true): exiting here just makes launchd
        # respawn us every ~25s forever (1400+ runs/day seen) while a Guard opened
        # from Finder / the installer keeps serving STALE code and never hands over.
        # Park quietly and take over the lock the moment that copy exits.
        if sys.platform == "darwin" and os.environ.get("XPC_SERVICE_NAME", "") in (
            "com.yespanchi.raksha",
            "com.gateway.guard",
        ):
            print(
                "[Gateway Guard] Another Guard holds the lock — LaunchAgent copy waiting to take over.",
                flush=True,
            )
            while not ensure_single_instance():  # each call already waits ~20s
                time.sleep(5.0)
        else:
            print("[Gateway Guard] Already running. Exit.")
            return
    # We are the Guard now — an update that stopped the old one is complete.
    # Do NOT delete the marker yet: the old Guard's failsafe watcher checks it right
    # after the old process exits; deleting it here raced that check and produced a
    # false "Tampered". The watcher only honours markers < 3 min old, so it expires.
    try:
        _upd = os.path.join(data_dir(), "update_in_progress.flag")
        if os.path.isfile(_upd):
            print("[Gateway Guard] Update complete — took over from previous Guard.", flush=True)
    except Exception:
        pass

    agent_id = get_or_create_agent_id()
    info = collect_agent_info(agent_id)
    os.environ["GATEWAY_AGENT_ID"] = agent_id
    os.environ["GATEWAY_AGENT_ID"] = agent_id
    os.environ["GATEWAY_AGENT_HOSTNAME"] = info["hostname"]
    os.environ["GATEWAY_AGENT_HOSTNAME"] = info["hostname"]
    lock_install_dir_against_deletion()

    print("==========================================================")
    print(f"   Gateway Enterprise Desktop Security Guard Agent v{AGENT_VERSION}")
    print("==========================================================")
    print(f"[Gateway Guard] Log file: {log_path}")
    print(f"[Gateway Guard] Data dir: {data_dir()}")
    print(f"[Gateway Guard] Agent ID: {agent_id}")
    print(f"[Gateway Guard] Hostname: {info['hostname']} / User: {info['username']}")
    print(f"[Gateway Guard] MAC: {info.get('mac_address') or '—'} / Transport: {info.get('transport_name') or '—'}")

    addon_script = get_resource_path("browser_ai_proxy.py")
    if not os.path.exists(addon_script):
        addon_script = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "proxy", "browser_ai_proxy.py"))
    addon = active_addon(addon_script)
    code_sha = running_bundle_sha()

    print(f"[Gateway Guard] Guard code: {'server bundle ' + code_sha[:8] if code_sha else 'built-in (installer)'}")
    print(f"[Gateway Guard] Proxy Addon: {addon}")
    print(f"[Gateway Guard] Backend URL: {GATEWAY_BACKEND_URL}")
    print(f"[Gateway Guard] Mode: {'network/server' if SERVER_MODE else 'endpoint'} (agent_type={AGENT_TYPE})")
    print(f"[Gateway Guard] Listen: {LISTEN_HOST} / advertise PAC proxy: {agent_config.PAC_ADVERTISE_ADDR or PROXY_ADDR}")
    print(f"[Gateway Guard] Local proxy: {PROXY_ADDR}")

    # 0. Wipe sticky ProxyServer / HTTP_PROXY leftovers from older builds BEFORE
    # anything else — otherwise Cursor/Claude stay ECONNREFUSED until Turn Off.
    if not SERVER_MODE:
        try:
            from guard_platform import purge_stale_proxy_leftovers

            purge_stale_proxy_leftovers()
        except Exception as purge_ex:
            print(f"[Gateway Guard WARNING] purge_stale_proxy_leftovers: {purge_ex}")

    # 1. Immediately ensure local PAC exists and start local PAC HTTP server (PAC_HTTP_PORT from .env)
    pac_file = local_pac_path()
    existing_pac = ""
    if os.path.isfile(pac_file):
        try:
            with open(pac_file, "r", encoding="utf-8") as f:
                existing_pac = f.read()
        except Exception:
            existing_pac = ""
    if not existing_pac:
        built = build_pac_from_targets(PROXY_ADDR)
        if built:
            write_local_pac(built)
        else:
            write_local_pac(
                "// Gateway — waiting for backend Target Websites\n"
                'function FindProxyForURL(url, host) { return "DIRECT"; }\n'
            )

    if not SERVER_MODE:
        start_local_pac_http_server()
        set_browser_quic(enable_quic=False)
        if IS_WIN:
            print("[Gateway Guard] Browser HTTP/3 (QUIC) disabled for Chromium browsers so Target Websites use the proxy.")
            print("[Gateway Guard] PAC policies: Chrome, Edge, Brave, Opera, Vivaldi + Firefox.")
        elif IS_MAC:
            print("[Gateway Guard] macOS system Auto Proxy URL set; Safari/Chrome/Firefox follow system proxy.")

    # 2. Asynchronous background bootstrap (Backend check, update, heartbeat, PAC refresh)
    # Instant startup: prevents any boot lag or network hangs when Windows/macOS starts up!
    def _async_bootstrap() -> None:
        try:
            check_backend()
            check_and_update_if_needed()
            hb = send_heartbeat(agent_id)
            if heartbeat_wants_uninstall(hb):
                apply_admin_uninstall(agent_id)  # exits on success; on refusal continue normal bootstrap
            new_pac = fetch_proxy_pac()
            if new_pac:
                write_local_pac(new_pac)
            # EXE-first: connect website, then discover / force-install / pair extension.
            try:
                from agent_config import PAC_HTTP_PORT
                from agent_extension import install_guard_extension

                install_guard_extension(f"http://127.0.0.1:{PAC_HTTP_PORT}")
            except Exception as ext_ex:
                print(f"[Gateway Guard WARNING] Extension bootstrap: {ext_ex}")
        except Exception as ex:
            print(f"[Gateway Guard WARNING] Background bootstrap: {ex}")

    threading.Thread(target=_async_bootstrap, daemon=True, name="GuardAsyncBootstrap").start()

    if SERVER_MODE:
        corp_pac = f"{GATEWAY_BACKEND_URL}/api/browser-ai/pac?proxy={agent_config.PAC_ADVERTISE_ADDR or PROXY_ADDR}"
        print("[Gateway Guard] SERVER MODE — shared network proxy (same Gateway dashboard as laptop Guard).")
        print(f"[Gateway Guard] Point office browsers / GPO PAC to: {corp_pac}")
        print("[Gateway Guard] Skipping local OS PAC + browser policy (endpoint-only).")
        # Server mode: silent CA ensure only — never interactive trust prompts here.
        if not install_ca_certificate(allow_ui_prompt=False):
            print(f"[Gateway Guard ERROR] CA trust failed — open {log_hint_path()}/ca_install_status.txt")
            print("[Gateway Guard ERROR] Distribute this CA to employee machines for HTTPS MITM.")
    else:
        # Daily Guard start: never re-prompt certificate trust (install / --trust-ca only).
        if not install_ca_certificate(allow_ui_prompt=False):
            print(f"[Gateway Guard ERROR] CA trust failed — open {log_hint_path()}/ca_install_status.txt")
            print("[Gateway Guard ERROR] Without CA trust, browsers will not accept MITM HTTPS.")
            print("[Gateway Guard ERROR] On Mac: run Trust_Certificate.command once (admin password), then reopen browsers.")

        try:
            if getattr(sys, "frozen", False):
                register_autostart(sys.executable)
                if IS_WIN:
                    register_windows_uninstall_entry(sys.executable)
        except Exception as e:
            print(f"[Gateway Guard WARNING] Autostart / Uninstall registration: {e}")

        maybe_first_run_prompt()

    stop_event = threading.Event()
    port = proxy_listen_port()

    # Fresh start after Turn On / reinstall — clear any prior Turn Off latch.
    try:
        agent_policy_sync.clear_agent_off()
    except Exception:
        pass

    # Hard-kill failsafe: if this process dies without atexit, a detached watcher
    # strips dead PAC so Claude/Chrome never show ERR_PROXY_CONNECTION_FAILED.
    # Windows + macOS (same role — EXE / .app).
    if not SERVER_MODE and (IS_WIN or IS_MAC):
        try:
            from agent_proxy_failsafe import start_orphan_proxy_failsafe

            start_orphan_proxy_failsafe(os.getpid(), agent_id=agent_id)
        except Exception as failsafe_ex:
            print(f"[Gateway Guard WARNING] PAC failsafe: {failsafe_ex}")

    def apply_pac_when_proxy_ready() -> None:
        """Wait for MitM + current CA trust — never push PAC while Chrome would show privacy errors."""
        from agent_certs import ca_trusted, install_ca_certificate as _install_ca

        for _ in range(100):  # ~20s
            if stop_event.is_set():
                return
            if port_open("127.0.0.1", port):
                if not ca_trusted():
                    print("[Gateway Guard] Proxy up but CA not trusted yet — silent install before PAC…")
                    _install_ca(allow_ui_prompt=False)
                    if not ca_trusted():
                        time.sleep(0.2)
                        continue
                print(
                    f"[Gateway Guard] Proxy listening on {LISTEN_HOST}:{port} "
                    f"(advertise {agent_config.PAC_ADVERTISE_ADDR or PROXY_ADDR})."
                )
                if not SERVER_MODE:
                    print(f"[Gateway Guard] Local proxy listening on {PROXY_ADDR} — applying PAC now.")
                    apply_pac_with_bust(silent=False, force_new=True)
                    # HTTP_PROXY only while MitM is up — never sticky across downtime.
                    try:
                        from guard_platform import set_desktop_http_proxy_env

                        set_desktop_http_proxy_env(True)
                    except Exception as proxy_env_ex:
                        print(f"[Gateway Guard WARNING] desktop HTTP_PROXY arm: {proxy_env_ex}")
                return
            time.sleep(0.2)
        print("[Gateway Guard WARNING] Proxy/CA not ready yet — PAC deferred; health loop will apply when ready.")

    def proxy_ready_watch() -> None:
        """After a supervise restart, restore strict PROXY once MitM is listening again."""
        if SERVER_MODE:
            return
        was_up = False
        while not stop_event.is_set():
            up = port_open("127.0.0.1", port)
            if up and not was_up:
                pac_restore_strict_proxy()
            elif not up and was_up:
                # MitM died while search engines are PROXY-only: fail open within ~1s so a
                # crash never leaves Google/Bing unreachable until the slower health loop runs.
                try:
                    from agent_pac_content import search_mitm_healthy

                    if search_mitm_healthy():
                        pac_fail_open_direct("local proxy stopped")
                except Exception as _fo_ex:
                    print(f"[Gateway Guard WARNING] fast fail-open skipped: {_fo_ex}")
            was_up = up
            stop_event.wait(1)

    threading.Thread(target=apply_pac_when_proxy_ready, daemon=True).start()
    if not SERVER_MODE:
        threading.Thread(target=proxy_ready_watch, daemon=True).start()
        threading.Thread(target=sync_pac_loop, args=(stop_event,), daemon=True).start()
        threading.Thread(target=agent_policy_sync.refresh_loop, args=(stop_event,), daemon=True).start()
        from agent_desktop_apps import start_desktop_ai_guard

        start_desktop_ai_guard(stop_event)
    # Cap backend eval hold so chat Sends stay snappy (regex when Ollama off; Ollama authority when on).
    os.environ.setdefault("GATEWAY_EVAL_TIMEOUT", "6")
    threading.Thread(target=heartbeat_loop, args=(agent_id, stop_event), daemon=True).start()
    threading.Thread(target=command_wait_loop, args=(agent_id, stop_event), daemon=True).start()
    threading.Thread(target=health_loop, args=(stop_event, port), daemon=True).start()

    _cleaned = {"done": False}

    def cleanup_and_exit(signum=None, frame=None):
        # Always strip PAC/proxy policies on exit so Claude/Chrome never keep
        # ERR_PROXY_CONNECTION_FAILED against a dead 127.0.0.1 PAC port.
        if _cleaned["done"]:
            return
        _cleaned["done"] = True
        print("\n[Gateway Guard] Shutting down agent...")
        stop_event.set()
        try:
            from agent_pac_orchestration import flush_pending_search_logs_from_disk

            flush_pending_search_logs_from_disk()
        except Exception:
            pass
        if not SERVER_MODE and _update_in_progress():
            # Package update: the new Guard starts in seconds. Keep the strict AI-host
            # PAC so Claude/ChatGPT cannot open direct connections in the gap (they keep
            # those connections, bypassing Guard until the app is restarted).
            print("[Gateway Guard] Update in progress — keeping PAC; new Guard takes over.", flush=True)
        elif not SERVER_MODE:
            try:
                # Strip PAC (fail-open) but KEEP autostart: a stop / update / restart is
                # not an uninstall. Uninstall paths call clear_guard_runtime(True) themselves.
                # (Was clear_startup=True → every .pkg update deleted the LaunchAgent and
                # the Guard never came back.)
                clear_guard_runtime(clear_startup=False)
            except Exception as exc:
                print(f"[Gateway Guard WARNING] Runtime clear on exit: {exc}")
        if signum is not None:
            # SIGTERM = Guard was stopped from outside (kill, update hand-off, crash
            # tooling). Exit non-zero so launchd relaunches it: a LaunchAgent loaded
            # with KeepAlive {SuccessfulExit=false} (older installs) never restarted
            # an exit-0 Guard and the laptop stayed unprotected. Turn Off / Uninstall
            # run `launchctl bootout` first, so they still stop Guard for good.
            sys.exit(75 if signum == signal.SIGTERM else 0)

    atexit.register(cleanup_and_exit)
    signal.signal(signal.SIGINT, cleanup_and_exit)
    signal.signal(signal.SIGTERM, cleanup_and_exit)

    print("[Gateway Guard] Agent is active. Sleep/shutdown keep monitoring; only uninstall stops Guard.")
    print("[Gateway Guard] IMPORTANT: Fully quit Chrome/Edge/Safari (all windows) then reopen for PAC to stick.")
    # mitmdump/asyncio requires the main thread (macOS: set_wakeup_fd). Do NOT run proxy in a worker thread.
    def _guard_is_uninstalling() -> bool:
        # Uninstall (key / remote) stops the worker on purpose — never respawn it, or an
        # orphan MitM keeps intercepting with a CA that was just removed (TLS errors).
        try:
            import agent_policy_sync

            if agent_policy_sync.is_uninstalling():
                return True
        except Exception:
            pass
        try:
            from agent_lifecycle import _authorized_uninstall_in_progress

            return bool(_authorized_uninstall_in_progress())
        except Exception:
            return False

    bundle_quick_failures = 0
    try:
        while not stop_event.is_set():
            # Ensure previous bind released before restart (avoids Errno 48 on macOS).
            free_proxy_port(port)
            for _ in range(60):
                if stop_event.is_set():
                    break
                if not port_open("127.0.0.1", port):
                    break
                time.sleep(0.25)
            started = time.time()
            try:
                run_proxy_server(addon, port=port)
            except Exception as e:
                print(f"[Gateway Guard WARNING] Proxy crashed: {e}")
            if stop_event.is_set():
                break
            if _guard_is_uninstalling():
                print("[Gateway Guard] Proxy stopped for uninstall — not restarting.", flush=True)
                stop_event.set()
                break
            if running_bundle_sha() and time.time() - started < 60:
                bundle_quick_failures += 1
                if bundle_quick_failures >= 2:
                    mark_bundle_bad(running_bundle_sha(), "MitM worker failed twice within 60s")
                    relaunch_guard("server code rejected — back to built-in code")
            else:
                bundle_quick_failures = 0
            if not SERVER_MODE:
                # Known restart window: fail-open FIRST so browsers do not get ERR_PROXY.
                pac_fail_open_direct("proxy engine restarting")
            print("[Gateway Guard] Proxy stopped — staying Active, restarting in 0.5s (sleep/wake safe).")
            free_proxy_port(port)
            # Fast rebind after sleep/crash so Admin UI does not flip Offline / Degraded.
            stop_event.wait(0.5)
            if _guard_is_uninstalling():
                print("[Gateway Guard] Uninstall in progress — proxy restart cancelled.", flush=True)
                stop_event.set()
                break
    finally:
        stop_event.set()
        if not SERVER_MODE and not _cleaned["done"] and not _update_in_progress():
            _cleaned["done"] = True
            clear_guard_runtime(clear_startup=False)


if __name__ == "__main__":
    main()
