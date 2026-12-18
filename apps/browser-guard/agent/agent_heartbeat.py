"""Backend heartbeat, fleet config merge, and admin uninstall handling."""

from __future__ import annotations

import json
import os
import random
import threading
import time

import agent_config
import agent_policy_sync
from agent_autoupdate import check_and_update_if_needed, nudge_update_check
from agent_browser_policy import set_browser_quic
from agent_config import HEARTBEAT_SECONDS, SERVER_MODE, GATEWAY_BACKEND_URL
from agent_http import _http_json
from agent_identity import collect_agent_info
from agent_lifecycle import launch_windows_uninstaller, schedule_install_removal
from agent_pac_orchestration import clear_guard_runtime, ensure_pac_still_on, pac_restore_strict_proxy
from agent_proxy_bundle import confirm_bundle_healthy, maybe_apply_bundle_async
from guard_platform import IS_MAC, data_dir  # IS_MAC: wake grace for Protection Degraded

_guard_paused = False
_license_expired_standby = False


def is_guard_paused() -> bool:
    global _guard_paused
    return _guard_paused


def pause_guard(agent_id: str) -> None:
    global _guard_paused
    if _guard_paused:
        return
    _guard_paused = True
    print("[Gateway Guard] PAUSE command: disabling proxy PAC & QUIC bypass (standby mode).")
    clear_guard_runtime(clear_startup=False)


def resume_guard(agent_id: str) -> None:
    global _guard_paused
    if not _guard_paused:
        return
    _guard_paused = False
    print("[Gateway Guard] RESUME command: re-enabling proxy PAC & monitoring.")
    pac_restore_strict_proxy()
    set_browser_quic(enable_quic=False)


def _license_inactive_message(data: dict | None, code: int) -> str:
    """Extract server license-expiry / inactive reason, or '' if not a license block.

    Prefer 401/402/403; also accept 500 when the body clearly says license-dead
    (older APIs returned LICENSE_EXPIRED as 500 and left PAC armed → proxy errors).
    """
    chunks: list[str] = []
    if isinstance(data, dict):
        for key in ("error", "message", "detail", "status_message", "reason"):
            val = data.get(key)
            if val:
                chunks.append(str(val))
        chunks.append(json.dumps(data, ensure_ascii=False)[:500])
    elif data is not None:
        chunks.append(str(data))
    blob = " ".join(chunks).upper()
    needles = (
        "LICENSE_EXPIRED",
        "LICENSE_INACTIVE",
        "LICENSE_CHECK_FAILED",
        "LICENSE EXPIRED",
        "LICENSE IS EXPIRED",
        "LICENSE INVALID",
        "EXPIRED OR INVALID",
        "ENTERPRISE LICENSE",
    )
    if not any(n in blob for n in needles):
        return ""
    if code not in (401, 402, 403, 500):
        return ""
    return " ".join(chunks)[:240]


def _enter_license_expired_standby(agent_id: str, reason: str) -> dict:
    """License validity ended → Guard OFF cleanly (PAC cleared, no crash / no site break)."""
    global _license_expired_standby
    first = not _license_expired_standby
    _license_expired_standby = True
    try:
        pause_guard(agent_id)
    except Exception as exc:
        print(f"[Gateway Guard] License standby pause note: {exc}", flush=True)
    if first:
        print(
            "[Gateway Guard] License validity ended — Guard OFF (standby). "
            "Browsing stays direct; no crash. Renew/activate license to turn Guard on again.",
            flush=True,
        )
        if reason:
            print(f"[Gateway Guard] License status: {reason[:180]}", flush=True)
        try:
            flag = os.path.join(data_dir(), "license_expired.flag")
            with open(flag, "w", encoding="utf-8") as f:
                f.write(reason or "LICENSE_EXPIRED")
        except Exception:
            pass
    return {"command": "pause", "license_expired": True, "status": "license_standby"}


def _clear_license_expired_standby(agent_id: str) -> None:
    """License valid again → leave standby and restore Guard if we paused for expiry."""
    global _license_expired_standby
    if not _license_expired_standby:
        return
    _license_expired_standby = False
    try:
        flag = os.path.join(data_dir(), "license_expired.flag")
        if os.path.isfile(flag):
            os.remove(flag)
    except Exception:
        pass
    try:
        resume_guard(agent_id)
    except Exception as exc:
        print(f"[Gateway Guard] License resume note: {exc}", flush=True)
    print("[Gateway Guard] License valid again — Guard ON.", flush=True)


