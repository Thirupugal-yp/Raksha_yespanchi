from __future__ import annotations

# Guard rules are enforced only from admin-created rule patterns (no built-in checksum detectors).

"""Browser extension that paints a blocked prompt inside the chat page.

The EXE packs this extension, serves it on the local PAC port, and force-installs
it into Chromium browsers. The page asks this process before Send. A block never
reaches the site, so the site stream does not have to be faked. The proxy remains
the backstop when the extension is not installed.
"""


import hashlib
import base64
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

from agent_config import AGENT_VERSION, GATEWAY_BACKEND_URL, PAC_HTTP_PORT
from agent_http import _http_json
from agent_identity import append_agent_governance_query
from guard_platform import IS_MAC, IS_WIN, data_dir
from guard_regex import compile_guard_regex, rule_hit

_COMPROMISED_EXTENSION_ID = "mipfhcmlcjfhmgldkokdckhndkebkllj"

def extension_source_dir() -> str:
    """Dev tree, the installed EXE folder, the frozen bundle, or the Guard data dir."""
    meipass = getattr(sys, "_MEIPASS", "") or ""
    candidates = [
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "extension")),
        os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "extension"),
        os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "..", "Resources", "extension")),
        os.path.join(meipass, "extension") if meipass else "",
        os.path.join(data_dir(), "extension"),
    ]
    for path in candidates:
        if path and os.path.isfile(os.path.join(path, "manifest.json")):
            return path
    return candidates[0]

def get_extension_version() -> str:
    """Return synchronized extension version matching manifest.json."""
    try:
        m_path = os.path.join(extension_source_dir(), "manifest.json")
        if os.path.isfile(m_path):
            with open(m_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                v = str(data.get("version") or "").strip()
                if v:
                    return v
    except Exception:
        pass
    return "1.5"

EXTENSION_VERSION = get_extension_version()
_sites_lock = threading.Lock()
_sites_cache: tuple[float, list[str]] = (0.0, [])
_blocked_sites_cache: tuple[float, list[str]] = (0.0, [])
_apps_monitor_sites_cache: tuple[float, list[str]] = (0.0, [])
# Target Apps "Block" (block_app): desktop app lock only — independent of website Block.
_blocked_apps_cache: list[str] = []
_domain_platform_map: dict[str, str] = {}
# Last time the backend Target Websites list was applied. While the backend is live it is
# the only source of truth: an extension's storage snapshot (possibly seconds old, or from
# another browser profile) must never overwrite it, or a Block/Unblock flips back and forth.
_backend_targets_ok_at = 0.0
_BACKEND_LIVE_SEC = 30.0


def _pem_path() -> str:
    configured = os.environ.get("GATEWAY_GUARD_EXTENSION_PEM", "").strip()
    if configured:
        return os.path.abspath(os.path.expandvars(os.path.expanduser(configured)))
    if IS_WIN:
        common_pem = os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "Gateway", "Guard", "guard_extension.pem")
        if os.path.isfile(common_pem):
            return common_pem
    data_pem = ""
    try:
        data_pem = os.path.join(data_dir(), "guard_extension.pem")
        if os.path.isfile(data_pem):
            return data_pem
    except Exception:
        data_pem = ""
    # Source checkout only (apps/browser-guard/agent/…). Installed Guard runs from the
    # encrypted bundle where __file__ is virtual and parents[1] resolved to "/" →
    # "Read-only file system: '/.secrets'" on every start.
    try:
        bg_root = Path(__file__).resolve().parents[1]
        if (bg_root / "agent").is_dir() and str(bg_root) not in ("/", ""):
            return os.path.join(str(bg_root), ".secrets", "guard_extension.pem")
    except Exception:
        pass
    return data_pem or os.path.join(os.path.expanduser("~"), ".gateway_guard_extension.pem")


def _crx_path() -> str:
    try:
        d = data_dir()
        if os.access(d, os.W_OK):
            return os.path.join(d, "guard_extension.crx")
    except Exception:
        pass
    bg_root = Path(__file__).resolve().parents[1]
    fallback = os.path.join(str(bg_root), "build", "guard_extension.crx")
    try:
        os.makedirs(os.path.dirname(fallback), exist_ok=True)
    except Exception:
        pass
    return fallback


def _unpacked_dir() -> str:
    override = os.environ.get("GATEWAY_GUARD_UNPACKED_DIR")
    if override:
        return override
    try:
        d = data_dir()
        p = os.path.join(d, "guard_extension")
        os.makedirs(p, exist_ok=True)
        return p
    except Exception:
        bg_root = Path(__file__).resolve().parents[1]
        fallback = os.path.join(str(bg_root), "build", "guard_extension")
        try:
            os.makedirs(fallback, exist_ok=True)
        except Exception:
            pass
        return fallback


def common_extension_dir() -> str:
    """Enterprise common extension directory shared across all users without personal profile paths."""
    if IS_WIN:
        base = os.environ.get("ProgramData") or r"C:\ProgramData"
        return os.path.join(base, "Gateway", "Guard", "guard_extension")
    elif sys.platform == "darwin":
        return "/Library/Application Support/Gateway/Guard/guard_extension"
    return os.path.join(data_dir(), "guard_extension")


def _upload_verdicts_path() -> str:
    """MitM writes per-upload verdicts here; extension ask() reads them when page bytes are missing."""
    return os.path.join(data_dir(), "upload_verdicts.json")


def _norm_upload_fname(name: str) -> str:
    n = (name or "").strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
    return n


# Wait for MitM upload extract/verdict — hang-agent safety only (same order as
# extension _FILE_PREDICT_WAIT_MS). Never a short poll that misses big-file OCR.
_MITM_VERDICT_WAIT_S = 24 * 60 * 60.0


def lookup_mitm_upload_verdict(
    host: str,
    file_name: str,
    size: int | None = None,
    *,
    wait_s: float = 0.0,
    sha256: str | None = None,
    uid: str | None = None,
) -> dict | None:
    """Use MitM's already-scanned upload verdict when the extension has no readable File bytes.

    Claude / some SPAs upload via network before the page exposes bytes to the extension.
    MitM still saw the PDF and wrote upload_verdicts.json — prefer that over false
    Verification Failed so Prompt Logs match Gemini (Blocked/Warned/Allowed).

    Match order: sha256 / uid (exact) → same admin target family + name/size.
    Broad TLD roots (google.com) are NOT used — that cross-bound parallel Google tabs.
    """
    path = _upload_verdicts_path()
    want = _norm_upload_fname(file_name)
    want_sha = str(sha256 or "").strip().lower()
    want_uid = str(uid or "").strip()
    if not want and not want_sha and not want_uid:
        return None
    clean_h = _normalize_host_domain(host)
    if clean_h.startswith("www."):
        clean_h = clean_h[4:]
    size_n = int(size) if size is not None else None
    deadline = time.time() + max(0.0, float(wait_s or 0.0))
    ttl = 15 * 60.0

    family: set[str] = set()
    if clean_h:
        family.add(clean_h)
        try:
            from uploads_detect import upload_domain_aliases

            for a in upload_domain_aliases(clean_h) or []:
                aa = _normalize_host_domain(str(a or ""))
                if aa.startswith("www."):
                    aa = aa[4:]
                if aa:
                    family.add(aa)
        except Exception:
            pass

    def _hosts_match(item_dom: str) -> bool:
        d = _normalize_host_domain(item_dom)
        if d.startswith("www."):
            d = d[4:]
        if not d or not clean_h:
            return False
        if d == clean_h or clean_h.endswith("." + d) or d.endswith("." + clean_h):
            return True
        if d in family:
            return True
        for a in family:
            if d == a or d.endswith("." + a) or a.endswith("." + d):
                return True
        return False

    while True:
        best = None
        best_score = -1
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as fh:
                    items = json.load(fh)
                if not isinstance(items, list):
                    items = []
            else:
                items = []
        except Exception:
            items = []
        now = time.time()
        for item in reversed(items):
            if not isinstance(item, dict):
                continue
            try:
                ts = float(item.get("ts") or 0)
            except Exception:
                ts = 0.0
            if now - ts > ttl:
                continue
            ver = str(item.get("verdict") or "").strip()
            if ver.lower() in ("", "unchecked"):
                continue
            item_sha = str(item.get("sha256") or "").strip().lower()
            item_uid = str(item.get("uid") or "").strip()
            # Strong identity — host family still required so a recycled hash cannot jump sites.
            if want_sha and item_sha and want_sha == item_sha and _hosts_match(str(item.get("domain") or "")):
                return item
            if want_uid and item_uid and want_uid == item_uid and _hosts_match(str(item.get("domain") or "")):
                return item
            if not want:
                continue
            if not _hosts_match(str(item.get("domain") or "")):
                continue
            iname = _norm_upload_fname(str(item.get("name") or ""))
            if iname != want:
                continue
            try:
                isize = int(item.get("size") or 0)
            except Exception:
                isize = 0
            # Allow tiny size drift (multipart padding / trailing newline).
            if size_n and isize and abs(isize - size_n) > 8:
                continue
            score = 2 if (size_n and isize and abs(isize - size_n) <= 8) else 1
            if score > best_score:
                best = item
                best_score = score
        if best is not None:
            return best
        if time.time() >= deadline:
            return None
        time.sleep(0.12)


def lookup_mitm_upload_extract(sha256_hex: str) -> str:
    """Reuse MitM's type-based extract for the same file bytes, if the sidecar is still fresh."""
    digest = str(sha256_hex or "").strip().lower()
    if len(digest) != 64:
        return ""
    path = os.path.join(os.path.dirname(_upload_verdicts_path()), "upload_extracts", digest + ".txt")
    try:
        if not os.path.isfile(path):
            return ""
        if time.time() - os.path.getmtime(path) > 60 * 60:
            return ""
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = (fh.read() or "").strip()
        if not text or text.startswith("[UNSCANNED") or "[EXTRACT FAILED]" in text:
            return ""
        return text
    except Exception:
        return ""


def _reuse_mitm_extract(raw_b: bytes) -> str:
    if not raw_b:
        return ""
    try:
        return lookup_mitm_upload_extract(hashlib.sha256(raw_b).hexdigest())
    except Exception:
        return ""


def _normalize_host_domain(value: str) -> str:
    """Normalize a hostname, URL, or host:port while preserving IPv6 literals."""
    from urllib.parse import urlsplit

    raw = str(value or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        try:
            raw = urlsplit(raw).hostname or ""
        except ValueError:
            return ""
    else:
        raw = raw.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
        if raw.startswith("[") and "]" in raw:
            raw = raw[1:raw.index("]")]
        elif raw.count(":") == 1:
            host, port = raw.rsplit(":", 1)
            if port.isdigit():
                raw = host
    raw = re.sub(r"^[*@.]+", "", raw)
    if raw.startswith("www."):
        raw = raw[4:]
    raw = re.sub(r"^[*@.]+", "", raw).rstrip(".")
    return raw


def host_monitored(host: str, domains: list[str]) -> bool:
    host = _normalize_host_domain(host)
    if not host:
        return False
    for domain in domains:
        d = _normalize_host_domain(str(domain or "").lstrip("*."))
        if not d:
            continue
        if host == d or host.endswith("." + d):
            return True
    return False


def is_internal_host(host: str) -> bool:
    """Check if host is internal/localhost/private network or the Unifai portal itself."""
    h = _normalize_host_domain(host)
    if not h or h in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    if h.endswith(".local") or h.endswith(".internal") or h.endswith(".lan") or h.endswith(".home") or h.endswith(".corp"):
        return True
    import ipaddress
    try:
        ip = ipaddress.ip_address(h)
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified:
            return True
    except Exception:
        pass
    backend = GATEWAY_BACKEND_URL or ""
    if backend:
        b_host = _normalize_host_domain(backend)
        if b_host and (h == b_host or h.endswith("." + b_host)):
            return True
    server_dom = os.environ.get("SERVER_DOMAIN") or ""
    if server_dom:
        s_host = _normalize_host_domain(server_dom)
        if s_host and (h == s_host or h.endswith("." + s_host)):
            return True
    return False


# Admin Target add/remove must apply within ~1s on browser + desktop apps.
# Push (policy event → refresh_now) updates these instantly; the TTL is only a safety net.
_TARGETS_FRESH_SEC = 60.0
_TARGETS_STALE_SEC = 7 * 24 * 3600.0  # any cached copy beats a blocking network call
_targets_refresh_lock = threading.Lock()
_targets_refreshing = False


def _apply_targets_payload(data: dict, now: float) -> list[str]:
    """Parse targets API JSON into memory + disk cache. Returns host list."""
    global _sites_cache, _blocked_sites_cache, _apps_monitor_sites_cache, _domain_platform_map
    hosts: list[str] = []
    b_hosts: list[str] = []
    apps_hosts: list[str] = []
    ba_hosts: list[str] = []
    platform_map: dict[str, str] = {}
    rows = data.get("targets") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    for row in rows:
        if not isinstance(row, dict):
            continue
        # Never treat DLP/rule "action" strings as Target toggles (false SITE BLOCK).
        is_mon = bool(row.get("monitored")) or str(row.get("status") or "").upper() in (
            "MONITORED",
            "ACTIVE",
        )
        if "block_site" in row:
            is_blk = bool(row.get("block_site"))  # explicit admin toggle wins (same as MitM)
        else:
            is_blk = str(row.get("status") or "").upper() == "BLOCKED"
        # Apps Monitor: default OFF when key missing (admin must enable).
        is_apps = bool(row.get("apps_monitor_enabled")) if "apps_monitor_enabled" in row else False
        domain = _normalize_host_domain(str(row.get("domain") or "").lstrip("*."))
        if not domain:
            continue
        if is_apps and domain not in apps_hosts:
            apps_hosts.append(domain)
        if bool(row.get("block_app")) and domain not in ba_hosts:
            ba_hosts.append(domain)
        if not is_mon and not is_blk:
            plat = str(row.get("platform_name") or "").strip()
            if plat and is_apps:
                platform_map[domain] = plat
            continue
        if domain not in hosts:
            hosts.append(domain)
        if is_blk and domain not in b_hosts:
            b_hosts.append(domain)
        plat = str(row.get("platform_name") or "").strip()
        if plat:
            platform_map[domain] = plat
    disk_cache_file = os.path.join(data_dir(), "targets_cache.json")
    # Raw backend reply for the MitM worker: on a policy wake it applies this local copy
    # at once (Block / Unblock in ~ms) instead of waiting on its own backend round trip.
    try:
        payload_file = os.path.join(data_dir(), "targets_payload.json")
        tmp_payload = payload_file + ".tmp"
        with open(tmp_payload, "w", encoding="utf-8") as f:
            json.dump({"fetched_at": now, "data": data}, f)
        os.replace(tmp_payload, payload_file)
    except Exception:
        pass
    global _backend_targets_ok_at, _blocked_apps_cache
    with _sites_lock:
        _sites_cache = (now, hosts)
        _blocked_sites_cache = (now, b_hosts)
        _apps_monitor_sites_cache = (now, apps_hosts)
        _blocked_apps_cache = list(ba_hosts)
        _domain_platform_map = platform_map
        _backend_targets_ok_at = time.time()
    try:
        with open(disk_cache_file, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "hosts": hosts,
                    "blocked_hosts": b_hosts,
                    "apps_monitor_hosts": apps_hosts,
                    "blocked_app_hosts": ba_hosts,
                    "platform_map": platform_map,
                },
                f,
            )
    except Exception:
        pass
    return list(hosts)


def _fetch_targets_from_backend() -> bool:
    """Background/sync refresh of Target Websites. Returns True on success."""
    from agent_http import _http_get_text

    body = ""
    candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
    seen_urls = set()
    for base in candidates:
        if base in seen_urls:
            continue
        seen_urls.add(base)
        body = _http_get_text(
            append_agent_governance_query(f"{base}/api/browser-ai/targets"),
            "application/json",
            timeout=15,
        ) or ""
        if "targets" not in body:
            body = _http_get_text(
                f"{base}/api/browser-ai/targets",
                "application/json",
                timeout=15,
            ) or ""
        if "targets" in body:
            break
    try:
        data = json.loads(body) if body else {}
    except Exception:
        data = {}
    if not isinstance(data, dict) or "targets" not in data:
        return False
    _apply_targets_payload(data, time.time())
    # Keep Target Apps DB catalog domains/aliases aligned with the agent.
    try:
        from desktop_ai_catalog import apply_gateway_target_apps_catalog

        # Optional overlay — older prod gateways return 404; keep builtin catalog silently.
        apps_body = ""
        for base in candidates:
            apps_body = _http_get_text(
                append_agent_governance_query(f"{base}/api/browser-ai/target-apps?for=agent"),
                "application/json",
                timeout=10,
                quiet=True,
            ) or ""
            if "apps" not in apps_body:
                apps_body = _http_get_text(
                    f"{base}/api/browser-ai/target-apps?for=agent",
                    "application/json",
                    timeout=10,
                    quiet=True,
                ) or ""
            if "apps" in apps_body:
                break
        apps_data = json.loads(apps_body) if apps_body else {}
        if isinstance(apps_data, dict):
            apply_gateway_target_apps_catalog(apps_data.get("apps"))
    except Exception:
        pass
    return True


def _schedule_targets_refresh() -> None:
    global _targets_refreshing
    with _targets_refresh_lock:
        if _targets_refreshing:
            return
        _targets_refreshing = True

    def _run() -> None:
        global _targets_refreshing
        try:
            _fetch_targets_from_backend()
        finally:
            with _targets_refresh_lock:
                _targets_refreshing = False

    threading.Thread(target=_run, name="targets-refresh", daemon=True).start()


def monitored_hosts() -> list[str]:
    """Domains the gateway monitors. Strictly synchronized live with PostgreSQL Target Websites."""
    global _sites_cache, _blocked_sites_cache, _domain_platform_map

    now = time.time()
    with _sites_lock:
        cached_at, cached = _sites_cache
        # invalidate_policy_caches() sets cached_at=0 — must NOT return stale as SWR
        # or new Target domains lag until background refresh finishes.
        invalidated = cached_at == 0.0
        age = now - cached_at if cached_at else 1e9
        if not invalidated and cached and age < _TARGETS_FRESH_SEC:
            return list(cached)
        # Stale-while-revalidate: never block Send/Predict on a slow backend (normal path).
        if not invalidated and cached and age < _TARGETS_STALE_SEC:
            stale = list(cached)
        elif not invalidated:
            stale = list(cached) if cached else None
        else:
            stale = None

    if stale is not None:
        _schedule_targets_refresh()
        return stale

    if _fetch_targets_from_backend():
        with _sites_lock:
            return list(_sites_cache[1] or [])

    # Backend unreachable (offline startup): read last known DB targets from disk cache
    global _apps_monitor_sites_cache
    disk_cache_file = os.path.join(data_dir(), "targets_cache.json")
    hosts: list[str] = []
    b_hosts: list[str] = []
    with _sites_lock:
        if _sites_cache[1]:
            return list(_sites_cache[1])
        if os.path.isfile(disk_cache_file):
            try:
                with open(disk_cache_file, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    hosts = saved.get("hosts", []) or []
                    b_hosts = saved.get("blocked_hosts", []) or []
                    a_hosts = saved.get("apps_monitor_hosts", []) or []
                    _domain_platform_map = saved.get("platform_map", {})
                    # Apps Monitor–only targets must hydrate even when Browser Monitor list is empty.
                    if hosts or a_hosts or b_hosts:
                        _sites_cache = (now, list(hosts))
                        _blocked_sites_cache = (now, list(b_hosts))
                        _apps_monitor_sites_cache = (now, list(a_hosts))
                        return list(hosts)
            except Exception:
                pass
        # Fallback: check Chrome local storage mirror
        chrome_cache_file = os.path.join(data_dir(), "chrome_storage_cache.json")
        if os.path.isfile(chrome_cache_file):
            try:
                with open(chrome_cache_file, "r", encoding="utf-8") as f:
                    c_saved = json.load(f)
                    c_hosts = c_saved.get("cached_sites") or []
                    c_b_hosts = c_saved.get("cached_blocked_sites") or []
                    c_a_hosts = c_saved.get("apps_monitor_hosts") or c_saved.get("cached_apps_monitor_sites") or []
                    for h in c_hosts:
                        d = _normalize_host_domain(str(h).lstrip("*."))
                        if d and d not in hosts:
                            hosts.append(d)
                    for h in c_b_hosts:
                        d = _normalize_host_domain(str(h).lstrip("*."))
                        if d and d not in b_hosts:
                            b_hosts.append(d)
                    a_hosts: list[str] = []
                    for h in c_a_hosts:
                        d = _normalize_host_domain(str(h).lstrip("*."))
                        if d and d not in a_hosts:
                            a_hosts.append(d)
                    if hosts or a_hosts or b_hosts:
                        _sites_cache = (now, list(hosts))
                        _blocked_sites_cache = (now, list(b_hosts))
                        _apps_monitor_sites_cache = (now, list(a_hosts))
                        return list(hosts)
            except Exception:
                pass
        # Fallback: scan disk LevelDB for browser extension local storage
        try:
            scanned = scan_disk_for_browser_extension_storage()
            if scanned.get("cached_sites") or scanned.get("apps_monitor_hosts") or scanned.get("cached_apps_monitor_sites"):
                for h in scanned.get("cached_sites") or []:
                    d = _normalize_host_domain(str(h).lstrip("*."))
                    if d and d not in hosts:
                        hosts.append(d)
                a_hosts2: list[str] = []
                for h in (scanned.get("apps_monitor_hosts") or scanned.get("cached_apps_monitor_sites") or []):
                    d = _normalize_host_domain(str(h).lstrip("*."))
                    if d and d not in a_hosts2:
                        a_hosts2.append(d)
                if hosts or a_hosts2 or b_hosts:
                    _sites_cache = (now, list(hosts))
                    _blocked_sites_cache = (now, list(b_hosts))
                    _apps_monitor_sites_cache = (now, list(a_hosts2))
                    return list(hosts)
        except Exception:
            pass
        _sites_cache = (now, [])
        _blocked_sites_cache = (now, [])
    return []


def invalidate_policy_caches() -> None:
    """Force the next sites/rules read to hit the backend (keeps data for offline fallback)."""
    global _sites_cache, _rules_cache, _apps_monitor_sites_cache
    with _sites_lock:
        _sites_cache = (0.0, _sites_cache[1])
        # Force apps-monitor list to re-pull with targets (new domain Apps toggle).
        try:
            _apps_monitor_sites_cache = (0.0, _apps_monitor_sites_cache[1] if len(_apps_monitor_sites_cache) > 1 else [])
        except Exception:
            _apps_monitor_sites_cache = (0.0, [])
    with _rules_lock:
        _rules_cache = (0.0, _rules_cache[1])


def blocked_hosts() -> list[str]:
    """Return all target domains marked with block_site = True."""
    monitored_hosts()
    with _sites_lock:
        return list(_blocked_sites_cache[1] if len(_blocked_sites_cache) > 1 and _blocked_sites_cache[1] else [])


def blocked_app_hosts() -> list[str]:
    """Domains whose desktop app is locked via Target Apps Block (never the website)."""
    monitored_hosts()
    with _sites_lock:
        if _blocked_apps_cache:
            return list(_blocked_apps_cache)
    try:
        with open(os.path.join(data_dir(), "targets_cache.json"), "r", encoding="utf-8") as f:
            return list(json.load(f).get("blocked_app_hosts") or [])
    except Exception:
        return []


def apps_monitor_hosts() -> list[str]:
    """Domains where desktop AI Apps Monitor is enabled (Target Websites 3rd toggle). Default OFF."""
    global _apps_monitor_sites_cache
    monitored_hosts()
    with _sites_lock:
        return list(_apps_monitor_sites_cache[1] or []) if len(_apps_monitor_sites_cache) > 1 else []


def domain_platform_map() -> dict[str, str]:
    """Target domain → platform_name (admin label) for desktop EXE matching."""
    monitored_hosts()
    with _sites_lock:
        return dict(_domain_platform_map or {})


_rules_lock = threading.Lock()
_rules_cache: tuple[float, list[dict]] = (0.0, [])
_governance_cache: dict = {
    "block_upload": False,
    "block_file_extension": False,
    "file_extension_mode": "block_listed",
    "restricted_file_extensions": "",
    "allowed_file_extensions": "",
    "file_extension_block_message": "",
    "file_extension_target_websites": "none",
    "upload_warning": "",
    "upload_target_websites": "",
    "block_clipboard": False,
    "clipboard_target_websites": "",
    "block_drag_drop": False,
    "drag_drop_target_websites": "",
    "block_download": False,
    "download_target_websites": "",
    "governance_target_websites": "",
    "governance_block_message": "",
    "clipboard_block_message": "",
    "drag_drop_block_message": "",
    "download_block_message": "",
    "block_screenshot": False,
    "screenshot_block_message": "",
    "screenshot_target_websites": "",
    "enforce_corporate_domains": False,
    "corporate_email_domains": "",
    "allowed_workspace_ids": "",
    "corporate_target_websites": "",
    "corporate_block_message": "",
    "enable_ollama_inspection": False,
    "ollama_inspection_target_websites": "",
    "ollama_block_message": "",
    "enable_prompt_optimization": False,
}


def scan_disk_for_browser_extension_storage() -> dict:
    """Scan local Chrome, Edge, and Chromium LevelDB folders for cached extension policy & uninstall keys."""
    result: dict = {}
    import glob
    base_dirs = []
    local_app_data = os.environ.get("LOCALAPPDATA") or ""
    app_data = os.environ.get("APPDATA") or ""
    if local_app_data:
        base_dirs.extend([
            os.path.join(local_app_data, "Google", "Chrome", "User Data"),
            os.path.join(local_app_data, "Microsoft", "Edge", "User Data"),
            os.path.join(local_app_data, "BraveSoftware", "Brave-Browser", "User Data"),
        ])
    if app_data:
        base_dirs.append(os.path.join(app_data, "Opera Software", "Opera Stable"))
    # macOS Chromium profiles (same LevelDB key shapes as Windows)
    if sys.platform == "darwin":
        mac_support = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
        base_dirs.extend([
            os.path.join(mac_support, "Google", "Chrome"),
            os.path.join(mac_support, "Google", "Chrome Canary"),
            os.path.join(mac_support, "Microsoft Edge"),
            os.path.join(mac_support, "BraveSoftware", "Brave-Browser"),
            os.path.join(mac_support, "Chromium"),
            os.path.join(mac_support, "Arc", "User Data"),
        ])

    ldb_files = []
    for udir in base_dirs:
        if os.path.isdir(udir):
            for pattern in (
                os.path.join(udir, "*", "Local Extension Settings", "*oicojccnbnkbgpnmcajehnbomjmcdhgb*", "*.log"),
                os.path.join(udir, "*", "Local Extension Settings", "*oicojccnbnkbgpnmcajehnbomjmcdhgb*", "*.ldb"),
                os.path.join(udir, "*", "Local Extension Settings", "*", "*.log"),
                os.path.join(udir, "*", "Local Extension Settings", "*", "*.ldb"),
            ):
                for fpath in glob.glob(pattern):
                    if fpath not in ldb_files:
                        ldb_files.append(fpath)

    for lf in ldb_files[:60]:
        try:
            with open(lf, "rb") as f:
                content = f.read(2_000_000)
            if b"cached_sites" in content and "cached_sites" not in result:
                m = re.search(rb'cached_sites[^\w\[]+(\[[^\]]+\])', content)
                if m:
                    try:
                        arr = json.loads(m.group(1).decode("utf-8", errors="ignore"))
                        if isinstance(arr, list) and arr:
                            result["cached_sites"] = arr
                    except Exception:
                        pass
            if b"apps_monitor_hosts" in content and "apps_monitor_hosts" not in result:
                m = re.search(rb'apps_monitor_hosts[^\w\[]+(\[[^\]]+\])', content)
                if m:
                    try:
                        arr = json.loads(m.group(1).decode("utf-8", errors="ignore"))
                        if isinstance(arr, list) and arr:
                            result["apps_monitor_hosts"] = arr
                    except Exception:
                        pass
            if b"cached_apps_monitor_sites" in content and "apps_monitor_hosts" not in result:
                m = re.search(rb'cached_apps_monitor_sites[^\w\[]+(\[[^\]]+\])', content)
                if m:
                    try:
                        arr = json.loads(m.group(1).decode("utf-8", errors="ignore"))
                        if isinstance(arr, list) and arr:
                            result["apps_monitor_hosts"] = arr
                    except Exception:
                        pass
            if b"cached_rules" in content and "cached_rules" not in result:
                m = re.search(rb'cached_rules[^\w\[]+(\[[^\]]+\])', content)
                if m:
                    try:
                        arr = json.loads(m.group(1).decode("utf-8", errors="ignore"))
                        if isinstance(arr, list) and arr:
                            result["cached_rules"] = arr
                    except Exception:
                        pass
            for k in ("company_key_hash", "common_key_hash", "agent_key_hash", "daily_key_hash"):
                if k not in result and k.encode("ascii") in content:
                    km = re.search(rf'{k}[^\"]*\"([a-f0-9]{{64}})\"'.encode("ascii"), content, re.IGNORECASE)
                    if km:
                        val = km.group(1).decode("ascii")
                        result[k] = val
                        if k in ("company_key_hash", "common_key_hash"):
                            result["company_key_hash"] = val
                            result["common_key_hash"] = val
                        if k in ("agent_key_hash", "daily_key_hash"):
                            result["agent_key_hash"] = val
                            result["daily_key_hash"] = val
            if result.get("cached_sites") and result.get("company_key_hash") and result.get("agent_key_hash"):
                break
        except Exception:
            continue
    return result


def ingest_chrome_storage(data: dict) -> None:
    """Store Chrome extension local storage snapshot in agent memory and persistent disk files."""
    if not isinstance(data, dict) or not data:
        return
    import time
    now = time.time()
    from guard_platform import data_dir
    d_dir = data_dir()

    # 1. Save full Chrome local storage mirror
    chrome_storage_file = os.path.join(d_dir, "chrome_storage_cache.json")
    try:
        with open(chrome_storage_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass

    # Backend reachable → it alone decides Target / Block / rules / controls. The
    # extension snapshot only seeds the caches while Guard is offline.
    backend_live = (time.time() - _backend_targets_ok_at) < _BACKEND_LIVE_SEC

    # 2. Extract and update target domains & blocked sites
    sites = data.get("cached_sites")
    b_sites = data.get("cached_blocked_sites")
    a_sites = data.get("apps_monitor_hosts") or data.get("cached_apps_monitor_sites")
    if not backend_live and isinstance(sites, list) and sites:
        h_list = []
        for s in sites:
            norm = _normalize_host_domain(str(s).lstrip("*."))
            if norm and norm not in h_list:
                h_list.append(norm)
        b_list = []
        if isinstance(b_sites, list):
            for s in b_sites:
                norm = _normalize_host_domain(str(s).lstrip("*."))
                if norm and norm not in b_list:
                    b_list.append(norm)
        a_list = []
        if isinstance(a_sites, list):
            for s in a_sites:
                norm = _normalize_host_domain(str(s).lstrip("*."))
                if norm and norm not in a_list:
                    a_list.append(norm)
        with _sites_lock:
            global _sites_cache, _blocked_sites_cache, _apps_monitor_sites_cache
            _sites_cache = (now, h_list)
            _blocked_sites_cache = (now, b_list)
            if a_list:
                _apps_monitor_sites_cache = (now, a_list)
        try:
            with open(os.path.join(d_dir, "targets_cache.json"), "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "hosts": h_list,
                        "blocked_hosts": b_list,
                        "apps_monitor_hosts": a_list,
                        "platform_map": _domain_platform_map,
                    },
                    f,
                    indent=2,
                )
        except Exception:
            pass
        try:
            from agent_pac_content import build_pac_from_targets, write_local_pac
            from agent_config import PROXY_ADDR
            # Never re-arm fail-closed Target PAC while MitM is down — that breaks
            # ChatGPT/Claude/Copilot websites during EXE/network/server outages.
            proxy_up = True
            try:
                from agent_desktop_apps import _proxy_listening

                proxy_up = bool(_proxy_listening())
            except Exception:
                proxy_up = True
            if not proxy_up:
                from agent_pac_orchestration import pac_fail_open_direct

                pac_fail_open_direct("policy refresh while local proxy down")
            else:
                pac = build_pac_from_targets(PROXY_ADDR)
                if pac:
                    write_local_pac(pac)
        except Exception:
            pass

    # 3. Extract and update DLP rules
    rules = data.get("cached_rules")
    if not backend_live and isinstance(rules, list) and rules:
        active_rules = []
        for r in rules:
            if isinstance(r, dict) and r.get("active") is not False:
                pat = str(r.get("pattern") or "").strip()
                if pat:
                    active_rules.append({
                        "id": str(r.get("id") or ""),
                        "name": str(r.get("name") or ""),
                        "pattern": pat,
                        "action": str(r.get("action") or "BLOCK"),
                        "warning_message": str(r.get("warning_message") or ""),
                        "description": str(r.get("description") or ""),
                    })
        if active_rules:
            with _rules_lock:
                global _rules_cache
                _rules_cache = (now, active_rules)
            try:
                with open(os.path.join(d_dir, "rules_cache.json"), "w", encoding="utf-8") as f:
                    json.dump(active_rules, f, indent=2)
            except Exception:
                pass

    # 4. Extract and update governance settings
    global _governance_cache
    gov_keys = (
        "block_upload", "upload_warning", "upload_target_websites",
        "file_extension_mode", "restricted_file_extensions", "allowed_file_extensions",
        "block_file_extension", "file_extension_block_message", "file_extension_target_websites",
        "block_clipboard", "clipboard_target_websites", "clipboard_block_message",
        "block_drag_drop", "drag_drop_target_websites", "drag_drop_block_message",
        "block_download", "download_target_websites", "download_block_message",
        "block_screenshot", "screenshot_block_message", "screenshot_target_websites",
        "enforce_corporate_domains", "corporate_email_domains", "allowed_workspace_ids",
        "corporate_target_websites", "corporate_block_message",
        "governance_target_websites", "governance_block_message",
        "enable_ollama_inspection", "ollama_inspection_target_websites", "ollama_block_message",
        "enable_prompt_optimization",
    )
    has_gov = False
    for k in gov_keys:
        if not backend_live and k in data:
            has_gov = True
            _governance_cache[k] = data[k]
    if has_gov:
        try:
            with open(os.path.join(d_dir, "governance_cache.json"), "w", encoding="utf-8") as f:
                json.dump(_governance_cache, f, indent=2)
        except Exception:
            pass

    # 5. Extract uninstall keys
    if data.get("uninstall_key_configured") or data.get("company_key_hash") or data.get("agent_key_hash") or data.get("common_key_hash") or data.get("daily_key_hash"):
        try:
            cache_file = os.path.join(d_dir, "cached_uninstall_keys.json")
            existing = {}
            if os.path.isfile(cache_file):
                try:
                    with open(cache_file, "r", encoding="utf-8") as ef:
                        existing = json.load(ef)
                except Exception:
                    pass
            existing["uninstall_key_configured"] = bool(data.get("uninstall_key_configured"))
            if data.get("uninstall_key_rotated_at"):
                existing["rotated_at"] = data.get("uninstall_key_rotated_at")
            c_key = data.get("company_key_hash") or data.get("common_key_hash")
            if c_key:
                existing["company_key_hash"] = c_key
                existing["common_key_hash"] = c_key
            d_key = data.get("agent_key_hash") or data.get("daily_key_hash")
            if d_key:
                existing["agent_key_hash"] = d_key
                existing["daily_key_hash"] = d_key
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(existing, f, indent=2)
        except Exception:
            pass

    print("[Gateway Guard] Synced & persisted policies from Chrome local storage.")


def get_cached_chrome_storage() -> dict:
    from guard_platform import data_dir
    d_dir = data_dir()
    cache_file = os.path.join(d_dir, "chrome_storage_cache.json")
    if os.path.isfile(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    hosts = monitored_hosts()
    b_hosts = blocked_hosts()
    a_hosts = apps_monitor_hosts()
    rules = dynamic_rules()
    gov = get_governance_controls()
    res = {
        "cached_sites": hosts,
        "cached_blocked_sites": b_hosts,
        "apps_monitor_hosts": a_hosts,
        "cached_apps_monitor_sites": a_hosts,
        "cached_rules": rules,
        "last_sync": time.time(),
    }
    res.update(gov)
    return res


def get_governance_controls() -> dict:
    """Return live data governance settings (clipboard, drag-drop, download)."""
    global _governance_cache
    # Ensure cache is refreshed by calling dynamic_rules() if empty or old
    try:
        dynamic_rules()
    except Exception:
        pass
    if not any(_governance_cache.values()):
        disk_gov_file = os.path.join(data_dir(), "governance_cache.json")
        if os.path.isfile(disk_gov_file):
            try:
                with open(disk_gov_file, "r", encoding="utf-8") as gf:
                    _governance_cache.update(json.load(gf))
            except Exception:
                pass
        elif os.path.isfile(os.path.join(data_dir(), "chrome_storage_cache.json")):
            try:
                with open(os.path.join(data_dir(), "chrome_storage_cache.json"), "r", encoding="utf-8") as cf:
                    c_data = json.load(cf)
                    for k in _governance_cache:
                        if k in c_data:
                            _governance_cache[k] = c_data[k]
            except Exception:
                pass
    return dict(_governance_cache)


# Push updates instantly; serve cache to the extension without ever blocking on the network
# (a >90s-old cache used to make /extension/rules wait ~3s on a live backend fetch).
_RULES_FRESH_SEC = 60.0
_RULES_STALE_SEC = 7 * 24 * 3600.0
_rules_refresh_lock = threading.Lock()
_rules_refreshing = False


_rules_has_ai_bot = False  # backend has AI Guard Bot rules (same flag the proxy reads)


def has_ai_bot_rules() -> bool:
    """True when the backend has AI Guard Bot rules (files must also go to the backend)."""
    try:
        dynamic_rules()
    except Exception:
        pass
    return bool(_rules_has_ai_bot)


def _parse_rules_payload(data: dict) -> list[dict]:
    """Extract active rules + governance toggles from rules API JSON."""
    global _governance_cache, _rules_has_ai_bot
    active_rules: list[dict] = []
    raw_rules = data.get("rules") or []
    try:
        _rules_has_ai_bot = bool(data.get("has_ai_bot")) or any(
            isinstance(r, dict)
            and r.get("active") is not False
            and "bot" in str(r.get("rule_type") or "").lower()
            for r in raw_rules
        )
    except Exception:
        pass
    for r in raw_rules:
        if isinstance(r, dict) and r.get("active") is not False:
            pattern = str(r.get("pattern") or "").strip()
            if pattern:
                active_rules.append({
                    "id": str(r.get("id") or ""),
                    "name": str(r.get("name") or ""),
                    "pattern": pattern,
                    "action": str(r.get("action") or "BLOCK"),
                    "warning_message": str(r.get("warning_message") or ""),
                    "description": str(r.get("description") or ""),
                })
    if any(k in data for k in _GOVERNANCE_PAYLOAD_KEYS):
        # Master switch off (enabled=false) turns every Browser Settings control off.
        on = data.get("enabled") is not False
        _governance_cache = {
            "block_upload": on and bool(data.get("block_upload")),
            "upload_warning": str(data.get("upload_warning") or ""),
            "upload_target_websites": str(data.get("upload_target_websites") or ""),
            "file_extension_mode": str(data.get("file_extension_mode") or "block_listed"),
            "restricted_file_extensions": str(data.get("restricted_file_extensions") or ""),
            "allowed_file_extensions": str(data.get("allowed_file_extensions") or ""),
            "block_file_extension": on and bool(data.get("block_file_extension")),
            "file_extension_block_message": str(data.get("file_extension_block_message") or ""),
            "file_extension_target_websites": str(data.get("file_extension_target_websites") or ""),
            "block_clipboard": on and bool(data.get("block_clipboard")),
            "clipboard_target_websites": str(data.get("clipboard_target_websites") or ""),
            "block_drag_drop": on and bool(data.get("block_drag_drop")),
            "drag_drop_target_websites": str(data.get("drag_drop_target_websites") or ""),
            "block_download": on and bool(data.get("block_download")),
            "download_target_websites": str(data.get("download_target_websites") or ""),
            "governance_target_websites": str(data.get("governance_target_websites") or ""),
            "governance_block_message": str(data.get("governance_block_message") or ""),
            "clipboard_block_message": str(data.get("clipboard_block_message") or ""),
            "drag_drop_block_message": str(data.get("drag_drop_block_message") or ""),
            "download_block_message": str(data.get("download_block_message") or ""),
            "block_screenshot": on and bool(data.get("block_screenshot")),
            "screenshot_block_message": str(data.get("screenshot_block_message") or ""),
            "screenshot_target_websites": str(data.get("screenshot_target_websites") or ""),
            "enforce_corporate_domains": on and bool(data.get("enforce_corporate_domains")),
            "corporate_email_domains": str(data.get("corporate_email_domains") or ""),
            "allowed_workspace_ids": str(data.get("allowed_workspace_ids") or ""),
            "corporate_target_websites": str(data.get("corporate_target_websites") or ""),
            "corporate_block_message": str(data.get("corporate_block_message") or ""),
            "enable_ollama_inspection": on and bool(data.get("enable_ollama_inspection")),
            "ollama_inspection_target_websites": str(data.get("ollama_inspection_target_websites") or ""),
            "ollama_block_message": str(data.get("ollama_block_message") or ""),
            "enable_prompt_optimization": on and bool(data.get("enable_prompt_optimization")),
        }
    return active_rules


# Any of these in a /rules payload means the backend sent Browser Settings (refresh the cache).
_GOVERNANCE_PAYLOAD_KEYS = (
    "enabled", "block_upload", "block_file_extension", "block_clipboard", "block_drag_drop",
    "block_download", "block_screenshot", "enforce_corporate_domains", "enable_ollama_inspection",
    "enable_prompt_optimization",
)


def _persist_rules_cache(active_rules: list[dict], now: float) -> None:
    global _rules_cache
    disk_rules_file = os.path.join(data_dir(), "rules_cache.json")
    disk_gov_file = os.path.join(data_dir(), "governance_cache.json")
    with _rules_lock:
        _rules_cache = (now, active_rules)
    try:
        with open(disk_rules_file, "w", encoding="utf-8") as f:
            json.dump(active_rules, f, indent=2)
    except Exception:
        pass
    try:
        with open(disk_gov_file, "w", encoding="utf-8") as gf:
            json.dump(_governance_cache, gf, indent=2)
    except Exception:
        pass


def _fetch_rules_from_backend() -> bool:
    from agent_http import _http_json

    candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
    seen_urls = set()
    for base in candidates:
        if base in seen_urls:
            continue
        seen_urls.add(base)
        try:
            code, data = _http_json("GET", append_agent_governance_query(f"{base}/api/browser-ai/rules"), timeout=15)
            if code != 200 or not isinstance(data, dict):
                code, data = _http_json("GET", f"{base}/api/browser-ai/rules", timeout=15)
            if code == 200 and isinstance(data, dict):
                active_rules = _parse_rules_payload(data)
                _persist_rules_cache(active_rules, time.time())
                return True
        except Exception:
            pass
    return False


def _schedule_rules_refresh() -> None:
    global _rules_refreshing
    with _rules_refresh_lock:
        if _rules_refreshing:
            return
        _rules_refreshing = True

    def _run() -> None:
        global _rules_refreshing
        try:
            _fetch_rules_from_backend()
        finally:
            with _rules_refresh_lock:
                _rules_refreshing = False

    threading.Thread(target=_run, name="rules-refresh", daemon=True).start()


_CANON_LOG_ACTIONS = {
    "block": "Blocked", "blocked": "Blocked",
    "redact": "Redacted", "redacted": "Redacted",
    "warn": "Warned", "warned": "Warned", "alert": "Warned",
    "allow": "Allowed", "allowed": "Allowed",
    "verification failed": "Verification Failed",
    "bot answered": "Bot Answered",
}


def canonical_log_action(action: str) -> str:
    """Backend action -> Prompt Log label. Unknown multi-word labels keep their own casing."""
    raw = str(action or "").strip()
    return _CANON_LOG_ACTIONS.get(raw.lower(), raw)


_RULE_ACTION_RANK = {"BLOCK": 3, "REDACT": 2, "WARN": 1}


def normalize_rule_action(action) -> str:
    """Canonical rule action: BLOCK / REDACT / WARN / ALLOW (unknown fails safe to BLOCK)."""
    a = str(action or "").strip().upper()
    if a in ("REDACT", "REDACTED", "MASK", "MASKED"):
        return "REDACT"
    if a in ("WARN", "WARNED", "WARNING", "ALERT"):
        return "WARN"
    if a in ("ALLOW", "ALLOWED", "PASS", "LOG", "LOG_ONLY"):
        return "ALLOW"
    return "BLOCK"


def rule_action_rank(action) -> int:
    return _RULE_ACTION_RANK.get(normalize_rule_action(action), 0) if action else 0


def rules_by_priority(rules: list[dict]) -> list[dict]:
    """Rules in decision order (BLOCK, REDACT, WARN); ALLOW rules are dropped."""
    out = [r for r in (rules or []) if normalize_rule_action(r.get("action")) != "ALLOW"]
    return sorted(out, key=lambda r: -rule_action_rank(r.get("action") or "BLOCK"))


def dynamic_rules() -> list[dict]:
    """Fetch live DLP rules directly from the Gateway backend / PostgreSQL DB."""
    global _rules_cache
    now = time.time()
    with _rules_lock:
        cached_at, cached = _rules_cache
        age = now - cached_at if cached_at else 1e9
        if cached is not None and age < _RULES_FRESH_SEC:
            return list(cached)
        stale = list(cached) if cached is not None and age < _RULES_STALE_SEC else None

    if stale is not None:
        _schedule_rules_refresh()
        return stale

    if _fetch_rules_from_backend():
        with _rules_lock:
            return list(_rules_cache[1] or [])

    active_rules: list[dict] = []
    disk_rules_file = os.path.join(data_dir(), "rules_cache.json")
    disk_gov_file = os.path.join(data_dir(), "governance_cache.json")
    with _rules_lock:
        if _rules_cache[1]:
            return list(_rules_cache[1])
        if os.path.isfile(disk_rules_file):
            try:
                with open(disk_rules_file, "r", encoding="utf-8") as f:
                    active_rules = json.load(f)
                if active_rules:
                    _rules_cache = (now, active_rules)
            except Exception:
                pass
        # Fallback to Chrome local storage mirror
        if not active_rules:
            chrome_cache_file = os.path.join(data_dir(), "chrome_storage_cache.json")
            if os.path.isfile(chrome_cache_file):
                try:
                    with open(chrome_cache_file, "r", encoding="utf-8") as f:
                        c_saved = json.load(f)
                        c_rules = c_saved.get("cached_rules") or []
                        for r in c_rules:
                            if isinstance(r, dict) and r.get("pattern"):
                                active_rules.append(r)
                        if active_rules:
                            _rules_cache = (now, active_rules)
                except Exception:
                    pass
        # Fallback to scanning disk LevelDB
        if not active_rules:
            try:
                scanned = scan_disk_for_browser_extension_storage()
                if scanned.get("cached_rules"):
                    active_rules = scanned["cached_rules"]
                    _rules_cache = (now, active_rules)
            except Exception:
                pass

        # Load cached governance offline
        if os.path.isfile(disk_gov_file):
            try:
                with open(disk_gov_file, "r", encoding="utf-8") as gf:
                    _governance_cache.update(json.load(gf))
            except Exception:
                pass
        elif os.path.isfile(os.path.join(data_dir(), "chrome_storage_cache.json")):
            try:
                with open(os.path.join(data_dir(), "chrome_storage_cache.json"), "r", encoding="utf-8") as cf:
                    c_data = json.load(cf)
                    for k in _governance_cache:
                        if k in c_data:
                            _governance_cache[k] = c_data[k]
            except Exception:
                pass

        if active_rules:
            return active_rules
        _rules_cache = (now, [])
    return []


# --- Guard Rule regex: one translation for agent, MitM proxy and extension ----------
# Rules are saved on the server as Go RE2. Python `re` and browser JS read some RE2
# syntax differently (mid-pattern (?i), (?s), (?P<n>), \z, \Q..\E) — a new rule used to
# block in one place and be silently skipped or throw in another. All three engines
# now run the same translation (keep identical to page_hook.js compileRegex).
_GUARD_FLAG_GROUP_RE = re.compile(r"\(\?([imsU]*)(?:-([imsU]*))?(\)|:)")
_GUARD_NAMED_GROUP_RE = re.compile(r"\(\?P?<([A-Za-z_][A-Za-z0-9_]*)>")
_GUARD_WORD_EDGE_L = r"(?<![0-9A-Za-z_])"
_GUARD_WORD_EDGE_R = r"(?![0-9A-Za-z_])"


def _guard_regex_portable(raw: str) -> tuple[str, set[str]]:
    """RE2 pattern → (Python pattern, flags subset of {'m','s'}). IGNORECASE is always on."""
    p = (raw or "").strip()
    flags: set[str] = set()
    out: list[str] = []
    i, n = 0, len(p)
    in_class = False
    class_open_at = -1
    while i < n:
        c = p[i]
        if c == "\\" and i + 1 < n:
            nx = p[i + 1]
            if not in_class and nx == "Q":
                j = p.find("\\E", i + 2)
                lit = p[i + 2:] if j < 0 else p[i + 2:j]
                out.append(re.escape(lit))
                i = n if j < 0 else j + 2
                continue
            if not in_class and nx == "z":
                out.append(r"\Z")
                i += 2
                continue
            out.append(p[i:i + 2])
            i += 2
            continue
        if in_class:
            # ']' right after '[' or '[^' is a literal member, not the end.
            if c == "]" and i != class_open_at:
                in_class = False
            out.append(c)
            i += 1
            continue
        if c == "[":
            in_class = True
            class_open_at = i + 1
            if i + 1 < n and p[i + 1] == "^":
                class_open_at = i + 2
            out.append(c)
            i += 1
            continue
        if c == "(" and p.startswith("(?", i):
            m = _GUARD_FLAG_GROUP_RE.match(p, i)
            if m:
                flags.update(ch for ch in (m.group(1) or "") if ch in "ms")
                if m.group(3) == ":":
                    out.append("(?:")
                i = m.end()
                continue
            m = _GUARD_NAMED_GROUP_RE.match(p, i)
            if m:
                out.append(f"(?P<{m.group(1)}>")
                i = m.end()
                continue
        out.append(c)
        i += 1
    body = "".join(out)
    return _guard_normalize_anchors(body), flags


def _guard_anchor_positions(body: str) -> list[int]:
    """Indexes of unescaped ^ / $ outside character classes."""
    pos: list[int] = []
    i, n = 0, len(body)
    in_class = False
    class_open_at = -1
    while i < n:
        c = body[i]
        if c == "\\":
            i += 2
            continue
        if in_class:
            if c == "]" and i != class_open_at:
                in_class = False
        elif c == "[":
            in_class = True
            class_open_at = i + 2 if i + 1 < n and body[i + 1] == "^" else i + 1
        elif c in "^$":
            pos.append(i)
        i += 1
    return pos


def _guard_normalize_anchors(body: str) -> str:
    """DLP scans whole prompts/files: ^X$ / ^X / X$ mean "X as its own token", not
    "the entire prompt". Word-edge lookarounds (not \\b) so ^\\+91… still matches."""
    if len(body) < 2:
        return body
    pos = _guard_anchor_positions(body)
    starts = 0 in pos
    ends = (len(body) - 1) in pos
    if not (starts or ends):
        return body
    inner = [x for x in pos if not (starts and x == 0) and not (ends and x == len(body) - 1)]
    if inner:
        return body  # complex anchoring (alternation of anchored parts) — keep as written
    core = body[1 if starts else 0: len(body) - 1 if ends else len(body)]
    if not core:
        return body
    return (
        (_GUARD_WORD_EDGE_L if starts else "")
        + "(?:" + core + ")"
        + (_GUARD_WORD_EDGE_R if ends else "")
    )


def _compile_rule_pattern(raw: str):
    """Same Guard Rule engine as the MitM proxy + extension (agent/guard_regex.py)."""
    return compile_guard_regex(raw)


def _collect_rule_match_words(rx, text: str, limit: int = 12) -> list[str]:
    """Unique substrings that matched a Guard Rule (for Admin Prompt Log column)."""
    out: list[str] = []
    if not text or rx is None:
        return out
    seen: set[str] = set()
    try:
        for m in rx.finditer(text):
            s = " ".join(str(m.group(0) or "").split()).strip()
            if not s:
                continue
            if len(s) > 80:
                s = s[:77] + "..."
            key = s.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(s)
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out


def mask_sensitive_value(val: str) -> str:
    """Masks sensitive text partially instead of replacing with [REDACTED].
    Example: Aadhaar (12 digits) '4573 4747 4637' -> '4573 47XX XXXX'
    """
    if not val:
        return val

    # 1. Email check
    if "@" in val and re.match(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$", val):
        parts = val.split("@", 1)
        user, domain = parts[0], parts[1]
        if len(user) <= 2:
            masked_user = user[0] + "*" * (len(user) - 1)
        else:
            masked_user = user[0] + "*" * (len(user) - 2) + user[-1]
        return masked_user + "@" + domain

    # 2. PAN Card (5 letters + 4 digits + 1 letter)
    if re.match(r"^[A-Za-z]{5}[0-9]{4}[A-Za-z]$", val):
        return val[:5] + "XXXX" + val[9:]

    # Count digits
    digits = [ch for ch in val if ch.isdigit()]
    d_count = len(digits)

    # 3. Numeric / PII with digits
    if d_count >= 4:
        if d_count == 12:  # Aadhaar: 12 digits -> keep first 6 digits, mask remaining 6 with 'X'
            visible_from_start = 6
            visible_from_end = 0
        elif 13 <= d_count <= 19:  # Credit Cards: keep first 6 and last 4
            visible_from_start = 6
            visible_from_end = 4
        elif d_count == 10:  # Phone: keep first 5
            visible_from_start = 5
            visible_from_end = 0
        elif d_count == 9:  # SSN: keep first 3
            visible_from_start = 3
            visible_from_end = 0
        else:
            visible_from_start = (d_count + 1) // 2
            visible_from_end = 0

        res = []
        d_idx = 0
        for ch in val:
            if ch.isdigit():
                if d_idx < visible_from_start:
                    res.append(ch)
                elif d_idx >= (d_count - visible_from_end):
                    res.append(ch)
                else:
                    res.append("X")
                d_idx += 1
            else:
                res.append(ch)
        return "".join(res)

    if d_count > 0 and len([ch for ch in val if ch.isalpha()]) == 0:
        return re.sub(r"\d", "X", val)

    # 4. Generic words/text: keep first char, mask rest with 'X', preserve separators
    res = []
    first_seen = False
    for ch in val:
        if ch.isalnum():
            if not first_seen:
                res.append(ch)
                first_seen = True
            else:
                res.append("X")
        else:
            res.append(ch)
    return "".join(res)


def redact_prompt_text(text: str, rule_name: str = "") -> str:
    """Mask the text that matched a redact rule. The warning stays in the card, not in the site request."""
    # Every REDACT rule that matches is masked, not only the one that named the decision.
    chosen = [
        rule for rule in dynamic_rules()
        if rule.get("action") and normalize_rule_action(rule.get("action")) == "REDACT"
    ]
    out = text or ""
    for rule in chosen:
        try:
            out = _compile_rule_pattern(str(rule.get("pattern") or "")).sub(
                lambda m: mask_sensitive_value(m.group(0)), out
            )
        except Exception:
            continue
    return out


def _full_mask_match(m) -> str:
    """Hide every sensitive char of one match. Digits → X when the match has digits
    (keeps the boundary letter/space the PIN/phone regex consumes), else letters+digits."""
    v = m.group(0)
    # Identifier-like values (PAN ABCDE1234F, EMP-ABCD1234 ...) carry a run of 4+ letters:
    # those letters are part of the secret too, so hide every letter and digit.
    if re.search(r"[A-Za-z]{4,}", v):
        return "".join("X" if ch.isalnum() else ch for ch in v)
    if any(ch.isdigit() for ch in v):
        return "".join("X" if ch.isdigit() else ch for ch in v)
    return "".join("X" if ch.isalnum() else ch for ch in v)


def full_mask_block_text(text: str) -> tuple[str, bool]:
    """Guard mode: a BLOCK-rule prompt is sent masked (613002 -> XXXXXX).

    BLOCK-rule values are masked fully; REDACT-rule values keep the previous partial method
    (mask_sensitive_value). Repeats until stable (regex boundaries consume a char, so
    back-to-back values need a 2nd pass). Returns (masked_text, still_violating):
    still_violating=True (a BLOCK rule still matches) -> caller must hard-block (fail-closed).
    """
    out = text or ""
    block_rxs = []
    redact_rxs = []
    for rule in dynamic_rules():
        action = str(rule.get("action") or "").upper()
        if action not in ("BLOCK", "BLOCKED", "REDACT", "REDACTED"):
            continue
        try:
            rx = _compile_rule_pattern(str(rule.get("pattern") or ""))
        except Exception:
            continue
        (block_rxs if action.startswith("BLOCK") else redact_rxs).append(rx)
    for _ in range(6):
        prev = out
        for rx in block_rxs:
            try:
                out = rx.sub(_full_mask_match, out)
            except Exception:
                continue
        for rx in redact_rxs:
            try:
                out = rx.sub(lambda m: mask_sensitive_value(m.group(0)), out)
            except Exception:
                continue
        if out == prev:
            break
    still = False
    for rx in block_rxs:
        try:
            if rule_hit(rx, out):
                still = True
                break
        except Exception:
            continue
    return out, still


TEXT_REDACTABLE_EXTENSIONS = {
    ".txt", ".csv", ".tsv", ".json", ".xml", ".html", ".htm",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".cpp",
    ".cs", ".go", ".rs", ".rb", ".php", ".sql", ".sh", ".bash",
    ".bat", ".ps1", ".env", ".yaml", ".yml", ".md", ".log",
    ".ini", ".cfg", ".conf", ".properties", ".toml"
}

# File names carry camera / screenshot / WhatsApp timestamps ("Screenshot 2026-10-31 181839.png",
# "IMG_20261031_181839.jpg", "IMG-20261031-WA0003.jpg"). Those digits must never trip PII rules
# such as PIN / phone / Aadhaar. Rules still see the rest of the name (e.g. "passwords_2026.xlsx").
_FILENAME_STAMP_RES = [
    re.compile(r"(?:19|20)\d{2}[-_.]?(?:0[1-9]|1[0-2])[-_.]?(?:[0-2]\d|3[01])(?:[ _T.-]*\d{2}[.:_-]?\d{2}[.:_-]?\d{2}(?:\d{1,3})?)?"),
    re.compile(r"\b\d{1,2}[.:]\d{2}(?:[.:]\d{2})?\s*(?:[AaPp][Mm])?\b"),
    re.compile(r"\bWA\d{3,}\b", re.I),
    re.compile(r"\(\d{1,3}\)"),
]


def filename_for_rules(name: str) -> str:
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    for rx in _FILENAME_STAMP_RES:
        base = rx.sub(" ", base)
    return " ".join(base.split())


def is_text_redactable_file(file_name: str, content_type: str = "") -> bool:
    fname = (file_name or "").strip()
    fext = os.path.splitext(fname)[1].lower()
    ct = (content_type or "").lower().strip()
    if fext in TEXT_REDACTABLE_EXTENSIONS:
        return True
    if ct.startswith("text/") or ct in ("application/json", "application/csv", "application/javascript", "application/x-yaml"):
        return True
    return False


def interpret_guard_decision(data: dict, text: str, rule: str = "") -> dict:
    """Map the gateway intercept result onto block, warning, or redact."""
    allowed = bool(data.get("allowed", True))
    action = str(data.get("action") or "")
    act = action.lower()
    rule_name = rule or str(data.get("rule_triggered") or "")
    warning = str(data.get("warning_message") or "").strip()
    reply = str(data.get("reply_text") or data.get("security_message") or "").strip()
    effective_msg = warning or reply or (f"Blocked by YP-Raksha ({rule_name})." if rule_name else "Blocked by YP-Raksha.")
    if (not allowed) or act in ("blocked", "block", "bot answered", "replied"):
        return {
            "blocked": True,
            "action": "Blocked" if act not in ("bot answered", "replied") else action,
            "message": effective_msg,
            "rule": rule_name,
            "redacted_prompt": "",
        }
    if act in ("redacted", "redact"):
        redacted = redact_prompt_text(text, rule_name)
        return {
            "blocked": False,
            "action": "Redacted",
            "message": warning or "Sensitive text was redacted by YP-Raksha.",
            "rule": rule_name,
            "redacted_prompt": redacted,
        }
    if act in ("warned", "warn", "alert"):
        return {
            "blocked": False,
            "action": "Warned",
            "message": warning or reply or "This request triggered a YP-Raksha warning.",
            "rule": rule_name,
            "redacted_prompt": "",
        }
    return {
        "blocked": False,
        "action": action or "Allowed",
        "message": "",
        "rule": rule_name,
        "redacted_prompt": "",
    }


_RECENT_EXTENSION_EVALS_LOCK = threading.Lock()
_RECENT_EXTENSION_EVALS: list[dict] = []
_LAST_UNREDACTED_PROMPTS: dict[str, str] = {}


def _prompt_looks_masked(s: str) -> bool:
    """True when text looks like a mask placeholder (XXXXX / **** / [REDACTED]), not the original."""
    u = (s or "").upper()
    if "[REDACTED]" in u:
        return True
    return (u.count("X") + (s or "").count("*")) >= 3




_ext_predict_log_at: dict[str, float] = {}
_EXT_PREDICT_LOG_TTL = 1.5
# Caption-less file rows wait this long for the real Send (prompt + same files) to replace them.
_EXT_FILE_ONLY_HOLD_SEC = 15.0
_ext_file_only_hold: dict[str, object] = {}
_ext_file_only_hold_lock = threading.Lock()


def _publish_extension_predict_logs(
    host: str,
    url: str,
    prompt: str,
    files_list: list | None,
    action: str,
    rule: str,
    message: str,
    file_verdicts: dict | None = None,
    violating_files: list | None = None,
    eval_id: str = "",
    persist: bool = False,
) -> None:
    """Async Prompt Log rows for extension attach/predict (eval_only). Never raises / never blocks Send.

    persist=True: real Send attempt (Enter / Send button) that was Blocked/Redacted in the page and
    never reaches the wire (Copilot/Gemini/DeepSeek hard-guard). Backend drops evaluation_only rows,
    so these must be posted as normal intercepts or the Prompt Log row never appears.
    """
    try:
        from agent_config import GATEWAY_BACKEND_URL
        from agent_http import _http_json

        if not GATEWAY_BACKEND_URL:
            return
        clean_h = (host or "").lower().strip(".")
        if clean_h.startswith("www."):
            clean_h = clean_h[4:]
        platform = ""
        try:
            with _sites_lock:
                platform = (_domain_platform_map or {}).get(clean_h, "")
                if not platform:
                    for d, p in (_domain_platform_map or {}).items():
                        if clean_h == d or clean_h.endswith("." + d):
                            platform = p
                            break
        except Exception:
            platform = ""
        if not platform:
            parts = clean_h.split(".")
            main_part = parts[0] if parts and parts[0] not in ("www", "chat", "app", "api", "m") else (
                parts[1] if len(parts) > 1 else clean_h
            )
            platform = main_part.title() if main_part else "Browser AI"
        try:
            from agent_identity import get_or_create_agent_id

            agent_id = os.environ.get("GATEWAY_AGENT_ID") or get_or_create_agent_id()
        except Exception:
            agent_id = os.environ.get("GATEWAY_AGENT_ID") or ""
        agent_hostname = (
            os.environ.get("GATEWAY_AGENT_HOSTNAME")
            or os.environ.get("COMPUTERNAME")
            or ""
        )
        act = (action or "Allowed").strip() or "Allowed"
        rule_s = (rule or "").strip()
        msg = (message or "").strip()
        fv = file_verdicts or {}
        viol = [str(x).strip() for x in (violating_files or []) if str(x).strip()]
        rows: list[tuple[str, str, str]] = []
        if isinstance(files_list, list) and files_list:
            n = len(files_list)
            for i, f in enumerate(files_list):
                if isinstance(f, dict):
                    # Prefer original picker name (Gemini/site rename must not replace Prompt Log label).
                    fn = (
                        str(f.get("originalName") or f.get("original_name") or f.get("name") or "").strip()
                        or "attachment"
                    )
                else:
                    fn = (str(f) or "").strip() or "attachment"
                f_act = str(fv.get(fn) or (fv.get(str((f or {}).get("name") or "")) if isinstance(f, dict) else "") or act or "Allowed").strip() or "Allowed"
                if fn in viol and f_act.lower() in ("allowed", ""):
                    f_act = act if act.lower() != "allowed" else "Blocked"
                label = f"{fn}({i + 1}/{n})" if n > 1 else fn
                cap = (prompt or "").strip()
                # Per-file row: "prompt (filename)". No orphan prompt-only row when files exist.
                body = f"{cap} ({label})" if cap else label
                rows.append((body[:40_000], f_act, rule_s, fn, cap))
        elif (prompt or "").strip():
            rows.append(((prompt or "").strip()[:40_000], act, rule_s, "", (prompt or "").strip()))
        if not rows:
            return
        now = time.monotonic()
        posts: list[dict] = []
        for row in rows:
            body, f_act, f_rule = row[0], row[1], row[2]
            fn_meta = row[3] if len(row) > 3 else ""
            cap_meta = row[4] if len(row) > 4 else ""
            # Hash of the FULL row text: long file names sharing a 120-char prefix must not collide
            # (a collided row was silently dropped from the Prompt Log).
            eid_key = str(eval_id or "").strip()
            dedupe = (
                f"{clean_h}|{eid_key}|{(f_act or '').lower()}|{hashlib.sha1(body.encode('utf-8', 'ignore')).hexdigest()}"
                if eid_key
                else f"{clean_h}|{(f_act or '').lower()}|{hashlib.sha1(body.encode('utf-8', 'ignore')).hexdigest()}"
            )
            retry_ttl = 0.25 if eid_key else _EXT_PREDICT_LOG_TTL
            if now - float(_ext_predict_log_at.get(dedupe) or 0) < retry_ttl:
                continue
            _ext_predict_log_at[dedupe] = now
            meta = {
                "domain": clean_h or host,
                "url": url or "",
                "method": "POST",
                "source": "browser_extension",
                "monitor": "browser",
                "evaluation_only": not persist,
                "phase": "send" if persist else "predict",
                "action": f_act,
                "rule": f_rule,
                "status": f"{f_act} ({f_rule})" if f_rule else f_act,
                # Same ChatGPT/MitM markers so Prompt Logs UI shows: caption (filename) + paperclip.
                "upload_scan": bool(fn_meta),
                "file_name": fn_meta or "",
                "user_caption": cap_meta or "",
            }
            # Correlation id so Guard/proxy can skip a second Prompt Log for the same predict.
            eid = str(eval_id or "").strip()
            if eid:
                meta["eval_id"] = eid
                meta["id"] = eid
            low = f_act.lower()
            if low.startswith("block") or low == "verification failed":
                meta["is_blocked"] = True
                meta["blocked_reason"] = f_rule or f_act
            elif low.startswith("warn") or low == "alert":
                meta["is_warned"] = True
            elif low.startswith("redact"):
                meta["is_redacted"] = True
            if msg and (meta.get("is_blocked") or meta.get("is_warned") or meta.get("is_redacted")):
                meta["warning_message"] = msg[:2000]
            posts.append({
                "platform": platform,
                "prompt": body,
                "client_ip": "127.0.0.1",
                "agent_id": agent_id,
                "agent_hostname": agent_hostname,
                "metadata": meta,
            })
        if len(_ext_predict_log_at) > 512:
            _ext_predict_log_at.clear()
        if not posts:
            return

        def _post_one(item: dict) -> None:
            # One row per file. Retry once on a connection-level failure only (never on a normal
            # reply, so a row that reached the backend is not duplicated).
            base = GATEWAY_BACKEND_URL.rstrip("/")
            err = ""
            for attempt in (1, 2):
                try:
                    code, _body = _http_json("POST", f"{base}/api/browser-ai/intercept", item, timeout=12)
                    if code and int(code) not in (502, 503, 504):
                        if int(code) >= 400:
                            # Backend rejected the row: surface it (it used to vanish silently).
                            print(
                                f"[Gateway Guard] Extension FILE/PROMPT PREDICT log rejected (HTTP {code}) | "
                                f"{str(item.get('prompt') or '')[:80]}",
                                flush=True,
                            )
                        return
                    err = f"status {code}"
                except Exception as exc:
                    err = str(exc)
                if attempt == 1:
                    time.sleep(0.3)
            print(
                f"[Gateway Guard] Extension FILE/PROMPT PREDICT log failed after retry: {err} | "
                f"{str(item.get('prompt') or '')[:80]}",
                flush=True,
            )

        # One Send = one Prompt Log row (every site, generic). A caption-less file row is held
        # briefly: if the same files then arrive WITH the user's prompt (the real Send), the
        # file-only row is dropped instead of showing up as a separate orphan row.
        file_keys = {
            f"{clean_h}|{str((p.get('metadata') or {}).get('file_name') or '').lower()}"
            for p in posts
            if (p.get("metadata") or {}).get("file_name")
        }
        has_caption = any((p.get("metadata") or {}).get("user_caption") for p in posts)
        hold_token = None
        with _ext_file_only_hold_lock:
            if has_caption or not persist:
                for k in file_keys:
                    _ext_file_only_hold.pop(k, None)
            elif persist and file_keys and len(file_keys) == len(posts):
                hold_token = object()
                for k in file_keys:
                    _ext_file_only_hold[k] = hold_token

        def _run() -> None:
            if hold_token is not None:
                time.sleep(_EXT_FILE_ONLY_HOLD_SEC)
                with _ext_file_only_hold_lock:
                    still = all(_ext_file_only_hold.get(k) is hold_token for k in file_keys)
                    for k in file_keys:
                        if _ext_file_only_hold.get(k) is hold_token:
                            _ext_file_only_hold.pop(k, None)
                if not still:
                    return  # the real Send (prompt + these files) superseded this row
            # Parallel posts: N files no longer take N x backend latency (30 files @0.2s = 6.7s before).
            if len(posts) == 1:
                _post_one(posts[0])
                return
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=min(8, len(posts)), thread_name_prefix="ext-predict-log") as pool:
                list(pool.map(_post_one, posts))

        threading.Thread(target=_run, name="ext-predict-log", daemon=True).start()
    except Exception as exc:
        print(f"[Gateway Guard] Extension predict log setup failed: {exc}", flush=True)


def _record_extension_eval(
    host: str,
    prompt: str,
    files: list | None = None,
    platform: str = "",
    eval_id: str = "",
    is_blocked: bool = False,
    action: str = "Allowed",
    rule: str = "",
    message: str = "",
    logged: bool = False,
) -> None:
    """Record that the browser extension handled this prompt/upload for proxy deduplication."""
    try:
        from guard_platform import data_dir
        cache_path = os.path.join(data_dir(), "recent_extension_evals.json")
        now = time.time()
        fnames = []
        if isinstance(files, list):
            for f in files:
                if isinstance(f, dict) and f.get("name"):
                    fnames.append(str(f["name"]).strip())
                elif isinstance(f, str) and f.strip():
                    fnames.append(f.strip())

        clean_h = (host or "").lower().strip(".")
        if clean_h.startswith("www."):
            clean_h = clean_h[4:]

        # Strip invisible zero-width formatting characters
        p_norm = re.sub(r'[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]', '', prompt or '').replace('\u00A0', ' ')
        p_clean = " ".join(p_norm.strip().split())

        # Record evaluated host and known API sibling hosts for Copilot/Sydney/Substrate
        hosts_to_record = [clean_h]
        copilot_hosts = ("copilot.microsoft.com", "copilot.cloud.microsoft", "copilot.com", "bing.com")
        if any(clean_h == ch or clean_h.endswith("." + ch) for ch in copilot_hosts):
            for ch_alias in (
                "sydney.bing.com",
                "substrate.office.com",
                "edgeservices.bing.com",
                "copilot.cloud.microsoft",
                "copilot.microsoft.com",
                "my.microsoftpersonalcontent.com",
            ):
                if ch_alias not in hosts_to_record:
                    hosts_to_record.append(ch_alias)

        new_rows = []
        for h in hosts_to_record:
            entry = {
                "host": h,
                "platform": (platform or "").strip(),
                "preview": p_clean[:150],
                "files": fnames,
                "time": now,
                "eval_id": str(eval_id or "").strip(),
                "id": str(eval_id or "").strip(),
                "is_blocked": bool(is_blocked),
                "action": str(action or ("Blocked" if is_blocked else "Allowed")),
                "rule": str(rule or ""),
                "message": str(message or ""),
                # MitM may skip duplicate log only when Prompt Log was actually persisted.
                "logged": bool(logged),
                "phase": "send" if logged else "predict",
            }
            new_rows.append(entry)
        with _RECENT_EXTENSION_EVALS_LOCK:
            global _RECENT_EXTENSION_EVALS
            # Prune entries older than 60 seconds
            _RECENT_EXTENSION_EVALS = [e for e in _RECENT_EXTENSION_EVALS if now - float(e.get("time") or 0) < 60]
            _RECENT_EXTENSION_EVALS.extend(new_rows)
            if len(_RECENT_EXTENSION_EVALS) > 400:
                _RECENT_EXTENSION_EVALS = _RECENT_EXTENSION_EVALS[-400:]
        # Shared disk merge with proxy record_proxy_eval (same lock + read-merge-write).
        try:
            from config_caches_rules import merge_recent_evals_disk

            merge_recent_evals_disk(new_rows)
        except Exception:
            # Fallback: write only our path under the local lock (dev / import order).
            with _RECENT_EXTENSION_EVALS_LOCK:
                try:
                    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                    tmp_path = cache_path + f".tmp.{os.getpid()}"
                    with open(tmp_path, "w", encoding="utf-8") as fp:
                        json.dump(_RECENT_EXTENSION_EVALS, fp)
                        fp.flush()
                        try:
                            os.fsync(fp.fileno())
                        except Exception:
                            pass
                    os.replace(tmp_path, cache_path)
                except Exception:
                    try:
                        os.remove(cache_path + f".tmp.{os.getpid()}")
                    except Exception:
                        pass
    except Exception:
        pass


# Files that the extension / desktop agent dropped on Send (Blocked / Redact = not sent).
# Shared with the proxy (excluded_send_files.json) so it strips — never blocks — the rest.
_EXCLUDED_SEND_LOCK = threading.Lock()
_EXCLUDED_SEND_TTL = 180.0


def record_excluded_send_files(host: str, names: list, verdict: str = "Blocked") -> None:
    try:
        from guard_platform import data_dir

        clean_h = (host or "").lower().strip(".")
        if clean_h.startswith("www."):
            clean_h = clean_h[4:]
        if ":" in clean_h:
            clean_h = clean_h.split(":", 1)[0]
        fnames = []
        hashes: dict = {}
        for n in names or []:
            sha = ""
            if isinstance(n, dict):
                sha = str(n.get("sha256") or "").strip().lower()
                n = str(n.get("name") or "")
            n = str(n or "").strip()
            if n and n not in fnames:
                fnames.append(n)
            if n and sha:
                hashes[n] = sha
        if not clean_h or not fnames:
            return
        path = os.path.join(data_dir(), "excluded_send_files.json")
        now = time.time()
        with _EXCLUDED_SEND_LOCK:
            items = []
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, list):
                    items = [e for e in loaded if isinstance(e, dict) and now - float(e.get("time") or 0) < _EXCLUDED_SEND_TTL]
            except Exception:
                items = []
            for n in fnames:
                entry = {"host": clean_h, "name": n, "verdict": str(verdict or "Blocked"), "time": now}
                if hashes.get(n):
                    # Content fingerprint: the proxy drops a later file only when its
                    # bytes match, not because the site gave it a similar name.
                    entry["sha256"] = hashes[n]
                items.append(entry)
            tmp = path + f".tmp.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(items[-500:], fh)
            os.replace(tmp, path)
        print(f"[Gateway Guard] Send-excluded file(s) | {clean_h} | {', '.join(fnames)} ({verdict})", flush=True)
    except Exception as exc:
        print(f"[Gateway Guard] record_excluded_send_files failed: {exc}", flush=True)


_RECENT_FILE_POSTS_LOCK = threading.Lock()
_RECENT_FILE_POSTS: dict[str, float] = {}

_RECENT_FILE_CAPTIONS_LOCK = threading.Lock()
_RECENT_FILE_CAPTIONS: dict[str, float] = {}


def _is_duplicate_file_post(key: str, ttl: float = 15.0) -> bool:
    now = time.time()
    with _RECENT_FILE_POSTS_LOCK:
        last = _RECENT_FILE_POSTS.get(key, 0)
        if isinstance(last, (int, float)) and (now - last < ttl):
            return True
        _RECENT_FILE_POSTS[key] = now
        if len(_RECENT_FILE_POSTS) > 200:
            for k in list(_RECENT_FILE_POSTS):
                v = _RECENT_FILE_POSTS.get(k)
                if isinstance(v, (int, float)):
                    if now - v > 60:
                        _RECENT_FILE_POSTS.pop(k, None)
                elif not isinstance(v, (int, float)):
                    # Clear stale decision dicts if over 60s
                    ts = _RECENT_FILE_POSTS.get("ts|" + k.replace("decision|", "").replace("eval_dec|", ""))
                    if isinstance(ts, (int, float)) and now - ts > 60:
                        _RECENT_FILE_POSTS.pop(k, None)
        return False


def _post_intercept_file(
    platform: str,
    prompt: str,
    file_name: str,
    content_type: str,
    file_payload: bytes,
    metadata: dict,
    client_ip: str = "127.0.0.1",
    agent_id: str = "",
    agent_hostname: str = "",
) -> bool:
    """Post single file upload to /api/browser-ai/intercept-file so backend stores attachment and activates View."""
    eval_id = metadata.get("eval_id") if isinstance(metadata, dict) else ""
    # Content fingerprint in the key: two DIFFERENT files that share a name ("attachment") must never be
    # collapsed into one post (the second one used to be silently dropped).
    try:
        import zlib as _zlib_dd
        _fp = f"{len(file_payload or b'')}:{_zlib_dd.crc32((file_payload or b'')[:262144]) & 0xFFFFFFFF:08x}"
    except Exception:
        _fp = str(len(file_payload or b""))
    dedupe_key = f"file_eval|{eval_id}|{file_name}|{_fp}" if eval_id else f"file_post|{platform}|{file_name}|{_fp}|{hash(prompt)}"
    if _is_duplicate_file_post(dedupe_key, ttl=1.5):
        print(f"[agent_extension] Skipping burst duplicate file post for {file_name}")
        return True
    try:
        from agent_http import _DIRECT_OPENER, _guard_headers
        boundary = f"----Gateway{int(time.time() * 1000)}"
        parts: list[bytes] = []

        def add_field(name: str, value: str) -> None:
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
            )

        add_field("platform", platform)
        add_field("prompt", prompt)
        add_field("client_ip", client_ip)
        add_field("agent_id", agent_id or "")
        add_field("agent_hostname", agent_hostname or "")
        add_field("agent_type", "endpoint")
        add_field("file_name", file_name)
        add_field("content_type", content_type or "application/octet-stream")
        ext_text = str((metadata or {}).get("extracted_text") or "")
        if ext_text:
            add_field("extracted_text", ext_text)
        add_field("metadata", json.dumps(metadata))
        if file_payload and len(file_payload) <= 4 << 30:
            # Sanitize filename for multipart (no " / CRLF injection).
            safe_name = (
                str(file_name or "attachment")
                .replace("\r", "_")
                .replace("\n", "_")
                .replace('"', "_")
                .replace("\\", "_")
            )[:180] or "attachment"
            hdr = (
                f"--{boundary}\r\n"
                f"Content-Disposition: form-data; name=\"file\"; filename=\"{safe_name}\"\r\n"
                f"Content-Type: {content_type or 'application/octet-stream'}\r\n\r\n"
            ).encode("utf-8")
            parts.append(hdr)
            parts.append(file_payload)
            parts.append(b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)
        candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
        seen_cands = set()
        for base in candidates:
            if base in seen_cands:
                continue
            seen_cands.add(base)
            # One retry: the audit row / attachment must not be lost to a single backend hiccup.
            for _attempt in (1, 2):
                try:
                    req = urllib.request.Request(
                        f"{base}/api/browser-ai/intercept-file",
                        data=body,
                        headers=_guard_headers({"Content-Type": f"multipart/form-data; boundary={boundary}"}),
                        method="POST",
                    )
                    # Cap wait so a hung backend cannot leak threads forever.
                    # Large uploads get a long but finite window.
                    timeout = 180 + len(body) / (128 * 1024) if file_payload else 30
                    with _DIRECT_OPENER.open(req, timeout=timeout) as resp:
                        if 200 <= getattr(resp, "status", 200) < 300:
                            return True
                    break
                except Exception as e:
                    print(f"[agent_extension] _post_intercept_file ({base}) attempt {_attempt}/2 failed: {e}")
                    if _attempt == 1:
                        time.sleep(2.0)
        return False
    except Exception as e:
        print(f"[agent_extension] _post_intercept_file failed: {e}")
        return False


def detect_real_file_type(raw_b: bytes, ftext: str = "", file_name: str = "", ctype: str = "") -> str:
    """Detect real file type by magic bytes, ZIP layout, MIME, and filename (anti-rename)."""
    ext = os.path.splitext(file_name or "")[1].lower().lstrip(".")
    if raw_b:
        # MZ / PE — avoid ASCII "MZ hello" text false positive
        if raw_b.startswith(b"MZ"):
            pe = False
            if len(raw_b) >= 0x40:
                try:
                    pe_off = int.from_bytes(raw_b[0x3C:0x40], "little")
                    if 0 < pe_off + 4 <= len(raw_b) and raw_b[pe_off:pe_off + 2] == b"PE":
                        pe = True
                except Exception:
                    pe = False
            if pe or (len(raw_b) > 2 and not (0x20 <= raw_b[2] <= 0x7E)):
                return "exe"
        if raw_b.startswith(b"\x7fELF"):
            return "elf"
        # Strict ZIP local/end headers only (not bare "PK..." text)
        if raw_b.startswith(b"PK\x03\x04") or raw_b.startswith(b"PK\x05\x06") or raw_b.startswith(b"PK\x07\x08"):
            # Full ZIP central-directory sniff (8KB head alone misses late xl/word/ppt paths)
            try:
                import zipfile
                import io as _io
                with zipfile.ZipFile(_io.BytesIO(raw_b)) as zf:
                    names = zf.namelist()
                    if any(n.lower().endswith(".iwa") for n in names):
                        return ext if ext in ("pages", "numbers", "key") else "iwork"
                    if "word/document.xml" in names or any(n.startswith("word/") for n in names):
                        return "docx"
                    if any(n.startswith("xl/") for n in names):
                        return "xlsx"
                    if any(n.startswith("ppt/") for n in names):
                        return "pptx"
                    if "content.xml" in names:
                        try:
                            mt = zf.read("mimetype").decode("utf-8", errors="ignore")
                            if "opendocument.text" in mt:
                                return "odt"
                            if "opendocument.spreadsheet" in mt:
                                return "ods"
                            if "opendocument.presentation" in mt:
                                return "odp"
                        except Exception:
                            return "odt"
            except Exception:
                head = raw_b[:65536]
                if b"xl/" in head or b"xl\\" in head:
                    return "xlsx"
                if b"word/" in head or b"word\\" in head:
                    return "docx"
                if b"ppt/" in head or b"ppt\\" in head:
                    return "pptx"
            # Filename alone must NOT upgrade a plain ZIP to Office (evil.docx bypass).
            return "zip"
        if raw_b.startswith(b"7z\xbc\xaf\x27\x1c"):
            return "7z"
        if raw_b.startswith(b"\x1f\x8b"):
            return "gz"
        if raw_b.startswith(b"BZh") and len(raw_b) > 10 and raw_b[3:4] in b"123456789" and raw_b[4:10] == b"\x31\x41\x59\x26\x53\x59":
            return "bz2"
        if raw_b.startswith(b"\xfd7zXZ\x00"):
            return "xz"
        if raw_b.startswith(b"Rar!\x1a\x07"):
            return "rar"
        if raw_b[257:262] == b"ustar":
            return "tar"
        # PDF magic only at start (not "%PDF-" mentioned inside a .md)
        if raw_b.startswith(b"%PDF-"):
            return "pdf"
        if raw_b.startswith(b"ID3") or (len(raw_b) >= 2 and raw_b[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
            return "mp3"
        if raw_b.startswith(b"RIFF") and len(raw_b) >= 12:
            if raw_b[8:12] == b"WAVE":
                return "wav"
            if raw_b[8:12] == b"WEBP":
                return "webp"
            if raw_b[8:12] == b"AVI ":
                return "avi"
        if raw_b.startswith(b"OggS"):
            return "ogg"
        if raw_b.startswith(b"fLaC"):
            return "flac"
        if raw_b.startswith(b"\x1a\x45\xdf\xa3"):
            return "webm"
        if len(raw_b) >= 12 and raw_b[4:8] == b"ftyp":
            brand = raw_b[8:12].decode("latin-1", errors="ignore").replace("\x00", "").strip().lower()
            if "heic" in brand or "heif" in brand or brand == "mif1":
                return "heic"
            if "avif" in brand or brand == "avis":
                return "avif"
            if brand in ("m4a", "mp4a") or "m4a" in brand:
                return "m4a"
            return "mp4"
        if raw_b.startswith(b"{\\rtf"):
            return "rtf"
        if raw_b.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            # Legacy OLE — refine via filename (xls/ppt/msg vs doc)
            if ext in ("xls", "xlt"):
                return "xls"
            if ext in ("ppt", "pot"):
                return "ppt"
            if ext == "msg":
                return "msg"
            return "doc"
        if raw_b.startswith(b"-----BEGIN ") or b"-----BEGIN " in raw_b[:256]:
            return "pem"
        if raw_b.startswith(b"8BPS"):
            return "psd"
        if raw_b.startswith((b"II*\x00", b"MM\x00*")):
            return "tiff"
        if raw_b.startswith(b"\x89PNG"):
            return "png"
        if len(raw_b) >= 3 and raw_b[0] == 0xFF and raw_b[1] == 0xD8 and raw_b[2] == 0xFF:
            return "jpg"
        if raw_b.startswith((b"GIF87a", b"GIF89a")):
            return "gif"
        # BMP: BM + valid DIB header size (avoid "BMW,..." CSV)
        if raw_b.startswith(b"BM") and len(raw_b) >= 18:
            dib = int.from_bytes(raw_b[14:18], "little")
            if dib in (12, 40, 108, 124):
                return "bmp"

    txt = (ftext or (raw_b[:2048].decode('utf-8', errors='ignore') if raw_b else "")).strip()
    if txt:
        if txt.startswith("-----BEGIN ") or "-----BEGIN RSA PRIVATE KEY" in txt or "-----BEGIN PRIVATE KEY" in txt:
            return "pem"
        # Real SQL only — not CSS/JS /* */ comments or English "Create/Use …" prose.
        _sql_dump = re.search(
            r"^--\s*(?:MySQL|MariaDB|PostgreSQL|pg_dump|SQLite|Oracle|SQL\s+Manager|Dump)",
            txt,
            re.IGNORECASE,
        )
        _sql_stmt = re.search(
            r"^(?:CREATE\s+(?:TABLE|INDEX|VIEW|DATABASE|SCHEMA|UNIQUE\s+INDEX)|INSERT\s+INTO|"
            r"DROP\s+(?:TABLE|INDEX|VIEW|DATABASE)|ALTER\s+TABLE|TRUNCATE\s+TABLE|"
            r"REPLACE\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|LOCK\s+TABLES|UNLOCK\s+TABLES|"
            r"SELECT\s+[\w\*]+\s+FROM)\b",
            txt,
            re.IGNORECASE | re.MULTILINE,
        )
        if _sql_dump or _sql_stmt:
            body = re.sub(r"^/\*[\s\S]*?\*/", "", txt, count=1).strip()
            if re.match(
                r"^(body|html|:root|\.|#|@|import |export |const |let |var |function )",
                body or "",
                re.IGNORECASE,
            ):
                pass  # stylesheet / JS after comment
            else:
                return "sql"
        # .env-like files only — not source that contains password =
        lines = [ln.strip() for ln in txt.splitlines()[:40] if ln.strip() and not ln.strip().startswith("#")]
        code_hint = any(
            re.match(r"^(import |from |def |class |function |const |let |var |package |using )", ln, re.I)
            for ln in lines
        )
        kv_lines = [ln for ln in lines if re.match(r"^(?:export\s+)?[A-Z][A-Z0-9_]{2,}\s*=\s*\S+", ln)]
        if (
            not code_hint
            and len(kv_lines) >= 2
            and any(k in txt.upper() for k in ("API_KEY", "SECRET", "PASSWORD", "DATABASE_URL", "TOKEN", "AWS_ACCESS_KEY"))
        ):
            return "env"
        # CSV heuristic when filename missing or wrong
        if ext in ("csv", "tsv") or ("," in txt[:200] and "\n" in txt[:500] and not txt.lstrip().startswith("{")):
            if ext in ("csv", "tsv", "") and txt.count(",") >= 2:
                return ext or "csv"

    ct = (ctype or "").lower().strip().split(";")[0]
    mime_map = {
        "application/x-msdownload": "exe", "application/x-dosexec": "exe", "application/x-executable": "exe",
        "application/zip": "zip", "application/x-zip-compressed": "zip", "application/x-7z-compressed": "7z",
        "application/x-tar": "tar", "application/gzip": "gz", "application/x-gzip": "gz", "application/pdf": "pdf",
        "application/sql": "sql", "application/x-sql": "sql", "text/x-sql": "sql",
        "application/x-pem-file": "pem", "application/x-x509-ca-cert": "pem",
        "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/wav": "wav", "audio/x-wav": "wav",
        "audio/ogg": "ogg", "audio/webm": "webm", "audio/flac": "flac", "audio/x-m4a": "m4a",
        "audio/aac": "aac", "audio/mp4": "m4a", "application/rtf": "rtf", "text/rtf": "rtf",
        "text/csv": "csv", "text/tab-separated-values": "tsv", "text/plain": "txt",
        "application/msword": "doc",
        "application/vnd.ms-excel": "xls",
        "application/vnd.ms-powerpoint": "ppt",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
        "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp",
    }
    if ct in mime_map:
        return mime_map[ct]
    return ext


def _is_telemetry_payload(prompt: str, url: str = "") -> bool:
    """Detect background push notifications, telemetry, analytics, and noise payloads."""
    low_u = (url or "").lower()
    if (
        "/uc/" in low_u
        or "/lat/" in low_u
        or "/telemetry" in low_u
        or "/beacon" in low_u
        or "/analytics" in low_u
        or "/ces/" in low_u
        # ChatGPT file-library background calls (image-favorites/status, library lists)
        # carry {"sources":[{"content_url":...}]} — request metadata, never a prompt/file Send.
        or "/backend-api/files/library/" in low_u
        or "/image-favorites" in low_u
    ):
        return True
    if not prompt:
        return False
    t = str(prompt).strip()
    if t[:1] == "{" and '"sources"' in t and '"content_url"' in t:
        try:
            _so = json.loads(t)
            if isinstance(_so, dict) and isinstance(_so.get("sources"), list) and set(_so) <= {"sources", "conversation_id", "message_id"}:
                return True
        except Exception:
            pass
    # ChatGPT file-library / upload API envelopes are request metadata, never prompts.
    if t[:1] in "{[" and t[-1:] in "}]" and any(
        k in t for k in ('"intended_use_case"', '"target_refs"', '"library_file_id"', '"entry_surface"')
    ):
        try:
            _obj = json.loads(t)
            if isinstance(_obj, list) and _obj and isinstance(_obj[0], dict):
                _obj = _obj[0]
            if isinstance(_obj, dict) and {"intended_use_case", "target_refs", "library_file_id", "entry_surface"} & set(_obj):
                return True
        except Exception:
            pass
    if not t:
        return False
    low_t = t.lower()
    if low_t in ("set", "ping", "pong", "heartbeat", "null", "me", "true", "false", "ready", "ack", "sync"):
        return True
    # Copilot UI chrome / upsell labels (exact only — never drop real sentences).
    if low_t in (
        "upgrade",
        "upgrade now",
        "try pro",
        "try copilot pro",
        "get copilot pro",
        "go pro",
        "sign in",
        "sign up",
        "subscribe",
    ):
        return True
    # Copilot GraphQL background queries mistaken for prompts (PLG = Product Led Growth).
    if (
        re.match(r"^(query|mutation|subscription)\s+\w+", t, re.I)
        or "filepromptsquery" in low_t
        or "$fileid" in low_t
        or "plgenvironmentquery" in low_t
        or "plsenvironmentquery" in low_t
        or "productledgrowth" in low_t
        or "plgsurfacenova" in low_t
        or ("loki.delve.office.com" in low_u)
        or ("operationname=plg" in low_u)
    ):
        return True
    if low_t.startswith("{") and (
        "app_name" in low_t
        or "has_web_push" in low_t
        or "web_push_" in low_t
        or "is_dark_mode" in low_t
        or "pixel_ratio" in low_t
        or "screen_height" in low_t
        or "screen_width" in low_t
        or "notification_permission" in low_t
        or "device_pixel_ratio" in low_t
    ):
        return True
    return False




def _winrt_ocr_image(img) -> str:
    """Windows.Media.Ocr via the winrt packages that ship inside YP_Raksha.exe (no winocr)."""
    import asyncio

    async def _run() -> str:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter
        import winrt.windows.foundation  # noqa: F401  (awaitable IAsyncOperation support)

        im = img.convert("RGBA")
        w, h = im.size
        if w < 8 or h < 8:
            return ""
        if max(w, h) > _OCR_IMAGE_MAX_DIM:
            s = _OCR_IMAGE_MAX_DIM / float(max(w, h))
            im = im.resize((max(8, int(w * s)), max(8, int(h * s))))
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            for tag in ("en-US", "en-GB", "en"):
                try:
                    if OcrEngine.is_language_supported(Language(tag)):
                        engine = OcrEngine.try_create_from_language(Language(tag))
                        if engine is not None:
                            break
                except Exception:
                    continue
        if engine is None:
            return ""
        writer = DataWriter()
        writer.write_bytes(bytearray(im.tobytes()))
        bmp = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.RGBA8, im.width, im.height)
        res = await engine.recognize_async(bmp)
        return (getattr(res, "text", "") or "").strip()

    result: dict = {}

    def _runner() -> None:
        try:
            result["t"] = asyncio.run(_run())
        except Exception as exc:  # noqa: BLE001
            result["e"] = exc

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    # No time limit: a large / dense image must be OCR'd fully, or its text is missed
    # and the file is wrongly Allowed. (Was 20s.)
    t.join()
    return str(result.get("t") or "")


try:  # HEIC / HEIF / AVIF decode for every PIL-based OCR path in the agent
    from pillow_heif import register_heif_opener as _register_heif_opener

    _register_heif_opener()
except Exception:
    pass

_OCR_IMAGE_MAX_DIM = 1600  # downscale huge scans before OCR (speed + stability)


def _vision_ocr_image(img) -> str:
    """Apple Vision OCR (macOS) for a PIL image. Returns recognized text lines joined by newlines."""
    import io as _io
    import Foundation  # type: ignore
    import Vision  # type: ignore

    buf = _io.BytesIO()
    img.save(buf, format="PNG")
    png = buf.getvalue()
    ns_data = Foundation.NSData.dataWithBytes_length_(png, len(png))
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(ns_data, Foundation.NSDictionary.dictionary())
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)
    try:
        if hasattr(request, "setAutomaticallyDetectsLanguage_"):
            request.setAutomaticallyDetectsLanguage_(True)
    except Exception:
        pass
    ok, err = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"Vision request failed: {err}")
    lines = []
    for obs in (request.results() or []):
        try:
            cands = obs.topCandidates_(1)
            if cands and len(cands):
                s = str(cands[0].string() or "").strip()
                if s:
                    lines.append(s)
        except Exception:
            continue
    return "\n".join(lines)


def _tesseract_ocr_image(img) -> str:
    """Optional pytesseract fallback — same on Mac and Windows when installed."""
    try:
        import pytesseract  # type: ignore
    except Exception:
        return ""
    try:
        import os as _os
        _cmd = ""
        try:
            from extract_office_backend import _resolve_tesseract_cmd

            _cmd = _resolve_tesseract_cmd() or ""
        except Exception:
            import shutil as _shutil

            for path in (
                [(_shutil.which("tesseract") or "")]
                + (
                    [
                        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                    ]
                    if sys.platform == "win32"
                    else ["/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract"]
                )
            ):
                if path and _os.path.isfile(path):
                    _cmd = path
                    break
        if _cmd:
            pytesseract.pytesseract.tesseract_cmd = _cmd
        text = (pytesseract.image_to_string(img, config="--psm 6") or "").strip()
        if not text:
            text = (pytesseract.image_to_string(img) or "").strip()
        return text
    except Exception:
        return ""


def extract_text_from_image(raw_bytes: bytes) -> str:
    """Fast local OCR — Mac (Apple Vision) and Windows (Media OCR) with shared tesseract fallback.

    Same contract on both OS: native OCR first → tesseract → empty string (never raise).
    """
    if not raw_bytes or len(raw_bytes) < 16:
        return ""
    # Never cut the bytes: a truncated picture does not decode, so OCR returned "" and the
    # file looked clean. Pixel size is bounded below (_OCR_IMAGE_MAX_DIM) after decoding.
    try:
        from PIL import Image, ImageOps, ImageEnhance
        import io
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
        w, h = img.size
        if max(w, h) > _OCR_IMAGE_MAX_DIM:
            s = _OCR_IMAGE_MAX_DIM / float(max(w, h))
            img = img.resize((max(8, int(w * s)), max(8, int(h * s))), Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS)
        # Light enhance — same prep on Mac + Windows for scanned / low-contrast shots.
        try:
            img = ImageOps.autocontrast(img.convert("RGB"), cutoff=1)
            img = ImageEnhance.Sharpness(img).enhance(1.25)
        except Exception:
            img = img.convert("RGB")

        text = ""
        if sys.platform == "darwin":
            # macOS: Apple Vision (built in) — Windows.Media.Ocr does not exist here.
            try:
                text = (_vision_ocr_image(img) or "").strip()
            except Exception as exc:  # noqa: BLE001
                print(f"[Gateway Guard] Apple Vision OCR failed: {exc}", flush=True)
                text = ""
        else:
            # Windows: winocr if present, else bundled winrt OCR.
            try:
                import winocr, asyncio
            except Exception:
                try:
                    text = (_winrt_ocr_image(img) or "").strip()
                except Exception:
                    text = ""
            else:
                async def _run():
                    res = await winocr.recognize_pil(img, lang="en")
                    return getattr(res, "text", "") or ""

                try:
                    loop = asyncio.get_event_loop()
                    if loop.is_running():
                        import concurrent.futures
                        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                            text = (ex.submit(asyncio.run, _run()).result() or "").strip()
                    else:
                        text = (loop.run_until_complete(_run()) or "").strip()
                except RuntimeError:
                    text = (asyncio.run(_run()) or "").strip()
                except Exception:
                    try:
                        text = (_winrt_ocr_image(img) or "").strip()
                    except Exception:
                        text = ""

        if text:
            return text
        # Shared fallback both OS — keeps Mac/Windows parity when native OCR misses.
        return _tesseract_ocr_image(img)
    except Exception:
        return ""


def _pdf_native_text_ok(text: str, min_chars: int = 25) -> bool:
    """True when PDF already has a usable text layer — skip OCR."""
    if not text:
        return False
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) < min_chars:
        return False
    printable = sum(1 for ch in compact if ch.isprintable())
    return printable / max(1, len(compact)) >= 0.85


# Native text is fast — cover large PDFs. OCR is heavier (downscaled pages); Send waits until done.
_PDF_TEXT_PAGES_MAX = 1 << 31
_PDF_OCR_PAGES_MAX = 1 << 31
_PDF_OCR_RENDER_MAX_DIM = 1600


_PYMUPDF_LOCK = None  # set below (shared across gateway + agent modules)


def _shared_mupdf_lock():
    """One process-wide lock for MuPDF + subprocess spawns.

    MuPDF is not thread-safe, and a fork() taken while another thread is inside MuPDF leaves the child with
    half-updated MuPDF state (crash report: "multi-threaded process forked ... crashed on child side of fork").
    So every PyMuPDF call and every subprocess spawn takes this same lock.
    """
    import builtins
    lk = getattr(builtins, "_YP_MUPDF_LOCK", None)
    if lk is None:
        lk = threading.RLock()
        setattr(builtins, "_YP_MUPDF_LOCK", lk)
    return lk


_PYMUPDF_LOCK = _shared_mupdf_lock()


def _install_spawn_lock():
    import subprocess
    if getattr(subprocess.Popen, "_yp_mupdf_locked", False):
        return
    _orig_init = subprocess.Popen.__init__

    def _locked_init(self, *a, **kw):
        with _PYMUPDF_LOCK:
            return _orig_init(self, *a, **kw)

    subprocess.Popen.__init__ = _locked_init
    subprocess.Popen._yp_mupdf_locked = True


_install_spawn_lock()


def _pymupdf_serialized(fn):
    """MuPDF is not thread-safe: concurrent parses from worker threads can corrupt state and segfault."""
    import functools

    @functools.wraps(fn)
    def _wrapper(*a, **kw):
        with _PYMUPDF_LOCK:
            return fn(*a, **kw)

    return _wrapper


def _open_real_pdf(fitz, raw_b: bytes):
    """Open bytes as a PDF; return None if PyMuPDF opened them as another format (not a genuine PDF).

    PDF-only APIs on a non-PDF document dereference a NULL pdf_document and segfault the whole process.
    """
    try:
        doc = fitz.open(stream=raw_b, filetype="pdf")
    except Exception:
        return None  # not a PDF MuPDF can parse at all — caller treats as "no PDF text"
    try:
        if getattr(doc, "is_pdf", False) and not getattr(doc, "is_closed", False):
            return doc
    except Exception:
        pass
    try:
        doc.close()
    except Exception:
        pass
    return None


@_pymupdf_serialized
def _extract_pdf_pymupdf_native(raw_b: bytes, fname: str = "") -> tuple[str, bool]:
    """Fast native text via PyMuPDF. Returns (text, encrypted)."""
    try:
        import pymupdf as fitz
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            return "", False
    doc = None
    try:
        doc = _open_real_pdf(fitz, raw_b)
        if doc is None:
            return "", False
        if getattr(doc, "is_encrypted", False):
            try:
                doc.authenticate("")
            except Exception:
                pass
            if getattr(doc, "is_encrypted", False) and getattr(doc, "needs_pass", 0):
                return f"[ENCRYPTED FILE] {fname or 'document'}: Password protected PDF document.", True
        parts = []
        for i, page in enumerate(doc):
            if i >= _PDF_TEXT_PAGES_MAX:
                break
            t = (page.get_text() or "").strip()
            if t:
                parts.append(t)
        return "\n".join(parts).strip(), False
    except Exception:
        return "", False
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def _extract_pdf_pymupdf_ocr(raw_b: bytes, max_pages: int = _PDF_OCR_PAGES_MAX) -> str:
    """Render pages (downscaled) and OCR — scanned / image-only PDFs only.

    The process-wide MuPDF/spawn lock is held ONLY while MuPDF renders one page. OCR (Apple Vision /
    WinRT / tesseract, which may spawn subprocesses) runs OUTSIDE it: holding the lock for the whole
    document froze every subprocess spawn in the agent (heartbeat, ffmpeg, tesseract) for minutes.
    """
    try:
        import pymupdf as fitz
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            return ""
    doc = None
    parts: list[str] = []
    failed_pages: list[int] = []
    try:
        with _PYMUPDF_LOCK:
            doc = _open_real_pdf(fitz, raw_b)
            n = min(int(doc.page_count or 0), max_pages) if doc is not None else 0
        if doc is None:
            return ""
        for i in range(n):
            png = b""
            try:
                with _PYMUPDF_LOCK:
                    page = doc.load_page(i)
                    rect = page.rect
                    long_edge = max(float(rect.width or 1), float(rect.height or 1))
                    scale = min(1.5, _PDF_OCR_RENDER_MAX_DIM / long_edge) if long_edge > 0 else 1.0
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    png = pix.tobytes("png")
            except Exception:
                failed_pages.append(i + 1)
                continue
            ocr_t = extract_text_from_image(png)
            if ocr_t and len(ocr_t.strip()) > 2:
                parts.append(ocr_t.strip())
    except Exception as exc:
        print(f"[Gateway Guard] PDF OCR render failed: {exc}", flush=True)
        failed_pages.append(0)
    finally:
        if doc is not None:
            try:
                with _PYMUPDF_LOCK:
                    doc.close()
            except Exception:
                pass
    if failed_pages:
        # A page that could not be rendered was NOT scanned -> never report the PDF as fully read.
        shown = ", ".join(str(p) for p in failed_pages[:20] if p) or "?"
        parts.append(f"[UNSCANNED: pdf page(s) {shown}] page could not be rendered for OCR")
    return "\n".join(parts).strip()


def _extract_pdf_smart(raw_b: bytes, fname: str = "") -> str:
    """PDF: PyMuPDF text first → pypdf fallback → OCR only if native text weak (capped)."""
    # 1) PyMuPDF native (fast)
    fitz_t, encrypted = _extract_pdf_pymupdf_native(raw_b, fname)
    if encrypted:
        return fitz_t
    if _pdf_native_text_ok(fitz_t):
        return fitz_t

    # 2) pypdf fallback (when fitz missing/weak)
    pypdf_t = ""
    try:
        import io
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(raw_b))
        if getattr(reader, "is_encrypted", False):
            return f"[ENCRYPTED FILE] {fname or 'document'}: Password protected PDF document."
        parts = []
        for i, page in enumerate(reader.pages):
            if i >= _PDF_TEXT_PAGES_MAX:
                break
            pt = page.extract_text()
            if pt and pt.strip():
                parts.append(pt.strip())
        pypdf_t = "\n".join(parts).strip()
        if _pdf_native_text_ok(pypdf_t):
            return pypdf_t
    except Exception:
        pass

    # 3) Weak/empty text layer → OCR pages (scanned / image PDF). Merge with any native text.
    best_native = fitz_t if len(fitz_t) >= len(pypdf_t or "") else (pypdf_t or "")
    ocr_t = _extract_pdf_pymupdf_ocr(raw_b, max_pages=_PDF_OCR_PAGES_MAX)
    if ocr_t:
        print(
            f"[Gateway Guard] PDF OCR used | {fname or 'pdf'} | pages<= {_PDF_OCR_PAGES_MAX} | {len(ocr_t)}c",
            flush=True,
        )
        if best_native and not _pdf_native_text_ok(best_native):
            return (best_native + "\n" + ocr_t).strip()
        if len(ocr_t) > len(best_native or ""):
            return ocr_t
    if best_native:
        return best_native

    # 4) Last resort: Flate stream / regex scrape
    try:
        import zlib
        stream_pattern = re.compile(rb"stream[\r\n]+(.*?)[\r\n]+endstream", re.DOTALL)
        scraped = []
        for m in stream_pattern.finditer(raw_b):
            try:
                decomp = zlib.decompress(m.group(1))
                text_matches = re.findall(rb"\((.*?)\)\s*T[jJ]", decomp)
                if text_matches:
                    scraped.append(" ".join(t.decode("utf-8", errors="ignore") for t in text_matches))
                else:
                    runs = re.findall(rb"[\x20-\x7E]{4,}", decomp)
                    if len(runs) > 5:
                        scraped.append(" ".join(r.decode("ascii", errors="ignore") for r in runs[:500]))
            except Exception:
                continue
            if scraped and sum(len(s) for s in scraped) > 2000:
                break
        if scraped:
            return "\n".join(scraped)
    except Exception:
        pass
    return ocr_t or ""


# File types where an empty extraction is a real "nothing to read" result
# (plain text, photos without text, audio/video). Anything else that yields no
# text — unknown binaries, broken/unreadable archives, scans OCR could not read —
# is fail-closed: the file is marked unscanned and Send is blocked.
_EMPTY_TEXT_OK_TYPES = frozenset({
    "png", "jpg", "jpeg", "gif", "bmp", "tif", "tiff", "webp", "heic", "avif", "psd",
    "mp3", "wav", "m4a", "flac", "ogg", "aac", "opus", "mp4", "mov", "mkv", "avi", "webm",
    "txt", "text", "csv", "tsv", "json", "xml", "html", "htm", "md", "log", "code",
})


_KNOWN_DOC_TYPES = frozenset({
    "pdf", "docx", "xlsx", "pptx", "doc", "xls", "ppt", "odt", "ods", "odp", "rtf", "msg",
    "pages", "numbers", "key", "iwork", "zip", "7z", "gz", "rar", "tar", "eml", "epub",
    "bz2", "xz", "tgz", "tbz2", "tbz", "txz",
    # SQLite databases are parsed table-by-table (_extract_sqlite_text), so a real read counts as verified.
    "sqlite", "sqlite3", "db", "db3",
})


def _is_plain_text_bytes(raw_b: bytes) -> bool:
    """UTF-8 / UTF-16 text with (almost) only printable characters — any language."""
    if not raw_b:
        return True
    try:
        if raw_b[:2] in (b"\xff\xfe", b"\xfe\xff"):
            s = raw_b.decode("utf-16", errors="strict")
        else:
            s = raw_b.decode("utf-8", errors="strict")
    except Exception:
        return False
    if not s:
        return True
    good = sum(1 for ch in s if ch.isprintable() or ch in "\r\n\t")
    return good / len(s) >= 0.97


# Markers emitted by the agent AND the proxy extractor when content could NOT be read.
# The proxy writes "[ENCRYPTED_FILE: ...]" / "[PASSWORD_PROTECTED_FILE:...]" (underscore) while the agent
# writes "[ENCRYPTED FILE]" (space) — both spellings must count as "not scanned" (fail-closed).
_UNREADABLE_MARKERS = (
    "[UNSCANNED",
    "[ENCRYPTED FILE]",
    "[ENCRYPTED_FILE",
    "[PASSWORD_PROTECTED_FILE",
    "[EXTRACT FAILED]",
)


def _has_unreadable_marker(text: str) -> bool:
    """True when extracted text contains ANY 'could not read / encrypted / failed' marker (also inside archives)."""
    if not text:
        return False
    return any(m in text for m in _UNREADABLE_MARKERS)


def _extraction_outcome_ok(text: str, raw_b: bytes, file_name: str, content_type: str, raw_text: str) -> bool:
    """True only when the file was fully read. Unknown/unreadable content → False (fail-closed)."""
    if _has_unreadable_marker(text):
        return False
    if not raw_b or not raw_b.strip():
        return True
    try:
        real = str(detect_real_file_type(raw_b, raw_text or "", file_name, content_type) or "").lower()
    except Exception:
        real = ""
    if real in _KNOWN_DOC_TYPES:
        # A real document/archive must yield text; empty = scan could not read it.
        return bool(text)
    if real in _EMPTY_TEXT_OK_TYPES:
        # Images / audio / video / text with nothing to read are fine (nothing to scan).
        return True
    # Unknown / binary / unlabeled: only OK if the payload really is readable text.
    return bool(text) and _is_plain_text_bytes(raw_b)


def _looks_like_image_bytes(data: bytes) -> bool:
    """Real image container by magic bytes (JPEG, PNG, GIF, WebP, BMP, TIFF, HEIC/AVIF)."""
    if not data or len(data) < 12:
        return False
    if data[:3] == b"\xff\xd8\xff":
        return True
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return True
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return True
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    if data[:2] == b"BM" and len(data) >= 26:
        return True
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return True
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"avif", b"avis", b"heim", b"heis"):
        return True
    return False


def extract_file_content_timed(
    raw_b: bytes,
    file_name: str = "",
    content_type: str = "",
    raw_text: str = "",
) -> tuple[str, bool, int]:
    """Wait until extract finishes — never cut mid-extract for a short timer.

    Returns (text, ok, extract_ms). ok=False only on hard exception after one retry.
    No content-hash cache. Callers wait however long extract takes (no 3-min ceiling).
    Publishes per-file % progress for extension + desktop UI.
    """
    try:
        from agent_file_progress import begin, finish, mark_extract_done, mark_extracting, mark_reading
    except Exception:
        begin = finish = mark_extract_done = mark_extracting = mark_reading = None  # type: ignore
    fname = (file_name or "").strip() or "file"
    if begin:
        try:
            begin(fname)
            mark_reading(fname)
            mark_extracting(fname)
        except Exception:
            pass
    ok = False
    text = ""
    t0 = time.monotonic()
    try:
        for attempt in (1, 2):
            try:
                text = (extract_file_content(raw_b, file_name, content_type, raw_text) or "").strip()
                ok = _extraction_outcome_ok(text, raw_b, file_name, content_type, raw_text)
                if not ok and "[UNSCANNED" not in text:
                    text = f"[UNSCANNED: {fname}] file type could not be read" + (("\n" + text) if text else "")
                break
            except Exception as exc:
                print(
                    f"[Gateway Guard] Extract failed (attempt {attempt}/2) | {file_name} | {exc}",
                    flush=True,
                )
        ms = max(0, int((time.monotonic() - t0) * 1000))
        return text, ok, ms
    finally:
        try:
            if ok and mark_extract_done:
                mark_extract_done(fname)
            elif finish:
                finish(fname, ok=False)
        except Exception:
            pass


# No depth / size / count caps on archives. The only guard is a CYCLE check: an archive that (directly or
# through nesting) contains a byte-identical copy of itself (quine-style zip) would recurse forever.
_ARCHIVE_TLS = threading.local()


def _nested_extract(m_bytes: bytes, name: str, depth: int) -> str:
    """Extract an archive member recursively; stop only on a true self-containing cycle."""
    active = getattr(_ARCHIVE_TLS, "active", None)
    if active is None:
        active = set()
        _ARCHIVE_TLS.active = active
    h = hashlib.sha256(m_bytes).digest()
    if h in active:
        return f"[UNSCANNED: {name}] archive contains itself (cycle)"
    active.add(h)
    try:
        return extract_file_content(m_bytes, name, "", "", depth + 1)
    except RecursionError:
        # Python's own stack limit — never swallow it silently (that would drop content unnoticed).
        return f"[UNSCANNED: {name}] archive nesting exceeds the interpreter stack"
    finally:
        active.discard(h)


def extract_file_content(raw_b: bytes, file_name: str = "", content_type: str = "", raw_text: str = "", _depth: int = 0) -> str:
    """Robust extraction for DLP: PDF, DOC/DOCX, XLS/XLSX, PPT/PPTX, CSV, code, OCR images, ZIP."""
    fname = (file_name or "").strip()
    fext = os.path.splitext(fname)[1].lower()
    ct = (content_type or "").lower().strip()

    # Header/magic wins over renamed extensions — pick extract method from real type.
    try:
        real = detect_real_file_type(raw_b or b"", raw_text or "", fname, ct) if (raw_b or raw_text) else ""
    except Exception:
        real = ""
    if real:
        _real_ext = {
            "pdf": ".pdf", "docx": ".docx", "xlsx": ".xlsx", "pptx": ".pptx",
            "doc": ".doc", "xls": ".xls", "ppt": ".ppt", "rtf": ".rtf",
            "png": ".png", "jpg": ".jpg", "jpeg": ".jpg", "gif": ".gif",
            "bmp": ".bmp", "webp": ".webp", "tif": ".tiff", "tiff": ".tiff",
            "mp3": ".mp3", "wav": ".wav", "ogg": ".ogg", "flac": ".flac",
            "m4a": ".m4a", "webm": ".webm", "aac": ".aac",
            "zip": ".zip", "7z": ".7z", "gz": ".gz", "rar": ".rar", "tar": ".tar",
            "bz2": ".bz2", "xz": ".xz",
            "exe": ".exe", "csv": ".csv", "sql": ".sql", "pem": ".pem", "env": ".env",
        }.get(str(real).lower())
        _real_ct = {
            "pdf": "application/pdf",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "doc": "application/msword",
            "xls": "application/vnd.ms-excel",
            "ppt": "application/vnd.ms-powerpoint",
            "rtf": "application/rtf",
            "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
            "gif": "image/gif", "bmp": "image/bmp", "webp": "image/webp",
            "tif": "image/tiff", "tiff": "image/tiff",
            "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg",
            "flac": "audio/flac", "m4a": "audio/mp4", "webm": "audio/webm",
            "zip": "application/zip", "7z": "application/x-7z-compressed",
            "gz": "application/gzip", "csv": "text/csv",
            "exe": "application/x-msdownload",
        }.get(str(real).lower())
        # Only override when magic/MIME produced a concrete type (not empty).
        if _real_ext:
            fext = _real_ext
            # Header wins over the NAME everywhere downstream: a docx saved as notes.txt (or a PNG
            # saved as report.pdf) must be extracted as docx / png, not by its fake extension.
            if os.path.splitext(fname)[1].lower() != _real_ext:
                fname = (os.path.splitext(fname)[0] or "file") + _real_ext
        if _real_ct:
            ct = _real_ct

    # 1. Try delegated extract_upload_text_for_rules if available
    try:
        p_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "proxy"))
        parts_dir = os.path.join(p_dir, "gateway_proxy_parts")
        for _p in (parts_dir, p_dir):
            if _p not in sys.path:
                sys.path.insert(0, _p)
        # Prefer the real gateway_proxy_parts extractors (avoid stale stub modules).
        try:
            import importlib
            _eob = importlib.import_module("extract_office_backend")
            _rules = getattr(_eob, "extract_upload_text_for_rules", None)
            if _rules:
                t = _rules(raw_b, content_type=ct, raw_text=raw_text, file_name=fname)
                if t and len(t.strip()) > 3 and not (
                    t.strip().startswith("IDATx") or (len(t) < 80 and "notes.txt" in t and "ZEBRA" not in t and "Customer" not in t)
                ):
                    return t.strip()
        except Exception:
            pass
        import browser_ai_proxy
        fn = getattr(browser_ai_proxy, "extract_upload_text_for_rules", None)
        if fn:
            t = fn(raw_b, content_type=ct, raw_text=raw_text, file_name=fname)
            if t and len(t.strip()) > 3:
                return t.strip()
    except Exception:
        pass

    if not raw_b and raw_text:
        return raw_text.strip()
    if not raw_b:
        return ""

    extracted_parts = []

    # 1.35 Email / MHTML — MIME headers + bodies + attachment text
    if fext in (".eml", ".mhtml", ".mht", ".mime") or (
        raw_b.lstrip()[:64].lower().startswith((b"from:", b"from ", b"mime-version:", b"received:"))
        or b"Content-Type: multipart/" in raw_b[:4096]
    ):
        try:
            from extract_office_backend import _extract_eml_mhtml_text

            eml_txt = (_extract_eml_mhtml_text(raw_b, fname) or "").strip()
            if eml_txt:
                extracted_parts.append(eml_txt)
        except Exception as _eml_exc:
            print(f"[Gateway Guard] EML/MHTML extract failed | {fname}: {_eml_exc}", flush=True)

    # 1.4 Explicit CSV / TSV (always text — never binary path)
    if fext in (".csv", ".tsv") or "csv" in ct or "tab-separated" in ct:
        for enc in ("utf-8-sig", "utf-8", "utf-16", "utf-16-le", "utf-16-be", "cp1252", "gb18030", "latin-1"):
            try:
                dec = raw_b.decode(enc, errors="strict").strip()
                if len(dec) >= 1:
                    extracted_parts.append(dec)
                    break
            except Exception:
                continue
        if not extracted_parts:
            extracted_parts.append(raw_b.decode("utf-8", errors="ignore").strip())

    # 1.45 SVG — XML vector text (never OCR-as-blank-image)
    if (
        fext == ".svg"
        or "svg" in ct
        or (raw_b.lstrip()[:256].lower().startswith((b"<?xml", b"<svg")) and b"<svg" in raw_b[:4096].lower())
    ):
        svg_txt = ""
        try:
            from extract_office_backend import _extract_svg_text as _svg_fn
            svg_txt = (_svg_fn(raw_b) or "").strip()
        except Exception:
            svg_txt = ""
        if not svg_txt:
            try:
                _raw_svg = raw_b.decode("utf-8", errors="ignore")
                svg_txt = re.sub(r"(?is)<[^>]+>", " ", _raw_svg)
                svg_txt = re.sub(r"\s+", " ", svg_txt).strip()
            except Exception:
                svg_txt = ""
        if svg_txt:
            extracted_parts.append(svg_txt)

    # 1.5 Images OCR (PNG, JPG, JPEG, WEBP, BMP, GIF, TIFF, HEIC, AVIF, ICO) — not SVG
    if (
        not extracted_parts
        and (
            fext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".heic", ".heif", ".avif", ".ico")
            or (ct.startswith("image/") and "svg" not in ct)
        )
    ):
        img_txt = ""
        _ocr_hard_fail = False
        try:
            img_txt = extract_text_from_image(raw_b) or ""
        except Exception as _ocr_exc:
            _ocr_hard_fail = True
            print(f"[Gateway Guard] Image OCR failed | {fname}: {_ocr_exc}", flush=True)
            img_txt = ""
        if img_txt and len(img_txt.strip()) > 1:
            extracted_parts.append(img_txt.strip())
            try:
                print(
                    f"[Gateway Guard] Image OCR extract | {fname or 'image'} | {len(img_txt.strip())} chars",
                    flush=True,
                )
            except Exception:
                pass
        elif not extracted_parts and not _ocr_hard_fail and fext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff") and raw_b:
            # Empty OCR is only "blank image" when the picture itself decodes. A truncated / corrupt / oversize
            # image also yields "" - that is an UNREAD file and must not be reported as cleanly scanned.
            try:
                import io as _io_img
                from PIL import Image as _PILImg

                _im = _PILImg.open(_io_img.BytesIO(raw_b))
                _im.load()
            except Exception as _img_err:
                _ocr_hard_fail = True
                extracted_parts.append(f"[UNSCANNED: {fname or 'image'}] image could not be decoded for OCR ({str(_img_err)[:80]})")
        if (not img_txt or len(img_txt.strip()) <= 1) and not extracted_parts and not _ocr_hard_fail:
            # OCR ran OK with no text (blank/logo) — NOT Verification Failed.
            extracted_parts.append(
                f"[IMAGE:{fname or 'image'}] OCR complete — no readable text."
            )

    # 1.6 Audio Files & Voice Recordings (.mp3, .wav, .m4a, .ogg, .webm, .flac, .aac, .wma, .opus)
    if fext in (".mp3", ".wav", ".m4a", ".ogg", ".webm", ".flac", ".aac", ".wma", ".opus") or ct.startswith("audio/"):
        audio_text = ""
        try:
            from extract_office_backend import _extract_audio_metadata_text, _extract_audio_text
            meta = _extract_audio_metadata_text(raw_b)
            if meta:
                audio_text = meta
            stt = _extract_audio_text(raw_b, ct, fname)
            if stt and len(stt.strip()) > 3:
                audio_text = f"{audio_text}\n{stt}".strip() if audio_text else stt.strip()
        except Exception:
            pass
        if not audio_text:
            audio_text = f"[AUDIO FILE] {fname} ({fext.upper()})"
        extracted_parts.append(audio_text)

    # 2. PDF Documents — PyMuPDF first; OCR only when native text missing (capped pages/size)
    if raw_b.startswith(b"%PDF-") or fext == ".pdf" or "application/pdf" in ct:
        try:
            pdf_txt = _extract_pdf_smart(raw_b, fname)
            if pdf_txt and pdf_txt.strip():
                extracted_parts.append(pdf_txt.strip())
        except Exception as exc:
            print(f"[Gateway Guard] PDF extract failed | {fname}: {exc}", flush=True)

    # 2.5 RTF Documents (.rtf)
    if raw_b.startswith(b"{\\rtf") or fext == ".rtf" or "rtf" in ct:
        try:
            rtf_str = raw_b.decode("latin-1", errors="ignore")
            clean_rtf = re.sub(r"\\[a-z0-9\-]+ ?", " ", rtf_str)
            clean_rtf = re.sub(r"[{}]", " ", clean_rtf)
            clean_rtf = " ".join(clean_rtf.split())
            if len(clean_rtf) > 3:
                extracted_parts.append(clean_rtf)  # full RTF text — no 100k cut
        except Exception:
            pass

    # 2.6 Legacy OLE Office (.doc, .xls, .ppt)
    # (Windows labels .rtf as application/msword — RTF is handled above, never twice.)
    if not raw_b.startswith(b"{\\rtf") and (raw_b.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1") or fext in (".doc", ".xls", ".ppt") or "msword" in ct or "vnd.ms-excel" in ct):
        try:
            runs = []
            for s in re.findall(rb"[\x20-\x7E]{4,}", raw_b):
                d = s.decode("ascii", errors="ignore").strip()
                if len(d) >= 4 and not d.startswith(("Root Entry", "CompObj", "WordDocument", "SummaryInformation")):
                    runs.append(d)
            for u in re.findall(rb"(?:[\x20-\x7E]\x00){4,}", raw_b):
                d = u.decode("utf-16le", errors="ignore").strip()
                if len(d) >= 4:
                    runs.append(d)
            if runs:
                extracted_parts.append(" ".join(runs))  # all OLE string runs
        except Exception:
            pass

    # 3. ZIP-based Office Documents (PK\x03\x04: .docx, .xlsx, .pptx, .odt, .ods, .odp, .zip)
    if raw_b.startswith(b"PK\x03\x04") or fext in (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".zip", ".docm", ".xlsm", ".pptm"):
        try:
            import io
            import zipfile
            with zipfile.ZipFile(io.BytesIO(raw_b)) as zf:
                if any(bool(zinfo.flag_bits & 0x1) for zinfo in zf.infolist()):
                    extracted_parts.append(f"[ENCRYPTED FILE] {fname}: Password protected archive.")
                names = zf.namelist()
                # A) Word (.docx / .docm) — document + headers/footers/footnotes
                doc_xmls = [
                    n for n in names
                    if n.startswith("word/") and n.endswith(".xml")
                    and any(x in n for x in ("document", "header", "footer", "footnotes", "endnotes", "comments"))
                ] or [n for n in names if n.startswith("word/") and n.endswith(".xml")]
                if doc_xmls:
                    for xn in doc_xmls:
                        try:
                            xml_bytes = zf.read(xn)
                            txts = re.findall(r'<w:t[^>]*>([^<]+)</w:t>', xml_bytes.decode('utf-8', errors='ignore'))
                            if txts:
                                extracted_parts.append(" ".join(txts))
                        except Exception:
                            pass

                # B) Excel (.xlsx / .xlsm) — shared strings first, then sheets / inline
                xl_order = []
                if "xl/sharedStrings.xml" in names:
                    xl_order.append("xl/sharedStrings.xml")
                xl_order += sorted(
                    n for n in names
                    if n.startswith("xl/") and n.endswith(".xml") and n != "xl/sharedStrings.xml"
                    and ("worksheets/" in n or "tables/" in n or n.endswith("workbook.xml"))
                )
                if not xl_order:
                    xl_order = [n for n in names if n.startswith("xl/") and n.endswith(".xml")]
                for xn in xl_order:
                    try:
                        xml_bytes = zf.read(xn)
                        decoded = xml_bytes.decode('utf-8', errors='ignore')
                        txts = re.findall(r'<(?:t|v|is)[^>]*>([^<]+)</(?:t|v|is)>', decoded)
                        if not txts:
                            txts = re.findall(r'<t[^>]*>([^<]+)</t>', decoded)
                        if txts:
                            extracted_parts.append(" ".join(txts))
                    except Exception:
                        pass

                # C) PowerPoint (.pptx / .pptm) — slides + notes
                ppt_xmls = [
                    n for n in names
                    if (n.startswith("ppt/slides/") or n.startswith("ppt/notesSlides/"))
                    and n.endswith(".xml")
                ]
                if ppt_xmls:
                    for xn in sorted(ppt_xmls):
                        try:
                            xml_bytes = zf.read(xn)
                            txts = re.findall(r'<a:t[^>]*>([^<]+)</a:t>', xml_bytes.decode('utf-8', errors='ignore'))
                            if txts:
                                extracted_parts.append(" ".join(txts))
                        except Exception:
                            pass

                # D) OpenDocument (.odt, .ods, .odp)
                if "content.xml" in names:
                    try:
                        xml_bytes = zf.read("content.xml")
                        txts = re.findall(r'>([^<]{2,})<', xml_bytes.decode('utf-8', errors='ignore'))
                        if txts:
                            extracted_parts.append(" ".join(t.strip() for t in txts if t.strip()))
                    except Exception:
                        pass

                # E) Generic ZIP: extract EVERY member by its own type (docx/pdf/csv/nested zip ...)
                # Always for .zip archives. Office packages (.docx/.xlsx/…) already filled
                # extracted_parts above — skip member walk then to avoid duplicate noise.
                _is_plain_zip = fext == ".zip" or (
                    (content_type or "").lower() in ("application/zip", "application/x-zip-compressed")
                    and fext not in (".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".odt", ".ods", ".odp")
                )
                if _is_plain_zip or not extracted_parts:
                    _member_hits = 0
                    _member_names: list[str] = []
                    _member_scanned = 0
                    for zinfo in zf.infolist():
                        zn = zinfo.filename
                        if zn.endswith("/") or zinfo.file_size <= 0:
                            continue
                        base_zn = os.path.basename(zn) or zn
                        _member_scanned += 1
                        if len(_member_names) < 200:
                            _member_names.append(base_zn)
                        try:
                            m_bytes = zf.read(zn)
                        except Exception as _m_err:
                            # Never skip silently: unreadable member → fail-closed marker.
                            extracted_parts.append(f"[UNSCANNED: {base_zn}] archive member could not be read: {str(_m_err)[:120]}")
                            continue
                        m_txt = _nested_extract(m_bytes, base_zn, _depth)
                        if not _extraction_outcome_ok(m_txt or "", m_bytes, base_zn, "", ""):
                            extracted_parts.append(f"[UNSCANNED: {base_zn}] unsupported or unreadable file inside archive")
                            continue
                        if m_txt and m_txt.strip():
                            extracted_parts.append(f"[FILE:{base_zn}]\n" + m_txt.strip())
                            _member_hits += 1
                    if _is_plain_zip:
                        # Prompt Log: clear member list so ZIP shows like other multi-part extracts
                        if _member_names:
                            extracted_parts.insert(
                                0,
                                "[ZIP_MEMBERS: " + ", ".join(_member_names[:100]) + "]",
                            )
                        if not _member_hits and not any(
                            p.startswith("[ENCRYPTED FILE]") for p in extracted_parts
                        ):
                            # Unzipped OK but no readable text — not Verification Failed
                            extracted_parts.append(
                                f"[ZIP:{fname or 'archive'}] Unzipped {_member_scanned} member(s) — "
                                "no extractable text."
                            )
                        try:
                            print(
                                f"[Gateway Guard] ZIP archive extract | file={fname or 'archive'} "
                                f"| scanned={_member_scanned} | members_text={_member_hits} "
                                f"| members={','.join(_member_names[:40])} "
                                f"| {sum(len(p) for p in extracted_parts)} chars",
                                flush=True,
                            )
                        except Exception:
                            pass
        except Exception:
            pass

    # 3.4 7z archives (py7zr 1.x extractall)
    if not extracted_parts and (raw_b[:6] == b"7z\xbc\xaf\x27\x1c" or fext == ".7z" or "7z" in ct):
        z7 = ""
        try:
            _parts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "proxy", "gateway_proxy_parts"))
            if _parts_dir not in sys.path:
                sys.path.insert(0, _parts_dir)
            import importlib
            _eob = importlib.import_module("extract_office_backend")
            # Prefer freshly loaded module attrs (avoid stale namespace stubs).
            _z7_fn = getattr(_eob, "_extract_7z_members_text", None)
            if _z7_fn:
                z7 = (_z7_fn(raw_b) or "").strip()
            if not z7:
                _full = getattr(_eob, "_extract_text_from_file_bytes", None)
                if _full:
                    z7 = (_full(raw_b, ct, fname) or "").strip()
        except Exception as _z7_exc:
            print(f"[Gateway Guard] 7z extract failed | {fname}: {_z7_exc}", flush=True)
            z7 = ""
        if z7:
            extracted_parts.append(z7)

    # 3.5 TAR / TAR.GZ / GZ archives
    if not extracted_parts and (
        raw_b[:2] == b"\x1f\x8b" or raw_b[:3] == b"BZh" or raw_b[:6] == b"\xfd7zXZ\x00"
        or raw_b[257:262] == b"ustar" or fext in (".tar", ".tgz", ".gz", ".bz2", ".tbz2", ".xz", ".txz")
    ):
        try:
            import io
            import tarfile
            with tarfile.open(fileobj=io.BytesIO(raw_b), mode="r:*") as tf:
                for mem in tf.getmembers():
                    if not mem.isfile() or mem.size <= 0:
                        continue
                    fh = tf.extractfile(mem)
                    if fh is None:
                        extracted_parts.append(f"[UNSCANNED: {os.path.basename(mem.name)}] archive member could not be opened")
                        continue
                    m_bytes = fh.read()
                    m_txt = _nested_extract(m_bytes, os.path.basename(mem.name), _depth)
                    if m_txt and m_txt.strip():
                        extracted_parts.append(f"[{mem.name}]: " + m_txt.strip())
        except Exception:
            try:
                if raw_b[:3] == b"BZh":
                    import bz2
                    inner = bz2.decompress(raw_b)
                elif raw_b[:6] == b"\xfd7zXZ\x00":
                    import lzma
                    inner = lzma.decompress(raw_b)
                else:
                    import gzip
                    inner = gzip.decompress(raw_b)
                inner_name = os.path.splitext(fname)[0] if fname.lower().endswith((".gz", ".bz2", ".xz")) else fname
                m_txt = _nested_extract(inner, inner_name, _depth)
                if m_txt and m_txt.strip():
                    extracted_parts.append(m_txt.strip())
            except Exception:
                pass

    # 3.8 Programming / config source — prefer clean text decode (never binary strings).
    _code_exts = (
        ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp", ".cc", ".cxx", ".h", ".hpp",
        ".cs", ".go", ".rs", ".php", ".rb", ".sh", ".ps1", ".bat", ".kt", ".kts", ".swift", ".scala",
        ".r", ".m", ".mm", ".dart", ".lua", ".pl", ".pm", ".vue", ".css", ".scss", ".less",
        ".graphql", ".proto", ".ipynb", ".sql", ".json", ".jsonl", ".xml", ".html", ".htm",
        ".yaml", ".yml", ".toml", ".md", ".txt", ".log", ".ini", ".cfg", ".conf", ".env",
    )
    if not extracted_parts and (fext in _code_exts or ct.startswith("text/") or "javascript" in ct or "json" in ct):
        # JSON flatten first so nested secrets are visible to rules
        if fext in (".json", ".jsonl", ".ndjson") or "json" in ct:
            try:
                from extract_office_backend import _extract_json_structured_text

                jtxt = (_extract_json_structured_text(raw_b, fname) or "").strip()
                if jtxt:
                    extracted_parts.append(jtxt)
            except Exception:
                pass
        if not extracted_parts:
            for enc in (
                "utf-8-sig", "utf-8", "utf-16", "utf-16-le", "utf-16-be",
                "cp1252", "cp1251", "gb18030", "big5", "shift_jis", "latin-1",
            ):
                try:
                    dec = raw_b.decode(enc, errors="strict").strip()
                    if len(dec) >= 1 and dec.count("\x00") < max(1, len(dec) * 0.02):
                        extracted_parts.append(dec)
                        break
                except Exception:
                    continue

    # Real binaries (image / PDF / archive / media / exe) must never be "decoded" as text —
    # that produced huge garbage text that could falsely match rules.
    _bin_magic = (
        b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"%PDF", b"PK\x03\x04", b"\x1f\x8b", b"RIFF", b"BM",
        b"MZ", b"\x7fELF", b"Rar!", b"7z\xbc\xaf", b"\xd0\xcf\x11\xe0", b"OggS", b"fLaC", b"ID3",
    )
    _looks_binary = raw_b.startswith(_bin_magic) or fext in (
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".pdf", ".zip",
        ".exe", ".dll", ".mp3", ".wav", ".mp4",
    )
    if not _looks_binary and raw_b:
        _sample = raw_b[:4096]
        _ctrl = sum(1 for b in _sample if b < 9 or (13 < b < 32))
        _looks_binary = _ctrl > len(_sample) * 0.10 and not (raw_b[:2] in (b"\xff\xfe", b"\xfe\xff"))

    # 4. Standard text/code decoding (multi-encoding)
    if not extracted_parts and not _looks_binary:
        try:
            from extract_office_backend import _extract_plain_text_bytes

            plain = (_extract_plain_text_bytes(raw_b) or "").strip()
            if plain:
                extracted_parts.append(plain)
        except Exception:
            for enc in (
                "utf-8-sig", "utf-8", "utf-16", "utf-16-le", "utf-16-be",
                "latin-1", "cp1252", "gb18030", "big5", "shift_jis",
            ):
                try:
                    dec = raw_b.decode(enc, errors="strict").strip()
                    if len(dec) >= 2 and dec.count("\x00") < len(dec) * 0.05:
                        extracted_parts.append(dec)
                        break
                except Exception:
                    continue

    # 4.5 SQLite DB uploads
    if not extracted_parts and (
        fext in (".db", ".sqlite", ".sqlite3", ".db3") or raw_b.startswith(b"SQLite format 3\x00")
    ):
        try:
            from extract_office_backend import _extract_sqlite_text

            db_txt = (_extract_sqlite_text(raw_b, fname) or "").strip()
            if db_txt:
                extracted_parts.append(db_txt)
        except Exception:
            pass

    # 5. Binary Printable Strings Fallback (ASCII + UTF-16LE/BE) — not for images/PDF/archives
    # (OCR / PDF / ZIP extractors above own those; strings from them are noise).
    _skip_strings = raw_b.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"%PDF", b"PK\x03\x04", b"\x1f\x8b", b"RIFF")) or fext in (
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".pdf", ".zip", ".gz", ".tgz")
    if not extracted_parts and len(raw_b) >= 4 and not _skip_strings:
        try:
            from extract_office_backend import _extract_binary_strings

            bin_txt = (_extract_binary_strings(raw_b) or "").strip()
            if bin_txt:
                extracted_parts.append(bin_txt)
        except Exception:
            bin_parts = []
            try:
                strs = re.findall(rb'[\x20-\x7E]{4,}', raw_b)
                for s_bytes in strs:
                    s_dec = s_bytes.decode("ascii", errors="ignore").strip()
                    if len(s_dec) >= 4:
                        bin_parts.append(s_dec)
            except Exception:
                pass
            try:
                u16_strs = re.findall(rb'(?:[\x20-\x7E]\x00){4,}', raw_b)
                for u_bytes in u16_strs:
                    u_dec = u_bytes.decode("utf-16le", errors="ignore").strip()
                    if len(u_dec) >= 4 and u_dec not in bin_parts:
                        bin_parts.append(u_dec)
            except Exception:
                pass
            if bin_parts:
                extracted_parts.append(" ".join(bin_parts))

    result = "\n".join(p for p in extracted_parts if p.strip()).strip()
    return result or raw_text


def control_target_raw(gov: dict, target_key: str) -> str:
    """Per-control Target Websites list (same rule as the extension and the dashboard).

    Empty / "none" = the control is off for every site; "ALL" / "*" = every monitored Target.
    governance_target_websites is only a legacy mirror of the clipboard list, so it must never
    leak into other controls.
    """
    gov = gov or {}
    raw = str(gov.get(target_key) or "").strip()
    if not raw and target_key == "clipboard_target_websites":
        raw = str(gov.get("governance_target_websites") or "").strip()
    return raw


def _is_control_active_for_site(host: str, configured_sites: str) -> bool:
    raw = (configured_sites or "").strip()
    if not raw or raw.lower() == "none":
        return False
    if raw.upper() in ("ALL", "*"):
        return True
    if not host:
        return False
    h = _normalize_host_domain(host.lower())
    for item in re.split(r'[,;\s]+', raw.lower()):
        cand = item.strip()
        if not cand or cand in ("none", "all", "*"):
            continue
        # Same cleaning as admin NormalizeDomain — strip URL/port/www/*.
        if "://" in cand:
            cand = cand.split("://", 1)[1]
        cand = cand.split("/")[0].split("?")[0].split("#")[0]
        if ":" in cand and not cand.startswith("["):
            host_part, _, maybe_port = cand.rpartition(":")
            if maybe_port.isdigit():
                cand = host_part
        cand = cand.lstrip("*@.").removeprefix("www.").lstrip("*@.").rstrip(".")
        cand = _normalize_host_domain(cand)
        if not cand:
            continue
        if h == cand or h.endswith("." + cand):
            return True
    return False

def _rules_still_match(text: str) -> bool:
    """True if any BLOCK/REDACT rule still matches the text (post-redaction safety check)."""
    if not text:
        return False
    for r in dynamic_rules() or []:
        act = str(r.get("action") or "").upper()
        if act not in ("REDACT", "REDACTED", "BLOCK", "BLOCKED"):
            continue
        pat = str(r.get("pattern") or "")
        if not pat:
            continue
        try:
            if rule_hit(_compile_rule_pattern(pat), text):
                return True
        except Exception:
            continue
    return False


_OFFICE_TEXT_NODES = re.compile(r"(<(?:w:t|t|a:t)(?:\s[^>]*)?>)([^<]*)(</(?:w:t|t|a:t)>)")


def _redact_office_bytes(raw: bytes, rule: str) -> bytes | None:
    """DOCX / XLSX / PPTX: mask matching values inside every XML text node, keep layout."""
    import io
    import zipfile
    from xml.sax.saxutils import escape, unescape

    try:
        src = zipfile.ZipFile(io.BytesIO(raw))
    except Exception:
        return None
    out = io.BytesIO()
    changed = False
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            name = info.filename.lower()
            if name.endswith(".xml") and (name.startswith(("word/", "xl/", "ppt/"))):
                xml = data.decode("utf-8", errors="ignore")

                def _mask(m):
                    nonlocal changed
                    plain = unescape(m.group(2))
                    masked = redact_prompt_text(plain, rule) if plain.strip() else plain
                    if masked != plain:
                        changed = True
                        return m.group(1) + escape(masked) + m.group(3)
                    return m.group(0)

                new_xml = _OFFICE_TEXT_NODES.sub(_mask, xml)
                if new_xml != xml:
                    data = new_xml.encode("utf-8")
            dst.writestr(info, data)
    return out.getvalue() if changed else None


@_pymupdf_serialized
def _redact_pdf_bytes(raw: bytes, rule: str) -> bytes | None:
    """PDF: true redaction with PyMuPDF — matched text is removed and covered by a black box."""
    try:
        import pymupdf as fitz
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            return None
    try:
        doc = _open_real_pdf(fitz, raw)
    except Exception:
        return None
    if doc is None:
        return None
    hits = 0
    try:
        for page in doc:
            text = page.get_text() or ""
            if not text.strip():
                continue
            masked = redact_prompt_text(text, rule)
            if masked == text:
                continue
            # Every original token that the mask changed is searched and redacted on the page.
            originals = set(re.findall(r"\S+", text)) - set(re.findall(r"\S+", masked))
            for tok in originals:
                for rect in page.search_for(tok):
                    page.add_redact_annot(rect, fill=(0, 0, 0))
                    hits += 1
            if hits:
                page.apply_redactions()
        if not hits:
            return None
        return doc.tobytes(garbage=3, deflate=True)
    except Exception:
        return None
    finally:
        try:
            doc.close()
        except Exception:
            pass


def redact_file_bytes(file_name: str, content_type: str, raw: bytes, rule: str) -> bytes | None:
    """Masked copy of a binary document, or None when it cannot be masked SAFELY (-> block).

    The masked copy is re-extracted and re-checked: if any BLOCK/REDACT rule still
    matches (e.g. a number split across Word runs), None is returned so the file is blocked.
    """
    fext = os.path.splitext(file_name or "")[1].lower()
    ct = (content_type or "").lower()
    masked = None
    if fext in (".docx", ".xlsx", ".pptx") or "openxmlformats" in ct:
        masked = _redact_office_bytes(raw, rule)
    elif fext == ".pdf" or "pdf" in ct or raw[:5] == b"%PDF-":
        masked = _redact_pdf_bytes(raw, rule)
    if not masked:
        return None
    try:
        check_text = extract_file_content(masked, file_name=file_name, content_type=content_type, raw_text="")
    except Exception:
        return None
    if _rules_still_match(check_text):
        return None
    return masked


class _PerRequestDict:
    """dict-like store private to the calling thread.

    The Guard HTTP server handles each browser request on its own thread. A single shared dict let
    one upload's masked copies be cleared or replaced by a parallel upload (two files attached
    quickly) and let a file inherit the previous request's masked copy of the same name.
    """

    _tl = threading.local()

    def _d(self) -> dict:
        d = getattr(self._tl, "d", None)
        if d is None:
            d = self._tl.d = {}
        return d

    def clear(self) -> None:
        self._d().clear()

    def __setitem__(self, k, v) -> None:
        self._d()[k] = v

    def __getitem__(self, k):
        return self._d()[k]

    def __contains__(self, k) -> bool:
        return k in self._d()

    def __iter__(self):
        return iter(list(self._d()))

    def __len__(self) -> int:
        return len(self._d())

    def keys(self):
        return list(self._d().keys())

    def get(self, k, default=None):
        return self._d().get(k, default)


_LAST_REDACTED_B64 = _PerRequestDict()


def _split_file_redaction(files_list: list, violating: list, file_text_map: dict, rule: str) -> tuple[list, dict]:
    """REDACT rule hit inside uploaded files (browser).

    Text files -> masked text. Word / Excel / PowerPoint / PDF -> masked copy of the same
    format (text nodes masked / PDF true redaction), re-checked before use.
    Anything that cannot be masked safely (images, audio, scanned PDFs, split runs) -> block.
    Returns (files_to_block, {file_name: redacted_text}); masked binary copies are put in
    _LAST_REDACTED_B64 {file_name: base64} for the caller's response.
    """
    import base64 as _b64

    _LAST_REDACTED_B64.clear()
    types, raws = {}, {}
    for f in files_list or []:
        if isinstance(f, dict) and f.get("name"):
            nm = str(f.get("name")).strip()
            types[nm] = str(f.get("type") or "")
            raws[nm] = str(f.get("base64") or "")
    binary, redacted = [], {}
    for fn in violating or []:
        text = file_text_map.get(fn) or ""
        if text and is_text_redactable_file(fn, types.get(fn, "")):
            masked = redact_prompt_text(text, rule or "")
            if masked and masked != text:
                redacted[fn] = masked
                continue
        raw_b64 = raws.get(fn, "")
        if raw_b64:
            try:
                masked_bytes = redact_file_bytes(fn, types.get(fn, ""), _b64.b64decode(raw_b64.split(",")[-1]), rule or "")
            except Exception:
                masked_bytes = None
            if masked_bytes:
                _LAST_REDACTED_B64[fn] = _b64.b64encode(masked_bytes).decode("ascii")
                redacted[fn] = redact_prompt_text(text, rule or "") if text else ""
                continue
        binary.append(fn)
    return binary, redacted


# Rule check reads the whole extracted file text (was 50K/100K chars, so rules
# never saw content further down in big files).
GW_RULE_TEXT_MAX = 1 << 40  # no size at which file text stops being checked


def _check_prompt_raw(
    host: str,
    url: str,
    prompt: str,
    files: list | None = None,
    upload_images: list | None = None,
    is_blocked: bool = False,
    rule: str = "",
    eval_id: str = "",
    action: str = "",
    original_prompt: str = "",
    eval_only: bool = False,
    monitor: str = "browser",
    send_log: bool = False,
    user_email: str = "",
) -> dict:
    """Evaluate browser extension prompts, files, and images against Gateway DLP policies."""
    import base64
    # Masked copies belong to ONE request: never reuse a previous file's copy by name.
    _LAST_REDACTED_B64.clear()
    # `url` here is the chat PAGE url (extension) — never a telemetry request url; testing it
    # dropped every prompt on a page whose address contains /ces/, /uc/, /lat/ ... unchecked.
    if _is_telemetry_payload(prompt, ""):
        return {"blocked": False, "passthrough": True, "action": "Allowed", "message": "", "rule": ""}
    # Desktop/web composer placeholders are not real user prompts.
    _ph = " ".join((prompt or "").strip().lower().split())
    if _ph in {
        "work with chatgpt",
        "message chatgpt",
        "ask chatgpt",
        "ask anything",
        "ask me anything",
        "send a message",
        "type a message",
        "ask claude",
        "message claude",
        "ask gemini",
        "ask copilot",
        "ask perplexity",
    } or (_ph.startswith("work with ") and len(_ph) <= 28):
        return {"blocked": False, "passthrough": True, "action": "Allowed", "message": "", "rule": ""}
    # Immediate site block check
    clean_h = (host or "").strip().lower()
    if clean_h.startswith("www."):
        clean_h = clean_h[4:]
    if ":" in clean_h:
        clean_h = clean_h.split(":", 1)[0]
    b_hosts = blocked_hosts()
    for bh in b_hosts:
        bh_clean = bh.lower().strip()
        if bh_clean and (clean_h == bh_clean or clean_h.endswith("." + bh_clean)):
            return {
                "blocked": True,
                "action": "Blocked",
                "rule": "Site Blocked",
                # Same copy as extension renderBlockedPage + proxy make_site_blocked_response
                "message": f"Access to {clean_h} is blocked by your organization's security policy.",
            }

    global _LAST_UNREDACTED_PROMPTS
    prompt = re.sub(r'[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]', '', prompt or '').replace('\u00A0', ' ').strip()
    orig_p = re.sub(r"[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]", "", original_prompt or "").replace("\u00A0", " ").strip()
    dom_key = (clean_h or "default").lower()
    if orig_p and not orig_p.upper().startswith("[REDACTED]") and len(orig_p) >= 2 and not _prompt_looks_masked(orig_p):
        _LAST_UNREDACTED_PROMPTS[dom_key] = orig_p
    elif prompt and not prompt.upper().startswith("[REDACTED]") and len(prompt) >= 2 and not _prompt_looks_masked(prompt):
        _LAST_UNREDACTED_PROMPTS[dom_key] = prompt
    elif prompt.upper().startswith("[REDACTED]") or _prompt_looks_masked(prompt) or _prompt_looks_masked(orig_p):
        # Only a masked / "[REDACTED]" placeholder may be mapped back to the user's real text.
        # An EMPTY prompt (file sent without a caption) must stay empty — reusing the
        # previous send's text leaked an old caption into the log and could block a
        # clean file because the earlier prompt matched a rule.
        cached_p = _LAST_UNREDACTED_PROMPTS.get(dom_key)
        if cached_p and not _prompt_looks_masked(cached_p):
            if not orig_p or _prompt_looks_masked(orig_p):
                orig_p = cached_p
    if orig_p and (not prompt or prompt == "[REDACTED]" or prompt.startswith("[REDACTED]") or _prompt_looks_masked(prompt)):
        prompt = orig_p
    # Prompt Logs must keep the original; never prefer a masked sibling.
    if orig_p and prompt and _prompt_looks_masked(prompt) and not _prompt_looks_masked(orig_p):
        text = orig_p
    else:
        text = orig_p or prompt
    eval_text = text
    raw_files_list = files if isinstance(files, list) else []
    images_list = upload_images if isinstance(upload_images, list) else []

    # Same name, different content = different files (all sites). Every per-file map below
    # is keyed by name, so give later same-name files a unique label "name (2).ext" and each
    # one is extracted, rule-checked and logged on its own. Same content stays one file.
    try:
        _by_name: dict = {}
        _relabelled = []
        for _f in raw_files_list:
            if not isinstance(_f, dict):
                _relabelled.append(_f)
                continue
            _n = str(_f.get("name") or "").strip()
            _body = str(_f.get("base64") or "") or str(_f.get("text") or "")
            _fp = (int(_f.get("size") or 0), hashlib.sha1(_body.encode("utf-8", "ignore")).hexdigest()[:12] if _body else "")
            _seen = _by_name.setdefault(_n.lower(), [])
            if _n and _seen and _fp not in _seen and (_fp[0] or _fp[1]):
                _stem, _dot, _ext = _n.rpartition(".")
                if not _dot:
                    _stem, _ext = _n, ""
                _f = dict(_f, name=f"{_stem} ({len(_seen) + 1})" + (f".{_ext}" if _ext else ""))
            if _fp not in _seen:
                _seen.append(_fp)
            _relabelled.append(_f)
        raw_files_list = _relabelled
    except Exception:
        pass

    # Clean and deduplicate files_list. Truncated DOM names ("report....docx") are kept
    # when they still carry bytes/base64/text — omitting them was a content fail-open.
    cleaned_files = []
    seen_fnames = set()
    for f in raw_files_list:
        fn = (f.get("name") if isinstance(f, dict) else str(f)).strip()
        if not fn:
            continue
        fn_lower = fn.lower()
        if fn_lower in seen_fnames:
            continue
        has_payload = False
        if isinstance(f, dict):
            has_payload = bool(
                str(f.get("base64") or "").strip()
                or str(f.get("text") or "").strip()
                or str(f.get("extracted_text") or "").strip()
                or int(f.get("size") or 0) > 0
                or str(f.get("path") or "").strip()
            )
        # Skip pure truncated name stubs with no payload only.
        if ("..." in fn or "\u2026" in fn) and not has_payload:
            continue
        seen_fnames.add(fn_lower)
        cleaned_files.append(f)
    files_list = cleaned_files

    # Images that arrive only in upload_images (no matching file entry) must go through the same
    # file pipeline (OCR/DLP, per-file verdict, Prompt Log row) on predict AND send. Before this,
    # such images were silently skipped on the predict path and never scanned or logged.
    # Images already present as a file entry (same base64) are not duplicated.
    # Multiset match: N identical staged images with N file entries -> 0 extras; N identical
    # staged images with 0 file entries -> N extras (each attachment is its own row).
    _known_b64: dict[str, int] = {}
    for f in files_list:
        if isinstance(f, dict):
            _k = str(f.get("base64") or "").strip()
            if _k:
                _known_b64[_k] = _known_b64.get(_k, 0) + 1
    _extra_imgs: list[dict] = []
    for _ii, _img in enumerate(images_list):
        if not isinstance(_img, str) or not _img.strip():
            continue
        _ib64 = _img.split(",")[-1].strip() if "," in _img else _img.strip()
        if not _ib64:
            continue
        if _known_b64.get(_ib64, 0) > 0:
            _known_b64[_ib64] -= 1
            continue
        _head = _img[:40].lower()
        _imime = "image/png"
        if "jpeg" in _head or "jpg" in _head:
            _imime = "image/jpeg"
        elif "webp" in _head:
            _imime = "image/webp"
        _extra_imgs.append({
            "name": f"staged_image_{len(_extra_imgs) + 1}.{_imime.split('/')[-1]}",
            "type": _imime,
            "base64": _ib64,
            "size": (len(_ib64) * 3) // 4,
        })
    if _extra_imgs:
        files_list = list(files_list) + _extra_imgs

    # Instant check deduplication for identical requests within 10 seconds (bypass for explicit governance actions)
    is_governance_action = bool(
        prompt.startswith("--drag drop")
        or prompt.startswith("--copy paste")
        or prompt.startswith("--download")
        or prompt.startswith("--screenshot")
        or prompt.startswith("--corporate account")
        or "[screenshot" in prompt.lower()
        or "[screen capture" in prompt.lower()
        or is_blocked
    )
    # Fingerprint includes size + content hash so same-name re-upload never reuses an old
    # decision (fresh extract + rule check every attach).
    _fp_parts: list[str] = []
    for _cf in files_list:
        if not isinstance(_cf, dict):
            continue
        _cn = str(_cf.get("name") or "").strip().lower()
        _cs = int(_cf.get("size") or 0)
        _cbody = str(_cf.get("base64") or "") or str(_cf.get("text") or "")
        _ch = hashlib.sha1(_cbody.encode("utf-8", "ignore")).hexdigest()[:12] if _cbody else ""
        _fp_parts.append(f"{_cn}:{_cs}:{_ch}")
    file_sig = ",".join(sorted(_fp_parts)) if _fp_parts else ",".join(sorted(seen_fnames))
    prompt_req_key = f"{clean_h}|{file_sig}|{prompt[:150]}"
    now_ts = time.time()
    if eval_id:
        # Identical in-flight eval_id only (double-post) — not a new attach of the same filename.
        with _RECENT_FILE_POSTS_LOCK:
            cached_dec = _RECENT_FILE_POSTS.get("eval_dec|" + eval_id)
            cached_ts = _RECENT_FILE_POSTS.get("eval_ts|" + eval_id, 0)
            if cached_dec and (now_ts - cached_ts < 1.0):
                return dict(cached_dec)
    elif not is_governance_action:
        with _RECENT_FILE_POSTS_LOCK:
            cached_dec = _RECENT_FILE_POSTS.get("decision|" + prompt_req_key)
            cached_ts = _RECENT_FILE_POSTS.get("ts|" + prompt_req_key, 0)
            # Same-instant double post only. The same prompt sent again ~1 s later is a NEW
            # send: it must be evaluated and get its own Prompt Log row.
            if cached_dec and (now_ts - cached_ts < 0.3):
                return dict(cached_dec)

    # Caption / prior-eval reuse: suppress ORPHAN text-only Prompt Log rows that belong
    # to a recent file+caption Send (even when eval_id is set — fast-path always sends one).
    # Still NEVER skip explicit governance / blocked attempts.
    if (
        not files_list
        and not images_list
        and text
        and not is_governance_action
        and not is_blocked
    ):
        clean_text = " ".join(re.sub(r'[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]', '', text).replace('\u00A0', ' ').strip().split()).lower()
        if clean_text:
            with _RECENT_FILE_CAPTIONS_LOCK:
                now_c = time.time()
                for cap_k, cap_ts in list(_RECENT_FILE_CAPTIONS.items()):
                    if now_c - cap_ts > 12.0:
                        _RECENT_FILE_CAPTIONS.pop(cap_k, None)
                    elif cap_k == clean_text and (now_c - cap_ts < 8.0):
                        # Already logged as file+caption — do not create a second text-only row.
                        return {
                            "blocked": False,
                            "action": "Allowed",
                            "rule": "",
                            "message": "",
                            "redacted_prompt": "",
                            "passthrough": True,
                        }
            # Without eval_id: also reuse recent file-eval decisions for the same caption.
            if not eval_id:
                with _RECENT_EXTENSION_EVALS_LOCK:
                    for ev in _RECENT_EXTENSION_EVALS:
                        if (now_ts - float(ev.get("time") or 0) < 15.0):
                            ev_preview = (ev.get("preview") or "").lower()
                            ev_files = ev.get("files") or []
                            # If earlier eval blocked because of a file, but current send has NO files (user removed file),
                            # NEVER reuse that file-based block! Let clean prompt re-evaluate.
                            if ev_files and bool(ev.get("is_blocked")):
                                continue
                            if ev_files and ev_preview and (ev_preview == clean_text[:150] or clean_text[:150].startswith(ev_preview) or ev_preview.startswith(clean_text[:150])):
                                return {
                                    "blocked": bool(ev.get("is_blocked")),
                                    "action": str(ev.get("action") or "Allowed"),
                                    "rule": str(ev.get("rule") or ""),
                                    "message": str(ev.get("message") or ""),
                                    "redacted_prompt": "",
                                }

    file_names = []
    file_extracted_texts = []
    file_text_map = {}

    # Parallel extract first (wait until each file finishes — no time-cut). Rules after extract.
    # No content-hash cache — every attach re-extracts.
    _extract_jobs = []
    for _fi, f in enumerate(files_list):
        if not isinstance(f, dict):
            continue
        fname = str(f.get("name") or "").strip()
        ctype = str(f.get("type") or "application/octet-stream").strip()
        fext = os.path.splitext(fname)[1].lower()
        norm_fext = fext.lstrip(".").lower()
        ftext = str(f.get("text") or "").strip()
        fb64 = str(f.get("base64") or "").strip()
        raw_b = b""
        if fb64:
            try:
                import base64
                _b64_src = fb64.split(",", 1)[1] if fb64.startswith("data:") and "," in fb64 else fb64
                raw_b = base64.b64decode(_b64_src)
            except Exception:
                # Corrupt base64 used to leave the file EMPTY and "ok" (nothing scanned, then Allowed).
                f["extract_failed"] = True
                f["extract_ok"] = False
                f["extracted_text"] = f"[UNSCANNED: {fname}] file data could not be decoded"
        if not raw_b and ftext:
            try:
                raw_b = ftext.encode("utf-8", errors="ignore")
            except Exception:
                pass
        if not raw_b and fext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".svg", ".tif", ".tiff") and images_list:
            for img_cand in images_list:
                if isinstance(img_cand, str) and img_cand:
                    cand_b64 = img_cand.split(",")[-1] if "," in img_cand else img_cand
                    try:
                        cand_bytes = base64.b64decode(cand_b64)
                        if len(cand_bytes) >= 8:
                            raw_b = cand_bytes
                            fb64 = cand_b64
                            f["base64"] = fb64
                            if not ctype or ctype == "application/octet-stream":
                                ctype = f"image/{norm_fext or 'png'}"
                                f["type"] = ctype
                            break
                    except Exception:
                        pass
        f["_raw_b_cache"] = raw_b
        f["_ctype_cache"] = ctype
        f["_fb64_cache"] = fb64
        # Delivery proof for the extension: how many bytes Guard actually received, and the
        # header-detected real type (never trust the file name or the browser MIME alone).
        f["received_bytes"] = len(raw_b or b"")
        try:
            f["detected_real_type"] = detect_real_file_type(raw_b or b"", ftext, fname, ctype) if (raw_b or ftext) else ""
        except Exception:
            f["detected_real_type"] = ""
        # Reuse MitM extract when the same bytes were already extracted at upload.
        # Re-extract only when bytes are new or the prior extract is empty/failed.
        prior_ext = str(f.get("extracted_text") or "").strip()
        if prior_ext and not raw_b:
            continue
        if raw_b:
            reused = _reuse_mitm_extract(raw_b)
            if reused:
                f["extracted_text"] = reused
                f["extract_ok"] = True
                f["extract_pct"] = 100
                f["extract_chars"] = len(reused)
                f["extract_ms"] = 0
                continue
            f["extracted_text"] = ""  # force fresh extract for this attach
        _extract_jobs.append((_fi, fname, ctype, ftext, raw_b))

    if _extract_jobs:
        import concurrent.futures

        def _job_extract(job):
            _fi, fname, ctype, ftext, raw_b = job
            text, ok, ms = extract_file_content_timed(raw_b, file_name=fname, content_type=ctype, raw_text=ftext)
            return _fi, text, ok, ms

        try:
            from config_caches_rules import bulk_extract_workers as _bulk_workers
            workers = _bulk_workers(len(_extract_jobs), floor=4, ceiling=64)
        except Exception:
            try:
                _cpu = int(os.cpu_count() or 4)
            except Exception:
                _cpu = 4
            workers = min(32, max(4, min(len(_extract_jobs), max(_cpu * 2, 8))))
        print(
            f"[Gateway Guard] Bulk file extract | files={len(_extract_jobs)} | workers={workers}",
            flush=True,
        )
        _done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for _fi, text, ok, ms in pool.map(_job_extract, _extract_jobs):
                _done += 1
                f = files_list[_fi]
                if not isinstance(f, dict):
                    continue
                fname_j = str(f.get("name") or "").strip() or "file"
                if text:
                    f["extracted_text"] = text
                else:
                    # Never leave a file with silent empty extract when bytes were present.
                    raw_len = int(f.get("received_bytes") or 0)
                    if raw_len > 0:
                        text = f"[UNSCANNED: {fname_j}] file type could not be read"
                        f["extracted_text"] = text
                        ok = False
                f["extract_ok"] = ok
                f["extract_ms"] = int(ms or 0)
                f["extract_pct"] = 100 if ok and text else (100 if ok else 0)
                f["extract_chars"] = len(text or "")
                if not ok:
                    f["extract_failed"] = True
                if _done == len(_extract_jobs) or _done % 50 == 0:
                    print(
                        f"[Gateway Guard] Bulk extract progress {_done}/{len(_extract_jobs)}",
                        flush=True,
                    )
        # Guarantee every job slot was written — pool.map can skip if a worker died hard.
        for _fi, fname, _ctype, _ftext, raw_b in _extract_jobs:
            f = files_list[_fi] if _fi < len(files_list) else None
            if not isinstance(f, dict):
                continue
            if f.get("extracted_text") or f.get("extract_ok") is not None or f.get("extract_failed"):
                continue
            marker = f"[UNSCANNED: {fname or 'file'}] extract worker returned no result"
            f["extracted_text"] = marker
            f["extract_ok"] = False
            f["extract_failed"] = True
            f["extract_pct"] = 0
            f["extract_chars"] = len(marker)
            f["extract_ms"] = 0

    for f in files_list:
        if isinstance(f, dict):
            fname = str(f.get("name") or "").strip()
            ctype = str(f.get("_ctype_cache") or f.get("type") or "application/octet-stream").strip()
            if fname and fname not in file_names:
                file_names.append(fname)
            fext = os.path.splitext(fname)[1].lower()
            norm_fext = fext.lstrip(".").lower()
            ftext = str(f.get("text") or "").strip()
            fb64 = str(f.get("_fb64_cache") or f.get("base64") or "").strip()
            raw_b = f.get("_raw_b_cache") if isinstance(f.get("_raw_b_cache"), (bytes, bytearray)) else b""

            extracted = str(f.get("extracted_text") or "").strip()
            if not extracted and not f.get("extract_failed"):
                extracted = extract_file_content(raw_b, file_name=fname, content_type=ctype, raw_text=ftext)
                if not _extraction_outcome_ok(extracted, raw_b, fname, ctype, ftext):
                    f["extract_failed"] = True
                    f["extract_ok"] = False
                    extracted = extracted or f"[UNSCANNED: {fname}] file type could not be read"
                    f["extracted_text"] = extracted

            # Fail-closed marker: extract failed after retry → block + Verification Failed.
            if f.get("extract_failed") or f.get("extract_ok") is False:
                if not extracted:
                    extracted = "[EXTRACT FAILED] File verification failed."
                    f["extracted_text"] = extracted

            f_content = extracted or ftext or ""
            if f_content:
                f["extracted_text"] = f_content
                file_extracted_texts.append(f_content)
            # Always register the file so filename rules still match when extract is empty
            # (images / binaries / OCR miss).
            if fname and fname not in file_text_map:
                file_text_map[fname] = f_content

            # When the file bytes arrived (base64), Guard's own fresh extract is the only content
            # used for rules — never a client-sent / earlier-extracted text of the same file.
            if ftext and len(ftext.strip()) > 0 and not fb64:
                eval_text += f"\n{ftext[:GW_RULE_TEXT_MAX]}"
            if extracted and len(extracted.strip()) > 3:
                eval_text += f"\n{extracted[:GW_RULE_TEXT_MAX]}"

            if fext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".svg", ".tif", ".tiff") and fb64:
                img_data = fb64 if fb64.startswith("data:") else f"data:image/{norm_fext or 'png'};base64,{fb64}"
                if img_data not in images_list:
                    images_list.append(img_data)
            f.pop("_raw_b_cache", None)
            f.pop("_ctype_cache", None)
            f.pop("_fb64_cache", None)
        elif isinstance(f, str) and f.strip():
            fn = f.strip()
            if fn not in file_names:
                file_names.append(fn)
            if fn not in file_text_map:
                file_text_map[fn] = ""

    # Anti-spoofing real file type check against restricted or allowed extensions
    block_ext_enabled = bool(_governance_cache.get("block_file_extension"))
    file_ext_target = str(_governance_cache.get("file_extension_target_websites") or "")
    restricted_str = str(_governance_cache.get("restricted_file_extensions") or "")
    allowed_str = str(_governance_cache.get("allowed_file_extensions") or "")
    mode = str(_governance_cache.get("file_extension_mode") or "block_listed")

    violating_ext_files = []
    violating_ext_types = []
    if block_ext_enabled and _is_control_active_for_site(host, file_ext_target):
        for cf in files_list:
            cf_name = (cf.get("name") if isinstance(cf, dict) else str(cf)).strip()
            cf_ext = os.path.splitext(cf_name)[1].lower()
            cf_norm = cf_ext.lstrip('.').lower()
            cf_raw = b""
            cf_text = ""
            cf_type = ""
            if isinstance(cf, dict):
                cf_type = str(cf.get("type") or "application/octet-stream").strip()
                cf_b64 = str(cf.get("base64") or "").strip()
                cf_text = str(cf.get("text") or "").strip()
                if cf_b64:
                    try:
                        import base64
                        cf_raw = base64.b64decode(cf_b64)
                    except Exception:
                        pass
                if not cf_raw and cf_text:
                    try:
                        cf_raw = cf_text.encode("utf-8", errors="ignore")
                    except Exception:
                        pass
            cf_real = detect_real_file_type(cf_raw, cf_text, cf_name, cf_type)
            def _norm_ext_alias(e: str) -> str:
                e = (e or "").strip().lstrip(".").lower()
                if e in ("jpeg", "jpe"):
                    return "jpg"
                if e in ("docm", "dotx", "dotm"):
                    return "docx"
                if e in ("xlsm", "xltx", "xltm"):
                    return "xlsx"
                if e in ("pptm", "potx", "potm"):
                    return "pptx"
                if e == "htm":
                    return "html"
                if e == "tif":
                    return "tiff"
                return e

            if mode == "allow_listed" and allowed_str.strip():
                allowed_list = [
                    _norm_ext_alias(x)
                    for x in re.split(r"[,;\s]+", allowed_str)
                    if x.strip()
                ]
                allowed_list = [x for x in allowed_list if x]
                if allowed_list:
                    # HEADER wins: real sniffed type must be on the allow-list.
                    # Filename alone must not pass a renamed binary (exe → report.pdf).
                    real_n = _norm_ext_alias(cf_real)
                    name_n = _norm_ext_alias(cf_norm)
                    if real_n:
                        is_allowed = real_n in allowed_list
                    else:
                        is_allowed = bool(name_n and name_n in allowed_list)
                    if not is_allowed:
                        if cf_name and cf_name not in violating_ext_files:
                            violating_ext_files.append(cf_name)
            elif mode != "allow_listed" and restricted_str.strip():
                restricted_list = [
                    _norm_ext_alias(x)
                    for x in re.split(r"[,;\s]+", restricted_str)
                    if x.strip()
                ]
                restricted_list = [x for x in restricted_list if x]
                if restricted_list:
                    real_n = _norm_ext_alias(cf_real)
                    name_n = _norm_ext_alias(cf_norm)
                    m_ext = real_n if (real_n and real_n in restricted_list) else (
                        name_n if (name_n and name_n in restricted_list) else ""
                    )
                    if m_ext:
                        if cf_name and cf_name not in violating_ext_files:
                            violating_ext_files.append(cf_name)
                        ext_tag = f".{m_ext}"
                        if ext_tag not in violating_ext_types:
                            violating_ext_types.append(ext_tag)

    if violating_ext_files:
        f_str = ", ".join(f"'{fn}'" for fn in violating_ext_files)
        types_str = ", ".join(violating_ext_types) if violating_ext_types else ""
        if mode == "allow_listed":
            msg = (
                f"File {f_str} is not permitted. Only approved file types ({', '.join('.' + e for e in allowed_list)}) may be uploaded. Please remove this file before sending."
                if len(violating_ext_files) == 1 else
                f"Files {f_str} are not permitted. Only approved file types ({', '.join('.' + e for e in allowed_list)}) may be uploaded. Please remove these files before sending."
            )
        else:
            msg = (
                f"File {f_str} ({types_str}) is restricted by corporate DLP policy. Please remove this file before sending."
                if len(violating_ext_files) == 1 else
                f"Files {f_str} ({types_str}) are restricted by corporate DLP policy. Please remove these files before sending."
            )
        # Admin's own File Extension warning (Browser Settings) wins over the generated text.
        custom_msg = str(_governance_cache.get("file_extension_block_message") or "").strip()
        if custom_msg:
            msg = custom_msg
        return {
            "blocked": True,
            "action": "Blocked",
            "message": msg,
            "rule": f"Restricted File Type ({types_str.upper()})" if types_str else "Restricted File Type",
            "violating_files": violating_ext_files,
            "file_verdicts": {fn: "Blocked" for fn in violating_ext_files},
            "redacted_prompt": "",
        }

    # Policy check: Block file uploads completely on designated targets
    block_upload_enabled = bool(_governance_cache.get("block_upload"))
    upload_target = str(_governance_cache.get("upload_target_websites") or "")
    if block_upload_enabled and files_list and _is_control_active_for_site(host, upload_target):
        upload_msg = str(_governance_cache.get("upload_warning") or "File uploads to this AI platform are disabled by corporate policy.")
        all_upl = [f.get("name") if isinstance(f, dict) else str(f) for f in files_list]
        return {
            "blocked": True,
            "action": "Blocked",
            "message": upload_msg,
            "rule": "File Upload Restricted",
            "violating_files": all_upl,
            "file_verdicts": {fn: "Blocked" for fn in all_upl},
            "redacted_prompt": "",
        }

    violating_files = []
    file_violation_map = {}  # fn -> {"is_blocked": bool, "action": str, "rule": str, "message": str, "matched_words": list}
    prompt_violated = False
    block_message = ""
    matched_rule_dict = None
    matched_action = ""
    matched_words_all: list[str] = []
    raw_prompt_text = (prompt or "").strip()

    # Early governance trigger detection (evaluated only when policy is enabled and active for host)
    drag_target = control_target_raw(_governance_cache, "drag_drop_target_websites")
    clip_target = control_target_raw(_governance_cache, "clipboard_target_websites")
    shot_target = control_target_raw(_governance_cache, "screenshot_target_websites")
    dl_target = control_target_raw(_governance_cache, "download_target_websites")
    corp_target = control_target_raw(_governance_cache, "corporate_target_websites")

    if bool(_governance_cache.get("block_drag_drop")) and _is_control_active_for_site(host, drag_target) and (raw_prompt_text.startswith("--drag drop") or "[drag" in raw_prompt_text.lower()):
        is_blocked = True
        matched_action = "BLOCK"
        rule = rule or "Drag & Drop Policy"
        block_message = block_message or str(_governance_cache.get("drag_drop_block_message") or "Drag & drop file upload into AI tools is disabled.")
    elif bool(_governance_cache.get("block_clipboard")) and _is_control_active_for_site(host, clip_target) and (raw_prompt_text.startswith("--copy paste") or "[clipboard" in raw_prompt_text.lower()):
        is_blocked = True
        matched_action = "BLOCK"
        is_copy = "copy" in raw_prompt_text.lower() and "paste" not in raw_prompt_text.lower()
        action_name = "Clipboard Copy Restricted" if is_copy else "Clipboard Paste Restricted"
        rule = rule or action_name
        block_message = block_message or str(_governance_cache.get("clipboard_block_message") or "Clipboard operations are restricted by company policy.")
    elif bool(_governance_cache.get("block_screenshot")) and _is_control_active_for_site(host, shot_target) and (raw_prompt_text.startswith("--screenshot") or "[screenshot" in raw_prompt_text.lower() or "[screen capture" in raw_prompt_text.lower()):
        is_blocked = True
        matched_action = "BLOCK"
        rule = rule or "Screen Capture Policy"
        block_message = block_message or str(_governance_cache.get("screenshot_block_message") or "Screen capture / screenshot upload is blocked.")
    elif bool(_governance_cache.get("block_download")) and _is_control_active_for_site(host, dl_target) and (raw_prompt_text.startswith("--download") or "[download" in raw_prompt_text.lower()):
        is_blocked = True
        matched_action = "BLOCK"
        rule = rule or "Download Policy"
        block_message = block_message or str(_governance_cache.get("download_block_message") or "Downloading content from AI tools is restricted.")
    elif bool(_governance_cache.get("enforce_corporate_domains")) and _is_control_active_for_site(host, corp_target) and (raw_prompt_text.startswith("--corporate account") or "[unauthorized domain]" in raw_prompt_text.lower() or "[corporate workspace" in raw_prompt_text.lower()):
        is_blocked = True
        matched_action = "BLOCK"
        rule = rule or "Unauthorized Personal Account"
        block_message = block_message or str(_governance_cache.get("corporate_block_message") or "Personal accounts are restricted by corporate security policy.")

    # Instant in-memory DLP regex match on prompt and individual files
    if (eval_text or file_text_map or raw_prompt_text) and not is_blocked:
        for r in dynamic_rules():
            pat = str(r.get("pattern") or "")
            if not pat:
                continue
            # ALLOW rules never change the decision.
            if normalize_rule_action(r.get("action")) == "ALLOW":
                continue
            try:
                rx = _compile_rule_pattern(pat)
                p_match = rule_hit(rx, raw_prompt_text)
                p_words = _collect_rule_match_words(rx, raw_prompt_text) if p_match else []
                f_matches = []
                f_words_map: dict[str, list[str]] = {}
                for fn, fcontent in file_text_map.items():
                    # Content only — never Block/Redact/Warn from file name alone.
                    words = _collect_rule_match_words(rx, fcontent or "")
                    if words:
                        if fn not in f_matches:
                            f_matches.append(fn)
                        f_words_map[fn] = words
                if not p_match and not f_matches and eval_text and rule_hit(rx, eval_text):
                    p_match = True
                    p_words = _collect_rule_match_words(rx, eval_text)

                if p_match or f_matches:
                    r_act = normalize_rule_action(r.get("action"))
                    r_name = str(r.get("name") or "Security Policy")
                    r_reason = str(r.get("warning_message") or r.get("description") or "").strip()
                    # Strongest action wins: BLOCK > REDACT > WARN.
                    if not matched_rule_dict or rule_action_rank(r_act) > rule_action_rank(matched_action):
                        matched_rule_dict = r
                        rule = r_name
                        matched_action = r_act
                    for w in p_words:
                        if w not in matched_words_all:
                            matched_words_all.append(w)
                    if f_matches:
                        for fm in f_matches:
                            if fm not in violating_files:
                                violating_files.append(fm)
                            words = list(f_words_map.get(fm) or [])
                            for w in words:
                                if w not in matched_words_all:
                                    matched_words_all.append(w)
                            if fm not in file_violation_map or rule_action_rank(r_act) > rule_action_rank(file_violation_map[fm].get("action")):
                                file_violation_map[fm] = {
                                    "is_blocked": r_act == "BLOCK",
                                    "action": {"BLOCK": "Blocked", "REDACT": "Redacted", "WARN": "Warned"}[r_act],
                                    "rule": r_name,
                                    "message": r_reason,
                                    "matched_words": words,
                                }
                            else:
                                prev = list(file_violation_map[fm].get("matched_words") or [])
                                for w in words:
                                    if w not in prev:
                                        prev.append(w)
                                file_violation_map[fm]["matched_words"] = prev
                    if p_match:
                        prompt_violated = True

                    if r_act in ("BLOCK", "BLOCKED"):
                        is_blocked = True
                        # If all uploaded files have already been identified as violating, we can stop; otherwise continue checking other files!
                        if not file_text_map or len(violating_files) >= len(file_text_map):
                            break
            except Exception:
                pass

    if is_blocked:
        # If the batch is blocked, violating_files must only list files that CANNOT proceed (i.e. files with BLOCK action or binary files under REDACT rule).
        # Text files that can be auto-redacted in-place do not need to be removed!
        blocked_files = []
        for fn in violating_files:
            f_dec = file_violation_map.get(fn, {})
            f_act = f_dec.get("action", "")
            if f_act in ("Blocked", "Block") or not is_text_redactable_file(fn):
                blocked_files.append(fn)
        if blocked_files:
            violating_files = blocked_files
        elif prompt_violated and not violating_files:
            # Blocked because of the PROMPT TEXT only: clean attached files are not violating and
            # must not be reported (they were all marked Blocked and locked Send for good files).
            pass
        elif files_list:
            for f in files_list:
                fn = (f.get("name") if isinstance(f, dict) else str(f)).strip()
                if fn and fn not in violating_files:
                    violating_files.append(fn)

    if is_blocked or matched_action:
        r_name = rule or "Restricted Content"
        if not matched_rule_dict and r_name:
            for dr in dynamic_rules():
                if dr.get("name") == r_name or dr.get("id") == r_name:
                    matched_rule_dict = dr
                    break
        rule_reason = ""
        if matched_rule_dict:
            rule_reason = str(matched_rule_dict.get("warning_message") or matched_rule_dict.get("description") or "").strip()

        # If user configured a custom blocked/warning message on the rule, use it directly!
        if rule_reason:
            # EXACTLY the Guard Rule's message — nothing appended (file names are listed by the
            # per-file Blocked/Redacted summary, not in the rule message).
            block_message = rule_reason
        elif not block_message and not is_blocked and str(matched_action or "").upper() in ("WARN", "WARNED", "ALERT"):
            # Warn-only: the Send is ALLOWED after the warning, so never say "blocked / remove".
            if violating_files:
                f_str = ", ".join(f"'{fn}'" for fn in violating_files)
                f_label = "file" if len(violating_files) == 1 else "files"
                block_message = f"Warning: {f_label} {f_str} matched Guard Rule ({r_name}). Review before sending."
            else:
                block_message = f"Warning: this request matched Guard Rule ({r_name}). Review before sending."
        elif not block_message:
            # Rule has no message of its own: one short default naming the rule.
            block_message = f"Blocked by YP-Raksha ({r_name})."
        if rule_reason and rule_reason.lower() != r_name.lower():
            rule = r_name

    if eval_only:
        all_violating = list(dict.fromkeys(violating_files + violating_ext_files))
        act_u = str(matched_action or ("BLOCK" if is_blocked else "")).upper()
        _client_act_l = str(action or "").strip().lower()
        _rule_l = str(rule or "").lower()
        # Honor extension Send-stop — never re-label as Allowed after a successful re-extract.
        # Prefer client Redact/Warn over bare is_blocked (excluded-file posts always set is_blocked).
        if act_u in ("BLOCK", "BLOCKED") and matched_rule_dict:
            # Agent's own BLOCK rule match outranks a client Redact/Warn label.
            act_u = "BLOCK"
        elif act_u in ("REDACT", "REDACTED") or _client_act_l in ("redacted", "redact"):
            act_u = "REDACT"
        elif act_u in ("WARN", "WARNED", "ALERT") or _client_act_l in ("warned", "warn", "alert"):
            act_u = "WARN"
        elif (
            act_u in ("BLOCK", "BLOCKED")
            or is_blocked
            or _client_act_l in ("blocked", "block", "verification failed")
            or "file verification failed" in _rule_l
        ):
            act_u = "BLOCK"

        if act_u in ("BLOCK", "BLOCKED"):
            if _client_act_l == "verification failed" or "file verification failed" in _rule_l:
                act_out, blocked_out = "Verification Failed", True
                rule = rule or "File Verification Failed"
            else:
                act_out, blocked_out = "Blocked", True
            redacted_out = ""
        elif act_u in ("REDACT", "REDACTED"):
            _bin, redacted_files_map = (_split_file_redaction(files_list, all_violating, file_text_map, rule) if monitor != "app" else (list(all_violating), {}))
            if _bin:
                # PDF / Office / image content cannot be masked in-place during upload -> block those.
                act_out, blocked_out = "Blocked", True
                all_violating = _bin
                f_str = ", ".join(f"'{fn}'" for fn in _bin)
                f_label = "File" if len(_bin) == 1 else "Files"
                block_message = (
                    f"{f_label} {f_str} contain restricted data ({rule or 'Guard Rule'}). "
                    "This file type cannot be masked automatically. Please remove the data or the file before sending."
                )
                redacted_out = ""
            elif redacted_files_map:
                act_out, blocked_out = "Redacted", False
                redacted_out = redact_prompt_text(text, rule or "") if text else ""
                block_message = f"Sensitive data in {', '.join(redacted_files_map)} was masked by YP-Raksha ({rule or 'Guard Rule'})."
                all_violating = list(redacted_files_map)
                redacted_b64_out = dict(_LAST_REDACTED_B64)
            else:
                act_out, blocked_out = "Redacted", False
                redacted_out = redact_prompt_text(text, rule or "")
                block_message = f"Sensitive text was redacted by YP-Raksha ({rule or 'Guard Rule'})."
                all_violating = []
        elif act_u in ("WARN", "WARNED", "ALERT"):
            act_out, blocked_out, redacted_out = "Warned", False, ""
            if all_violating and not block_message:
                f_str = ", ".join(f"'{fn}'" for fn in all_violating)
                block_message = (
                    f"Warning: file(s) {f_str} matched Guard Rule ({rule or 'Security Warning'}). "
                    "Review before sending."
                )
        else:
            act_out, blocked_out, redacted_out = "Allowed", False, ""
        # Per-file verdict so the extension / desktop agent can drop ONLY the bad files on Send.
        file_verdicts: dict[str, str] = {}
        for _fn, _fd in file_violation_map.items():
            file_verdicts[_fn] = str(_fd.get("action") or "Blocked")
        for _fn in violating_ext_files:
            file_verdicts[_fn] = "Blocked"
        for _fn in all_violating:
            if _fn not in file_verdicts:
                file_verdicts[_fn] = act_out or "Blocked"
        if blocked_out and files_list:
            for _f in files_list:
                _fn = (_f.get("name") if isinstance(_f, dict) else str(_f)).strip()
                if _fn and _fn not in file_verdicts:
                    file_verdicts[_fn] = "Blocked"
        # Extract miss/empty → Block send for user; Prompt Log = Verification Failed
        # (not Allowed / not plain Blocked badge).
        _extract_fail_names = []
        for _f in files_list:
            if not isinstance(_f, dict):
                continue
            _n = str(_f.get("name") or "").strip()
            if not _n:
                continue
            _extracted = str(_f.get("extracted_text") or "").strip()
            _client_text = str(_f.get("text") or "").strip()
            _body = _extracted or _client_text
            # Soft placeholders that are NOT a successful content scan (STT/encrypted/office miss).
            # Blank image OCR ("OCR complete — no readable text") stays empty-but-ok for images.
            _ct = str(_f.get("type") or _f.get("sniffedType") or "").lower()
            _is_image = _ct.startswith("image/") or any(
                _n.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")
            )
            # Encrypted / office miss = hard VF. Audio placeholder alone is NOT VF —
            # filename/metadata rules still apply; STT miss is not "corrupt file".
            _soft_miss = bool(
                _has_unreadable_marker(_body)
                or (
                    "no extractable text" in _body.lower()
                    and not _is_image
                    and not _body.startswith("[AUDIO")
                )
            )
            _client_usable = len(_client_text) > 20 and not _client_text.startswith("[EXTRACT FAILED]")
            # Guard's OWN extract hit an unreadable/encrypted marker: client-sent text must never waive that
            # (a page could ship any 21+ char string to turn a failed scan into Allowed).
            if _client_usable and (_has_unreadable_marker(_extracted) or int(_f.get("received_bytes") or 0) > 0):
                _client_usable = False
            # Hard fail only — do not VF when client already shipped readable text (re-predict race).
            _hard_fail = bool(
                (
                    (_f.get("extract_failed") or _f.get("extract_ok") is False)
                    and not _client_usable
                )
                or _extracted.startswith("[EXTRACT FAILED]")
                or _soft_miss
            )
            _empty = _hard_fail or (not _body and not str(_f.get("base64") or "").strip() and not _client_usable)
            if _empty:
                file_verdicts[_n] = "Blocked"
                _extract_fail_names.append(_n)
        # Claude / SPA path: extension had no page bytes, but MitM already judged the upload.
        # Rescue those names from false Verification Failed so Prompt Logs match real policy.
        if _extract_fail_names:
            _still_fail: list[str] = []
            _mitm_blocked: list[str] = []
            _mitm_warned: list[str] = []
            _mitm_redacted: list[str] = []
            _mitm_rule = ""
            for _n in list(_extract_fail_names):
                _sz = None
                _sha = None
                _uid = None
                for _f in files_list:
                    if isinstance(_f, dict) and str(_f.get("name") or "").strip() == _n:
                        try:
                            _sz = int(_f.get("size") or 0) or None
                        except Exception:
                            _sz = None
                        _sha = str(_f.get("sha256") or "").strip() or None
                        _uid = str(_f.get("cache_uid") or _f.get("uid") or "").strip() or None
                        break
                # Wait until MitM finishes extract+verdict (large files need more than a
                # short poll — same spirit as extension file wait, no mid-extract give-up).
                _hit = lookup_mitm_upload_verdict(
                    clean_h, _n, _sz, wait_s=_MITM_VERDICT_WAIT_S, sha256=_sha, uid=_uid,
                )
                if not _hit:
                    _still_fail.append(_n)
                    continue
                _mv = str(_hit.get("verdict") or "").strip()
                _mr = str(_hit.get("rule") or "").strip()
                if _mr:
                    _mitm_rule = _mr
                print(
                    f"[Gateway Guard] MitM upload verdict rescued extension miss | "
                    f"{clean_h} | {_n} | {_mv}" + (f" ({_mr})" if _mr else ""),
                    flush=True,
                )
                if _mv.lower().startswith("block"):
                    file_verdicts[_n] = "Blocked"
                    _mitm_blocked.append(_n)
                elif _mv.lower().startswith("warn") or _mv.lower() == "alert":
                    file_verdicts[_n] = "Warned"
                    _mitm_warned.append(_n)
                elif _mv.lower().startswith("redact"):
                    file_verdicts[_n] = "Redacted"
                    _mitm_redacted.append(_n)
                else:
                    # MitM Allowed after full extract — trust that over empty client bytes.
                    file_verdicts[_n] = "Allowed"
            _extract_fail_names = _still_fail
            if _mitm_blocked:
                blocked_out = True
                act_out = "Blocked"
                rule = _mitm_rule or rule or "Security Policy"
                f_str = ", ".join(f"'{n}'" for n in _mitm_blocked)
                block_message = (
                    f"File(s) {f_str} blocked by Guard Rule ({rule})."
                )
                for _n in _mitm_blocked:
                    if _n not in all_violating:
                        all_violating.append(_n)
            elif _mitm_redacted and not blocked_out:
                act_out = "Redacted"
                blocked_out = True  # file Redact = hard stop until removed
                rule = _mitm_rule or rule or "Security Policy"
                for _n in _mitm_redacted:
                    if _n not in all_violating:
                        all_violating.append(_n)
                block_message = (
                    f"Remove restricted file(s): {', '.join(_mitm_redacted)}"
                )
            elif _mitm_warned and not blocked_out and act_out not in ("Blocked", "Redacted"):
                act_out = "Warned"
                blocked_out = False
                rule = _mitm_rule or rule or "Security Warning"
                for _n in _mitm_warned:
                    if _n not in all_violating:
                        all_violating.append(_n)
                if not block_message:
                    f_str = ", ".join(f"'{n}'" for n in _mitm_warned)
                    block_message = (
                        f"Warning: file(s) {f_str} matched Guard Rule ({rule}). "
                        "Review before sending."
                    )
        if _extract_fail_names:
            blocked_out = True
            act_out = "Verification Failed"
            rule = "File Verification Failed"
            f_str = ", ".join(f"'{n}'" for n in _extract_fail_names)
            block_message = (
                f"Security checking failed for {f_str}. "
                "Not allowed — remove the file(s) or try a readable copy."
            )
            if not all_violating:
                all_violating = list(_extract_fail_names)
            else:
                for _n in _extract_fail_names:
                    if _n not in all_violating:
                        all_violating.append(_n)
        # Progress UI: rules done → 100% per file (browser + apps).
        try:
            from agent_file_progress import finish, mark_rules

            for _f in files_list:
                if not isinstance(_f, dict):
                    continue
                _n = str(_f.get("name") or "").strip()
                if not _n:
                    continue
                mark_rules(_n)
                finish(_n, ok=_n not in _extract_fail_names)
        except Exception:
            pass
        # Per-file extract timing for Send warning UI (complete / incomplete + ms).
        file_extract_meta: dict[str, dict] = {}
        for _f in files_list:
            if not isinstance(_f, dict):
                continue
            _n = str(_f.get("name") or "").strip()
            if not _n:
                continue
            _body = str(_f.get("extracted_text") or _f.get("text") or "").strip()
            _ok = False if (_f.get("extract_failed") or _f.get("extract_ok") is False) else bool(_body)
            if "extract_ok" in _f and _f.get("extract_ok") is True and _body:
                _ok = True
            _pct = 100 if _ok else 0
            try:
                if _f.get("extract_pct") is not None:
                    _pct = max(0, min(100, int(_f.get("extract_pct"))))
            except Exception:
                pass
            file_extract_meta[_n] = {
                "ms": int(_f.get("extract_ms") or 0),
                "ok": _ok,
                "pct": _pct,
                "chars": int(_f.get("extract_chars") or len(_body)),
                "received_bytes": int(_f.get("received_bytes") or 0),
                "detected_type": str(_f.get("detected_real_type") or ""),
            }
        _mw = list(matched_words_all)[:20]
        _rule_out = rule or (matched_rule_dict.get("name") if matched_rule_dict else "")
        _msg_out = block_message or ("Blocked by YP-Raksha." if blocked_out else "")
        # Prompt Logs: ONLY on real Send (send_log). Attach/predict (eval_only + files,
        # empty caption) used to persist a filename-only orphan row beside the later
        # Send row ("Screenshot…" + "ok da (Screenshot…)"). Verdicts still return to
        # the extension; MitM / ask() Send path owns the single Prompt Log row.
        try:
            if send_log:
                _publish_extension_predict_logs(
                    host=host,
                    url=url,
                    prompt=prompt or original_prompt or "",
                    files_list=files_list,
                    action=str(act_out or "Allowed"),
                    rule=str(_rule_out or ""),
                    message=str(_msg_out or ""),
                    file_verdicts=file_verdicts,
                    violating_files=all_violating,
                    eval_id=str(eval_id or ""),
                    persist=True,
                )
            _record_extension_eval(
                host=host,
                prompt=prompt or original_prompt or "",
                files=files_list,
                eval_id=eval_id,
                is_blocked=bool(blocked_out),
                action=str(act_out or "Allowed"),
                rule=str(_rule_out or ""),
                message=str(_msg_out or ""),
                logged=bool(send_log),
            )
        except Exception:
            pass
        return {
            "file_verdicts": file_verdicts,
            "file_extract_meta": file_extract_meta,
            "matched_words": _mw,
            "rule_matched_words": ", ".join(_mw),
            "blocked": blocked_out,
            "action": act_out,
            "rule": _rule_out,
            "message": _msg_out,
            "violating_files": all_violating,
            "redacted_prompt": redacted_out,
            "redacted_files": redacted_files_map if 'redacted_files_map' in locals() else {},
            "redacted_files_b64": redacted_b64_out if 'redacted_b64_out' in locals() else {},
            "extracted_text": "\n".join(file_extracted_texts) if file_extracted_texts else "",
            "detected_types": [
                str((f.get("type") if isinstance(f, dict) else "") or "")
                for f in files_list
            ] if files_list else [],
        }

    if not text and not images_list and not files_list:
        return {"blocked": False, "message": "", "rule": ""}
    # Send-time fail-closed: a file Guard could not read (encrypted / unreadable / extract error) must
    # never be Allowed here just because the predict-time (eval_only) verdict was not honoured upstream.
    try:
        _send_fail_names: list[str] = []
        for _sf in files_list:
            if not isinstance(_sf, dict):
                continue
            _sn = str(_sf.get("name") or "").strip()
            if not _sn:
                continue
            _sb = str(_sf.get("extracted_text") or "").strip()
            if _sf.get("extract_failed") or _sf.get("extract_ok") is False or _has_unreadable_marker(_sb):
                _send_fail_names.append(_sn)
        if _send_fail_names:
            _sf_str = ", ".join(f"'{n}'" for n in _send_fail_names)
            _sf_msg = f"Security checking failed for {_sf_str}. Not allowed — remove the file(s) or try a readable copy."
            _sf_verdicts = {n: "Blocked" for n in _send_fail_names}
            try:
                if send_log:
                    _publish_extension_predict_logs(
                        host=host,
                        url=url,
                        prompt=prompt or original_prompt or "",
                        files_list=files_list,
                        action="Verification Failed",
                        rule="File Verification Failed",
                        message=_sf_msg,
                        file_verdicts=_sf_verdicts,
                        violating_files=list(_send_fail_names),
                        eval_id=str(eval_id or ""),
                        persist=True,
                    )
            except Exception:
                pass
            return {
                "file_verdicts": _sf_verdicts,
                "blocked": True,
                "action": "Verification Failed",
                "rule": "File Verification Failed",
                "message": _sf_msg,
                "violating_files": list(_send_fail_names),
                "redacted_prompt": "",
            }
    except Exception as _sf_exc:
        print(f"[Gateway Guard] Send-time extract-fail guard error: {_sf_exc}", flush=True)
    # Format platform cleanly from database Target Websites mapping
    clean_host = (host or "").lower().strip(".")
    if clean_host.startswith("www."):
        clean_host = clean_host[4:]

    # An internal/private target remains protected when an administrator explicitly
    # adds it to Target Websites. Unlisted local services still bypass inspection.
    target_hosts = monitored_hosts()
    is_target_host = host_monitored(clean_host, target_hosts) or host_monitored(host, target_hosts)
    if is_blocked or matched_action:
        is_target_host = True

    if (is_internal_host(clean_host) or is_internal_host(host)) and not is_target_host:
        return {"blocked": False, "passthrough": True, "message": "", "rule": ""}

    # STRICT BLOCK: If domain is marked as "Block entire website", block immediately!
    b_hosts = blocked_hosts()
    if host_monitored(clean_host, b_hosts) or host_monitored(host, b_hosts):
        return {
            "blocked": True,
            "action": "Blocked",
            "message": f"Access to {clean_host} is blocked by your organization's security policy.",
            "rule": "Block Entire Website",
            "redacted_prompt": "",
        }

    platform = ""
    with _sites_lock:
        platform = _domain_platform_map.get(clean_host, "")
        if not platform:
            for d, p in _domain_platform_map.items():
                if clean_host == d or clean_host.endswith("." + d):
                    platform = p
                    break

    # STRICT BYPASS: ONLY outside monitored websites in Target Websites are evaluated/logged!
    if not platform:
        if not is_target_host:
            # Not an outside monitored AI website — ignore completely (NO logging)
            return {"blocked": False, "passthrough": True, "message": "", "rule": ""}
        # Fallback platform name dynamically parsed from host:
        parts = clean_host.split(".")
        main_part = parts[0] if parts and parts[0] not in ("www", "chat", "app", "api", "m") else (parts[1] if len(parts) > 1 else clean_host)
        platform = main_part.title() if main_part else (clean_host or "Browser AI")

    if not GATEWAY_BACKEND_URL:
        # Offline mode: evaluate locally against cached DLP rules
        if is_blocked:
            all_v = list(violating_files)
            if not all_v and files_list and not prompt_violated:
                all_v = [(f.get("name") if isinstance(f, dict) else str(f)).strip() for f in files_list]
            return {
                "blocked": True,
                "action": "Blocked",
                "message": block_message or (f"Blocked by YP-Raksha ({rule})." if rule else "Blocked by YP-Raksha."),
                "rule": rule or "Data Loss Prevention Rule",
                "violating_files": all_v,
                "file_verdicts": {fn: "Blocked" for fn in all_v},
                "redacted_prompt": "",
            }
        for r in rules_by_priority(dynamic_rules()):
            pat = str(r.get("pattern") or "")
            if pat:
                try:
                    rx = _compile_rule_pattern(pat)
                    p_match = rule_hit(rx, raw_prompt_text)
                    f_matches = []
                    for fn, fcontent in file_text_map.items():
                        # Content only — never Block/Redact/Warn from file name alone.
                        if fcontent and rule_hit(rx, fcontent):
                            if fn not in f_matches:
                                f_matches.append(fn)
                    if not p_match and not f_matches and rule_hit(rx, text):
                        p_match = True

                    if p_match or f_matches:
                        act = normalize_rule_action(r.get("action"))
                        r_name = str(r.get("name") or "Security Policy")
                        r_reason = str(r.get("warning_message") or r.get("description") or "").strip()
                        reason_display = f" (Reason: {r_reason})" if (r_reason and r_reason.lower() != r_name.lower()) else (f" ({r_reason})" if r_reason else "")

                        warn_msg = ""
                        if f_matches and p_match:
                            warn_msg = f"Prompt and file(s) {', '.join(repr(x) for x in f_matches)} contain restricted data: {r_name}{reason_display}. Request blocked by security policy. Please remove the file(s) before sending."
                        elif f_matches:
                            if len(f_matches) == 1:
                                warn_msg = f"File '{f_matches[0]}' contains restricted data: {r_name}{reason_display}. Upload blocked by corporate DLP policy. Please remove this file before sending."
                            else:
                                warn_msg = f"Files {', '.join(repr(x) for x in f_matches)} contain restricted data: {r_name}{reason_display}. Upload blocked by corporate DLP policy. Please remove these files before sending."
                        elif p_match:
                            warn_msg = f"Prompt contains restricted data: {r_name}{reason_display}. Request blocked by security policy."

                        rule_label = f"{r_name}: {r_reason}" if (r_reason and r_reason.lower() != r_name.lower()) else (r_reason or r_name)

                        if act in ("BLOCK", "BLOCKED"):
                            all_v = list(f_matches) if f_matches else ([(f.get("name") if isinstance(f, dict) else str(f)).strip() for f in files_list] if (files_list and not p_match) else [])
                            return {
                                "blocked": True,
                                "action": "Blocked",
                                "message": r_reason or f"Blocked by YP-Raksha ({r_name}).",
                                "rule": rule_label,
                                "violating_files": all_v,
                                "file_verdicts": {fn: "Blocked" for fn in all_v},
                                "redacted_prompt": "",
                            }
                        if act in ("REDACT", "REDACTED"):
                            # File bodies cannot be partial-masked safely — same as block UX: remove file(s).
                            if f_matches:
                                if len(f_matches) == 1:
                                    redact_block_msg = (
                                        f"File '{f_matches[0]}' contains restricted data: {r_name}{reason_display}. "
                                        "Remove this file before sending — file content cannot be auto-redacted."
                                    )
                                else:
                                    redact_block_msg = (
                                        f"Files {', '.join(repr(x) for x in f_matches)} contain restricted data: {r_name}{reason_display}. "
                                        "Remove these files before sending — file content cannot be auto-redacted."
                                    )
                                return {
                                    "blocked": True,
                                    "action": "Blocked",
                                    "message": warn_msg or redact_block_msg,
                                    "rule": rule_label,
                                    "violating_files": f_matches,
                                    "redacted_prompt": "",
                                }
                            return {"blocked": False, "action": "Redacted", "message": warn_msg or "Sensitive text redacted by YP-Raksha", "rule": rule_label, "violating_files": f_matches, "redacted_prompt": redact_prompt_text(text, r_name)}
                        if act in ("WARN", "WARNED", "ALERT"):
                            return {"blocked": False, "action": "Warned", "message": warn_msg or "This request triggered a YP-Raksha warning", "rule": rule_label, "violating_files": f_matches, "redacted_prompt": ""}
                except Exception:
                    pass
        return {"blocked": False, "passthrough": True, "action": "Allowed", "message": "", "rule": ""}

    agent_hostname = os.environ.get("GATEWAY_AGENT_HOSTNAME") or os.environ.get("COMPUTERNAME") or ""
    try:
        from agent_identity import get_or_create_agent_id
        agent_id = os.environ.get("GATEWAY_AGENT_ID") or get_or_create_agent_id()
    except Exception:
        agent_id = os.environ.get("GATEWAY_AGENT_ID") or ""

    meta = {
        "domain": host or "",
        "url": url or "",
        "method": "POST",
        "source": "extension",
        "monitor": "browser",
        "desktop_name": agent_hostname,
        "file_count": len(files_list),
        "image_count": len(images_list),
    }
    if str(eval_id or "").strip():
        meta["eval_id"] = str(eval_id).strip()
        meta["id"] = str(eval_id).strip()
    _ai_email = (user_email or "").strip().lower()
    if _ai_email and "@" in _ai_email:
        meta["user_email"] = _ai_email
        meta["ai_email"] = _ai_email
        try:
            from agent_seen_ai_emails import remember_ai_session_email

            remember_ai_session_email(_ai_email, host or "")
        except Exception:
            pass
    _mw_meta = list(matched_words_all)[:20]
    if _mw_meta:
        meta["matched_words"] = _mw_meta
        meta["rule_matched_words"] = ", ".join(_mw_meta)
    if action:
        meta["action"] = action
    if rule:
        meta["rule"] = rule
        meta["rule_triggered"] = rule
    user_caption = (prompt or "").strip()
    user_caption = re.sub(r'\[(?:File|Extracted File):.*?\]', '', user_caption).strip()

    if file_names:
        meta["file_name"] = ", ".join(file_names)
        meta["user_caption"] = user_caption
        meta["upload_scan"] = True
    if is_blocked:
        meta["is_blocked"] = True
        meta["blocked_reason"] = rule or "Client Security Rule"
    if prompt.startswith("--drag drop") or "[drag" in prompt.lower():
        meta["is_blocked"] = True
        meta["blocked_reason"] = rule or "Drag & Drop Policy"
        meta["status"] = "Blocked (Drag & Drop Restricted)"
        meta["predicted_category"] = "drag_drop_governance"
        rule = rule or "Drag & Drop Policy"
        is_blocked = True
    elif prompt.startswith("--copy paste") or "[clipboard" in prompt.lower():
        meta["is_blocked"] = True
        is_copy = "copy" in prompt.lower() and "paste" not in prompt.lower()
        if "[clipboard copy" in prompt.lower():
            is_copy = True
        elif "[clipboard paste" in prompt.lower():
            is_copy = False
        action_name = "Clipboard Copy Restricted" if is_copy else "Clipboard Paste Restricted"
        meta["blocked_reason"] = action_name
        meta["status"] = f"Blocked ({action_name})"
        meta["predicted_category"] = "clipboard_governance"
        rule = action_name
        is_blocked = True
    elif prompt.startswith("--screenshot") or "[screenshot" in prompt.lower() or "[screen capture" in prompt.lower():
        meta["is_blocked"] = True
        meta["blocked_reason"] = rule or "Screen Capture Policy"
        meta["status"] = "Blocked (Screen Capture Restricted)"
        meta["predicted_category"] = "screenshot_restriction"
        rule = rule or "Screen Capture Policy"
        is_blocked = True
    elif prompt.startswith("--download") or "[download" in prompt.lower():
        meta["is_blocked"] = True
        meta["blocked_reason"] = rule or "Download Policy"
        meta["status"] = "Blocked (Download Restricted)"
        meta["predicted_category"] = "download_governance"
        rule = rule or "Download Policy"
        is_blocked = True
    elif prompt.startswith("--corporate account") or "[unauthorized domain]" in prompt.lower() or "[corporate workspace" in prompt.lower():
        meta["is_blocked"] = True
        meta["blocked_reason"] = rule or "Unauthorized Personal Account"
        meta["status"] = "Blocked (Unauthorized Personal Account)"
        meta["predicted_category"] = "CORPORATE_WORKSPACE_BLOCKED"
        rule = "Corporate AI Workspace Policy"
        is_blocked = True

    _ma = str(matched_action or "").upper()
    if is_blocked or _ma in ("BLOCK", "BLOCKED"):
        eval_action = action or meta.get("status") or "Blocked"
        eval_blocked = True
    elif _ma in ("REDACT", "REDACTED") or str(action or "").lower() in ("redacted", "redact"):
        eval_action = "Redacted"
        eval_blocked = False
    elif _ma in ("WARN", "WARNED", "ALERT") or str(action or "").lower() in ("warned", "warn", "alert"):
        eval_action = "Warned"
        eval_blocked = False
    else:
        eval_action = action or meta.get("status") or ("Blocked" if is_blocked else "Allowed")
        eval_blocked = bool(is_blocked)
    _record_extension_eval(
        clean_host or host,
        user_caption or text,
        file_names,
        platform=platform,
        eval_id=eval_id,
        is_blocked=eval_blocked,
        action=eval_action,
        rule=rule or meta.get("blocked_reason") or "",
        message=block_message or meta.get("blocked_reason") or "",
    )

    candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
    seen_bases = set()
    unique_candidates = []
    for b in candidates:
        if b not in seen_bases:
            seen_bases.add(b)
            unique_candidates.append(b)

    # Multi-file support: Post individual clean record for each attached file (no phantom joined row!)
    if files_list:
        # Deduplicate files_list by filename
        seen_fns = set()
        deduped_files = []
        for f_item in files_list:
            item_name = (f_item.get("name") if isinstance(f_item, dict) else str(f_item)).strip()
            if item_name and item_name.lower() not in seen_fns:
                seen_fns.add(item_name.lower())
                deduped_files.append(f_item)
        files_list = deduped_files

        if user_caption and not is_blocked:
            norm_cap = " ".join(user_caption.strip().split()).lower()
            if norm_cap:
                with _RECENT_FILE_CAPTIONS_LOCK:
                    _RECENT_FILE_CAPTIONS[norm_cap] = time.time()
        n_total_files = len(files_list)
        for f_idx, f in enumerate(files_list):
            if isinstance(f, dict):
                fn = (
                    str(f.get("originalName") or f.get("original_name") or f.get("name") or "").strip()
                    or "attachment"
                )
            else:
                fn = (str(f) or "").strip() or "attachment"
            f_label = f"{fn}({f_idx + 1}/{n_total_files})" if n_total_files > 1 else fn
            # Prompt Logs: prompt (filename) per file — never a separate prompt-only sibling row.
            f_prompt = f"{user_caption} ({f_label})" if user_caption else f_label

            f_bytes = b""
            f_ct = "application/octet-stream"
            f_ext_text = ""
            if isinstance(f, dict):
                f_ext_text = str(f.get("extracted_text") or "").strip()
                fb64 = str(f.get("base64") or "").strip()
                if fb64:
                    try:
                        import base64
                        f_bytes = base64.b64decode(fb64)
                    except Exception:
                        pass
                elif f.get("text"):
                    f_bytes = str(f["text"]).encode("utf-8")
                fn_ext = os.path.splitext(fn)[1].lower()
                _img_exts = (
                    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".svg",
                    ".tif", ".tiff", ".heic", ".heif", ".avif", ".ico",
                )
                if not f_bytes and fn_ext in _img_exts and images_list:
                    # Fallback only when this file has no bytes of its own. Never take a
                    # different file's image: pair by position when counts match, and accept
                    # only bytes whose magic really is an image (else Prompt Log shows a broken pic).
                    _cands = [c for c in images_list if isinstance(c, str) and c]
                    _pick = []
                    if len(_cands) == len(files_list):
                        _pick = [_cands[f_idx]]
                    elif len(files_list) == 1:
                        _pick = _cands
                    for img_cand in _pick:
                        cand_b64 = img_cand.split(",")[-1] if "," in img_cand else img_cand
                        try:
                            cand_bytes = base64.b64decode(cand_b64)
                        except Exception:
                            continue
                        if _looks_like_image_bytes(cand_bytes):
                            f_bytes = cand_bytes
                            break
                f_ct = str(f.get("type") or "application/octet-stream").strip()
                if not f_ct or f_ct == "application/octet-stream":
                    if fn_ext in _img_exts:
                        _ie = fn_ext.lstrip(".").lower() or "png"
                        if _ie in ("jpg", "jpeg"):
                            f_ct = "image/jpeg"
                        elif _ie == "svg":
                            f_ct = "image/svg+xml"
                        elif _ie in ("tif", "tiff"):
                            f_ct = "image/tiff"
                        elif _ie == "ico":
                            f_ct = "image/x-icon"
                        else:
                            f_ct = f"image/{_ie}"
                    elif fn_ext == ".docx":
                        f_ct = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    elif fn_ext == ".xlsx":
                        f_ct = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    elif fn_ext == ".pdf":
                        f_ct = "application/pdf"
                    elif fn_ext == ".zip":
                        f_ct = "application/zip"

                # Extract OCR text for images if not already extracted
                if not f_ext_text and f_bytes and fn_ext in _img_exts:
                    try:
                        p_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "proxy"))
                        if p_dir not in sys.path:
                            sys.path.insert(0, p_dir)
                        import browser_ai_proxy
                        extract_fn = getattr(browser_ai_proxy, "extract_upload_text_for_rules", None)
                        if extract_fn:
                            f_ext_text = extract_fn(f_bytes, content_type=f_ct, file_name=fn)
                    except Exception:
                        pass

            f_meta = dict(meta)
            f_meta["file_name"] = fn
            f_meta["multi_file_count"] = n_total_files
            f_meta["multi_file_index"] = f_idx + 1
            if f_ext_text:
                f_meta["extracted_text"] = f_ext_text[:20_000_000]
                # Surface ZIP member names in Prompt Log metadata (same clarity as other files)
                if "[ZIP_MEMBERS:" in f_ext_text:
                    try:
                        _zm = f_ext_text.split("[ZIP_MEMBERS:", 1)[1].split("]", 1)[0].strip()
                        if _zm:
                            f_meta["zip_members"] = [m.strip() for m in _zm.split(",") if m.strip()][:100]
                            f_meta["zip_member_count"] = len(f_meta["zip_members"])
                    except Exception:
                        pass
                if f_ext_text.startswith("[IMAGE:") or "[IMAGE:" in f_ext_text[:80]:
                    f_meta["extract_kind"] = "image_ocr"
                elif "[ZIP_MEMBERS:" in f_ext_text or f_ext_text.startswith("[ZIP:"):
                    f_meta["extract_kind"] = "zip"
            if fb64:
                f_meta["upload_images"] = [f"data:{f_ct};base64,{fb64}"]
            elif images_list:
                f_meta["upload_images"] = images_list[:5]

            # Per-file DLP decision isolation: clean files in a batch are marked Allowed, text redacted marked Redacted, binary marked Blocked
            file_dec = file_violation_map.get(fn)
            # The extension masked / warned this file at import (the upload already carries the
            # masked copy) -> keep that action in the Prompt Log instead of "Allowed".
            pre_act = str((f.get("pre_action") if isinstance(f, dict) else "") or "")
            if not file_dec and pre_act in ("Redacted", "Warned"):
                file_dec = {
                    "action": pre_act,
                    "is_blocked": False,
                    "rule": str(f.get("pre_rule") or ""),
                    "message": "Masked before upload" if pre_act == "Redacted" else "Warned at import",
                }
            if file_dec:
                f_act = file_dec.get("action", "Blocked")
                f_is_b = file_dec.get("is_blocked", False)
                _f_mw = list(file_dec.get("matched_words") or [])[:12]
                if _f_mw:
                    f_meta["matched_words"] = _f_mw
                    f_meta["rule_matched_words"] = ", ".join(_f_mw)
                elif _mw_meta:
                    f_meta["matched_words"] = _mw_meta
                    f_meta["rule_matched_words"] = ", ".join(_mw_meta)
                if f_act in ("Redacted", "Redact") and pre_act != "Redacted":
                    if fn in _LAST_REDACTED_B64 and monitor != "app":
                        # Office / PDF masked copy produced for this send: log the masked file.
                        fb64 = _LAST_REDACTED_B64[fn]
                        f_bytes = base64.b64decode(fb64)
                    elif not is_text_redactable_file(fn, f_ct) or monitor == "app":
                        f_is_b = True
                        f_act = "Blocked"
                    else:
                        red_content = redact_prompt_text(file_text_map.get(fn, "") or f_ext_text, file_dec.get("rule", ""))
                        if red_content:
                            f_ext_text = red_content
                            f_meta["extracted_text"] = f_ext_text[:20_000_000]
                            f_bytes = red_content.encode("utf-8")
                            fb64 = base64.b64encode(f_bytes).decode("ascii")
                f_meta["is_blocked"] = f_is_b
                f_meta["blocked_reason"] = file_dec.get("rule", "")
                f_meta["status"] = f"{f_act} ({file_dec.get('rule', '')})"
                f_meta["action"] = f_act
            elif violating_files:
                f_meta["is_blocked"] = False
                f_meta["blocked_reason"] = ""
                f_meta["status"] = "Allowed"
                f_meta["action"] = "Allowed"

            # Dedupe by platform+name+caption (not eval_id) so UI ask + network replay
            # cannot create two Prompt Log rows for the same file send.
            # Include the file's bytes: two different files with the same name (screenshots,
            # pasted "image.png") must each get their own row, not be dropped as a replay.
            _f_fp = hashlib.sha1(f_bytes).hexdigest()[:12] if f_bytes else ""
            f_dedupe_key = (
                f"ext_file|{platform}|{fn}|{_f_fp}|{hash((user_caption or '').strip().lower())}|{n_total_files}"
            )

            if not _is_duplicate_file_post(f_dedupe_key, ttl=12.0):
                if not f_bytes and fb64:
                    try:
                        import base64
                        f_bytes = base64.b64decode(fb64)
                    except Exception:
                        pass
                if not f_bytes and images_list:
                    for img_cand in images_list:
                        if isinstance(img_cand, str) and img_cand:
                            cand_b64 = img_cand.split(",")[-1] if "," in img_cand else img_cand
                            try:
                                cand_bytes = base64.b64decode(cand_b64)
                                if len(cand_bytes) >= 8:
                                    f_bytes = cand_bytes
                                    break
                            except Exception:
                                pass

                if f_bytes:
                    threading.Thread(
                        target=_post_intercept_file,
                        kwargs=dict(
                            platform=platform,
                            prompt=f_prompt,
                            file_name=fn,
                            content_type=f_ct,
                            file_payload=f_bytes,
                            metadata=f_meta,
                            client_ip="127.0.0.1",
                            agent_id=agent_id,
                            agent_hostname=agent_hostname,
                        ),
                        daemon=True,
                    ).start()
                else:
                    payload = {
                        "platform": platform,
                        "prompt": f_prompt,
                        "client_ip": "127.0.0.1",
                        "agent_id": agent_id,
                        "agent_hostname": agent_hostname,
                        "upload_images": images_list[:5],
                        "metadata": f_meta,
                    }
                    for base in unique_candidates:
                        threading.Thread(
                            target=_http_json,
                            args=("POST", f"{base}/api/browser-ai/intercept", payload),
                            kwargs=dict(timeout=15),
                            daemon=True,
                        ).start()
                        break

        if is_blocked:
            all_v = list(violating_files)
            # Prompt-text-only block: clean attached files are NOT violating (never list them).
            if not all_v and files_list and not prompt_violated:
                all_v = [(f.get("name") if isinstance(f, dict) else str(f)).strip() for f in files_list]
            b_msg = block_message or (f"Blocked by YP-Raksha ({rule})." if rule else "Blocked by YP-Raksha.")
            if all_v and not any(fn in b_msg for fn in all_v):
                f_str = ", ".join(f"'{fn}'" for fn in all_v)
                f_label = "File" if len(all_v) == 1 else "Files"
                b_msg = f"{b_msg} ({f_label}: {f_str}). Please remove before sending."
            res = {
                "blocked": True,
                "action": "Blocked",
                "message": b_msg,
                "rule": rule or "Data Loss Prevention Rule",
                "violating_files": all_v,
                "file_verdicts": {fn: "Blocked" for fn in all_v},
                "redacted_prompt": "",
            }
            with _RECENT_FILE_POSTS_LOCK:
                _RECENT_FILE_POSTS["decision|" + prompt_req_key] = res
                _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
            return res
        elif matched_action in ("WARN", "WARNED", "ALERT"):
            res = {
                "blocked": False,
                "action": "Warned",
                "message": block_message or "This request triggered a YP-Raksha warning.",
                "rule": rule or "Security Warning",
                "violating_files": violating_files,
                "redacted_prompt": "",
            }
            with _RECENT_FILE_POSTS_LOCK:
                _RECENT_FILE_POSTS["decision|" + prompt_req_key] = res
                _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
            return res
        elif matched_action in ("REDACT", "REDACTED"):
            _bin, _red_map = (_split_file_redaction(files_list, violating_files, file_text_map, rule) if monitor != "app" else (list(violating_files), {}))
            if _bin:
                f_str = ", ".join(f"'{fn}'" for fn in _bin)
                f_label = "File" if len(_bin) == 1 else "Files"
                res = {
                    "blocked": True,
                    "action": "Blocked",
                    "message": block_message or (
                        f"{f_label} {f_str} contain restricted data ({rule or 'Guard Rule'}). "
                        "This file type cannot be masked automatically. Please remove the data or the file before sending."
                    ),
                    "rule": rule or "Data Redaction",
                    "violating_files": _bin,
                    "redacted_prompt": "",
                    "redacted_files": {},
                }
            elif _red_map:
                res = {
                    "blocked": False,
                    "action": "Redacted",
                    "message": block_message or f"Sensitive data in {', '.join(_red_map)} was masked by YP-Raksha ({rule or 'Guard Rule'}).",
                    "rule": rule or "Data Redaction",
                    "violating_files": list(_red_map),
                    "redacted_prompt": redact_prompt_text(text, rule or "") if text else "",
                    "redacted_files": _red_map,
                    "redacted_files_b64": dict(_LAST_REDACTED_B64),
                }
            else:
                redact_msg = f"Sensitive text was redacted by YP-Raksha ({rule or 'Guard Rule'})."
                res = {
                    "blocked": False,
                    "action": "Redacted",
                    "message": block_message or redact_msg,
                    "rule": rule or "Data Redaction",
                    "violating_files": [],
                    "redacted_prompt": redact_prompt_text(text, rule or ""),
                    "redacted_files": {},
                }
            with _RECENT_FILE_POSTS_LOCK:
                _RECENT_FILE_POSTS["decision|" + prompt_req_key] = res
                _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
            return res
        else:
            res = {
                "blocked": False,
                "action": "Allowed",
                "message": "",
                "rule": rule or "",
                "redacted_prompt": "",
            }
            with _RECENT_FILE_POSTS_LOCK:
                _RECENT_FILE_POSTS["decision|" + prompt_req_key] = res
                _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
            return res

    if file_extracted_texts:
        meta["extracted_text"] = "\n\n".join(file_extracted_texts)[:20_000_000]

    if "[REDACTED]" in text.upper() or str(action or "").lower() in ("redacted", "redact"):
        meta["action"] = "Redacted"
        meta["is_redacted"] = True

    effective_prompt = (orig_p or text)
    if effective_prompt.strip().upper().startswith("[REDACTED]") or _prompt_looks_masked(effective_prompt):
        cached_p = _LAST_UNREDACTED_PROMPTS.get((clean_h or "default").lower())
        if cached_p and not _prompt_looks_masked(cached_p):
            effective_prompt = cached_p
        elif orig_p and not _prompt_looks_masked(orig_p):
            effective_prompt = orig_p
    meta["original_prompt"] = effective_prompt[:40000]
    payload = {
        "platform": platform,
        "prompt": effective_prompt[:40000],
        "original_prompt": effective_prompt[:40000],
        "client_ip": "127.0.0.1",
        "agent_id": agent_id,
        "agent_hostname": agent_hostname,
        "upload_images": images_list[:5],
        "metadata": meta,
    }
    candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
    seen_bases = set()
    unique_candidates = []
    for b in candidates:
        if b not in seen_bases:
            seen_bases.add(b)
            unique_candidates.append(b)

    gov_ctrls = get_governance_controls()
    is_ollama_active = bool(gov_ctrls.get("enable_ollama_inspection"))
    if is_blocked and not is_ollama_active:
        if not files_list:
            for base in unique_candidates:
                threading.Thread(
                    target=_http_json,
                    args=("POST", f"{base}/api/browser-ai/intercept", payload),
                    kwargs=dict(timeout=15),
                    daemon=True,
                ).start()
                break
        b_msg = block_message or (f"Blocked by YP-Raksha ({rule})." if rule else "Blocked by YP-Raksha.")
        if violating_files and not any(fn in b_msg for fn in violating_files):
            f_str = ", ".join(f"'{fn}'" for fn in violating_files)
            f_label = "File" if len(violating_files) == 1 else "Files"
            b_msg = f"{b_msg} ({f_label}: {f_str}). Please remove before sending."
        res = {
            "blocked": True,
            "action": "Blocked",
            "message": b_msg,
            "rule": rule or "Data Loss Prevention Rule",
            "violating_files": violating_files,
            "redacted_prompt": "",
        }
        with _RECENT_FILE_POSTS_LOCK:
            _RECENT_FILE_POSTS["decision|" + prompt_req_key] = res
            _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
            if eval_id:
                _RECENT_FILE_POSTS["eval_dec|" + eval_id] = res
                _RECENT_FILE_POSTS["eval_ts|" + eval_id] = time.time()
        return res

    # Filter out noise prompts and internal RPC protobuf blobs
    t_clean = text.strip()
    # NOISE only decides "no Prompt Log row". It must NEVER skip the DLP rule check: a typed
    # "query customers ssn ..." or a lone pasted API key / token (>40 chars, no spaces) used to be
    # waved through unchecked. The page URL is not used (it is the chat page, not a telemetry call).
    _noise_prompt = bool(
        t_clean.lower() in (
            "set", "ping", "pong", "heartbeat", "null", "me", "true", "false",
            "upgrade", "upgrade now", "try pro", "try copilot pro", "get copilot pro",
            "go pro", "sign in", "sign up", "subscribe",
        )
        or _is_telemetry_payload(t_clean, "")
        or re.match(r"^(query|mutation|subscription)\s+\w+", t_clean, re.I)
        or "filepromptsquery" in t_clean.lower()
        or (len(t_clean) > 40 and " " not in t_clean and re.match(r"^[A-Za-z0-9+/=]+$", t_clean))
    )

    # Only collapse true double-posts of the SAME eval_id (browser fired twice).
    # Never skip by prompt text — every Enter/Send must create a Prompt Log row.
    if eval_id and _is_duplicate_file_post(f"p_eval|{eval_id}", ttl=0.8):
        return {"blocked": False, "action": "Allowed", "message": "", "rule": "", "passthrough": True}

    # Instant local DLP first so Send/Predict never waits on a slow backend.
    local_decision = None
    for r in rules_by_priority(dynamic_rules()):
        pat = str(r.get("pattern") or "")
        if not pat:
            continue
        try:
            rx = _compile_rule_pattern(pat)
            if not rule_hit(rx, text):
                continue
            act = normalize_rule_action(r.get("action"))
            r_name = str(r.get("name") or "Security Policy")
            warn_msg = str(r.get("warning_message") or "")
            if act in ("BLOCK", "BLOCKED"):
                local_decision = {
                    "blocked": True,
                    "action": "Blocked",
                    "message": warn_msg or f"Blocked by YP-Raksha ({r_name}).",
                    "rule": r_name,
                    "redacted_prompt": "",
                }
            elif act in ("REDACT", "REDACTED"):
                local_decision = {
                    "blocked": False,
                    "action": "Redacted",
                    "message": warn_msg or "Sensitive text redacted by YP-Raksha",
                    "rule": r_name,
                    "redacted_prompt": redact_prompt_text(text, r_name),
                }
            elif act in ("WARN", "WARNED", "ALERT"):
                local_decision = {
                    "blocked": False,
                    "action": "Warned",
                    "message": warn_msg or "This request triggered a YP-Raksha warning",
                    "rule": r_name,
                    "redacted_prompt": "",
                }
            if local_decision:
                break
        except Exception:
            continue

    if _noise_prompt and not local_decision:
        return {"blocked": False, "passthrough": True, "message": "", "rule": ""}

    def _post_intercept_once(base: str, post_payload: dict, timeout: int) -> tuple[int, dict | None]:
        """POST intercept; on 429 sleep briefly and retry once before caller queues."""
        try:
            c, d = _http_json(
                "POST",
                f"{base}/api/browser-ai/intercept",
                post_payload,
                timeout=timeout,
            )
        except Exception:
            return 0, None
        if c == 429:
            time.sleep(random.uniform(1.0, 5.0))
            try:
                c, d = _http_json(
                    "POST",
                    f"{base}/api/browser-ai/intercept",
                    post_payload,
                    timeout=timeout,
                )
            except Exception:
                return 429, None
        return c, d if isinstance(d, dict) else None

    def _queue_or_post(post_payload: dict, sync_timeout: int = 0) -> tuple[int, dict | None]:
        """Post intercept; on failure queue for later flush. sync_timeout=0 → background only."""
        if sync_timeout <= 0:
            def _bg() -> None:
                posted = False
                for base in unique_candidates:
                    c, d = _post_intercept_once(base, post_payload, 15)
                    if c == 200 and isinstance(d, dict):
                        posted = True
                        _flush_pending_audit_logs()
                        break
                if not posted:
                    _append_pending_audit_log(post_payload)

            threading.Thread(target=_bg, name="intercept-post", daemon=True).start()
            return 0, None

        code_out, data_out = 0, None
        for base in unique_candidates:
            code_out, data_out = _post_intercept_once(base, post_payload, sync_timeout)
            if code_out == 200 and isinstance(data_out, dict):
                threading.Thread(target=_flush_pending_audit_logs, daemon=True).start()
                return code_out, data_out
        _append_pending_audit_log(post_payload)
        return code_out, data_out

    if local_decision is not None:
        meta["action"] = local_decision.get("action") or meta.get("action")
        meta["rule"] = local_decision.get("rule") or ""
        if local_decision.get("blocked"):
            meta["is_blocked"] = True
            meta["blocked_reason"] = local_decision.get("rule") or "Data Loss Prevention Rule"
        payload["metadata"] = meta

    _text_audit_owned = False
    # When sending a prompt (eval_only=False), evaluate synchronously with the backend (Double-Layer / Ollama)
    if not eval_only:
        # Client already decided Blocked / Verification Failed (e.g. Send full-stop). Do not
        # let a later backend "Allowed" overwrite Prompt Logs while the site toast stays Blocked.
        _client_action_l = str(action or meta.get("action") or "").strip().lower()
        if is_blocked or _client_action_l in ("blocked", "block", "verification failed"):
            _force_act = "Verification Failed" if (
                _client_action_l == "verification failed"
                or "file verification failed" in str(rule or meta.get("rule") or "").lower()
            ) else "Blocked"
            _force_rule = rule or meta.get("blocked_reason") or meta.get("rule") or (
                "File Verification Failed" if _force_act == "Verification Failed" else "Security Policy"
            )
            _force_dec = {
                "blocked": True,
                "action": _force_act,
                "message": block_message or meta.get("blocked_reason") or f"{_force_act} by YP-Raksha.",
                "rule": _force_rule,
                "violating_files": violating_files,
                "redacted_prompt": "",
            }
            meta["is_blocked"] = True
            meta["action"] = _force_act
            meta["rule"] = _force_rule
            meta["blocked_reason"] = _force_rule
            payload["metadata"] = meta
            _queue_or_post(payload, sync_timeout=0)
            with _RECENT_FILE_POSTS_LOCK:
                _RECENT_FILE_POSTS["decision|" + prompt_req_key] = _force_dec
                _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
                if eval_id:
                    _RECENT_FILE_POSTS["eval_dec|" + eval_id] = _force_dec
                    _RECENT_FILE_POSTS["eval_ts|" + eval_id] = time.time()
            return _force_dec

        _has_files_payload = bool(files_list) or bool(images_list)
        _text_fast = (not _has_files_payload) and (not is_ollama_active)
        # A local rule hit already decided: answer now, audit in background (never wait on network).
        if _text_fast and local_decision is not None:
            _queue_or_post(payload, sync_timeout=0)
            with _RECENT_FILE_POSTS_LOCK:
                _RECENT_FILE_POSTS["decision|" + prompt_req_key] = local_decision
                _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
                if eval_id:
                    _RECENT_FILE_POSTS["eval_dec|" + eval_id] = local_decision
                    _RECENT_FILE_POSTS["eval_ts|" + eval_id] = time.time()
            return local_decision
        # Text with no local hit: the backend verdict gets a short budget (Send must not stall).
        # One thread owns the single audit row; if the verdict is late, Send goes with the local
        # decision (allow) and the row is still logged when the backend answers.
        if _text_fast:
            _text_holder: dict = {}
            _text_done = threading.Event()

            def _text_post() -> None:
                try:
                    _text_holder["r"] = _queue_or_post(payload, sync_timeout=35)
                except Exception:
                    _text_holder["r"] = (0, None)
                finally:
                    _text_done.set()

            threading.Thread(target=_text_post, name="text-verdict", daemon=True).start()
            if _text_done.wait(_TEXT_VERDICT_BUDGET_S):
                code_out, data_out = _text_holder.get("r", (0, None))
            else:
                code_out, data_out = 0, None
            _text_audit_owned = True
        else:
            # Files: wait as long as needed. Ollama authority: cold remote load can exceed 60s.
            _ollama_wait = int(float(os.environ.get("GATEWAY_OLLAMA_EVAL_TIMEOUT", "600") or "600"))
            _ollama_wait = max(60, min(_ollama_wait, 620))
            code_out, data_out = _queue_or_post(
                payload,
                sync_timeout=(10**9 if _has_files_payload else (_ollama_wait if is_ollama_active else 35)),
            )
        if code_out == 200 and isinstance(data_out, dict):
            allowed_be = bool(data_out.get("allowed", True))
            action_be = canonical_log_action(data_out.get("action") or ("Allowed" if allowed_be else "Blocked"))
            rule_be = str(data_out.get("rule_triggered") or "")
            warn_msg = str(data_out.get("warning_message") or "")
            redacted_p = str(data_out.get("redacted_prompt") or "")

            layer_be = int(data_out.get("layer") or 1)
            ollama_active_be = bool(data_out.get("ollama_active", False))

            if not allowed_be or action_be in ("Blocked", "Block"):
                b_msg = warn_msg or (f"Blocked by YP-Raksha ({rule_be})." if rule_be else "Blocked by YP-Raksha.")
                if violating_files and not any(fn in b_msg for fn in violating_files):
                    f_str = ", ".join(f"'{fn}'" for fn in violating_files)
                    f_label = "File" if len(violating_files) == 1 else "Files"
                    b_msg = f"{b_msg} ({f_label}: {f_str}). Please remove before sending."
                dec = {
                    "blocked": True,
                    "action": "Blocked",
                    "message": b_msg,
                    "rule": rule_be or "Security Policy",
                    "violating_files": violating_files,
                    "redacted_prompt": "",
                    "layer": layer_be,
                    "ollama_active": ollama_active_be,
                }
            elif action_be in ("Redacted", "Redact"):
                dec = {
                    "blocked": False,
                    "action": "Redacted",
                    "message": warn_msg or "Sensitive text was redacted by YP-Raksha.",
                    "rule": rule_be or "Data Redaction",
                    "violating_files": violating_files,
                    "redacted_prompt": redacted_p or redact_prompt_text(text, rule_be),
                    "layer": layer_be,
                    "ollama_active": ollama_active_be,
                }
            elif action_be in ("Warned", "Warn", "Alert"):
                dec = {
                    "blocked": False,
                    "action": "Warned",
                    "message": warn_msg or "This request triggered a security warning.",
                    "rule": rule_be or "Security Warning",
                    "violating_files": violating_files,
                    "redacted_prompt": "",
                    "layer": layer_be,
                    "ollama_active": ollama_active_be,
                }
            else:
                dec = {
                    "blocked": False,
                    "action": "Allowed",
                    "message": "",
                    "rule": "",
                    "redacted_prompt": "",
                    "layer": layer_be,
                    "ollama_active": ollama_active_be,
                }

            with _RECENT_FILE_POSTS_LOCK:
                _RECENT_FILE_POSTS["decision|" + prompt_req_key] = dec
                _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
                if eval_id:
                    _RECENT_FILE_POSTS["eval_dec|" + eval_id] = dec
                    _RECENT_FILE_POSTS["eval_ts|" + eval_id] = time.time()
            return dec

    if local_decision is not None:
        _queue_or_post(payload, sync_timeout=0)
        with _RECENT_FILE_POSTS_LOCK:
            _RECENT_FILE_POSTS["decision|" + prompt_req_key] = local_decision
            _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
            if eval_id:
                _RECENT_FILE_POSTS["eval_dec|" + eval_id] = local_decision
                _RECENT_FILE_POSTS["eval_ts|" + eval_id] = time.time()
        return local_decision

    # No local DLP match: allow instantly and audit in background (no Send/Predict stall).
    allow_dec = {"blocked": False, "action": "Allowed", "passthrough": True, "message": "", "rule": ""}
    if not _text_audit_owned:  # text budget path: the verdict thread already owns the audit row
        _queue_or_post(payload, sync_timeout=0)
    with _RECENT_FILE_POSTS_LOCK:
        _RECENT_FILE_POSTS["decision|" + prompt_req_key] = allow_dec
        _RECENT_FILE_POSTS["ts|" + prompt_req_key] = time.time()
        if eval_id:
            _RECENT_FILE_POSTS["eval_dec|" + eval_id] = allow_dec
            _RECENT_FILE_POSTS["eval_ts|" + eval_id] = time.time()
    return allow_dec


# Text Send never waits for the backend: local rules decide at once, the backend audit/verdict
# runs in the background (Prompt Log row still written). Ollama Layer-2 keeps its own sync wait.
_TEXT_VERDICT_BUDGET_S = 0.0

_BLOCK_MASK_RECENT: dict = {}
_BLOCK_MASK_RECENT_LOCK = threading.Lock()
try:
    from guard_platform import GUARD_BLOCK_MASK_HEADLINE as BLOCK_MASK_MESSAGE
except Exception:
    BLOCK_MASK_MESSAGE = "Sensitive data hidden - only the masked message was sent."
# False = a text BLOCK hard-blocks the prompt (never sent; same warning as before).
# True  = legacy "Block as full-mask Redact" behaviour (masked prompt is sent).
BLOCK_TEXT_MASK_SEND = False


def _ext_block_as_full_redact(dec: dict, text: str, files, images, is_blocked: bool) -> dict:
    """Guard policy: a TEXT Block travels the Redact path with its values fully masked.

    _check_prompt_raw already logged the attempt as Blocked (original text). The returned decision
    is Redacted + the masked text (block_masked=True keeps the "Blocked" warning label), so every
    site's Redact flow (Enter, UI Send, Gemini/Copilot hard guard) sends the masked message.
    Files / site / corporate blocks and text that cannot be fully masked stay hard Blocks.
    """
    try:
        if not BLOCK_TEXT_MASK_SEND:
            return dec
        if not isinstance(dec, dict) or is_blocked:
            return dec
        if not dec.get("blocked") or str(dec.get("action") or "") != "Blocked":
            return dec
        if files or images or (dec.get("violating_files") or []):
            return dec
        rule_name = str(dec.get("rule") or "").strip()
        # Only an admin regex BLOCK rule can be masked; policy blocks stay hard Blocks.
        if not rule_name or not any(
            str(r.get("name") or "").strip() == rule_name and normalize_rule_action(r.get("action")) == "BLOCK"
            for r in dynamic_rules()
        ):
            return dec
        clean = re.sub(r"[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]", "", text or "").replace("\u00A0", " ").strip()
        if not clean:
            return dec
        masked, still = full_mask_block_text(clean)
        masked = (masked or "").strip()
        if still or not masked or masked == clean:
            return dec
        out = dict(dec)
        out.update(
            blocked=False,
            action="Redacted",
            redacted_prompt=masked,
            block_masked=True,
            # Show the rule's own Block message (red Block bubble), not a generic "redacted" notice.
            message=str(dec.get("message") or "").strip() or BLOCK_MASK_MESSAGE,
        )
        return out
    except Exception:
        return dec


_GOV_EVENT_RECENT: dict = {}
_GOV_EVENT_RECENT_LOCK = threading.Lock()
_GOV_EVENT_DEDUPE_SEC = 1.2


def _governance_event_kind(prompt: str) -> str:
    """Browser Settings event class of a governance log prompt ('' for a normal prompt)."""
    p = (prompt or "").lstrip().lower()
    if p.startswith("--copy paste"):
        tag = p.split("[", 1)[1].split("]", 1)[0] if "[" in p else ""
        # Right-click on a selection is reported as a copy by page_hook.js and as a
        # context-menu block by content.js: same user action.
        return "clipboard-copy" if ("copy" in tag or "context menu" in tag) else "clipboard-paste"
    for prefix, kind in (("--drag drop", "drag-drop"), ("--screenshot", "screenshot"), ("--download", "download")):
        if p.startswith(prefix):
            return kind
    return ""


def extract_files_only(
    host: str,
    files: list | None = None,
    upload_images: list | None = None,
) -> dict:
    """Extension-owned rules mode: Guard extracts file text + magic type only (no rule decide).

    Returns per-file extracted_text / extract_ok / extract_ms / detected_real_type.
    When page bytes are missing, MitM upload_verdicts.json may still supply a wire verdict
    hint (extension applies rules / toast from that).
    """
    files_list = [dict(f) for f in (files or []) if isinstance(f, dict)]
    images_list = upload_images if isinstance(upload_images, list) else []
    clean_h = _normalize_host_domain(host or "")
    if clean_h.startswith("www."):
        clean_h = clean_h[4:]
    out_files: list[dict] = []
    # Reuse the same decode + bulk extract path as _check_prompt_raw (short circuit after extract).
    _extract_jobs = []
    for _fi, f in enumerate(files_list):
        fname = str(f.get("name") or "").strip() or f"file_{_fi + 1}"
        ctype = str(f.get("type") or "application/octet-stream").strip()
        fext = os.path.splitext(fname)[1].lower()
        norm_fext = fext.lstrip(".").lower()
        ftext = str(f.get("text") or "").strip()
        fb64 = str(f.get("base64") or "").strip()
        raw_b = b""
        if fb64:
            try:
                _b64_src = fb64.split(",", 1)[1] if fb64.startswith("data:") and "," in fb64 else fb64
                raw_b = base64.b64decode(_b64_src)
            except Exception:
                f["extract_failed"] = True
                f["extract_ok"] = False
                f["extracted_text"] = f"[UNSCANNED: {fname}] file data could not be decoded"
        if not raw_b and ftext:
            try:
                raw_b = ftext.encode("utf-8", errors="ignore")
            except Exception:
                pass
        if not raw_b and fext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".svg", ".tif", ".tiff") and images_list:
            for img_cand in images_list:
                if isinstance(img_cand, str) and img_cand:
                    cand_b64 = img_cand.split(",")[-1] if "," in img_cand else img_cand
                    try:
                        cand_bytes = base64.b64decode(cand_b64)
                        if len(cand_bytes) >= 8:
                            raw_b = cand_bytes
                            if not ctype or ctype == "application/octet-stream":
                                ctype = f"image/{norm_fext or 'png'}"
                            break
                    except Exception:
                        pass
        f["received_bytes"] = len(raw_b or b"")
        try:
            f["detected_real_type"] = (
                detect_real_file_type(raw_b or b"", ftext, fname, ctype) if (raw_b or ftext) else ""
            )
        except Exception:
            f["detected_real_type"] = ""
        # Prefer magic/header type over browser name MIME when present.
        if f.get("detected_real_type"):
            f["type"] = str(f["detected_real_type"])
            f["sniffedType"] = str(f["detected_real_type"])
        prior = str(f.get("extracted_text") or "").strip()
        if prior and not raw_b:
            out_files.append(f)
            continue
        if raw_b:
            reused = _reuse_mitm_extract(raw_b)
            if reused:
                f["extracted_text"] = reused
                f["extract_ok"] = True
                f["extract_pct"] = 100
                f["extract_chars"] = len(reused)
                f["extract_ms"] = 0
                out_files.append(f)
                continue
            f["extracted_text"] = ""
            _extract_jobs.append((_fi, fname, ctype, ftext, raw_b))
        else:
            # No page bytes: try MitM verdict as hint for the extension (not a rule engine here).
            _sz = None
            try:
                _sz = int(f.get("size") or 0) or None
            except Exception:
                _sz = None
            _sha = str(f.get("sha256") or "").strip() or None
            _uid = str(f.get("cache_uid") or f.get("uid") or "").strip() or None
            _hit = lookup_mitm_upload_verdict(
                clean_h, fname, _sz, wait_s=_MITM_VERDICT_WAIT_S, sha256=_sha, uid=_uid,
            )
            if _hit:
                f["mitm_verdict"] = str(_hit.get("verdict") or "")
                f["mitm_rule"] = str(_hit.get("rule") or "")
                f["extract_ok"] = True
                f["extract_pct"] = 100
                f["extracted_text"] = f.get("extracted_text") or ""
            else:
                f["extract_ok"] = False
                f["extract_failed"] = True
                f["extracted_text"] = f.get("extracted_text") or ""
            out_files.append(f)

    if _extract_jobs:
        import concurrent.futures

        def _job_extract(job):
            _fi, fname, ctype, ftext, raw_b = job
            text, ok, ms = extract_file_content_timed(raw_b, file_name=fname, content_type=ctype, raw_text=ftext)
            return _fi, text, ok, ms

        try:
            from config_caches_rules import bulk_extract_workers as _bulk_workers
            workers = _bulk_workers(len(_extract_jobs), floor=4, ceiling=64)
        except Exception:
            workers = min(8, max(2, len(_extract_jobs)))
        print(
            f"[Gateway Guard] Extract-only | files={len(_extract_jobs)} | workers={workers}",
            flush=True,
        )
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for _fi, text, ok, ms in pool.map(_job_extract, _extract_jobs):
                f = files_list[_fi]
                if not isinstance(f, dict):
                    continue
                fname_j = str(f.get("name") or "").strip() or "file"
                if text:
                    f["extracted_text"] = text
                elif int(f.get("received_bytes") or 0) > 0:
                    f["extracted_text"] = f"[UNSCANNED: {fname_j}] file type could not be read"
                    ok = False
                f["extract_ok"] = bool(ok)
                f["extract_ms"] = int(ms or 0)
                f["extract_pct"] = 100 if ok else 0
                f["extract_chars"] = len(str(f.get("extracted_text") or ""))
                if not ok:
                    f["extract_failed"] = True
                out_files.append(f)

    # Preserve order for files that went through extract jobs + early outs.
    by_name = {str(f.get("name") or "").strip().lower(): f for f in out_files if isinstance(f, dict)}
    ordered = []
    for f in files_list:
        key = str(f.get("name") or "").strip().lower()
        ordered.append(by_name.get(key, f))
    return {
        "blocked": False,
        "action": "Extracted",
        "rule": "",
        "message": "",
        "extract_only": True,
        "passthrough": True,
        "files": ordered,
        "file_extract_meta": {
            str(f.get("name") or ""): {
                "extract_ok": bool(f.get("extract_ok")),
                "extract_ms": int(f.get("extract_ms") or 0),
                "extract_pct": int(f.get("extract_pct") or 0),
                "detected_type": str(f.get("detected_real_type") or f.get("sniffedType") or ""),
                "mitm_verdict": str(f.get("mitm_verdict") or ""),
                "mitm_rule": str(f.get("mitm_rule") or ""),
            }
            for f in ordered
            if isinstance(f, dict) and f.get("name")
        },
    }


def check_prompt(
    host: str,
    url: str,
    prompt: str,
    files: list | None = None,
    upload_images: list | None = None,
    is_blocked: bool = False,
    rule: str = "",
    eval_id: str = "",
    action: str = "",
    original_prompt: str = "",
    eval_only: bool = False,
    monitor: str = "browser",
    send_log: bool = False,
    user_email: str = "",
    extract_only: bool = False,
) -> dict:
    """Extension prompt check + Guard 'Block -> full mask & send' conversion."""
    if extract_only:
        return extract_files_only(host, files, upload_images)
    _bk = ((host or "").lower().replace("www.", "", 1), " ".join((original_prompt or prompt or "").split()))
    now = time.time()
    _gk = _governance_event_kind(prompt)
    if _gk and is_blocked:
        # content.js (isolated world) and page_hook.js (page world) both report the same
        # clipboard / drag-drop / screenshot / download block: one user action = one row.
        _gkey = (_bk[0], _gk)
        with _GOV_EVENT_RECENT_LOCK:
            seen = _GOV_EVENT_RECENT.get(_gkey, 0.0)
            _GOV_EVENT_RECENT[_gkey] = now
            if len(_GOV_EVENT_RECENT) > 500:
                _GOV_EVENT_RECENT.clear()
        if seen and now - seen < _GOV_EVENT_DEDUPE_SEC:
            return {
                "blocked": True, "action": "Blocked", "rule": rule or "", "message": "",
                "redacted_prompt": "", "deduped": True,
            }
    if is_blocked and not files and not upload_images:
        # The page echoes a Prompt Log post for a Block we already evaluated + logged
        # (agent check -> masked send). One Send = one Blocked row.
        with _BLOCK_MASK_RECENT_LOCK:
            seen = _BLOCK_MASK_RECENT.get(_bk, 0.0)
        if seen and now - seen < 30.0:
            return {
                "blocked": True, "action": "Blocked", "rule": rule or "", "message": "",
                "redacted_prompt": "", "deduped": True,
            }
    dec = _check_prompt_raw(
        host, url, prompt, files, upload_images, is_blocked, rule, eval_id, action,
        original_prompt, eval_only, monitor, send_log, user_email=user_email or "",
    )
    out = _ext_block_as_full_redact(dec, original_prompt or prompt, files, upload_images, is_blocked)
    if out is not dec and isinstance(out, dict) and out.get("block_masked") and not eval_only:
        with _BLOCK_MASK_RECENT_LOCK:
            _BLOCK_MASK_RECENT[_bk] = now
            if len(_BLOCK_MASK_RECENT) > 200:
                _BLOCK_MASK_RECENT.clear()
    return out


_PENDING_AUDIT_LOGS_LOCK = threading.Lock()


def _append_pending_audit_log(post_payload: dict) -> None:
    """Queue one failed intercept POST under a process-wide lock (parallel posts safe)."""
    try:
        log_file = os.path.join(data_dir(), "pending_audit_logs.json")
        with _PENDING_AUDIT_LOGS_LOCK:
            pending_logs = []
            if os.path.isfile(log_file):
                try:
                    with open(log_file, "r", encoding="utf-8") as pf:
                        pending_logs = json.load(pf)
                except Exception:
                    pending_logs = []
            if not isinstance(pending_logs, list):
                pending_logs = []
            # FIFO: keep newest 500 — never silently drop the latest event.
            if len(pending_logs) >= 500:
                pending_logs = pending_logs[-499:]
            pending_logs.append(post_payload)
            tmp = log_file + f".tmp.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as pf:
                json.dump(pending_logs, pf)
            os.replace(tmp, log_file)
    except Exception:
        pass


def _flush_pending_audit_logs() -> None:
    """Flush audit logs that were queued locally while the website network was down."""
    try:
        log_file = os.path.join(data_dir(), "pending_audit_logs.json")
        if not GATEWAY_BACKEND_URL:
            return
        with _PENDING_AUDIT_LOGS_LOCK:
            if not os.path.isfile(log_file):
                return
            try:
                with open(log_file, "r", encoding="utf-8") as f:
                    logs = json.load(f)
            except Exception:
                return
            if not isinstance(logs, list) or not logs:
                return
            batch = list(logs[:50])
            rest = list(logs[50:])
        remaining = []
        for item in batch:
            try:
                c, _ = _http_json("POST", f"{GATEWAY_BACKEND_URL}/api/browser-ai/intercept", item, timeout=4)
                if c != 200:
                    remaining.append(item)
            except Exception:
                remaining.append(item)
        with _PENDING_AUDIT_LOGS_LOCK:
            # Re-read in case another thread appended while we posted.
            leftover = []
            if os.path.isfile(log_file):
                try:
                    with open(log_file, "r", encoding="utf-8") as f:
                        cur = json.load(f)
                    if isinstance(cur, list) and len(cur) > len(batch):
                        leftover = cur[len(batch):]
                except Exception:
                    leftover = rest
            else:
                leftover = rest
            out = remaining + leftover
            if out:
                tmp = log_file + f".tmp.{os.getpid()}"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(out, f)
                os.replace(tmp, log_file)
            else:
                try:
                    os.remove(log_file)
                except Exception:
                    pass
    except Exception:
        pass



def _ensure_pem() -> str:
    path = _pem_path()
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        try:
            if extension_id_from_pem(path) != _COMPROMISED_EXTENSION_ID:
                return path
        except Exception:
            if os.environ.get("GATEWAY_GUARD_EXTENSION_PEM"):
                raise ValueError("Configured browser extension signing key is invalid.")
        # The old repository key was exposed. Never use it to sign updates.
        if os.environ.get("GATEWAY_GUARD_EXTENSION_PEM"):
            raise ValueError("Configured signing key is compromised; provision a rotated key.")
        path = os.path.join(data_dir(), "guard_extension.pem")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    temp_path = path + f".tmp.{os.getpid()}"
    with open(temp_path, "wb") as f:
        f.write(pem)
    try:
        os.chmod(temp_path, 0o600)
    except OSError:
        pass
    os.replace(temp_path, path)
    return path


def _extension_id_from_public_key(pub: bytes) -> str:
    digest = hashlib.sha256(pub).digest()
    out = []
    for byte in digest[:16]:
        out.append(chr(ord("a") + ((byte >> 4) & 0xF)))
        out.append(chr(ord("a") + (byte & 0xF)))
    return "".join(out)


def extension_id_from_pem(pem_path: str) -> str:
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    with open(pem_path, "rb") as f:
        key = load_pem_private_key(f.read(), password=None)
    pub = key.public_key().public_bytes(
        serialization_encoding(),
        public_format(),
    )
    return _extension_id_from_public_key(pub)


def _public_key_b64(pem_path: str) -> str:
    import base64
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    with open(pem_path, "rb") as f:
        key = load_pem_private_key(f.read(), password=None)
    pub = key.public_key().public_bytes(
        serialization_encoding(),
        public_format(),
    )
    return base64.b64encode(pub).decode("ascii")


def get_extension_id() -> str:
    """Return the ID for the locally provisioned, persistent signing key."""
    return extension_id_from_pem(_ensure_pem())



def serialization_encoding():
    from cryptography.hazmat.primitives import serialization
    return serialization.Encoding.DER


def public_format():
    from cryptography.hazmat.primitives import serialization
    return serialization.PublicFormat.SubjectPublicKeyInfo


def _find_chrome() -> str:
    if IS_MAC:
        # Build-time CRX signing only (scripts/pack_all_extensions.py sets this).
        # The running Guard on employee Macs must never launch Chrome to pack.
        if os.environ.get("GATEWAY_GUARD_PACK_ALLOW_MAC_CHROME") != "1":
            return ""
        for app in (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ):
            if os.path.isfile(app):
                return app
        return ""
    roots = [
        os.environ.get("PROGRAMFILES", r"C:\Program Files"),
        os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    rels = [
        os.path.join("Google", "Chrome", "Application", "chrome.exe"),
        os.path.join("Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join("BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
    ]
    for root in roots:
        if not root:
            continue
        for rel in rels:
            path = os.path.join(root, rel)
            if os.path.isfile(path):
                return path
    return ""


def _mac_uchg(path: str, locked: bool) -> bool:
    """macOS: toggle Guard's own immutable flag on the extension folder (no-op elsewhere).

    Returns True when the flag change applied (or not needed). Never raises.
    """
    if sys.platform != "darwin" or not os.path.exists(path):
        return True
    try:
        r = subprocess.run(
            ["chflags", "-R", "uchg" if locked else "nouchg", path],
            capture_output=True,
            timeout=60,
        )
        return int(getattr(r, "returncode", 1) or 0) == 0
    except Exception:
        return False


def _dir_is_writable(path: str) -> bool:
    """True when we can create AND replace files in path (uchg / ACL aware)."""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, f".gw_write_probe_{os.getpid()}")
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("1")
        # Re-open existing path for write — uchg on a leftover file fails here even when
        # creating a *new* probe file succeeded.
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("2")
        os.remove(probe)
        endpoint = os.path.join(path, "endpoint.js")
        if os.path.isfile(endpoint):
            with open(endpoint, "a", encoding="utf-8"):
                pass
        return True
    except Exception:
        return False


def _write_endpoint_js(dst: str, base_url: str, srv_host: str) -> None:
    body = (
        "var GATEWAY_GUARD_BASE = "
        + json.dumps(base_url)
        + ";\nvar GATEWAY_SERVER_HOST = "
        + json.dumps(srv_host)
        + ";\n"
    )
    path = os.path.join(dst, "endpoint.js")
    # Clear immutable on this one file before replace (tree unlock can miss leftovers).
    _mac_uchg(path, locked=False)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(body)


def _extension_live_mirror_dir(src: str) -> str:
    """Writable unpack target that is never the source tree."""
    alt = os.path.join(data_dir(), "extension_live")
    try:
        os.makedirs(alt, exist_ok=True)
    except Exception:
        pass
    if os.path.abspath(alt) == os.path.abspath(src):
        alt = os.path.join(data_dir(), "extension_live_unpack")
        try:
            os.makedirs(alt, exist_ok=True)
        except Exception:
            pass
    return alt


def _copy_extension_tree(src: str, dst: str) -> None:
    if os.path.abspath(dst) == os.path.abspath(src):
        raise RuntimeError("refusing to unpack extension onto its own source dir")
    if os.path.isdir(dst):
        shutil.rmtree(dst, ignore_errors=False)
    os.makedirs(dst, exist_ok=True)
    shutil.copytree(
        src,
        dst,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("*.pem", "*.crx", "*.zip", "*.xpi"),
    )


def _write_unpacked(base_url: str) -> str:
    src = extension_source_dir()
    primary = _unpacked_dir()
    dst = primary
    # Guard locks its own extension copy (uchg). Unlock only for this rewrite, then re-lock,
    # so the update actually lands and the tamper protection stays on.
    _mac_uchg(dst, locked=False)
    # If uchg unlock failed (common after TCC / immutable leftovers), never spam
    # "Operation not permitted" — fall back to a writable mirror.
    if not _dir_is_writable(dst):
        alt = _extension_live_mirror_dir(src)
        if _dir_is_writable(alt):
            print(
                f"[Gateway Guard] Extension unpack using writable mirror ({alt}) — "
                f"locked copy at {primary} skipped.",
                flush=True,
            )
            dst = alt
        else:
            raise PermissionError(f"Extension unpack dirs not writable: {primary}")
    try:
        _copy_extension_tree(src, dst)
    except Exception:
        # Primary tree still partially locked — retry once on the writable mirror.
        alt = _extension_live_mirror_dir(src)
        if os.path.abspath(alt) != os.path.abspath(dst) and _dir_is_writable(alt):
            print(
                f"[Gateway Guard] Extension unpack retry on writable mirror ({alt}).",
                flush=True,
            )
            dst = alt
            _copy_extension_tree(src, dst)
        else:
            try:
                if os.path.abspath(dst) == os.path.abspath(primary):
                    _mac_uchg(dst, locked=True)
            except Exception:
                pass
            raise
    srv_host = ""
    try:
        from agent_config import GATEWAY_BACKEND_URL
        if GATEWAY_BACKEND_URL:
            from urllib.parse import urlsplit

            parsed = urlsplit(
                GATEWAY_BACKEND_URL
                if "://" in GATEWAY_BACKEND_URL
                else "//" + GATEWAY_BACKEND_URL
            )
            srv_host = parsed.netloc.rsplit("@", 1)[-1]
    except Exception:
        pass
    try:
        _write_endpoint_js(dst, base_url, srv_host)
    except OSError:
        alt = _extension_live_mirror_dir(src)
        if os.path.abspath(alt) == os.path.abspath(dst):
            raise
        print(
            f"[Gateway Guard] endpoint.js locked on {dst}; finishing unpack on {alt}.",
            flush=True,
        )
        dst = alt
        _copy_extension_tree(src, dst)
        _write_endpoint_js(dst, base_url, srv_host)
    # Keep the extension identity and version aligned with the private key used
    # to sign the CRX. The private key never enters the extension bundle.
    pem = _ensure_pem()
    cur_ver = get_extension_version()
    man_path = os.path.join(dst, "manifest.json")
    if os.path.isfile(man_path):
        try:
            with open(man_path, "r", encoding="utf-8") as f:
                man_data = json.load(f)
            man_data["version"] = cur_ver
            man_data["key"] = _public_key_b64(pem)
            with open(man_path, "w", encoding="utf-8") as f:
                json.dump(man_data, f, indent=2)
        except Exception:
            pass
    # Only re-lock the canonical guard_extension tree (not the writable mirror).
    try:
        if os.path.abspath(dst) == os.path.abspath(primary):
            _mac_uchg(dst, locked=True)
    except Exception:
        pass
    return dst


def pack_extension(base_url: str) -> str:
    """Pack the extension. Returns the crx path, or empty when Chrome cannot pack it."""
    if not os.path.isfile(os.path.join(extension_source_dir(), "manifest.json")):
        # Installed Mac .app ships no unpacked extension (employees use the ZIP/Safari
        # app). Skip quietly instead of logging "No such file: '/extension'".
        return ""
    pem = _ensure_pem()
    unpacked = _write_unpacked(base_url)
    chrome = _find_chrome()
    if not chrome:
        # Mac live agent never packs via Chrome — silence (not an employee-facing error).
        return ""
    packed = unpacked + ".crx"
    try:
        if os.path.isfile(packed):
            os.remove(packed)
    except OSError as e:
        print(f"[Gateway Guard WARNING] Stale extension package could not be removed: {e}")
        return ""

    pack_args = [f"--pack-extension={unpacked}", f"--pack-extension-key={pem}", "--no-message-box"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if IS_WIN else 0
    try:
        try:
            pack_profile = os.path.join(data_dir(), "crx-pack-profile")
            os.makedirs(pack_profile, exist_ok=True)
        except Exception:
            bg_root = Path(__file__).resolve().parents[1]
            pack_profile = os.path.join(str(bg_root), "build", "crx-pack-profile")
            try:
                os.makedirs(pack_profile, exist_ok=True)
            except Exception:
                pass
        subprocess.run(
            [chrome, f"--user-data-dir={pack_profile}", *pack_args],
            timeout=60,
            check=False,
            capture_output=True,
            creationflags=flags,
        )
        if not os.path.isfile(packed):
            # Some managed/headless Windows hosts abort Chrome's normal startup
            # before the pack-only task runs. Retry in a private headless profile.
            fallback_profile = pack_profile + "-headless"
            subprocess.run(
                [
                    chrome,
                    f"--user-data-dir={fallback_profile}",
                    *pack_args,
                    "--no-sandbox",
                    "--disable-gpu",
                    "--headless=new",
                ],
                timeout=60,
                check=False,
                capture_output=True,
                creationflags=flags,
            )
    except Exception as e:
        print(f"[Gateway Guard WARNING] Extension pack failed: {e}")
        return ""
    if not os.path.isfile(packed):
        print("[Gateway Guard WARNING] Chrome did not write the extension package.")
        return ""
    try:
        import base64
        import io
        import struct
        import zipfile

        with open(packed, "rb") as f:
            raw = f.read()
        if raw[:4] != b"Cr24" or len(raw) < 12:
            raise ValueError("Invalid CRX header")
        format_version, header_length = struct.unpack_from("<II", raw, 4)
        if format_version != 3:
            raise ValueError("Unsupported CRX version")
        with zipfile.ZipFile(io.BytesIO(raw[12 + header_length:]), "r") as zf:
            packaged_manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        packaged_key = base64.b64decode(packaged_manifest.get("key") or "", validate=True)
        if extension_id_from_pem(pem) != _extension_id_from_public_key(packaged_key):
            raise ValueError("CRX manifest key does not match the signing key")
        with open(os.path.join(unpacked, "manifest.json"), "r", encoding="utf-8") as f:
            expected_manifest = json.load(f)
        if packaged_manifest.get("version") != expected_manifest.get("version"):
            raise ValueError("CRX version does not match the current extension source")
    except Exception as e:
        print(f"[Gateway Guard WARNING] Chrome wrote an invalid or mismatched CRX: {e}")
        try:
            os.remove(packed)
        except OSError:
            pass
        return ""
    if os.path.abspath(packed) != os.path.abspath(_crx_path()):
        try:
            shutil.copy2(packed, _crx_path())
            try:
                os.remove(packed)
            except Exception:
                pass
            return _crx_path()
        except Exception:
            return packed
    return packed


def update_xml(extension_id: str, base_url: str) -> bytes:
    cur_ver = get_extension_version()
    xml = (
        "<?xml version='1.0' encoding='UTF-8'?>\n"
        "<gupdate xmlns='http://www.google.com/update2/response' protocol='2.0'>\n"
        f"  <app appid='{extension_id}'>\n"
        f"    <updatecheck codebase='{base_url}/extension/guard.crx' version='{cur_ver}' />\n"
        "  </app>\n"
        "</gupdate>\n"
    )
    return xml.encode("utf-8")


FIREFOX_ID = "yp-raksha@gateway.guard"


def _extension_settings(extension_id: str, update_url: str) -> str:
    # force_installed + override_update_url: Chrome/Edge hide Remove/Disable
    # and keep updating from the local Guard CRX endpoint (no employee opt-out).
    settings = {
        extension_id: {
            "installation_mode": "force_installed",
            "update_url": update_url,
            "override_update_url": True,
            "incognito": "spanning",
            "toolbar_pin": "force_unpinned",
        }
    }
    if extension_id != _COMPROMISED_EXTENSION_ID:
        settings[_COMPROMISED_EXTENSION_ID] = {"installation_mode": "blocked"}
    return json.dumps(settings)


def _mac_managed_roots() -> list[str]:
    names = [
        os.path.join("Google", "Chrome"),
        os.path.join("Google", "Chrome Canary"),
        os.path.join("Microsoft Edge"),
        os.path.join("BraveSoftware", "Brave-Browser"),
        os.path.join("Chromium"),
        os.path.join("Vivaldi"),
        os.path.join("com.operasoftware.Opera"),
    ]
    roots = []
    # User-level managed policy (works without root)
    user_support = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    roots.extend([os.path.join(user_support, name, "policies", "managed") for name in names])
    # Machine-level managed policy (for Jamf / Kandji / Intune MDM root installs)
    machine_support = "/Library/Application Support"
    roots.extend([os.path.join(machine_support, name, "policies", "managed") for name in names])
    return roots


def _write_mac_extension_policy(extension_id: str, update_url: str) -> None:
    policy = {
        "ExtensionInstallForcelist": [f"{extension_id};{update_url}"],
        "ExtensionSettings": json.loads(_extension_settings(extension_id, update_url)),
    }
    for root in _mac_managed_roots():
        path = os.path.join(root, "yp-raksha.json")
        try:
            os.makedirs(root, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(policy, f, indent=2)
        except Exception as e:
            print(f"[Gateway Guard WARNING] YP-Raksha Mac policy failed ({root}): {e}")


def _remove_mac_extension_policy() -> None:
    for root in _mac_managed_roots():
        path = os.path.join(root, "yp-raksha.json")
        try:
            if os.path.isfile(path):
                os.remove(path)
        except Exception:
            pass


def _firefox_settings(base_url: str) -> str:
    return json.dumps({
        FIREFOX_ID: {
            "installation_mode": "force_installed",
            "install_url": f"{base_url}/extension/yp-raksha.xpi",
        }
    })


def _write_firefox_policy(base_url: str) -> None:
    signed_xpi = os.path.join(data_dir(), "yp-raksha.xpi")
    if not is_signed_firefox_xpi(signed_xpi):
        _remove_firefox_policy()
        print("[Gateway Guard WARNING] Firefox install skipped: a Mozilla-signed XPI is not provisioned.")
        return
    raw = _firefox_settings(base_url)
    if IS_WIN:
        try:
            import winreg
            from agent_browser_policy import _set_reg_sz
            for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                _set_reg_sz(root, r"Software\Policies\Mozilla\Firefox", "ExtensionSettings", raw)
        except Exception as e:
            print(f"[Gateway Guard WARNING] YP-Raksha Firefox policy failed: {e}")
    dist_dirs = []
    if IS_WIN:
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
            root = os.environ.get(env, "")
            if root:
                dist_dirs.append(os.path.join(root, "Mozilla Firefox", "distribution"))
    else:
        dist_dirs.append("/Applications/Firefox.app/Contents/Resources/distribution")
        dist_dirs.append(os.path.expanduser("~/Applications/Firefox.app/Contents/Resources/distribution"))
    body = json.dumps({"policies": {"ExtensionSettings": json.loads(raw)}}, indent=2)
    for folder in dist_dirs:
        path = os.path.join(folder, "policies.json")
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
        except Exception:
            pass


def _remove_firefox_policy() -> None:
    if IS_WIN:
        try:
            import winreg
            from agent_browser_policy import _delete_reg_value
            for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                _delete_reg_value(root, r"Software\Policies\Mozilla\Firefox", "ExtensionSettings")
        except Exception:
            pass


def is_signed_firefox_xpi(path: str) -> bool:
    """Return true only for an XPI containing Mozilla's detached signatures."""
    import zipfile
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = {name.upper() for name in zf.namelist()}
        return (
            "META-INF/MOZILLA.RSA" in names
            and "META-INF/MOZILLA.SF" in names
            and "META-INF/MANIFEST.MF" in names
        )
    except Exception:
        return False


def build_xpi(unpacked_dir: str) -> str:
    """Copy a pre-signed Mozilla XPI; never label a raw ZIP as installable."""
    dest = os.path.join(data_dir(), "yp-raksha.xpi")
    candidates = [
        os.environ.get("GATEWAY_GUARD_SIGNED_XPI", "").strip(),
        os.path.join(extension_source_dir(), "yp-raksha.xpi"),
        os.path.join(os.path.dirname(extension_source_dir()), "release", "yp-raksha.xpi"),
        os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "yp-raksha.xpi"),
        os.path.join(getattr(sys, "_MEIPASS", "") or "", "yp-raksha.xpi"),
    ]
    for source in candidates:
        if source and os.path.isfile(source) and is_signed_firefox_xpi(source):
            if os.path.abspath(source) != os.path.abspath(dest):
                shutil.copy2(source, dest)
            return dest
    if os.path.isfile(dest) and not is_signed_firefox_xpi(dest):
        try:
            os.remove(dest)
        except OSError:
            pass
    return ""


_extension_bootstrap_at: float = 0.0
_extension_seek_started = False
_extension_prompted_missing = False
_machine_policy_elevate_attempted = False


def extension_pair_grace_seconds() -> float:
    try:
        return max(15.0, float(os.environ.get("GATEWAY_EXTENSION_PAIR_GRACE_SEC", "90") or "90"))
    except (TypeError, ValueError):
        return 90.0


def mark_extension_bootstrap() -> None:
    """Start the EXE-first pair grace window (allow Target pages while browsers pick up CRX)."""
    global _extension_bootstrap_at
    _extension_bootstrap_at = time.time()


def in_extension_pair_grace() -> bool:
    if _extension_bootstrap_at <= 0:
        return False
    return (time.time() - _extension_bootstrap_at) < extension_pair_grace_seconds()


def install_guard_extension(base_url: str) -> None:
    """Serve extension endpoint only — NO force-install. You install the extension yourself; Guard just connects.

    Packs/serves CRX + update.xml for optional manual load. Never writes Chrome/Edge force-install policy.
    """
    if not base_url:
        return
    base = base_url.rstrip("/")
    mark_extension_bootstrap()
    print(f"[Gateway Guard] Extension endpoint ready at {base} — waiting for manual install + connect (no force-install).")
    try:
        ensure_status_watcher()
    except Exception:
        pass
    # Clear any leftover force-install policy from older builds.
    try:
        if IS_WIN:
            _write_force_install("", "")
        else:
            _remove_mac_extension_policy()
            _remove_firefox_policy()
    except Exception as clear_ex:
        print(f"[Gateway Guard WARNING] Clear old force-install policy: {clear_ex}")
    try:
        packed = pack_extension(base)
        ext_id = get_extension_id() or ""
        if packed:
            print(f"[Gateway Guard] Extension package ready for manual install ({ext_id or 'id-pending'}).")
        else:
            # Mac never packs via Chrome in the live agent — unpacked + served CRX is enough.
            print(
                f"[Gateway Guard] Extension files ready at {base}/extension/install — "
                f"connect when the browser extension pairs (id={ext_id or 'pending'}).",
                flush=True,
            )
    except Exception as exc:
        # Keep endpoint up; avoid alarming "Operation not permitted" as a hard failure.
        print(f"[Gateway Guard] Extension unpack note: {exc}", flush=True)
        print(f"[Gateway Guard] Endpoint still listening on {base}; connect when you install the extension.")
    try:
        ensure_extension_seek_loop(base)
    except Exception:
        pass


def _reapply_force_install(base_url: str, *, elevate: bool = False) -> None:
    """Disabled — Guard never force-installs; manual install + connect only."""
    return


def _open_extension_install_page(base_url: str) -> None:
    """No-op: no employee helper page; no force-install UI."""
    return


def _extension_seek_loop(base_url: str) -> None:
    """Watch for manual extension connect only. No force-install, no employee UI."""
    global _extension_prompted_missing
    base = (base_url or "").rstrip("/")
    time.sleep(8.0)
    while True:
        try:
            status = get_extension_status()
            if status == "connected":
                _extension_prompted_missing = False
                time.sleep(20.0)
                continue
            if status in ("uninstalled", "installed", "off") and not _extension_prompted_missing:
                _extension_prompted_missing = True
                print(
                    f"[Gateway Guard] Extension status={status} — install extension yourself; "
                    f"Guard waits to connect (no force-install).",
                    flush=True,
                )
            time.sleep(20.0)
        except Exception:
            time.sleep(20.0)


def ensure_extension_seek_loop(base_url: str) -> None:
    global _extension_seek_started
    if _extension_seek_started:
        return
    _extension_seek_started = True
    try:
        t = threading.Thread(
            target=_extension_seek_loop,
            args=((base_url or "").rstrip("/"),),
            daemon=True,
            name="ExtensionSeekLoop",
        )
        t.start()
    except Exception:
        _extension_seek_started = False



def remove_guard_extension_policy() -> None:
    """Drop YP-Raksha from every browser. Called when the Guard uninstall key is accepted."""
    if IS_WIN:
        _write_force_install("", "")
    else:
        _remove_mac_extension_policy()
    _detach_browser_shortcuts()
    _remove_firefox_policy()
    print("[Gateway Guard] YP-Raksha removed from browser policy and shortcuts.")


def _attach_browser_shortcuts(unpacked_dir: str) -> None:
    if not IS_WIN or not os.path.isdir(unpacked_dir):
        return
    clean_path = os.path.abspath(unpacked_dir).replace('"', '')
    ps_script = (
        '$extPath = "$env:ProgramData\\Gateway\\Guard\\guard_extension"\n'
        'if (!(Test-Path $extPath)) { $extPath = "$env:LOCALAPPDATA\\Gateway\\Guard\\guard_extension" }\n'
        'if (!(Test-Path $extPath)) { $extPath = "$env:ProgramFiles\\Gateway\\Guard\\extension" }\n'
        f'if (!(Test-Path $extPath)) {{ $extPath = \'{clean_path}\' }}\n'
        '$argToAdd = "--load-extension=`"" + $extPath + "`""\n'
        '$wsh = New-Object -ComObject WScript.Shell\n'
        '$shApp = New-Object -ComObject Shell.Application\n'
        '$searchDirs = @(\n'
        '    [Environment]::GetFolderPath("Desktop"),\n'
        '    [Environment]::GetFolderPath("CommonDesktopDirectory"),\n'
        '    [Environment]::GetFolderPath("Programs"),\n'
        '    [Environment]::GetFolderPath("CommonPrograms"),\n'
        '    "$env:APPDATA\\Microsoft\\Internet Explorer\\Quick Launch\\User Pinned\\TaskBar",\n'
        '    "$env:APPDATA\\Microsoft\\Internet Explorer\\Quick Launch"\n'
        ')\n'
        '$oneDrive = "$env:USERPROFILE\\OneDrive"\n'
        'if (Test-Path $oneDrive) {\n'
        '    Get-ChildItem -Path $oneDrive -Filter "*Desktop*" -Directory -Depth 2 -ErrorAction SilentlyContinue | ForEach-Object {\n'
        '        $searchDirs += $_.FullName\n'
        '    }\n'
        '}\n'
        'foreach ($dir in $searchDirs) {\n'
        '    if (Test-Path $dir) {\n'
        '        try {\n'
        '            $folder = $shApp.Namespace($dir)\n'
        '            if ($folder) {\n'
        '                foreach ($item in $folder.Items()) {\n'
        '                    if ($item.Name -match "chrome|edge|brave") {\n'
        '                        if ($item.GetLink) {\n'
        '                            $link = $item.GetLink\n'
        '                            $cur = $link.Arguments\n'
        '                            $clean = ($cur -replace \'--load-extension=[^\\s"]+\', \'\' -replace \'--load-extension="[^"]*"\', \'\').Trim()\n'
        '                            $link.Arguments = ($clean + " " + $argToAdd).Trim()\n'
        '                            $link.Save()\n'
        '                        }\n'
        '                    }\n'
        '                }\n'
        '            }\n'
        '        } catch {}\n'
        '        Get-ChildItem -Path $dir -Filter *.lnk -Depth 2 -ErrorAction SilentlyContinue | ForEach-Object {\n'
        '            $name = $_.Name.ToLower()\n'
        '            if ($true) {\n'
        '                try {\n'
        '                    $linkPath = $_.FullName\n'
        '                    try {\n'
        '                        $fso = New-Object -ComObject Scripting.FileSystemObject\n'
        '                        $linkPath = $fso.GetFile($_.FullName).ShortPath\n'
        '                    } catch {}\n'
        '                    $sc = $wsh.CreateShortcut($linkPath)\n'
        '                    $target = $sc.TargetPath\n'
        '                    if ($target -match "chrome\\.exe" -or $target -match "msedge\\.exe" -or $target -match "brave\\.exe") {\n'
        '                        $cur = $sc.Arguments\n'
        '                        $clean = ($cur -replace \'--load-extension=[^\\s"]+\', \'\' -replace \'--load-extension="[^"]*"\', \'\').Trim()\n'
        '                        $sc.Arguments = ($clean + " " + $argToAdd).Trim()\n'
        '                        $sc.Save()\n'
        '                    }\n'
        '                } catch {}\n'
        '            }\n'
        '        }\n'
        '    }\n'
        '}\n'
        '# Ensure Microsoft Edge exists on user Desktop\n'
        '$desk = [Environment]::GetFolderPath("Desktop")\n'
        '$edgeDesk = Join-Path $desk "Microsoft Edge.lnk"\n'
        'if (!(Test-Path $edgeDesk)) {\n'
        '    $startEdge = "$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs\\Microsoft Edge.lnk"\n'
        '    if (Test-Path $startEdge) { Copy-Item -Path $startEdge -Destination $edgeDesk -Force -ErrorAction SilentlyContinue }\n'
        '}\n'
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            timeout=15,
            check=False,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:
        print(f"[Gateway Guard WARNING] Browser shortcut attach failed: {e}")


def _detach_browser_shortcuts() -> None:
    if not IS_WIN:
        return
    ps_script = (
        '$wsh = New-Object -ComObject WScript.Shell\n'
        '$shApp = New-Object -ComObject Shell.Application\n'
        '$searchDirs = @(\n'
        '    [Environment]::GetFolderPath("Desktop"),\n'
        '    [Environment]::GetFolderPath("CommonDesktopDirectory"),\n'
        '    [Environment]::GetFolderPath("Programs"),\n'
        '    [Environment]::GetFolderPath("CommonPrograms"),\n'
        '    "$env:APPDATA\\Microsoft\\Internet Explorer\\Quick Launch\\User Pinned\\TaskBar",\n'
        '    "$env:APPDATA\\Microsoft\\Internet Explorer\\Quick Launch"\n'
        ')\n'
        '$oneDrive = "$env:USERPROFILE\\OneDrive"\n'
        'if (Test-Path $oneDrive) {\n'
        '    Get-ChildItem -Path $oneDrive -Filter "*Desktop*" -Directory -Depth 2 -ErrorAction SilentlyContinue | ForEach-Object {\n'
        '        $searchDirs += $_.FullName\n'
        '    }\n'
        '}\n'
        'foreach ($dir in $searchDirs) {\n'
        '    if (Test-Path $dir) {\n'
        '        try {\n'
        '            $folder = $shApp.Namespace($dir)\n'
        '            if ($folder) {\n'
        '                foreach ($item in $folder.Items()) {\n'
        '                    if ($item.Name -match "chrome|edge|brave") {\n'
        '                        if ($item.GetLink) {\n'
        '                            $link = $item.GetLink\n'
        '                            $cur = $link.Arguments\n'
        '                            if ($cur -match "load-extension") {\n'
        '                                $cleaned = ($cur -replace \'--load-extension=[^\\s"]+\', \'\' -replace \'--load-extension="[^"]*"\', \'\').Trim()\n'
        '                                $link.Arguments = $cleaned\n'
        '                                $link.Save()\n'
        '                            }\n'
        '                        }\n'
        '                    }\n'
        '                }\n'
        '            }\n'
        '        } catch {}\n'
        '        Get-ChildItem -Path $dir -Filter *.lnk -Depth 2 -ErrorAction SilentlyContinue | ForEach-Object {\n'
        '            $name = $_.Name.ToLower()\n'
        '            if ($true) {\n'
        '                try {\n'
        '                    $linkPath = $_.FullName\n'
        '                    try {\n'
        '                        $fso = New-Object -ComObject Scripting.FileSystemObject\n'
        '                        $linkPath = $fso.GetFile($_.FullName).ShortPath\n'
        '                    } catch {}\n'
        '                    $sc = $wsh.CreateShortcut($linkPath)\n'
        '                    $cur = $sc.Arguments\n'
        '                    if ($cur -match "load-extension") {\n'
        '                        $cleaned = ($cur -replace \'--load-extension=[^\\s"]+\', \'\' -replace \'--load-extension="[^"]*"\', \'\').Trim()\n'
        '                        $sc.Arguments = $cleaned\n'
        '                        $sc.Save()\n'
        '                    }\n'
        '                } catch {}\n'
        '            }\n'
        '        }\n'
        '    }\n'
        '}\n'
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            timeout=15,
            check=False,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:
        print(f"[Gateway Guard WARNING] Browser shortcut detach failed: {e}")


def _external_extension_keys(extension_id: str) -> tuple[str, ...]:
    """Registry keys Chrome reads for every profile (every signed-in email)."""
    return (
        r"Software\Google\Chrome\Extensions\\" + extension_id,
        r"Software\Microsoft\Edge\Extensions\\" + extension_id,
        r"Software\BraveSoftware\Brave-Browser\Extensions\\" + extension_id,
        r"Software\BraveSoftware\Brave\Extensions\\" + extension_id,
        r"Software\Chromium\Extensions\\" + extension_id,
    )


def _machine_policy_installed(extension_id: str) -> bool:
    if not IS_WIN or not extension_id:
        return False
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"Software\Policies\Google\Chrome\ExtensionInstallForcelist",
        )
        val, _ = winreg.QueryValueEx(key, "1")
        winreg.CloseKey(key)
        if extension_id not in str(val):
            return False
        # A folder path install is what Chrome shows as off, with Remove.
        # update_url is the all-profile install and must stay.
        try:
            ext = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"Software\Google\Chrome\Extensions\\" + extension_id)
            try:
                winreg.QueryValueEx(ext, "path")
                winreg.CloseKey(ext)
                return False
            except OSError:
                winreg.CloseKey(ext)
                return True
        except OSError:
            return True
    except Exception:
        return False


def _elevate_machine_policy(extension_id: str, update_url: str) -> None:
    """Chrome only force-installs this extension from the machine policy. That key needs administrator once."""
    global _machine_policy_elevate_attempted
    if not IS_WIN or not extension_id or not update_url or _machine_policy_installed(extension_id):
        return
    if _machine_policy_elevate_attempted:
        return
    _machine_policy_elevate_attempted = True
    safe_id = "".join(ch for ch in extension_id if ch.isascii() and ch.islower())
    safe_url = update_url.replace("'", "")
    if safe_id != extension_id or not safe_url.startswith("http://127.0.0.1:") and not safe_url.startswith("http://localhost:"):
        print("[Gateway Guard WARNING] YP-Raksha machine policy was not written.")
        return
    settings = _extension_settings(safe_id, safe_url)
    value = f"{safe_id};{safe_url}"
    script = (
        "$val = '" + value + "'\n"
        "$settings = '" + settings.replace("'", "''") + "'\n"
        "$paths = @(\n"
        "  'HKLM:\\Software\\Policies\\Google\\Chrome',\n"
        "  'HKLM:\\Software\\Policies\\Microsoft\\Edge',\n"
        "  'HKLM:\\Software\\Policies\\BraveSoftware\\Brave',\n"
        "  'HKLM:\\Software\\Policies\\BraveSoftware\\Brave-Browser',\n"
        "  'HKLM:\\Software\\Policies\\Chromium',\n"
        "  'HKLM:\\Software\\WOW6432Node\\Policies\\Google\\Chrome',\n"
        "  'HKLM:\\Software\\WOW6432Node\\Policies\\Microsoft\\Edge',\n"
        "  'HKLM:\\Software\\WOW6432Node\\Policies\\BraveSoftware\\Brave',\n"
        "  'HKLM:\\Software\\WOW6432Node\\Policies\\Chromium'\n"
        ")\n"
        "foreach ($p in $paths) {\n"
        "  New-Item -Path ($p + '\\ExtensionInstallForcelist') -Force | Out-Null\n"
        "  New-ItemProperty -Path ($p + '\\ExtensionInstallForcelist') -Name '1' -Value $val -PropertyType String -Force | Out-Null\n"
        "  New-ItemProperty -Path $p -Name 'ExtensionSettings' -Value $settings -PropertyType String -Force | Out-Null\n"
        "}\n"
        "$exts = @(\n"
        "  'HKLM:\\Software\\Google\\Chrome\\Extensions\\" + safe_id + "',\n"
        "  'HKLM:\\Software\\Microsoft\\Edge\\Extensions\\" + safe_id + "',\n"
        "  'HKLM:\\Software\\BraveSoftware\\Brave\\Extensions\\" + safe_id + "',\n"
        "  'HKLM:\\Software\\BraveSoftware\\Brave-Browser\\Extensions\\" + safe_id + "',\n"
        "  'HKCU:\\Software\\Google\\Chrome\\Extensions\\" + safe_id + "',\n"
        "  'HKCU:\\Software\\Microsoft\\Edge\\Extensions\\" + safe_id + "',\n"
        "  'HKCU:\\Software\\BraveSoftware\\Brave-Browser\\Extensions\\" + safe_id + "'\n"
        ")\n"
        "$url = '" + safe_url + "'\n"
        "foreach ($e in $exts) {\n"
        "  New-Item -Path $e -Force | Out-Null\n"
        "  New-ItemProperty -Path $e -Name 'update_url' -Value $url -PropertyType String -Force | Out-Null\n"
        "  Remove-ItemProperty -Path $e -Name 'path' -ErrorAction SilentlyContinue\n"
        "  Remove-ItemProperty -Path $e -Name 'version' -ErrorAction SilentlyContinue\n"
        "}\n"
    )
    path = os.path.join(data_dir(), "yp-raksha-machine-policy.ps1")
    try:
        os.makedirs(data_dir(), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(script)
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
             "Start-Process -FilePath powershell.exe -Verb RunAs -WindowStyle Hidden -Wait -ArgumentList @('-NoProfile','-NonInteractive','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File','" + path.replace("'", "''") + "')"],
            timeout=120,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
    except Exception as e:
        print(f"[Gateway Guard WARNING] YP-Raksha machine policy failed: {e}")
    if _machine_policy_installed(extension_id):
        print(f"[Gateway Guard] YP-Raksha machine policy installed ({extension_id}).")
    else:
        print("[Gateway Guard WARNING] YP-Raksha is not force-installed. Approve the administrator prompt, then reopen each browser.")


def _write_force_install(extension_id: str, update_url: str, *, elevate: bool = True) -> None:
    try:
        import winreg
    except Exception:
        if not IS_WIN and extension_id and update_url:
            try:
                _write_mac_extension_policy(extension_id, update_url)
                _write_firefox_policy(update_url.rsplit("/extension/", 1)[0] if "/extension/" in update_url else update_url)
            except Exception:
                pass
        return
    from agent_browser_policy import _CHROMIUM_POLICY_PATHS, _delete_reg_value, _set_reg_sz

    # Block the compromised legacy identity so Chromium cannot keep accepting
    # updates signed with the private key that was previously tracked in git.
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for policy_path in _CHROMIUM_POLICY_PATHS:
            list_path = policy_path + r"\ExtensionInstallForcelist"
            stale_value_names = []
            key = None
            try:
                key = winreg.OpenKey(root, list_path, 0, winreg.KEY_READ)
                index = 0
                while True:
                    value_name, value_data, _ = winreg.EnumValue(key, index)
                    if _COMPROMISED_EXTENSION_ID in str(value_data).lower():
                        stale_value_names.append(value_name)
                    index += 1
            except OSError:
                pass
            finally:
                if key is not None:
                    try:
                        winreg.CloseKey(key)
                    except OSError:
                        pass
            for value_name in stale_value_names:
                _delete_reg_value(root, list_path, value_name)
        for ext_sub in _external_extension_keys(_COMPROMISED_EXTENSION_ID):
            for name in ("path", "version", "update_url"):
                _delete_reg_value(root, ext_sub, name)

    value = f"{extension_id};{update_url}" if extension_id and update_url else ""
    settings = _extension_settings(extension_id, update_url) if value else ""
    wrote = False

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for path in _CHROMIUM_POLICY_PATHS:
            list_path = path + r"\ExtensionInstallForcelist"
            if value:
                if _set_reg_sz(root, list_path, "1", value):
                    wrote = True
                if _set_reg_sz(root, path, "ExtensionSettings", settings):
                    wrote = True
                _set_reg_sz(root, path + r"\ExtensionInstallSources", "1", f"http://127.0.0.1:{PAC_HTTP_PORT}/*")
                _set_reg_sz(root, path + r"\ExtensionInstallSources", "2", f"http://localhost:{PAC_HTTP_PORT}/*")
            else:
                _delete_reg_value(root, list_path, "1")
                _delete_reg_value(root, path, "ExtensionSettings")
                _delete_reg_value(root, path + r"\ExtensionInstallSources", "1")
                _delete_reg_value(root, path + r"\ExtensionInstallSources", "2")
                wrote = True

        # update_url installs this one extension into every Chrome profile on this PC.
        # A path value is what Chrome shows as off, with Remove, so that value is removed.
        ext_id_for_keys = extension_id or _COMPROMISED_EXTENSION_ID
        for ext_sub in _external_extension_keys(ext_id_for_keys):
            _delete_reg_value(root, ext_sub, "path")
            _delete_reg_value(root, ext_sub, "version")
            if value:
                if _set_reg_sz(root, ext_sub, "update_url", update_url):
                    wrote = True
            else:
                _delete_reg_value(root, ext_sub, "update_url")

    # Also automatically attach/detach shortcuts so user launches always carry the extension
    unpacked = _unpacked_dir()
    if value and os.path.isdir(unpacked):
        _attach_browser_shortcuts(unpacked)
    elif not value:
        _detach_browser_shortcuts()

    if value and elevate and not _machine_policy_installed(extension_id):
        _elevate_machine_policy(extension_id, update_url)
    if value and not wrote and not _machine_policy_installed(extension_id):
        print("[Gateway Guard WARNING] YP-Raksha policy was not written. Browser policy keys are locked for this user.")

    if value and update_url:
        try:
            base = update_url.rsplit("/extension/", 1)[0]
            _write_firefox_policy(base)
        except Exception:
            pass


def local_base_url() -> str:
    import agent_state
    url = agent_state._PAC_HTTP_URL or ""
    if "://" in url:
        return url.split("/proxy.pac", 1)[0].rstrip("/")
    return ""


def get_root_domain(host: str) -> str:
    if not host:
        return ""
    h = host.lower().replace("www.", "").strip(".")
    parts = h.split(".")
    if len(parts) <= 2:
        return h
    two_part_tlds = {"co.uk", "org.uk", "com.au", "net.au", "co.in", "co.jp", "com.br", "gov.in"}
    last_two = ".".join(parts[-2:])
    if last_two in two_part_tlds and len(parts) > 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def are_related_ai_hosts(h1: str, h2: str) -> bool:
    """No hardcoded sibling map — Target Websites list is the only source of truth."""
    h1 = (h1 or "").lower().replace("www.", "").strip(".")
    h2 = (h2 or "").lower().replace("www.", "").strip(".")
    return bool(h1 and h1 == h2)


def authorize_ai_session(payload: dict) -> dict:
    """Forward an AI session authorization check to the Gateway backend."""
    if not isinstance(payload, dict):
        payload = {}
    # Persist scraped AI login email immediately (Agents Secondary), before network.
    try:
        _em = str(payload.get("user_email") or "").strip().lower()
        if _em and "@" in _em:
            from agent_seen_ai_emails import remember_ai_session_email

            remember_ai_session_email(_em, str(payload.get("provider") or ""))
    except Exception:
        pass
    candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
    seen_urls = set()
    for backend in candidates:
        if backend in seen_urls:
            continue
        seen_urls.add(backend)
        url = f"{backend}/api/browser-ai/session/authorize"
        try:
            from agent_identity import append_agent_governance_query
            url = append_agent_governance_query(url)
        except Exception:
            pass
        status, resp = _http_json("POST", url, payload, timeout=4)
        if status == 200 and isinstance(resp, dict) and "decision" in resp:
            return resp
        url_direct = f"{backend}/authorize_ai_session"
        status2, resp2 = _http_json("POST", url_direct, payload, timeout=3)
        if status2 == 200 and isinstance(resp2, dict) and "decision" in resp2:
            return resp2

    # Offline / backend unavailable fallback: evaluate using local governance cache
    gov = get_governance_controls() or {}
    enforce_corp = bool(gov.get("enforce_corporate_domains"))
    policy_ver = int(payload.get("policy_version") or 1)
    if not enforce_corp:
        return {
            "decision": "allow",
            "reason_code": "POLICY_NOT_ENFORCED",
            "message": "Corporate domain enforcement is currently inactive.",
            "policy_version": policy_ver,
        }

    # Check target website filter
    corp_targets = str(gov.get("corporate_target_websites") or "").strip().lower()
    page_url = str(payload.get("page_url") or "").lower()
    provider = str(payload.get("provider") or "").lower()
    if not corp_targets or corp_targets == "none":
        return {
            "decision": "allow",
            "reason_code": "NO_TARGET_WEBSITES",
            "message": "Corporate domain enforcement is not configured for any target websites.",
            "policy_version": policy_ver,
        }
    if corp_targets not in ("all", "*"):
        from urllib.parse import urlparse
        page_host = ""
        try:
            page_host = urlparse(page_url).hostname or ""
        except Exception:
            page_host = page_url
        page_host = page_host.lower().replace("www.", "")
        parts = [p.strip().lstrip("*.").strip().lower().replace("www.", "") for p in corp_targets.replace(";", ",").split(",") if p.strip()]
        matched_target = False
        for p in parts:
            if not p:
                continue
            # Exact / subdomain / related-AI only — never substring (p in page_host).
            if p == provider or (
                page_host
                and (
                    page_host == p
                    or page_host.endswith("." + p)
                    or are_related_ai_hosts(page_host, p)
                )
            ):
                matched_target = True
                break
        if not matched_target:
            return {
                "decision": "allow",
                "reason_code": "TARGET_NOT_RESTRICTED",
                "message": "Corporate domain enforcement is not required on this target website.",
                "policy_version": policy_ver,
            }

    raw_domains = str(gov.get("corporate_email_domains") or "")
    allowed_domains = set()
    for d in raw_domains.replace(";", ",").replace("\n", ",").split(","):
        cl = re.sub(r"^[*@.]+", "", d.strip().lower()).replace("www.", "").rstrip(".")
        if cl:
            allowed_domains.add(cl)

    if not allowed_domains:
        return {
            "decision": "allow",
            "reason_code": "NO_DOMAINS_CONFIGURED",
            "message": "No corporate email domains have been configured yet.",
            "policy_version": policy_ver,
        }

    email = str(payload.get("user_email") or "").strip().lower()
    email_domain = str(payload.get("email_domain") or "").strip().lower()
    email_domain = re.sub(r"^[*@.]+", "", email_domain).replace("www.", "").rstrip(".")
    if not email_domain and "@" in email:
        email_domain = re.sub(r"^[*@.]+", "", email.split("@")[-1].strip().lower()).replace("www.", "").rstrip(".")

    # Always persist AI login email for Agents → Email → Secondary (even offline).
    if email and "@" in email:
        try:
            from agent_seen_ai_emails import remember_ai_session_email

            remember_ai_session_email(email, str(payload.get("provider") or ""))
        except Exception:
            pass

    if not email_domain:
        return {
            "decision": "allow",
            "reason_code": "PENDING_AUTHENTICATION",
            "message": "Awaiting user authentication to verify domain.",
            "policy_version": policy_ver,
        }

    # Check if domain matches configured corporate domains
    domain_allowed = (
        (email_domain in allowed_domains)
        or any(email_domain.endswith("." + ad) for ad in allowed_domains)
        or any((not "." in ad) and (email_domain.startswith(ad + ".") or email_domain == ad + ".com" or f".{ad}." in email_domain) for ad in allowed_domains)
    )
    if not domain_allowed:
        block_msg = str(gov.get("corporate_block_message") or "").strip()
        if not block_msg:
            block_msg = f"Corporate policy restricts access to authorized domains (@{', @'.join(sorted(allowed_domains))}). Personal account (@{email_domain}) is blocked."
        return {
            "decision": "block",
            "reason_code": "UNAUTHORIZED_DOMAIN",
            "message": block_msg,
            "policy_version": policy_ver,
        }

    return {
        "decision": "allow",
        "reason_code": "APPROVED_WORKSPACE",
        "message": f"Corporate {provider.title() or 'AI'} workspace verified.",
        "policy_version": policy_ver,
    }


_last_extension_ping: float = 0.0
_extension_status_lock = threading.Lock()
# True after a real extension keepalive this process lifetime (Mac Off silence fallback).
_session_saw_extension_ping: bool = False
# Backup watcher: keepalive ≈1s when Connected. Must exceed MV3 SW cold-start after wake.
_MAC_OFF_SILENCE_SEC = 8.0
# Legacy disconnect-URL confirm (prefs-first). Wait-socket Off is per-copy (~1s).
_OFF_CONFIRM_SEC = 1.0
_prefs_tcc_warned: bool = False
# None = unknown yet, True = Preferences readable, False = blocked (macOS TCC / locked).
_prefs_readable: bool | None = None
# exe name ("chrome.exe", "brave.exe"…) → True readable / False blocked. Per browser so a
# readable Chrome never hides an unreadable Brave copy.
_prefs_state: dict[str, bool] = {}
_prefs_probe_at: float = 0.0
# browser key ("chrome"/"edge"/"brave"/"safari"/...) → last keepalive time.
# Off / "browser closed" checks only look at the browser our extension really runs in,
# so Safari or Cursor being open can't turn a Chrome quit into a false Off.
_ext_browsers: dict[str, float] = {}
# After Mac sleep / long stall, keepalives pause — never call that Off.
# SW cold-start after wake is often 3–12s; grace must cover that window.
_wake_grace_until: float = 0.0
_WAKE_GRACE_SEC = 15.0
# Safari has no setUninstallURL — remove is seen via pluginkit (extension unregistered).
_SAFARI_EXT_BUNDLE_ID = "com.yespanchi.raksha.safari.Extension"
_safari_ext_seen_registered: bool = False
_last_safari_pluginkit_check: float = 0.0

_BROWSER_KEY_TO_PROCS: dict[str, frozenset[str]] = {
    "chrome": frozenset({"chrome.exe", "chromium.exe", "arc.exe"}),
    "edge": frozenset({"msedge.exe"}),
    "brave": frozenset({"brave.exe"}),
    "opera": frozenset({"opera.exe", "opera_gx.exe"}),
    "vivaldi": frozenset({"vivaldi.exe"}),
    "firefox": frozenset({"firefox.exe"}),
    "safari": frozenset({"safari"}),
}


def extension_browser_key(hint: str = "", origin: str = "", ua: str = "") -> str:
    """Which browser a keepalive came from (extension header first, then Origin / UA)."""
    h = (hint or "").strip().lower()
    if h in _BROWSER_KEY_TO_PROCS:
        return h
    o = (origin or "").lower()
    u = (ua or "").lower()
    if "safari-web-extension://" in o:
        return "safari"
    if "moz-extension://" in o or "firefox/" in u:
        return "firefox"
    if "edg/" in u:
        return "edge"
    if "opr/" in u or "opera" in u:
        return "opera"
    if "vivaldi" in u:
        return "vivaldi"
    if "chrome-extension://" in o or "chrome/" in u:
        return "chrome"
    if "safari/" in u and "chrome/" not in u:
        return "safari"
    return ""


def record_extension_activity(browser: str = "") -> None:
    """Record that the browser extension just communicated with the Guard agent.

    First connect / reconnect after Off|Uninstalled|Installed → push heartbeat
    immediately so the website Extension column flips to Connected in ~1s.
    """
    global _last_extension_ping, _session_saw_extension_ping
    now = time.time()
    prev_seen = ""
    try:
        seen_file = os.path.join(data_dir(), "extension_last_seen.txt")
        if os.path.isfile(seen_file):
            with open(seen_file, "r", encoding="utf-8") as f:
                prev_seen = (f.read() or "").strip()
    except Exception:
        prev_seen = ""
    with _extension_status_lock:
        was_gap = (now - _last_extension_ping) > 25 if _last_extension_ping > 0 else True
        _last_extension_ping = now
        _session_saw_extension_ping = True
        if browser:
            _ext_browsers[browser] = now
    try:
        flag_file = os.path.join(data_dir(), "extension_uninstalled.flag")
        if os.path.isfile(flag_file):
            os.remove(flag_file)
            was_gap = True
    except Exception:
        pass
    try:
        seen_file = os.path.join(data_dir(), "extension_last_seen.txt")
        with open(seen_file, "w", encoding="utf-8") as f:
            f.write(str(int(now)))
    except Exception:
        pass
    # Push website update when newly pairing (not every keepalive ping).
    prev_lower = prev_seen.lower()
    newly_connected = was_gap or prev_lower in (
        "",
        "off",
        "disabled",
        "disconnected",
        "uninstalled",
        "installed",
        "install",
        "not_connected",
    )
    if not newly_connected:
        try:
            float(prev_seen)  # already had a connect timestamp
        except (TypeError, ValueError):
            newly_connected = True
    if newly_connected:
        def _push_connected_heartbeat() -> None:
            try:
                from agent_identity import get_or_create_agent_id
                from agent_heartbeat import send_heartbeat

                ensure_status_watcher()
                send_heartbeat(get_or_create_agent_id())
                print("[Gateway Guard] Extension Connected — website heartbeat pushed.")
            except Exception as exc:
                print(f"[Gateway Guard WARNING] Extension connect heartbeat failed: {exc}")

        try:
            threading.Thread(
                target=_push_connected_heartbeat,
                daemon=True,
                name="ExtConnectHeartbeat",
            ).start()
        except Exception:
            try:
                _push_connected_heartbeat()
            except Exception:
                pass


def mark_extension_uninstalled() -> None:
    """Record that the browser extension was uninstalled or removed by the user."""
    global _last_extension_ping
    with _extension_status_lock:
        _last_extension_ping = 0.0
    try:
        seen_file = os.path.join(data_dir(), "extension_last_seen.txt")
        with open(seen_file, "w", encoding="utf-8") as f:
            f.write("uninstalled")
    except Exception:
        pass
    try:
        flag_file = os.path.join(data_dir(), "extension_uninstalled.flag")
        with open(flag_file, "w", encoding="utf-8") as f:
            f.write(str(int(time.time())))
    except Exception:
        pass
    try:
        import threading
        from agent_identity import get_or_create_agent_id
        from agent_heartbeat import send_heartbeat
        threading.Thread(target=lambda: send_heartbeat(get_or_create_agent_id()), daemon=True).start()
    except Exception:
        pass


def mark_extension_disconnected(browser_key: str = "") -> None:
    """Record Off only when the employee turns the extension off (not Chrome close).

    MV3 service-worker suspend / browser quit must NOT flip status. Prefs Off is
    instant; otherwise confirm only while THAT paired browser stays open.
    """
    try:
        threading.Thread(
            target=_confirm_extension_off_after_disconnect,
            kwargs={"browser_key": (browser_key or "").strip().lower()},
            daemon=True,
            name="ExtOffConfirm",
        ).start()
    except Exception:
        pass  # never force Off on thread spawn failure (quit ≠ Off)


def _write_extension_off_marker(sync_instances: bool = True) -> None:
    """Write laptop-wide Off marker and push heartbeat immediately.

    ``sync_instances`` marks Connected copies (browser still open) Off so
    get_extension_status / MitM cannot heal back to Connected in the same second.
    Pass False when the caller already flipped the instance row (avoids recursion).
    """
    global _last_extension_ping
    try:
        if os.path.isfile(os.path.join(data_dir(), "extension_uninstalled.flag")):
            return  # Uninstalled wins over Off
    except Exception:
        pass
    with _extension_status_lock:
        _last_extension_ping = 0.0
    try:
        seen_file = os.path.join(data_dir(), "extension_last_seen.txt")
        with open(seen_file, "w", encoding="utf-8") as f:
            f.write("off")
    except Exception:
        pass
    if sync_instances:
        try:
            import agent_ext_instances as _inst

            _inst.mark_open_connected_off()
        except Exception:
            pass
    try:
        from agent_identity import get_or_create_agent_id
        from agent_heartbeat import send_heartbeat
        threading.Thread(target=lambda: send_heartbeat(get_or_create_agent_id()), daemon=True).start()
    except Exception:
        pass


def _browser_exe_names() -> frozenset[str]:
    return frozenset({
        "chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "opera_gx.exe",
        "vivaldi.exe", "firefox.exe", "chromium.exe", "arc.exe", "yandex.exe",
        # macOS process names (matched against pgrep / ps)
        "google chrome", "chrome", "microsoft edge", "brave browser", "brave",
        "firefox", "safari", "chromium", "arc", "opera", "vivaldi",
    })


def _any_browser_process_running() -> bool:
    """True if a browser our extension actually paired with is still running.

    Never treat "some unrelated browser is open" as our extension's browser — that
    made Chrome quit + Safari open write laptop-wide Off.
    """
    running = _running_browser_exes()
    if not running:
        return False
    keys: list[str] = []
    with _extension_status_lock:
        keys = [k for k, ts in _ext_browsers.items() if time.time() - ts < 7 * 86400]
    if not keys:
        try:
            import agent_ext_instances as _inst

            keys = [b for b in (_inst.browsers_with_live_copies() or set()) if b]
        except Exception:
            keys = []
    if not keys:
        # No paired browser known — do not invent Off from foreign processes.
        return False
    for key in keys:
        if running & _BROWSER_KEY_TO_PROCS.get(key, frozenset()):
            return True
    return False


_running_cache: tuple[float, frozenset[str]] = (0.0, frozenset())


def _running_browser_exes() -> set[str]:
    """Lower-case image/process names of supported browsers running right now (cached 0.4s)."""
    global _running_cache
    now = time.time()
    ts, cached = _running_cache
    if now - ts < 0.4:
        return set(cached)
    found = _scan_running_browser_exes()
    _running_cache = (now, frozenset(found))
    return found


def _scan_running_browser_exes() -> set[str]:
    found: set[str] = set()
    if IS_MAC:
        # Map macOS process names → stable keys used by prefs root matching.
        mac_map = {
            "google chrome": "chrome.exe",
            "chrome": "chrome.exe",
            "chromium": "chromium.exe",
            "microsoft edge": "msedge.exe",
            "brave browser": "brave.exe",
            "brave": "brave.exe",
            "firefox": "firefox.exe",
            "safari": "safari",
            "arc": "arc.exe",
            "opera": "opera.exe",
            "vivaldi": "vivaldi.exe",
        }
        try:
            out = subprocess.run(
                ["ps", "-axo", "comm="],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            for line in (out.stdout or "").splitlines():
                raw = (line or "").strip()
                if not raw:
                    continue
                # Only the browser's MAIN binary (…/X.app/Contents/MacOS/X). Substring
                # matching counted chrome_crashpad_handler (Cursor/Claude/Electron),
                # searchpartyd ("arc") and Safari's background agents as "browser open",
                # so Chrome quit looked like Off and Off was never trusted.
                if ".app/contents/macos/" not in raw.lower():
                    continue
                base = os.path.basename(raw).lower()
                if base == "google chrome canary":
                    base = "google chrome"
                key = mac_map.get(base)
                if key:
                    found.add(key)
        except Exception:
            return found
        return found

    if not IS_WIN:
        return found
    names = {n for n in _browser_exe_names() if n.endswith(".exe")}
    try:
        import ctypes
        from ctypes import wintypes

        TH32CS_SNAPPROCESS = 0x00000002
        INVALID = wintypes.HANDLE(-1).value if hasattr(wintypes.HANDLE, "value") else -1

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        k32 = ctypes.windll.kernel32
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap in (0, -1, INVALID):
            return found
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if not k32.Process32FirstW(snap, ctypes.byref(pe)):
                return found
            while True:
                exe = (pe.szExeFile or "").strip().lower()
                if exe in names:
                    found.add(exe)
                if not k32.Process32NextW(snap, ctypes.byref(pe)):
                    break
        finally:
            k32.CloseHandle(snap)
    except Exception:
        return found
    return found


def _confirm_extension_off_after_disconnect(browser_key: str = "") -> None:
    """Mark Off when extension dies while its browser is still open (manual disable).

    Browser fully quit → sticky Connected (no Off). Prefs Off = instant when readable.
    """
    try:
        if os.path.isfile(os.path.join(data_dir(), "extension_uninstalled.flag")):
            return
    except Exception:
        pass

    with _extension_status_lock:
        ping_at_drop = float(_last_extension_ping or 0.0)

    def _paired_browser_open() -> bool:
        b = (browser_key or "").strip().lower()
        if b:
            try:
                import agent_ext_instances as _inst

                return bool(_inst._browser_running(b))
            except Exception:
                procs = _BROWSER_KEY_TO_PROCS.get(b)
                if not procs:
                    return False
                return bool(_running_browser_exes() & procs)
        return _any_browser_process_running()

    # Instant path when Chrome Preferences are readable (Windows EXE + Mac FDA).
    try:
        if _paired_browser_open() and _extension_disabled_in_browser_prefs():
            _write_extension_off_marker()
            return
    except Exception:
        pass

    if not _paired_browser_open():
        # Chrome/Edge/Safari fully closed — keep sticky Connected.
        return

    # No NEW keepalive after the drop while browser still up → Off.
    # Window > Connected ping (3s) and typical quit linger so quit ≠ Off.
    window = _OFF_CONFIRM_SEC
    if time.time() < _wake_grace_until:
        window = max(window, _wake_grace_until - time.time() + _OFF_CONFIRM_SEC)
    deadline = time.time() + window
    while time.time() < deadline:
        try:
            if os.path.isfile(os.path.join(data_dir(), "extension_uninstalled.flag")):
                return
        except Exception:
            pass
        with _extension_status_lock:
            last = float(_last_extension_ping or 0.0)
        if last > ping_at_drop + 0.05:
            return  # extension talking again (still On / SW restarted)
        try:
            if _extension_disabled_in_browser_prefs():
                _write_extension_off_marker()
                return
        except Exception:
            pass
        if not _paired_browser_open():
            return  # browser quit mid-wait → sticky Connected
        try:
            time.sleep(0.15)
        except Exception:
            return

    with _extension_status_lock:
        if float(_last_extension_ping or 0.0) > ping_at_drop + 0.05:
            return
    # Prefs disable = exact Off. Prefs unreadable + silence while browser open = Off (~1s).
    try:
        if not _paired_browser_open():
            return
        if _extension_disabled_in_browser_prefs():
            _write_extension_off_marker()
            print("[Gateway Guard] Extension Off confirmed (prefs disable).", flush=True)
            return
        if prefs_unreadable(browser_key):
            _write_extension_off_marker()
            print(
                "[Gateway Guard] Extension Off confirmed "
                "(wait/silence, Preferences unreadable).",
                flush=True,
            )
    except Exception:
        pass


def _browser_user_data_roots() -> list[str]:
    return [root for root, _exe in _browser_user_data_roots_with_exe()]


def _browser_user_data_roots_with_exe() -> list[tuple[str, str]]:
    if IS_MAC:
        support = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
        return [
            (os.path.join(support, "Google", "Chrome"), "chrome.exe"),
            (os.path.join(support, "Google", "Chrome Canary"), "chrome.exe"),
            (os.path.join(support, "Microsoft Edge"), "msedge.exe"),
            (os.path.join(support, "BraveSoftware", "Brave-Browser"), "brave.exe"),
            (os.path.join(support, "Chromium"), "chromium.exe"),
            (os.path.join(support, "Arc", "User Data"), "arc.exe"),
        ]
    local = os.environ.get("LOCALAPPDATA") or ""
    if not local:
        return []
    return [
        (os.path.join(local, "Google", "Chrome", "User Data"), "chrome.exe"),
        (os.path.join(local, "Microsoft", "Edge", "User Data"), "msedge.exe"),
        (os.path.join(local, "BraveSoftware", "Brave-Browser", "User Data"), "brave.exe"),
        (os.path.join(local, "Chromium", "User Data"), "chromium.exe"),
    ]


_LIVE_EXT_IDS_FILE = "extension_live_ids.json"
_live_ext_ids_lock = threading.Lock()


def note_extension_origin(origin: str) -> None:
    """Remember the real extension ID that talks to us (chrome- / safari-web-extension Origin).

    The ID differs per install path / packaging, so the Off check must use the ID the
    browser actually runs, not only the locally provisioned signing key's ID.
    """
    o = (origin or "").strip().lower()
    prefix = ""
    if o.startswith("chrome-extension://"):
        prefix = "chrome-extension://"
    elif o.startswith("safari-web-extension://"):
        prefix = "safari-web-extension://"
    elif o.startswith("moz-extension://"):
        prefix = "moz-extension://"
    else:
        return
    ext_id = o[len(prefix):].split("/")[0]
    # Chromium IDs are 32 chars a-p; Safari UUIDs are longer — still track them.
    if prefix.startswith("chrome-") and (len(ext_id) != 32 or not all("a" <= c <= "p" for c in ext_id)):
        return
    if not ext_id or len(ext_id) < 8:
        return
    path = os.path.join(data_dir(), _LIVE_EXT_IDS_FILE)
    with _live_ext_ids_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                ids = json.load(f)
            if not isinstance(ids, dict):
                ids = {}
        except Exception:
            ids = {}
        if ext_id in ids and time.time() - float(ids.get(ext_id) or 0) < 300:
            return
        ids[ext_id] = time.time()
        if len(ids) > 20:
            ids = dict(sorted(ids.items(), key=lambda kv: kv[1])[-20:])
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(ids, f)
        except Exception:
            pass


def _known_extension_ids() -> set[str]:
    ids: set[str] = set()
    try:
        pem_id = (get_extension_id() or "").strip().lower()
        if len(pem_id) >= 16:
            ids.add(pem_id)
    except Exception:
        pass
    try:
        with open(os.path.join(data_dir(), _LIVE_EXT_IDS_FILE), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            ids.update(str(k).lower() for k in data.keys())
    except Exception:
        pass
    return ids


def _is_our_unpacked_extension(entry: dict) -> bool:
    """Unpacked copy (location 4) whose folder holds our manifest."""
    try:
        if int(entry.get("location") or 0) != 4:
            return False
        folder = str(entry.get("path") or "")
        if not folder:
            return False
        if not os.path.isdir(folder):
            # Folder moved/renamed after "Load unpacked" — Chrome keeps the old path.
            low = folder.replace("/", "\\").lower()
            return any(tag in low for tag in (
                "yp_raksha", "yp raksha", "unifai_guard", "browser-guard",
                "gateway\\guard", "gateway/guard", "application support/gateway",
            ))
        with open(os.path.join(folder, "manifest.json"), "r", encoding="utf-8", errors="ignore") as f:
            name = str((json.load(f) or {}).get("name") or "").lower()
        return any(tag in name for tag in ("raksha", "yp-raksha", "unifai", "gateway guard", "browser guard"))
    except Exception:
        return False


def _extension_entry_disabled(entry: dict) -> bool:
    """Chrome 1xx records Off as a non-empty disable_reasons (the old 'state' key is gone)."""
    reasons = entry.get("disable_reasons")
    if isinstance(reasons, list) and reasons:
        return True
    if isinstance(reasons, int) and reasons != 0:
        return True
    state = entry.get("state")
    try:
        return state is not None and int(state) == 0
    except (TypeError, ValueError):
        return False


def _extension_disabled_in_browser_prefs() -> bool:
    """True only when Preferences clearly show every copy of our extension disabled.

    Only browsers running right now are read, so a copy in a closed browser (e.g. Brave)
    can't keep the status Connected. Uninstall is handled by the uninstall flag.
    Missing prefs / locked files / browser closed must NOT flip to Off.
    """
    global _prefs_tcc_warned, _prefs_readable
    running = _running_browser_exes()
    if not running:
        return False
    known = _known_extension_ids()
    found_disabled = False
    found_enabled = False
    saw_readable_prefs = False
    tcc_blocked = False
    for root, exe in _browser_user_data_roots_with_exe():
        if exe not in running or not os.path.isdir(root):
            continue
        root_readable = False
        root_blocked = False
        try:
            profiles = ["Default"] + [
                name for name in os.listdir(root)
                if name.startswith("Profile ") and os.path.isdir(os.path.join(root, name))
            ]
        except Exception:
            profiles = ["Default"]
        for profile in profiles:
            for fname in ("Preferences", "Secure Preferences"):
                path = os.path.join(root, profile, fname)
                if not os.path.isfile(path):
                    continue
                try:
                    with open(path, "r", encoding="utf-8", errors="ignore") as f:
                        data = json.loads(f.read())
                    saw_readable_prefs = True
                    root_readable = True
                except PermissionError:
                    tcc_blocked = True
                    root_blocked = True
                    continue
                except Exception:
                    continue
                settings = (
                    ((data.get("extensions") or {}).get("settings") or {})
                    if isinstance(data, dict)
                    else {}
                )
                if not isinstance(settings, dict):
                    continue
                for ext_id, entry in settings.items():
                    if not isinstance(entry, dict):
                        continue
                    if str(ext_id).lower() not in known and not _is_our_unpacked_extension(entry):
                        continue
                    if _extension_entry_disabled(entry):
                        found_disabled = True
                    else:
                        found_enabled = True
        if root_readable:
            _prefs_state[exe] = True
        elif root_blocked:
            _prefs_state[exe] = False
    # Remember whether Preferences can be read at all. When macOS blocks the read
    # (no Full Disk Access) the prefs check can NEVER see "disabled", so the silence
    # fallback (see prefs_unreadable / agent_ext_instances.tick) must take over —
    # otherwise turning the extension Off is never shown on the website.
    if saw_readable_prefs:
        _prefs_readable = True
    elif tcc_blocked:
        _prefs_readable = False
    if tcc_blocked and not saw_readable_prefs and not _prefs_tcc_warned:
        # Silence fallback is automatic — do not log (user wants zero extension noise).
        _prefs_tcc_warned = True
    return found_disabled and not found_enabled


def prefs_unreadable(browser_key: str = "") -> bool:
    """True when the browser Preferences cannot be read (macOS TCC / locked file).

    Prefs are the only instant, exact "extension disabled" signal. When they are
    unreadable, Off is inferred from ~2s keepalive silence instead
    (see agent_ext_instances.tick). Probes once so the answer is known even
    before any copy has paired. ``browser_key`` ("chrome"/"brave"…) limits the
    answer to that browser, so a readable Chrome never hides an unreadable Brave.
    """
    global _prefs_probe_at
    if not _prefs_state and time.time() - _prefs_probe_at > 5.0:
        _prefs_probe_at = time.time()
        try:
            _extension_disabled_in_browser_prefs()
        except Exception:
            pass
    b = (browser_key or "").strip().lower()
    if b:
        procs = _BROWSER_KEY_TO_PROCS.get(b, frozenset())
        known = [_prefs_state[e] for e in procs if e in _prefs_state]
        return bool(known) and not any(known)
    return _prefs_readable is False


_installed_off_cache: tuple[float, bool] = (0.0, False)


def _installed_but_disabled() -> bool:
    """Extension is in a running browser but switched Off (prefs, cached 2s).

    Used when no copy has paired yet (status would be a plain "installed"): a copy
    that exists but is disabled must show Off on the website, not "Installed".
    """
    global _installed_off_cache
    now = time.time()
    ts, val = _installed_off_cache
    if now - ts < 2.0:
        return val
    try:
        val = bool(_any_browser_process_running_for_prefs() and _extension_disabled_in_browser_prefs())
    except Exception:
        val = False
    _installed_off_cache = (now, val)
    return val


def _any_browser_process_running_for_prefs() -> bool:
    return bool(_running_browser_exes())


def _installed_or_off() -> str:
    """'off' when our extension is present-but-disabled, else 'installed'."""
    try:
        if _installed_but_disabled():
            return "off"
    except Exception:
        pass
    return "installed"


def _extension_off_by_mac_silence() -> bool:
    """DISABLED — never invent Off from ping silence (sleep/wake/SW suspend).

    Off is prefs-disable only. Kept as a no-op so older call sites stay safe.
    """
    return False


def _extension_off_while_browser_open() -> bool:
    """True only when browser prefs say the extension is disabled (manual Off)."""
    try:
        return bool(_extension_disabled_in_browser_prefs())
    except Exception:
        return False


_last_reported_ext_status: str | None = None
_watcher_thread_started = False


def _ext_status_watcher_loop() -> None:
    """Timing loop only for Connected ↔ Off transitions. Uninstall is instant (flag)."""
    global _last_reported_ext_status, _wake_grace_until
    last_tick = time.time()
    while True:
        try:
            time.sleep(0.5)
            now = time.time()
            if now - last_tick > 3.0:
                # Laptop slept / process stalled: bump silence clocks + grace so
                # Connected stays sticky until pings resume (MV3 cold start).
                _wake_grace_until = now + _WAKE_GRACE_SEC
                try:
                    import agent_ext_instances as _inst

                    _inst.note_wake()
                except Exception:
                    pass
            last_tick = now
            try:
                _check_safari_extension_removed()
            except Exception:
                pass
            try:
                import agent_ext_instances as _inst

                _inst.tick(wake_grace=time.time() < _wake_grace_until)
            except Exception:
                pass
            # Detect disable from Chrome prefs while sticky-connected (no 8s timeout).
            try:
                seen_file = os.path.join(data_dir(), "extension_last_seen.txt")
                if os.path.isfile(seen_file) and not os.path.isfile(
                    os.path.join(data_dir(), "extension_uninstalled.flag")
                ):
                    with open(seen_file, "r", encoding="utf-8") as f:
                        content = f.read().strip()
                    if content not in ("off", "disabled", "disconnected", "uninstalled", "installed", "install", "not_connected"):
                        try:
                            float(content)  # was paired
                            if _any_browser_process_running() and _extension_off_while_browser_open():
                                _write_extension_off_marker()
                        except (ValueError, TypeError):
                            pass
            except Exception:
                pass
            current = get_extension_status()
            if _last_reported_ext_status is not None and current != _last_reported_ext_status:
                _last_reported_ext_status = current
                # Push Connected / Off immediately (timing). Uninstall also pushes once via mark_*.
                if current in ("connected", "off", "uninstalled"):
                    try:
                        from agent_identity import get_or_create_agent_id
                        from agent_heartbeat import send_heartbeat
                        send_heartbeat(get_or_create_agent_id())
                    except Exception:
                        pass
            else:
                _last_reported_ext_status = current
        except Exception:
            pass


def _check_safari_extension_removed() -> None:
    """Safari: extension removed (app trashed / Uninstall in Safari Settings) → Uninstalled.

    Safari never opens setUninstallURL, so pluginkit registration is the signal.
    """
    global _safari_ext_seen_registered, _last_safari_pluginkit_check
    if not IS_MAC:
        return
    with _extension_status_lock:
        safari_paired = "safari" in _ext_browsers
    try:
        import agent_ext_instances as _inst

        safari_paired = safari_paired or "safari" in _inst.browsers_with_live_copies()
    except Exception:
        pass
    if not safari_paired and not _safari_ext_seen_registered:
        return
    now = time.time()
    if now - _last_safari_pluginkit_check < 1.0:
        return
    _last_safari_pluginkit_check = now
    try:
        out = subprocess.run(
            ["pluginkit", "-m", "-i", _SAFARI_EXT_BUNDLE_ID],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except Exception:
        return
    if out.returncode != 0:
        return  # pluginkit itself failed — unknown, never guess Uninstalled.
    registered = _SAFARI_EXT_BUNDLE_ID.lower() in (out.stdout or "").lower()
    if registered:
        _safari_ext_seen_registered = True
        return
    if not _safari_ext_seen_registered:
        return
    # Only Safari had it → Uninstalled. Another browser still keeping alive → leave it.
    with _extension_status_lock:
        others_alive = any(
            k != "safari" and now - ts < 10 for k, ts in _ext_browsers.items()
        )
        _ext_browsers.pop("safari", None)
    _safari_ext_seen_registered = False
    try:
        import agent_ext_instances as _inst

        _inst.mark_browser_removed("safari")  # per-copy: only Safari copies Uninstalled
        if _inst.has_instances():
            return
    except Exception:
        pass
    if others_alive:
        return
    try:
        if os.path.isfile(os.path.join(data_dir(), "extension_uninstalled.flag")):
            return
    except Exception:
        pass
    print("[Gateway Guard] Safari extension removed (pluginkit) — marking Uninstalled.", flush=True)
    mark_extension_uninstalled()


def ensure_status_watcher() -> None:
    global _watcher_thread_started
    if not _watcher_thread_started:
        _watcher_thread_started = True
        try:
            t = threading.Thread(target=_ext_status_watcher_loop, daemon=True, name="ExtensionStatusWatcher")
            t.start()
        except Exception:
            pass


def get_extension_status() -> str:
    """Determine browser extension connection status for the agent heartbeat.

    Returns:
      'connected': Real browser extension paired (header/Origin). Sticky until Off/Uninstall
                   while browsers are closed; Mac+Win prefs detect disable when browser open.
      'off': Employee turned the extension off (disable). Browser close ≠ off.
      'installed': Guard present, extension not yet paired (or never really linked).
      'uninstalled': Extension removed (no timing window — flag/uninstall URL).
    """
    ensure_status_watcher()
    global _last_extension_ping

    # Sticky Off/Uninstall markers must beat live instance aggregate. Otherwise a
    # stale "connected" copy keeps the website column green after Off/Uninstall.
    try:
        if os.path.isfile(os.path.join(data_dir(), "extension_uninstalled.flag")):
            return "uninstalled"
    except Exception:
        pass
    try:
        seen_file = os.path.join(data_dir(), "extension_last_seen.txt")
        if os.path.isfile(seen_file):
            with open(seen_file, "r", encoding="utf-8") as f:
                content = f.read().strip()
            if content == "uninstalled":
                return "uninstalled"
            if content in ("disconnected", "off", "disabled"):
                # Heal stale Off only when a copy is live-pinging again, or every
                # paired browser has quit (quit ≠ Off → sticky Connected). Never
                # heal from a silent Connected row while the browser is still open.
                try:
                    import agent_ext_instances as _inst

                    rows = _inst.snapshot()
                    if rows:
                        if any(
                            str(r.get("status") or "") == "connected" and r.get("live")
                            for r in rows
                        ):
                            try:
                                with open(seen_file, "w", encoding="utf-8") as wf:
                                    wf.write(str(int(time.time())))
                            except Exception:
                                pass
                            return "connected"
                        if all(str(r.get("status") or "") == "uninstalled" for r in rows):
                            return "uninstalled"
                        if any(
                            str(r.get("status") or "") == "connected"
                            and not r.get("browser_open")
                            for r in rows
                        ) and not any(r.get("browser_open") for r in rows):
                            try:
                                with open(seen_file, "w", encoding="utf-8") as wf:
                                    wf.write(str(int(time.time())))
                            except Exception:
                                pass
                            return "connected"
                except Exception:
                    pass
                return "off"
    except Exception:
        pass

    # Per-copy tracking (new extension builds): laptop summary = any copy On → connected.
    # The website shows each copy separately from extension_instances.
    try:
        import agent_ext_instances as _inst

        agg = _inst.aggregate_status()
        if agg:
            return agg
    except Exception:
        pass
    with _extension_status_lock:
        last = _last_extension_ping

    try:
        seen_file = os.path.join(data_dir(), "extension_last_seen.txt")
        if os.path.isfile(seen_file):
            with open(seen_file, "r", encoding="utf-8") as f:
                content = f.read().strip()
            if content in ("installed", "install", "not_connected"):
                return _installed_or_off()
            try:
                ts = float(content)
                # Stale fake Connected (old curl/ping without extension header): never paired
                # a real extension ID → treat as not connected until a real extension checks in.
                if not _known_extension_ids() and (time.time() - ts) > 20.0:
                    if last <= 0 or (time.time() - last) > 20.0:
                        return _installed_or_off()
                if last <= 0:
                    with _extension_status_lock:
                        _last_extension_ping = ts
                # While a browser is open, Off (prefs or Mac silence) beats sticky Connected.
                try:
                    if _any_browser_process_running() and _extension_off_while_browser_open():
                        return "off"
                except Exception:
                    pass
                # Sticky Connected: browser close must NOT become Off.
                return "connected"
            except (ValueError, TypeError):
                return _installed_or_off()
    except Exception:
        pass

    if last > 0 and _known_extension_ids():
        return "connected"

    # Never paired (fresh install / wiped state). A copy that is in the browser but
    # switched Off must still show Off on the website — not a plain "Installed".
    return _installed_or_off()






def _admin_block_message_for_rule(rule_name: str) -> str:
    """The Guard Rule's own block message (warning_message) by rule name — used by block popups."""
    name = str(rule_name or "").strip().lower()
    if not name:
        return ""
    # "Rule: reason" labels (rule_label) -> the rule name part
    base = name.split(":")[0].strip()
    for r in dynamic_rules():
        rn = str(r.get("name") or "").strip().lower()
        if rn and rn in (name, base):
            return str(r.get("warning_message") or "").strip()
    return ""


try:
    from guard_platform import set_block_message_resolver as _set_bmr

    _set_bmr(_admin_block_message_for_rule)
except Exception:
    pass
