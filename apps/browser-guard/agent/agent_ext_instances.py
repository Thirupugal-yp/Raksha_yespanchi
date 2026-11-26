"""Per-copy browser extension status (each Chrome/Edge/Brave profile, Safari, Firefox).

One laptop can run several copies of the YP-Raksha extension. A single laptop-wide
status made one copy that was On hide another copy the employee switched Off or
removed. Every copy now sends its own permanent install ID (X-Browser-Guard-Instance)
and the Guard tracks each one:

  connected   — keepalive from this copy in the last few seconds
  off         — its browser is open but this copy went silent / its socket dropped
  uninstalled — its uninstall URL fired (Chrome family) or Safari unregistered it

A copy whose browser is fully quit keeps its last status (browser close ≠ Off).
The list is sent in every heartbeat as `extension_instances`.
"""
from __future__ import annotations

import json
import os
import threading
import time

from guard_platform import data_dir

_FILE = "extension_instances.json"
_lock = threading.Lock()
_instances: dict[str, dict] = {}
_loaded = False

OFF_CONFIRM_SEC = 1.5   # keepalive is every 1s
SILENCE_OFF_SEC = 3.5
# Connected copy that has not pinged within this window is not "live".
LIVE_CONNECTED_SEC = 3.5
_KEEP_UNINSTALLED_SEC = 24 * 3600
_KEEP_IDLE_SEC = 7 * 24 * 3600


def _path() -> str:
    return os.path.join(data_dir(), _FILE)


def _load() -> None:
    global _loaded, _instances
    if _loaded:
        return
    _loaded = True
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _instances = {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except Exception:
        _instances = {}


def _save() -> None:
    try:
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_instances, f)
        os.replace(tmp, _path())
    except Exception:
        pass


def instance_key(inst: str, browser: str, ext_id: str) -> str:
    """Stable key. Copies from older extension builds (no install ID) fall back to browser+ID."""
    inst = (inst or "").strip()[:64]
    if inst:
        return inst
    b = (browser or "unknown").strip().lower()
    e = (ext_id or "").strip().lower()
    return f"legacy:{b}:{e}" if e else f"legacy:{b}"


def ext_id_from_origin(origin: str) -> str:
    o = (origin or "").strip().lower()
    for prefix in ("chrome-extension://", "safari-web-extension://", "moz-extension://"):
        if o.startswith(prefix):
            return o[len(prefix):].split("/")[0][:64]
    return ""


def _set_status(rec: dict, status: str, now: float) -> bool:
    if rec.get("status") == status:
        return False
    rec["status"] = status
    rec["status_since"] = now
    return True


def _push_heartbeat_async() -> None:
    def _run() -> None:
        try:
            from agent_heartbeat import send_heartbeat
            from agent_identity import get_or_create_agent_id

            send_heartbeat(get_or_create_agent_id())
        except Exception as exc:
            print(f"[Gateway Guard WARNING] Extension status heartbeat failed: {exc}", flush=True)

    threading.Thread(target=_run, daemon=True, name="ExtInstanceHeartbeat").start()


def _log_change(key: str, rec: dict) -> None:
    print(
        f"[Gateway Guard] Extension copy {rec.get('browser') or '?'}:{key[:8]} → "
        f"{rec.get('status')} — website heartbeat pushed.",
        flush=True,
    )


def _find_uuid_for_browser(browser: str, ext_id: str = "") -> str:
    """Return an existing real install-ID key for this browser (not legacy:…)."""
    b_norm = (browser or "").strip().lower()
    e_norm = (ext_id or "").strip().lower()
    if not b_norm:
        return ""
    best = ""
    best_last = -1.0
    for k, other in _instances.items():
        if not k or k.startswith("legacy:"):
            continue
        if (other.get("browser") or "").strip().lower() != b_norm:
            continue
        other_ext = (other.get("extension_id") or "").strip().lower()
        if e_norm and other_ext and other_ext != e_norm:
            continue
        last = float(other.get("last_seen") or 0)
        if last >= best_last:
            best_last = last
            best = k
    return best


def _purge_legacy_for_browser(browser: str) -> bool:
    """Drop MV3 wake ghosts (`legacy:chrome:…`) once a real UUID copy exists."""
    b_norm = (browser or "").strip().lower() or "unknown"
    prefix = f"legacy:{b_norm}"
    changed = False
    for k in [k for k in _instances if k == prefix or k.startswith(prefix + ":")]:
        _instances.pop(k, None)
        changed = True
    return changed


