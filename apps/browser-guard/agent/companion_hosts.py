"""Auto-discovered companion hosts for admin Target Websites.

A Target site often sends its chat / upload requests to a host outside the Target
domain (``chat.x.com`` → ``api.x.com``, ``x-cdn.net``, ``bucket.s3.amazonaws.com``).
Those requests skipped the proxy, so prompts there were never checked and file Sends
failed closed with "content not captured" (upload bytes never seen).

The extension (page_hook.js, only on armed Target tabs) reports cross-host
POST/PUT/PATCH requests. Guard keeps them here and folds them into the Target list
as monitor-only entries (same platform → same upload family), so PAC routes them
through the proxy and the proxy treats them as that Target. No product host lists:
the admin adds the site, everything the site calls is learned.

Shared by the agent (PAC + /extension/companion-hosts) and the MitM worker
(config_caches_rules._apply_targets_from_data).
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import time

COMPANION_FILE = "companion_hosts.json"
MAX_PER_TARGET = 15
MAX_TOTAL = 120
TTL_SEC = 30 * 24 * 3600
MAX_HOST_LEN = 200

_lock = threading.Lock()
_mem: dict | None = None
_mem_mtime = 0.0

# Generic third-party noise (analytics / ads / error reporting / captcha / auth / payments /
# fonts / social). Never MitM these just because a Target page called them. Not a product
# list: the Target itself is never named here.
# Substring of any host label (long, unambiguous words):
_NOISE_SUBSTR = (
    "analytics", "telemetry", "metrics", "sentry", "segment", "statsig", "datadog",
    "newrelic", "nr-data", "mixpanel", "amplitude", "hotjar", "fullstory", "clarity",
    "doubleclick", "googletagmanager", "googlesyndication", "googleadservices",
    "adservice", "adsystem", "tracking", "tracker", "beacon", "collector", "bugsnag",
    "logrocket", "intercom", "zendesk", "launchdarkly", "featuregates", "featureassets",
    "growthbook", "optimizely", "cloudflareinsights", "recaptcha", "hcaptcha", "turnstile",
    "arkoselabs", "funcaptcha", "stripe", "paypal", "braintree", "checkout", "gstatic",
    "auth0", "okta", "oauth", "appleid", "facebook", "twitter", "linkedin", "tiktok",
    "snapchat", "reddit", "cookielaw", "onetrust", "cookiebot", "consent",
)
# Whole host label only (short words that appear inside real names, e.g. "uploads"):
_NOISE_LABEL = {
    "ads", "ad", "log", "logs", "rum", "pixel", "px", "events-log", "login", "signin",
    "sso", "accounts", "account", "auth", "identity", "id", "fonts", "challenges",
    "captcha", "pay", "payments", "billing", "track", "stats", "stat", "ping",
}


# Shared-hosting apexes: a specific subdomain (bucket.s3.amazonaws.com) is fine, the
# bare apex would MitM every customer of that provider.
_SHARED_APEX = {
    "amazonaws.com", "cloudfront.net", "azureedge.net", "azurewebsites.net",
    "blob.core.windows.net", "core.windows.net", "googleapis.com", "appspot.com",
    "googleusercontent.com", "akamaihd.net", "akamaized.net", "fastly.net",
    "cloudflare.com", "workers.dev", "pages.dev", "vercel.app", "netlify.app",
    "herokuapp.com", "firebaseio.com", "firebaseapp.com", "web.app", "github.io",
    "co.uk", "co.in", "com.au", "co.jp", "com.br",
}

# ChatGPT / Claude API + upload CDN siblings belong to Desktop Apps Monitor / Apps Block
# only. Never auto-learn them as Browser Target Website companions (hardcode policy:
# website companions = Gemini + Copilot only). Admin may still add these domains
# explicitly as Target rows.
_DESKTOP_ONLY_COMPANION_SUFFIXES = (
    "oaiusercontent.com",
    "api.openai.com",
    "api.anthropic.com",
    "claudeusercontent.com",
)

_HOST_RE = re.compile(r"^(?=.{4,200}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$")


def _data_dir() -> str:
    try:
        from guard_platform import data_dir

        return data_dir()
    except Exception:
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Gateway", "Guard")


def _path() -> str:
    return os.path.join(_data_dir(), COMPANION_FILE)


def normalize_host(h: str) -> str:
    h = str(h or "").strip().lower()
    if "://" in h:
        h = h.split("://", 1)[1]
    h = h.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" in h:
        h = h.rsplit("@", 1)[1]
    if h.startswith("[") or h.count(":") > 1:
        return ""  # IPv6 literal
    h = h.split(":", 1)[0].strip(".")
    if h.startswith("www."):
        h = h[4:]
    return h


def _covered_by(host: str, domain: str) -> bool:
    return bool(domain) and (host == domain or host.endswith("." + domain))


def is_desktop_only_companion(host: str) -> bool:
    """True for ChatGPT/Claude desktop API/CDN hosts that must not auto-join browser Targets."""
    h = normalize_host(host)
    if not h:
        return False
    for suffix in _DESKTOP_ONLY_COMPANION_SUFFIXES:
        if h == suffix or h.endswith("." + suffix):
            return True
    return False


def is_candidate_host(host: str, target: str) -> bool:
    """True when ``host`` may become a companion of Target ``target``."""
    h = normalize_host(host)
    t = normalize_host(target)
    if not h or not t or len(h) > MAX_HOST_LEN or not _HOST_RE.match(h):
        return False
    try:
        ipaddress.ip_address(h)
        return False
    except ValueError:
        pass
    if h in ("localhost",) or h.endswith((".local", ".internal", ".lan", ".home", ".corp", ".localhost", ".test")):
        return False
    if _covered_by(h, t):
        return False  # Target rule already covers it
    if is_desktop_only_companion(h):
        return False  # Desktop Apps siblings — never browser auto-companions
    if h in _SHARED_APEX or h.count(".") < 1:
        return False
    for label in h.split("."):
        if label in _NOISE_LABEL:
            return False
        if any(n in label for n in _NOISE_SUBSTR):
            return False
    return True


def _load_unlocked() -> dict:
    global _mem, _mem_mtime
    p = _path()
    try:
        mt = os.path.getmtime(p)
    except OSError:
        _mem, _mem_mtime = {"targets": {}}, 0.0
        return _mem
    if _mem is not None and mt == _mem_mtime:
        return _mem
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get("targets"), dict):
            data = {"targets": {}}
    except Exception:
        data = {"targets": {}}
    _mem, _mem_mtime = data, mt
    return data


def _save_unlocked(data: dict) -> None:
    global _mem, _mem_mtime
    p = _path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, p)
    _mem = data
    try:
        _mem_mtime = os.path.getmtime(p)
    except OSError:
        _mem_mtime = 0.0


def _prune(data: dict, now: float) -> bool:
    changed = False
    for t in list(data["targets"].keys()):
        hosts = data["targets"][t].get("hosts") or {}
        for h in list(hosts.keys()):
            if now - float(hosts[h].get("last") or 0) > TTL_SEC:
                hosts.pop(h, None)
                changed = True
        if not hosts:
            data["targets"].pop(t, None)
            changed = True
    return changed


def record(target: str, hosts: list, now: float | None = None) -> list[str]:
    """Store hosts seen from Target ``target``'s page. Returns hosts that are NEW."""
    now = float(now if now is not None else time.time())
    t = normalize_host(target)
    if not t:
        return []
    added: list[str] = []
    with _lock:
        data = _load_unlocked()
        changed = _prune(data, now)
        entry = data["targets"].setdefault(t, {"hosts": {}})
        known = entry.setdefault("hosts", {})
        total = sum(len((v or {}).get("hosts") or {}) for v in data["targets"].values())
        for raw in hosts or []:
            h = normalize_host(raw.get("host") if isinstance(raw, dict) else raw)
            if not is_candidate_host(h, t):
                continue
            rec = known.get(h)
            if rec:
                # Refresh at most hourly — no disk write per request.
                if now - float(rec.get("last") or 0) > 3600:
                    rec["last"] = now
                    rec["count"] = int(rec.get("count") or 0) + 1
                    changed = True
                continue
            if len(known) >= MAX_PER_TARGET or total >= MAX_TOTAL:
                continue
            known[h] = {"first": now, "last": now, "count": 1}
            total += 1
            added.append(h)
            changed = True
        if not known:
            data["targets"].pop(t, None)
        if changed:
            try:
                _save_unlocked(data)
            except Exception as e:
                print(f"[Gateway Guard WARNING] companion hosts save failed: {e}", flush=True)
    return added