def send_heartbeat(agent_id: str, status: str = "active", *, reconnect: bool = False) -> dict | None:
    info = collect_agent_info(agent_id, status=status)
    # Longer than the server's own limit (heartbeatDBTimeout, 8s): giving up earlier threw away
    # answers that were on their way, worst of all right after sleep, and showed the Guard Offline.
    code, data = _http_json(
        "POST",
        f"{GATEWAY_BACKEND_URL}/api/browser-ai/agents/heartbeat",
        info,
        timeout=10,
        max_attempts=2,
    )
    if code == 200:
        _clear_license_expired_standby(agent_id)
        print(f"[Gateway Guard] Heartbeat OK ({info.get('hostname')} / {info.get('ip_address')} / {info.get('mac_address')} / {status})")
        apply_fleet_config_from_heartbeat(data if isinstance(data, dict) else None)
        apply_release_hints_from_heartbeat(data if isinstance(data, dict) else None)
        cache_uninstall_key_hashes(data if isinstance(data, dict) else None)
        if isinstance(data, dict):
            agent_obj = data.get("agent")
            if isinstance(agent_obj, dict) and str(agent_obj.get("health_status", "")).lower() == "ok":
                tamper_flag = os.path.join(data_dir(), "tamper.flag")
                if os.path.isfile(tamper_flag):
                    try:
                        os.remove(tamper_flag)
                        print("[Gateway Guard] Local tamper flag cleared following admin reset.")
                    except Exception:
                        pass
        return data if isinstance(data, dict) else {}
    lic_reason = _license_inactive_message(data if isinstance(data, dict) else None, int(code or 0))
    if lic_reason:
        return _enter_license_expired_standby(agent_id, lic_reason)
    # License standby: do not spam warnings every tick while server keeps rejecting.
    if _license_expired_standby:
        return {"command": "pause", "license_expired": True, "status": "license_standby"}
    try:
        from agent_http import _log_http_warning

        _log_http_warning(
            "heartbeat_fail",
            f"[Gateway Guard WARNING] Heartbeat failed status={code} body={data}",
        )
    except Exception:
        print(f"[Gateway Guard WARNING] Heartbeat failed status={code} body={data}", flush=True)
    return None