def record_ping(inst: str, browser: str, ext_id: str, version: str = "") -> None:
    now = time.time()
    changed = False
    inst = (inst or "").strip()
    browser = (browser or "").strip().lower()
    ext_id = (ext_id or "").strip().lower()
    with _lock:
        _load()
        # MV3 service-worker cold start often pings before chrome.storage restores
        # guard_instance_id → empty Instance header. Never mint a legacy ghost when a
        # real UUID copy already exists for this browser (that flash is the "ghost
        # extension" on the website). Re-attach the ping to the UUID instead.
        if not inst:
            existing = _find_uuid_for_browser(browser, ext_id)
            if existing:
                inst = existing
            else:
                # No UUID yet — still refuse to create a brand-new legacy row when ANY
                # non-legacy copy for this browser is already tracked (install in flight).
                for k, other in _instances.items():
                    if k.startswith("legacy:"):
                        continue
                    if (other.get("browser") or "").strip().lower() == browser:
                        inst = k
                        break
                if not inst:
                    # First-ever ping before install ID is ready: skip recording.
                    # Extension will re-ping with Instance within ~1s after storage loads.
                    return

        key = instance_key(inst, browser, ext_id)
        # Never persist a new legacy:* key — those are the MV3 ghost rows.
        if key.startswith("legacy:"):
            existing = _find_uuid_for_browser(browser, ext_id)
            if existing:
                key = existing
            else:
                return

        rec = _instances.get(key)
        if rec is None:
            rec = {"id": key, "browser": browser or "", "first_seen": now}
            _instances[key] = rec
            changed = True
        if browser and rec.get("browser") != browser:
            rec["browser"] = browser
        if ext_id:
            rec["extension_id"] = ext_id
        if version:
            rec["version"] = version
        prev_ping = float(rec.get("last_seen") or 0)
        rec["last_seen"] = now
        if _set_status(rec, "connected", now):
            changed = True
        # Real install ID talking → drop every legacy placeholder for this browser.
        if _purge_legacy_for_browser(browser):
            changed = True
        # Clean up ghosts for this browser; keep other copies only if they are still live-pinging.
        b_norm = browser
        if b_norm:
            for k, other in list(_instances.items()):
                if k == key:
                    continue
                if (other.get("browser") or "").strip().lower() != b_norm:
                    continue
                other_last = float(other.get("last_seen") or 0)
                other_st = (other.get("status") or "").strip().lower()
                # Drop uninstalled ghosts once a live copy is talking.
                if other_st == "uninstalled":
                    _instances.pop(k, None)
                    changed = True
                    continue
                # Drop stale "connected"/off copies that stopped pinging (not live).
                # Real multi-copy setups (3 live extensions) keep pinging → all stay.
                if now - other_last > LIVE_CONNECTED_SEC:
                    _instances.pop(k, None)
                    changed = True
        if changed or now - prev_ping > 30:
            _save()
    if changed:
        _log_change(key, rec)
        _push_heartbeat_async()


def _browser_running(browser: str) -> bool:
    """True only when that browser process is actually running.

    Empty process list ⇒ False. Critical: after Chrome quit, keepalives stop; if we
    treated empty as True, ``tick()`` wrongly marked the copy Off. Browser close must
    keep last status (connected). Off only when the browser is still open and the
    copy goes silent / prefs show disabled / uninstall.
    """
    try:
        from agent_extension import _BROWSER_KEY_TO_PROCS, _running_browser_exes

        running = _running_browser_exes()
        if not running:
            return False
        procs = _BROWSER_KEY_TO_PROCS.get((browser or "").lower())
        if not procs:
            return bool(running)
        return bool(running & procs)
    except Exception:
        # Scan failure: never invent Off via silence (prefer sticky last status).
        return False


def on_wait_closed(inst: str, browser: str, ext_id: str) -> None:
    """This copy's parked /extension/wait socket closed → confirm Off for THIS copy only."""
    key = instance_key(inst, browser, ext_id)
    with _lock:
        _load()
        rec = _instances.get(key)
        if rec is None or rec.get("status") == "uninstalled":
            return
        ping_at_drop = float(rec.get("last_seen") or 0)

    def _confirm() -> None:
        deadline = time.time() + OFF_CONFIRM_SEC
        while time.time() < deadline:
            time.sleep(0.1)
            with _lock:
                r = _instances.get(key)
                if r is None or r.get("status") == "uninstalled":
                    return
                if float(r.get("last_seen") or 0) > ping_at_drop + 0.05:
                    return  # same copy talking again (still On / worker restarted)
        if not _browser_running(rec.get("browser") or browser):
            return  # browser quit → keep last status
        _mark(key, "off")

    threading.Thread(target=_confirm, daemon=True, name="ExtInstanceOffConfirm").start()


def _mark(key: str, status: str) -> bool:
    now = time.time()
    with _lock:
        _load()
        rec = _instances.get(key)
        if rec is None:
            return False
        if status == "off" and rec.get("status") == "uninstalled":
            return False
        if not _set_status(rec, status, now):
            return False
        _save()
    _log_change(key, rec)
    _push_heartbeat_async()
    return True


def mark_uninstalled(inst: str, browser: str = "") -> bool:
    """Uninstall URL fired. With an install ID only that copy is Uninstalled.

    Returns True when a known copy was marked (caller skips the laptop-wide fallback).
    """
    inst = (inst or "").strip()
    if inst:
        with _lock:
            _load()
            known = inst in _instances
            if not known:
                now = time.time()
                _instances[inst] = {"id": inst, "browser": browser or "", "first_seen": now,
                                    "status": "connected", "status_since": now}
            # Clean up older uninstalled copies for the same browser so only the latest remains
            b_norm = (browser or "").strip().lower()
            if b_norm:
                for k, other in list(_instances.items()):
                    if k != inst and (other.get("browser") or "").strip().lower() == b_norm:
                        if other.get("status") == "uninstalled":
                            _instances.pop(k, None)
        _mark(inst, "uninstalled")
        return True
    # Older extension build (no ID): mark that browser's legacy copies.
    hit = False
    with _lock:
        _load()
        keys = [k for k, r in _instances.items()
                if k.startswith("legacy:") and (not browser or (r.get("browser") or "") == browser)]
    for k in keys:
        hit = _mark(k, "uninstalled") or hit
    return hit


