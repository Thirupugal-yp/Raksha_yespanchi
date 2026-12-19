"""Live policy version shared with the browser extension and the MitM worker.

The server wakes this Guard with a "policy" event when Target Websites, rules, or
governance controls change. refresh_now() re-pulls them and bumps the version only
when something really changed. The extension background and the proxy worker
long-poll /extension/wait on the local port, so an admin edit on the website reaches
the browser in about a second. A slow refresh loop is the fallback for servers
that do not send events.
"""

from __future__ import annotations

import json
import random
import threading

# Admin edits arrive by PUSH (server "policy" event on /agents/wait-command → refresh
# after per-agent jitter up to ~15s). This loop is only the safety net. At 1s it pulled
# rules + targets every second per device (~2,000 req/s for 1,000 devices) even when
# nothing changed.
REFRESH_FALLBACK_SECONDS = 60.0  # push channel healthy
REFRESH_FALLBACK_NO_PUSH_SECONDS = 10.0  # older server without wait-command (404)
# Extra stagger so fallback polls from a large fleet do not align on the same second.
REFRESH_FALLBACK_JITTER_SECONDS = 15.0
push_channel_ok = True
WAIT_MAX_SECONDS = 20.0  # under the 30s idle limit of an MV3 extension service worker

_cond = threading.Condition()
_version = 0
_fingerprint = ""
_uninstalling = False
_agent_off = False
_refresh_nudge = threading.Event()
pac_nudge = threading.Event()
# One overlapping targets+rules pull per process (policy event + fallback loop).
_refresh_lock = threading.Semaphore(1)
# Spread fleet policy GETs after a server "policy" wake (0–15s).
_POLICY_EVENT_JITTER_SECONDS = 15.0


def current_version() -> int:
    with _cond:
        return _version


def is_uninstalling() -> bool:
    with _cond:
        return _uninstalling


def is_agent_off() -> bool:
    with _cond:
        return _agent_off


def note_policy(snapshot) -> bool:
    """Bump the version when the policy snapshot differs from the last one."""
    global _version, _fingerprint
    fp = json.dumps(snapshot, sort_keys=True, default=str)
    with _cond:
        if fp == _fingerprint:
            return False
        _fingerprint = fp
        _version += 1
        _cond.notify_all()
        return True


def refresh_now() -> int:
    """Re-pull Target Websites, rules and controls from the backend now."""
    if not _refresh_lock.acquire(blocking=False):
        # Another refresh is already in flight — nudge so the loop runs again after.
        _refresh_nudge.set()
        return current_version()
    try:
        import agent_extension as ext

        ext.invalidate_policy_caches()
        # Synchronous backend pull so a newly added domain/rule is live this second
        # (do not rely on stale-while-revalidate returning the previous list).
        # Targets (Block / Unblock) and rules in parallel: a Block toggle must not wait
        # behind the rules round trip.
        def _pull(fn):
            try:
                fn()
            except Exception:
                pass

        rules_thread = threading.Thread(
            target=_pull, args=(ext._fetch_rules_from_backend,), name="policy-rules-pull", daemon=True
        )
        rules_thread.start()
        _pull(ext._fetch_targets_from_backend)

        def _snapshot():
            try:
                apps = ext.apps_monitor_hosts()
            except Exception:
                apps = []
            return [ext.monitored_hosts(), ext.blocked_hosts(), ext.dynamic_rules(), apps, ext.get_governance_controls()]

        # Targets are in: publish now so Block / Unblock reaches the extension and the
        # proxy this instant, not after the rules round trip. Rules bump again below.
        try:
            note_policy(_snapshot())
        except Exception:
            pass
        rules_thread.join(15.0)
        note_policy(_snapshot())
        return current_version()
    finally:
        _refresh_lock.release()


def wait_for_change(since: int, timeout: float) -> tuple[int, bool, bool]:
    """Block until policy changes, uninstall, or Turn Off. Returns (version, uninstalling, agent_off)."""
    timeout = max(0.0, min(float(timeout), WAIT_MAX_SECONDS))
    with _cond:
        _cond.wait_for(lambda: _version != since or _uninstalling or _agent_off, timeout)
        return _version, _uninstalling, _agent_off


def signal_uninstalling() -> None:
    """Release every waiting extension with uninstalling=true before Guard exits."""
    global _uninstalling
    with _cond:
        _uninstalling = True
        _cond.notify_all()


def signal_agent_off() -> None:
    """Turn Off bat: wake parked /extension/wait so popup shows OFF this second."""
    global _agent_off
    with _cond:
        _agent_off = True
        _cond.notify_all()


def clear_agent_off() -> None:
    """Called when Guard starts / Turn On so Off latch does not stick after restart."""
    global _agent_off
    with _cond:
        _agent_off = False


def on_server_policy_event() -> None:
    """Server said the policy changed: jitter then nudge refresh so PAC + rules follow.

    Jitter lives here (not only in command_wait_loop) so every caller spreads fleet
    GETs instead of stampededing the backend the same second.
    """
    import time

    def _wake() -> None:
        time.sleep(random.uniform(0.0, _POLICY_EVENT_JITTER_SECONDS))
        _refresh_nudge.set()
        pac_nudge.set()

    threading.Thread(target=_wake, name="policy-event-jitter", daemon=True).start()


def refresh_loop(stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        try:
            refresh_now()
        except Exception as e:
            print(f"[Gateway Guard WARNING] Policy refresh failed: {e}")
        base = REFRESH_FALLBACK_SECONDS if push_channel_ok else REFRESH_FALLBACK_NO_PUSH_SECONDS
        _refresh_nudge.wait(base + random.uniform(0.0, REFRESH_FALLBACK_JITTER_SECONDS))
        _refresh_nudge.clear()
