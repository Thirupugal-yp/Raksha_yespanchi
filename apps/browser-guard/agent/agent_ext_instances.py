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

# Prefs-Off confirm (wait-socket alone must NOT Off — MV3 suspend kills /extension/wait).
OFF_CONFIRM_SEC = 1.0
# Live badge window (UI "recently pinged").
LIVE_CONNECTED_SEC = 6.0
# When Preferences are unreadable (macOS without Full Disk Access), Off is inferred
# from keepalive silence while the browser stays open. Extension pings every ~1s while
# the service worker is awake; after disable, pings stop immediately → Off in ~2s.
# (MV3 suspend also stops pings briefly; next alarm/activity ping restores Connected,
# and MitM correctly owns predict while the worker is asleep.)
SILENCE_FAST_OFF_SEC = 2.0
SILENCE_FALLBACK_SEC = SILENCE_FAST_OFF_SEC  # alias — keep old name for log strings
SILENCE_OFF_SEC = SILENCE_FAST_OFF_SEC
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
    key = ""
    rec = None
    prev_ping = 0.0
    inst = (inst or "").strip()
    browser = (browser or "").strip().lower()
    ext_id = (ext_id or "").strip().lower()
    with _lock:
        _load()
        # MV3 SW cold start often pings before chrome.storage restores guard_instance_id.
        # Re-attach to UUID; never mint a legacy ghost. If still empty, refresh last_seen
        # on the best existing copy so silence tick does not flip Off.
        if not inst:
            existing = _find_uuid_for_browser(browser, ext_id)
            if existing:
                inst = existing
            else:
                for k, other in _instances.items():
                    if k.startswith("legacy:"):
                        continue
                    if (other.get("browser") or "").strip().lower() == browser:
                        inst = k
                        break
            if not inst:
                candidates = [
                    (k, other)
                    for k, other in _instances.items()
                    if (other.get("browser") or "").strip().lower() == browser
                    and (other.get("status") or "") != "uninstalled"
                ]
                if not candidates:
                    candidates = [
                        (k, other)
                        for k, other in _instances.items()
                        if (other.get("status") or "") == "connected"
                    ]
                if not candidates:
                    return  # first install — wait for Instance header
                candidates.sort(
                    key=lambda kv: float((kv[1] or {}).get("last_seen") or 0),
                    reverse=True,
                )
                key, rec = candidates[0]
                prev_ping = float(rec.get("last_seen") or 0)
                rec["last_seen"] = now
                if _set_status(rec, "connected", now):
                    changed = True
                if changed or now - prev_ping > 30:
                    _save()
                # Fall through to heartbeat outside lock.

        if inst:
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
            # Clean up ghosts for this browser; keep other copies only if still live-pinging.
            b_norm = browser
            if b_norm:
                for k, other in list(_instances.items()):
                    if k == key:
                        continue
                    if (other.get("browser") or "").strip().lower() != b_norm:
                        continue
                    other_last = float(other.get("last_seen") or 0)
                    other_st = (other.get("status") or "").strip().lower()
                    if other_st == "uninstalled":
                        _instances.pop(k, None)
                        changed = True
                        continue
                    if now - other_last > LIVE_CONNECTED_SEC:
                        _instances.pop(k, None)
                        changed = True
            if changed or now - prev_ping > 30:
                _save()

    if changed and rec is not None and key:
        _log_change(key, rec)
        _push_heartbeat_async()


def _browser_running(browser: str) -> bool:
    """True only when that browser process is actually running.

    Empty process list ⇒ False. Unknown/empty browser key ⇒ False (never invent Off
    from "some other browser is open"). Browser close must keep last status (connected).
    Off only when THIS browser is still open and the copy goes silent / prefs / uninstall.
    """
    try:
        from agent_extension import _BROWSER_KEY_TO_PROCS, _running_browser_exes

        b = (browser or "").strip().lower()
        if not b:
            return False
        running = _running_browser_exes()
        if not running:
            return False
        procs = _BROWSER_KEY_TO_PROCS.get(b)
        if not procs:
            return False
        return bool(running & procs)
    except Exception:
        # Scan failure: never invent Off via silence (prefer sticky last status).
        return False


