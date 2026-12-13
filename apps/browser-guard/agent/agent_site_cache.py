"""Clear prompt/file session caches when a Target site/app is closed.

Extension reports open/close per tab. When the last tab for a host closes, Guard
writes a clear-request that the MitM worker drains (in-memory upload + prompt
caches live in that process). Disk artifacts (verdicts / desktop seeds) are
cleared here immediately.
"""
from __future__ import annotations

import json
import os
import threading
import time

from guard_platform import data_dir

_lock = threading.Lock()
# host -> set of tab tokens still open
_open_tabs: dict[str, set[str]] = {}
_CLEAR_REQ_FILE = "clear_site_caches.json"


def _norm_host(host: str) -> str:
    h = (host or "").strip().lower()
    if h.startswith("www."):
        h = h[4:]
    return h[:200]


def _clear_req_path() -> str:
    return os.path.join(data_dir(), _CLEAR_REQ_FILE)


def _queue_mitm_clear(host: str) -> None:
    """Ask MitM to drop in-memory prompt/file caches for this host."""
    h = _norm_host(host)
    if not h:
        return
    path = _clear_req_path()
    now = time.time()
    with _lock:
        rows: list = []
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            rows = list(raw.get("hosts") or []) if isinstance(raw, dict) else []
        except Exception:
            rows = []
        rows = [
            r for r in rows
            if isinstance(r, dict)
            and (now - float(r.get("ts") or 0)) < 120.0
            and _norm_host(str(r.get("host") or "")) != h
        ]
        rows.append({"host": h, "ts": now})
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"hosts": rows[-64:]}, fh)
            os.replace(tmp, path)
        except Exception:
            pass


def _clear_disk_caches(host: str) -> None:
    h = _norm_host(host)
    if not h:
        return
    try:
        from uploads_detect import clear_upload_verdicts, clear_desktop_upload_seeds_for_domain

        clear_upload_verdicts(h)
        clear_desktop_upload_seeds_for_domain(h)
    except Exception:
        try:
            # Agent process may not have MitM parts on sys.path the same way.
            import sys

            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            parts = os.path.join(root, "proxy", "gateway_proxy_parts")
            if parts not in sys.path:
                sys.path.insert(0, parts)
            from uploads_detect import clear_upload_verdicts, clear_desktop_upload_seeds_for_domain

            clear_upload_verdicts(h)
            clear_desktop_upload_seeds_for_domain(h)
        except Exception:
            pass
    # Best-effort: if MitM parts are importable in-process, clear memory too.
    try:
        from uploads_detect import clear_domain_upload_caches

        clear_domain_upload_caches(h)
    except Exception:
        pass
    try:
        from config_caches_rules import clear_domain_prompt_caches

        clear_domain_prompt_caches(h)
    except Exception:
        pass


def note_site_open(host: str, tab_token: str = "") -> dict:
    h = _norm_host(host)
    tok = (tab_token or "").strip()[:64] or f"anon-{int(time.time() * 1000)}"
    if not h:
        return {"status": "ok", "host": "", "open": 0}
    with _lock:
        tabs = _open_tabs.setdefault(h, set())
        tabs.add(tok)
        n = len(tabs)
    return {"status": "ok", "host": h, "open": n, "tab": tok}


def note_site_close(host: str, tab_token: str = "", force: bool = False) -> dict:
    """Close one tab (or force-clear). Last tab → wipe prompt/file caches."""
    h = _norm_host(host)
    tok = (tab_token or "").strip()[:64]
    if not h:
        return {"status": "ok", "host": "", "open": 0, "cleared": False}
    cleared = False
    reason = ""
    with _lock:
        tabs = _open_tabs.get(h) or set()
        if force:
            tabs.clear()
            reason = "forced"
        elif tok and tok in tabs:
            tabs.discard(tok)
            reason = "last tab closed"
        elif not tok and tabs:
            # No token: treat as one anonymous close.
            tabs.pop()
            reason = "last tab closed"
        else:
            # Close for a tab Guard never saw open (agent restarted since it opened, or a
            # duplicate close). We cannot know it was the last one, so never wipe caches —
            # that wiped upload verdicts of tabs still composing a Send.
            n = len(tabs)
            return {"status": "ok", "host": h, "open": n, "cleared": False, "ignored": True}
        if tabs:
            _open_tabs[h] = tabs
            n = len(tabs)
        else:
            _open_tabs.pop(h, None)
            n = 0
            cleared = True
    if cleared:
        _queue_mitm_clear(h)
        _clear_disk_caches(h)
        print(f"[Gateway Guard] Site caches cleared | host={h} | reason={reason}", flush=True)
    return {"status": "ok", "host": h, "open": n, "cleared": cleared}


def note_app_closed(host: str) -> dict:
    """Desktop AI app exited — always clear that host's prompt/file caches."""
    return note_site_close(host, tab_token="", force=True)