def mark_browser_removed(browser: str) -> None:
    """Safari unregistered the extension (pluginkit) → all Safari copies Uninstalled."""
    with _lock:
        _load()
        keys = [k for k, r in _instances.items()
                if (r.get("browser") or "") == browser and r.get("status") != "uninstalled"]
    for k in keys:
        _mark(k, "uninstalled")


def tick(wake_grace: bool = False) -> None:
    """Called every ~0.5s: silence fallback Off + pruning."""
    now = time.time()
    to_off: list[str] = []
    pruned = False
    with _lock:
        _load()
        for key, rec in list(_instances.items()):
            st = rec.get("status")
            since = float(rec.get("status_since") or 0)
            last = float(rec.get("last_seen") or 0)
            if st == "uninstalled" and now - since > _KEEP_UNINSTALLED_SEC:
                _instances.pop(key, None)
                pruned = True
                continue
            if st != "uninstalled" and last and now - last > _KEEP_IDLE_SEC:
                _instances.pop(key, None)
                pruned = True
                continue
            if st == "connected" and not wake_grace and last and now - last >= SILENCE_OFF_SEC:
                to_off.append(key)
        if pruned:
            _save()
    for key in to_off:
        with _lock:
            rec = _instances.get(key) or {}
        b_key = (rec.get("browser") or "").strip().lower()
        # If another copy for the same browser is actively connected, this silent one was replaced
        other_active = any(
            k != key
            and (r.get("browser") or "").strip().lower() == b_key
            and r.get("status") == "connected"
            and now - float(r.get("last_seen") or 0) < LIVE_CONNECTED_SEC
            for k, r in _instances.items()
        )
        if other_active:
            with _lock:
                _instances.pop(key, None)
                _save()
            _push_heartbeat_async()
            continue
        if _browser_running(b_key):
            _mark(key, "off")


def has_instances() -> bool:
    with _lock:
        _load()
        return bool(_instances)


def browsers_with_live_copies() -> set[str]:
    with _lock:
        _load()
        return {(r.get("browser") or "") for r in _instances.values() if r.get("status") != "uninstalled"}


def aggregate_status() -> str:
    """Laptop-wide summary for the old single Extension column."""
    with _lock:
        _load()
        sts = [r.get("status") for r in _instances.values()]
    if not sts:
        return ""
    if "connected" in sts:
        return "connected"
    if "off" in sts:
        return "off"
    if all(s == "uninstalled" for s in sts):
        return "uninstalled"
    return "installed"


def snapshot() -> list[dict]:
    """Per-copy status for heartbeat / Admin UI.

    Live-pinging copies stay ``connected``. Silent while browser still open → ``off``
    (manual disable). Silent because browser quit → keep ``connected`` (browser close ≠ Off).
    Multiple live copies (1–N) are all returned — e.g. 3 live extensions → 3 rows.

    Legacy MV3 wake ghosts (`legacy:browser:…`) are never shown when a real UUID copy
    exists for that browser — that was the website "ghost extension" flicker.
    """
    now = time.time()
    with _lock:
        _load()
        # Hide + purge leftover legacy ghosts when a UUID copy is present.
        browsers_with_uuid = {
            (r.get("browser") or "").strip().lower()
            for k, r in _instances.items()
            if k and not str(k).startswith("legacy:")
        }
        purged = False
        for k in list(_instances.keys()):
            if not str(k).startswith("legacy:"):
                continue
            b = (_instances[k].get("browser") or "").strip().lower()
            if b in browsers_with_uuid:
                _instances.pop(k, None)
                purged = True
        if purged:
            _save()
        recs = [dict(r) for r in _instances.values() if not str(r.get("id") or "").startswith("legacy:")]
    out: list[dict] = []
    for r in sorted(recs, key=lambda x: (x.get("browser") or "", float(x.get("first_seen") or 0))):
        status = str(r.get("status") or "installed")
        last = float(r.get("last_seen") or 0)
        browser = str(r.get("browser") or "")
        browser_open = _browser_running(browser)
        if status == "connected" and (not last or now - last > LIVE_CONNECTED_SEC):
            if browser_open:
                # Extension silent but Chrome still running → real Off / disabled.
                status = "off"
            # else: browser quit — keep last connected (do not show Off).
        out.append({
            "id": str(r.get("id") or ""),
            "browser": browser,
            "extension_id": str(r.get("extension_id") or ""),
            "version": str(r.get("version") or ""),
            "status": status,
            "last_seen": int(last),
            "status_since": int(float(r.get("status_since") or 0)),
            "browser_open": browser_open,
        })
    return out