def on_wait_closed(inst: str, browser: str, ext_id: str) -> None:
    """MV3 wait-socket close alone must NEVER flip Off (suspend/wake closes the socket).

    Off ONLY when THAT browser is still running AND Chrome/Safari prefs say the
    extension is disabled (employee manual Off). No silence / timing Off ever.
    Browser quit → sticky Connected.
    """
    key = instance_key(inst, browser, ext_id)
    with _lock:
        _load()
        rec = _instances.get(key)
        if rec is None or rec.get("status") == "uninstalled":
            return
        ping_at_drop = float(rec.get("last_seen") or 0)
        b_key = (rec.get("browser") or browser or "").strip().lower()

    def _confirm() -> None:
        try:
            from agent_extension import _extension_disabled_in_browser_prefs

            if _browser_running(b_key) and _extension_disabled_in_browser_prefs():
                _mark(key, "off")
                return
        except Exception:
            pass
        if not _browser_running(b_key):
            return  # quit / crash → sticky Connected
        deadline = time.time() + OFF_CONFIRM_SEC
        while time.time() < deadline:
            time.sleep(0.08)
            with _lock:
                r = _instances.get(key)
                if r is None or r.get("status") == "uninstalled":
                    return
                if float(r.get("last_seen") or 0) > ping_at_drop + 0.05:
                    return  # worker back → still On
            if not _browser_running(b_key):
                return
            try:
                from agent_extension import _extension_disabled_in_browser_prefs

                if _extension_disabled_in_browser_prefs():
                    _mark(key, "off")
                    return
            except Exception:
                pass
        # Prefs unreadable (macOS no FDA): wait drop + ~1s no ping while browser
        # still open → Off immediately so MitM predicts in the next second.
        try:
            from agent_extension import prefs_unreadable

            if prefs_unreadable(b_key) and _browser_running(b_key):
                with _lock:
                    r = _instances.get(key)
                    if r is None or r.get("status") == "uninstalled":
                        return
                    if float(r.get("last_seen") or 0) > ping_at_drop + 0.05:
                        return
                _mark(key, "off")
                print(
                    f"[Gateway Guard] Extension Off — wait closed + silence "
                    f"(Preferences unreadable, browser still open).",
                    flush=True,
                )
        except Exception:
            pass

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
        # Snapshot for laptop-wide marker (any other live Connected copy?).
        others_connected = any(
            k != key and (r.get("status") or "") == "connected"
            for k, r in _instances.items()
        )
    _log_change(key, rec)
    # Keep extension_last_seen.txt in sync so website column flips in the same second.
    try:
        if status == "off" and not others_connected:
            from agent_extension import _write_extension_off_marker

            _write_extension_off_marker(sync_instances=False)
            return True  # marker already pushed heartbeat
        if status == "connected":
            seen = os.path.join(data_dir(), "extension_last_seen.txt")
            with open(seen, "w", encoding="utf-8") as f:
                f.write(str(int(now)))
    except Exception:
        pass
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


def note_wake() -> None:
    """Laptop sleep/wake: refresh silence clocks so sticky Connected does not flip Off
    while the MV3 service worker is still cold-starting (ping resumes in a few seconds)."""
    now = time.time()
    with _lock:
        _load()
        changed = False
        for rec in _instances.values():
            if (rec.get("status") or "") != "connected":
                continue
            rec["last_seen"] = now
            changed = True
        if changed:
            _save()


_CHROMIUM_BROWSERS = frozenset({"chrome", "edge", "brave", "opera", "vivaldi", "arc", "chromium"})
_browser_up_since: dict[str, float] = {}
_last_silence_scan = 0.0


def _silence_off_candidates(now: float, wake_grace: bool) -> list[str]:
    """Copies that must be marked Off because Preferences can't be read.

    Prefs are the only exact "disabled" signal. When macOS blocks that read (no Full
    Disk Access) a disabled extension would stay Connected forever. Fallback: a copy
    whose browser has been open the whole time and has sent NO keepalive for
    ``SILENCE_FAST_OFF_SEC`` (~2s) is Off — disable stops the 1s ping stream at once.
    Sleep/wake, browser quit, and relaunch never count (wake grace, browser-open-since
    clock, note_wake).
    """
    global _last_silence_scan
    if wake_grace or now - _last_silence_scan < 0.35:
        return []
    need = SILENCE_FAST_OFF_SEC
    with _lock:
        silent = [
            (k, (r.get("browser") or "").strip().lower(), float(r.get("last_seen") or 0))
            for k, r in _instances.items()
            if r.get("status") == "connected"
            and (r.get("browser") or "").strip().lower() in _CHROMIUM_BROWSERS
            and float(r.get("last_seen") or 0)
            and now - float(r.get("last_seen") or 0) > need * 0.6
        ]
    if not silent:
        _browser_up_since.clear()
        return []
    _last_silence_scan = now
    try:
        from agent_extension import prefs_unreadable
    except Exception:
        return []
    out: list[str] = []
    open_now: set[str] = set()
    for key, browser, last in silent:
        try:
            if not prefs_unreadable(browser):
                continue  # prefs readable → exact prefs path decides Off, never silence
        except Exception:
            continue
        if not _browser_running(browser):
            _browser_up_since.pop(browser, None)  # quit → sticky, restart clock
            continue
        open_now.add(browser)
        # First time we see it open: if the last ping was only just missed the browser
        # was open then too (it pinged) → count from that ping; otherwise from now.
        first = last if now - last < need + 4 else now
        up_since = _browser_up_since.setdefault(browser, first)
        if now - max(last, up_since) > need:
            out.append(key)
    for b in list(_browser_up_since):
        if b not in open_now:
            _browser_up_since.pop(b, None)
    return out