def companions_for(target: str) -> list[str]:
    t = normalize_host(target)
    with _lock:
        data = _load_unlocked()
        now = time.time()
        hosts = ((data["targets"].get(t) or {}).get("hosts")) or {}
        return sorted(h for h, r in hosts.items() if now - float((r or {}).get("last") or 0) <= TTL_SEC)


def _row_monitored(row: dict) -> bool:
    if bool(row.get("block_site")):
        return False  # blocked site: page never loads, and companions must not inherit Block
    return bool(row.get("monitored")) or str(row.get("status") or "").upper() in ("MONITORED", "ACTIVE")


def merge_into_targets(targets: list) -> list:
    """Return ``targets`` plus monitor-only companion rows for still-Monitored Targets.

    Companions follow their Target: Target removed / Monitor OFF → companions drop out.
    A companion already covered by any admin Target is skipped (admin row wins).
    """
    if not isinstance(targets, list) or not targets:
        return targets
    with _lock:
        data = _load_unlocked()
    stored = data.get("targets") or {}
    if not stored:
        return targets
    admin_domains = [
        normalize_host(r.get("domain")) for r in targets if isinstance(r, dict) and normalize_host(r.get("domain"))
    ]
    now = time.time()
    out = list(targets)
    added: set[str] = set()
    for row in targets:
        if not isinstance(row, dict) or row.get("companion_of") or not _row_monitored(row):
            continue
        d = normalize_host(row.get("domain"))
        if not d:
            continue
        # Stored under the page host; the admin row may be the parent (x.com covers chat.x.com).
        for t_key, entry in stored.items():
            if not _covered_by(t_key, d):
                continue
            for h, r in ((entry or {}).get("hosts") or {}).items():
                if h in added or now - float((r or {}).get("last") or 0) > TTL_SEC:
                    continue
                if any(_covered_by(h, a) for a in admin_domains):
                    continue
                if not is_candidate_host(h, d):
                    continue
                added.add(h)
                out.append({
                    "domain": h,
                    "platform_name": row.get("platform_name") or d,
                    "monitored": True,
                    "block_site": False,
                    "block_app": False,
                    "apps_monitor_enabled": False,
                    "host_role": "",
                    # Same platform_name → same upload family (no parent_id: backend id types vary).
                    "companion_of": d,
                })
    return out