def apply_fleet_config_from_heartbeat(data: dict | None) -> None:
    """Merge company fleet defaults from Postgres (via heartbeat) into this process."""
    if not isinstance(data, dict):
        return
    fleet = data.get("fleet_config")
    if not isinstance(fleet, dict):
        return
    try:
        sync = int(fleet.get("pac_sync_seconds") or 0)
        if sync >= 2:
            agent_config.PAC_SYNC_SECONDS = min(sync, 600)
            os.environ["GATEWAY_PAC_SYNC_SECONDS"] = str(agent_config.PAC_SYNC_SECONDS)
            os.environ["GATEWAY_PAC_SYNC_SECONDS"] = str(agent_config.PAC_SYNC_SECONDS)
    except Exception:
        pass
    adv = str(fleet.get("pac_advertise_addr") or "").strip()
    if adv and SERVER_MODE:
        agent_config.PAC_ADVERTISE_ADDR = adv
        os.environ["GATEWAY_PAC_ADVERTISE_ADDR"] = adv
        os.environ["GATEWAY_PAC_ADVERTISE_ADDR"] = adv
    # Persist a copy for support under data_dir
    try:
        path = os.path.join(data_dir(), "fleet_config_from_db.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(fleet, f, indent=2)
    except Exception:
        pass


def seed_baked_uninstall_keys() -> None:
    """On startup: seed offline cache from EXE-baked common/daily hashes (no network needed)."""
    try:
        from baked_uninstall_keys import baked_key_payload

        baked = baked_key_payload()
    except Exception:
        return
    if not baked:
        return
    cache_file = os.path.join(data_dir(), "cached_uninstall_keys.json")
    try:
        existing = {}
        if os.path.isfile(cache_file):
            try:
                with open(cache_file, "r", encoding="utf-8") as f:
                    existing = json.load(f)
            except Exception:
                existing = {}
        # Prefer live heartbeat values; only fill gaps from baked EXE hashes.
        for k, v in baked.items():
            if k == "baked_at":
                existing.setdefault("baked_at", v)
                continue
            if v and not str(existing.get(k) or "").strip():
                existing[k] = v
        existing.setdefault("synced_at", time.time())
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(existing, f, indent=2)
    except Exception:
        pass


def cache_uninstall_key_hashes(data: dict | None) -> None:
    """Cache today's rotating daily uninstall key hash and company key hash for offline emergency uninstall."""
    # Always keep EXE-baked hashes available even when heartbeat body is thin.
    seed_baked_uninstall_keys()
    if not isinstance(data, dict):
        return
    agent_info = data.get("agent")
    settings_info = data.get("settings")
    if not isinstance(agent_info, dict) and not isinstance(settings_info, dict):
        return
    agent_key_hash = agent_info.get("uninstall_key_hash") if isinstance(agent_info, dict) else ""
    company_key_hash = settings_info.get("uninstall_key_hash") if isinstance(settings_info, dict) else ""
    if not agent_key_hash and not company_key_hash:
        return
    cache_file = os.path.join(data_dir(), "cached_uninstall_keys.json")
    try:
        existing = {}
        if os.path.isfile(cache_file):
            try:
                with open(cache_file, "r", encoding="utf-8") as f:
                    existing = json.load(f)
            except Exception:
                pass
        if agent_key_hash:
            existing["agent_key_hash"] = agent_key_hash
            existing["daily_key_hash"] = agent_key_hash
        if company_key_hash:
            existing["company_key_hash"] = company_key_hash
            existing["common_key_hash"] = company_key_hash
        if isinstance(agent_info, dict) and agent_info.get("id"):
            existing["agent_id"] = agent_info["id"]
        if isinstance(agent_info, dict) and agent_info.get("uninstall_key_rotated_at"):
            existing["rotated_at"] = agent_info["uninstall_key_rotated_at"]
        existing["synced_at"] = time.time()
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(existing, f, indent=2)
    except Exception:
        pass


def apply_release_hints_from_heartbeat(data: dict | None) -> None:
    """Admin Rebuild: new installer → update check now; new Guard code → stage it and restart."""
    if not isinstance(data, dict) or heartbeat_wants_uninstall(data):
        return
    try:
        key = "latest_mac_guard_version" if IS_MAC else "latest_guard_version"
        nudge_update_check(str(data.get(key) or ""))
    except Exception as e:
        print(f"[Gateway Guard WARNING] Update hint ignored: {e}")
    try:
        maybe_apply_bundle_async(data.get("proxy_bundle"))
    except Exception as e:
        print(f"[Gateway Guard WARNING] Guard code hint ignored: {e}")


def heartbeat_wants_uninstall(data: dict | None) -> bool:
    if not isinstance(data, dict):
        return False
    if str(data.get("command") or "").strip().lower() == "uninstall":
        return True
    agent = data.get("agent") if isinstance(data.get("agent"), dict) else {}
    status = str(agent.get("status") or "").strip().lower()
    return bool(agent.get("uninstall_requested")) or status == "uninstall_pending"


def apply_admin_uninstall(agent_id: str) -> None:
    """Remote uninstall after admin verified company key on the API request.

    Stops Guard, clears PAC/autostart, then deletes the installed EXE / .app.
    Always re-checks uninstall-status first so a flaky offline/reconnect race can
    never wipe the install without a live admin authorization.
    """
    from agent_lifecycle import remote_uninstall_authorized

    try:
        if not remote_uninstall_authorized(agent_id):
            print(
                "[Gateway Guard] Ignoring uninstall command — server did not confirm "
                "admin authorization (offline / stale). Guard stays installed.",
                flush=True,
            )
            return
    except Exception as exc:
        print(
            f"[Gateway Guard WARNING] Uninstall authorization check failed ({exc}) — "
            "refusing to auto-uninstall while unsure. Guard stays installed.",
            flush=True,
        )
        return

    print("[Gateway Guard] Remote uninstall authorized — stopping Guard + removing install.")
    _http_json(
        "POST",
        f"{GATEWAY_BACKEND_URL}/api/browser-ai/agents/uninstall-ack",
        {"agent_id": agent_id},
    )
    # Same full wipe as key uninstall (CA/Keychain + durable AgentId + deferred app/exe delete).
    try:
        from agent_lifecycle import _finalize_authorized_uninstall, exit_after_authorized_uninstall

        _finalize_authorized_uninstall(schedule_cleanup=True)
        time.sleep(0.2)
        exit_after_authorized_uninstall()
    except Exception as exc:
        print(f"[Gateway Guard WARNING] remote uninstall finalize failed: {exc}", flush=True)
        try:
            schedule_install_removal()
        except Exception:
            pass
        os._exit(0)


_WAKE_GAP_S = 20.0


def _slept(waited_s: float, asked_s: float, wall_s: float, mono_s: float) -> bool:
    """True when the laptop slept during one heartbeat round.

    waited_s / asked_s: the pause between rounds, real vs requested. wall_s / mono_s: the whole
    round on both clocks (the monotonic clock stops during Mac sleep). A slow server makes a
    round long on BOTH clocks and is not sleep: treating it as sleep reset the system proxy every
    ~24 s, and browsers opened direct connections past the Guard meanwhile.
    """
    return waited_s - asked_s > _WAKE_GAP_S or wall_s - mono_s > _WAKE_GAP_S


def _reassert_pac_after_reconnect() -> None:
    """Server answers again. Touch the proxy only if it was really switched to fail-open."""
    from agent_pac_orchestration import _mitm_proxy_listening, availability_fail_open_active

    if availability_fail_open_active() and _mitm_proxy_listening():
        pac_restore_strict_proxy()
    else:
        ensure_pac_still_on(silent=True)


def heartbeat_loop(agent_id: str, stop_event: threading.Event) -> None:
    ticks = 0
    fail_streak = 0
    last_mono = time.monotonic()
    last_wall = time.time()
    waited_s = asked_s = 0.0
    while not stop_event.is_set():
        try:
            # Laptop sleep/wake / long stall → force reconnect heartbeat immediately
            # so website Agents do not sit Offline until the next 12s tick.
            now_mono = time.monotonic()
            now_wall = time.time()
            woke = _slept(waited_s, asked_s, now_wall - last_wall, now_mono - last_mono)
            if woke:
                fail_streak = max(fail_streak, 1)
                print(
                    "[Gateway Guard] Wake/gap detected — immediate heartbeat so Agent stays Online.",
                    flush=True,
                )
                # Suppress false "Protection Degraded" while MitM re-binds after sleep.
                try:
                    if IS_MAC:
                        from agent_desktop_apps import note_mac_wake_gap

                        note_mac_wake_gap()
                except Exception:
                    pass
                try:
                    agent_policy_sync.pac_nudge.set()
                except Exception:
                    pass
            last_mono = now_mono
            last_wall = now_wall

            current_status = "paused" if is_guard_paused() else "active"
            data = send_heartbeat(agent_id, status=current_status, reconnect=(fail_streak > 0 or woke))
            if data is None:
                fail_streak += 1
                if fail_streak == 1 or fail_streak % 5 == 0:
                    print(
                        f"[Gateway Guard WARNING] Gateway unreachable (streak={fail_streak}). "
                        "Guard stays ON locally; auto-reconnects to SERVER_DOMAIN as soon as network returns.",
                        flush=True,
                    )
            else:
                # Signal restored after outage → pull Target/rules/settings + re-assert PAC now.
                if fail_streak > 0:
                    print(
                        f"[Gateway Guard] Website/server connected again after {fail_streak} miss(es) — fast policy sync.",
                        flush=True,
                    )
                    try:
                        agent_policy_sync.refresh_now()
                    except Exception as exc:
                        print(f"[Gateway Guard WARNING] Post-reconnect policy refresh failed: {exc}", flush=True)
                    agent_policy_sync.pac_nudge.set()
                    if not is_guard_paused():
                        try:
                            _reassert_pac_after_reconnect()
                        except Exception as exc:
                            print(f"[Gateway Guard WARNING] Post-reconnect PAC restore failed: {exc}", flush=True)
                    # Immediate second heartbeat so website Agent status flips to Connected fast.
                    try:
                        send_heartbeat(agent_id, status=current_status, reconnect=True)
                    except Exception:
                        pass
                fail_streak = 0

            if heartbeat_wants_uninstall(data):
                # Success never returns (process exits). A refusal (server unreachable / not authorized yet)
                # must NOT end this loop: heartbeat would stop and the website would show the Guard Offline.
                apply_admin_uninstall(agent_id)

            cmd = str((data or {}).get("command") or "").strip().lower()
            agent_obj = (data or {}).get("agent") if isinstance((data or {}).get("agent"), dict) else {}
            server_status = str(agent_obj.get("status") or "").strip().lower()

            # License ended → stay OFF; never auto-resume from a stale "active" echo.
            if (data or {}).get("license_expired"):
                pause_guard(agent_id)
            elif cmd == "pause" or server_status == "paused":
                pause_guard(agent_id)
            elif cmd in ("resume", "active") or server_status == "active":
                if is_guard_paused() and not _license_expired_standby:
                    resume_guard(agent_id)

            ticks += 1
            if not is_guard_paused():
                if data is not None and ticks >= 2:
                    confirm_bundle_healthy()
                # Re-assert PAC only every ~2 min — every-tick registry poke can drop tunnels on Windows.
                if ticks % 10 == 1:
                    ensure_pac_still_on(silent=True)
                # Re-lock install dir so manual chflags/ACL clear cannot leave app deletable without key.
                if ticks % 5 == 1:
                    try:
                        from agent_lifecycle import ensure_install_dir_locked

                        ensure_install_dir_locked()
                    except Exception:
                        pass
                set_browser_quic(enable_quic=False)

            # Auto-update check every hour (rate-limited inside check_and_update_if_needed)
            check_and_update_if_needed()
        except Exception as e:
            fail_streak += 1
            print(f"[Gateway Guard WARNING] Unexpected error in heartbeat loop: {e}")
        # Network down → retry very fast so SERVER_DOMAIN reconnect is near-instant when net returns.
        # 1s for first misses, then 2–3s; healthy → HEARTBEAT_SECONDS (45s) + small jitter
        # so a whole fleet does not land heartbeats on the same second.
        if fail_streak <= 0:
            wait_s = HEARTBEAT_SECONDS + random.uniform(0.0, 5.0)
        elif fail_streak <= 5:
            wait_s = 1
        else:
            wait_s = 3
        wait_mono, wait_wall = time.monotonic(), time.time()
        stop_event.wait(wait_s)
        asked_s = wait_s
        waited_s = max(time.monotonic() - wait_mono, time.time() - wait_wall)


COMMAND_WAIT_TIMEOUT = 40  # server holds the request ~25s


def command_wait_loop(agent_id: str, stop_event: threading.Event) -> None:
    """Long-poll the server so remote uninstall / Rebuild & Publish land in ~1s, not on the next heartbeat."""
    url = f"{GATEWAY_BACKEND_URL}/api/browser-ai/agents/wait-command"
    failures = 0
    while not stop_event.is_set():
        started = time.monotonic()
        code, data = _http_json("POST", url, {"agent_id": agent_id}, timeout=COMMAND_WAIT_TIMEOUT)
        if code == 200:
            failures = 0
            agent_policy_sync.push_channel_ok = True
            event = str((data or {}).get("event") or "").strip().lower() if isinstance(data, dict) else ""
            if event == "policy":
                # Target Websites / rules / controls changed on the website: re-pull now.
                # Spread ~1k agents over ~15s so policy GETs do not stampede the backend.
                stop_event.wait(random.uniform(0.0, 15.0))
                agent_policy_sync.on_server_policy_event()
                stop_event.wait(0.2)
                continue
            if event:
                print(f"[Gateway Guard] Server event: {event}")
                if event == "uninstall":
                    print(f"[Gateway Guard] Remote uninstall command received from server.")
                    apply_admin_uninstall(agent_id)  # exits on success; on refusal keep listening
                elif event == "rebuild":
                    # Spread fleet-wide bundle downloads so the server is not hit by every Guard at once.
                    stop_event.wait(random.uniform(0.0, 30.0))
                elif event == "pause":
                    pause_guard(agent_id)
                elif event == "resume":
                    resume_guard(agent_id)
                hb = send_heartbeat(agent_id, status="paused" if is_guard_paused() else "active")
                if heartbeat_wants_uninstall(hb):
                    apply_admin_uninstall(agent_id)
            if time.monotonic() - started < 1.0:
                stop_event.wait(2)
            continue
        if code == 404:
            # Older server without wait-command — heartbeat still delivers commands.
            agent_policy_sync.push_channel_ok = False  # faster policy fallback poll
            stop_event.wait(600)
            continue
        failures += 1
        # Fast backoff while offline (max 8s) so website reconnect is quick once net is back.
        stop_event.wait(min(8, 1 + failures))