def mark_open_connected_off() -> bool:
    """Flip every Connected copy whose browser is still open → Off (laptop-wide Off).

    Used when the Off marker is written from prefs/silence so sticky instance rows
    cannot heal the website / MitM back to Connected in the same second.
    """
    now = time.time()
    changed_keys: list[str] = []
    with _lock:
        _load()
        for key, rec in list(_instances.items()):
            if (rec.get("status") or "") != "connected":
                continue
            browser = (rec.get("browser") or "").strip().lower()
            if browser and not _browser_running(browser):
                continue  # quit → sticky Connected
            if not _set_status(rec, "off", now):
                continue
            changed_keys.append(key)
        if changed_keys:
            _save()
    for key in changed_keys:
        rec = _instances.get(key) or {"id": key, "status": "off"}
        _log_change(key, rec)
    if changed_keys:
        _push_heartbeat_async()
        return True
    return False


def tick(wake_grace: bool = False) -> None:
    """Called every ~0.5s: prune ghosts, and the prefs-unreadable silence fallback.

    With readable prefs, Off is prefs-disable only (on_wait_closed / watcher).
    When prefs are unreadable (macOS without Full Disk Access) a short keepalive
    silence (~2s) with the browser still open marks Off so MitM predicts immediately.
    Uninstall = uninstall URL / pluginkit.
    """
    now = time.time()
    try:
        for key in _silence_off_candidates(now, wake_grace):
            if _mark(key, "off"):
                print(
                    f"[Gateway Guard] Extension Off — no keepalive for >{SILENCE_FAST_OFF_SEC:.0f}s "
                    "while its browser is open (Preferences unreadable).",
                    flush=True,
                )
    except Exception:
        pass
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
            # Drop replaced silent ghosts when another live copy exists for same browser.
            if st == "connected" and last and now - last > LIVE_CONNECTED_SEC:
                b_key = (rec.get("browser") or "").strip().lower()
                if not b_key:
                    continue
                other_active = any(
                    k != key
                    and (r.get("browser") or "").strip().lower() == b_key
                    and r.get("status") == "connected"
                    and now - float(r.get("last_seen") or 0) < LIVE_CONNECTED_SEC
                    for k, r in _instances.items()
                )
                if other_active:
                    _instances.pop(key, None)
                    pruned = True
        if pruned:
            _save()
            _push_heartbeat_async()


def has_instances() -> bool:
    with _lock:
        _load()
        return bool(_instances)


def browsers_with_live_copies() -> set[str]:
    with _lock:
        _load()
        return {(r.get("browser") or "") for r in _instances.values() if r.get("status") != "uninstalled"}


def aggregate_status() -> str:
    """Laptop-wide summary — browser-open aware (quit stays Connected, not Off)."""
    rows = snapshot()
    if not rows:
        return ""
    sts = [str(r.get("status") or "") for r in rows]
    if "connected" in sts:
        return "connected"
    if "off" in sts:
        return "off"
    if all(s == "uninstalled" for s in sts):
        return "uninstalled"
    return "installed"


def snapshot() -> list[dict]:
    """Per-copy status for heartbeat / Admin UI.

    Status is sticky from prefs Off / uninstall only — silence, sleep, wait-socket,
    and browser quit never invent Off. ``live`` is a soft badge from last ping age.
    Multiple copies (1–N) are all returned.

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
        # Sticky: silence / browser quit never invents Off in the UI.
        # status stays as persisted (connected|off|uninstalled) from prefs/uninstall only.
        out.append({
            "id": str(r.get("id") or ""),
            "browser": browser,
            "extension_id": str(r.get("extension_id") or ""),
            "version": str(r.get("version") or ""),
            "status": status,
            "last_seen": int(last),
            "status_since": int(float(r.get("status_since") or 0)),
            "browser_open": browser_open,
            "live": bool(last and now - last < LIVE_CONNECTED_SEC),
        })
    return out
