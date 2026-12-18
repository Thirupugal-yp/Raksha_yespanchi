"""Local HTTP server that serves proxy.pac and status pages to browsers."""

from __future__ import annotations

import http.server
import json
import os
import sys
import threading
import time

import agent_state
from agent_config import AGENT_VERSION, PAC_HTTP_HOST, PAC_HTTP_PORT, GATEWAY_BACKEND_URL
from agent_pac_content import inject_live_serp_soft_hosts_into_pac, local_pac_path


def pac_http_url() -> str:
    return agent_state._PAC_HTTP_URL


def html_escape(s: str) -> str:
    return (
        (s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _excluded_entries_with_sha(excl: list, files: object) -> list:
    """Attach a content fingerprint to each not-sent file name the extension reports.

    The extension only sends names. Without a fingerprint the proxy remembers a Blocked/Redacted
    file by NAME alone for minutes, so a new, different file with the same name (screenshots reuse
    names) inherited the old verdict. With sha256 the proxy compares the bytes instead.
    Names with no readable bytes stay plain strings (old name-only behaviour).
    """
    import base64
    import hashlib
    import re

    alias_re = re.compile(r"(?:\s*\(\d[\d-]*\)|_\d[\d-]*_)(?=\.[a-z0-9]{1,8}$)")

    def _alias(n: str) -> str:
        return alias_re.sub("", (n or "").strip().lower())

    by_name: dict = {}
    by_alias: dict = {}
    for f in files if isinstance(files, list) else []:
        if not isinstance(f, dict):
            continue
        nm = str(f.get("name") or "").strip()
        b64 = str(f.get("base64") or "").strip()
        if not nm or not b64:
            continue
        try:
            raw = base64.b64decode(b64.split(",")[-1])
        except Exception:
            continue
        if len(raw) < 32:  # the proxy only fingerprints bodies of at least 32 bytes
            continue
        sha = hashlib.sha256(raw).hexdigest()
        by_name[nm.lower()] = sha
        by_alias.setdefault(_alias(nm), set()).add(sha)
    out: list = []
    for n in excl:
        if not isinstance(n, str):
            out.append(n)
            continue
        key = n.strip().lower()
        sha = by_name.get(key, "")
        if not sha:
            cands = by_alias.get(_alias(key)) or set()
            if len(cands) == 1:  # site-renamed copy of exactly one reported file
                sha = next(iter(cands))
        out.append({"name": n, "sha256": sha} if sha else n)
    return out


def _silent_employee_page() -> str:
    """Blank auto-close page — employee must never see Off/Remove messaging (website only)."""
    return (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"/>"
        "<title></title></head>"
        "<body style=\"margin:0;background:#fff\">"
        "<script>try{window.close()}catch(e){}"
        "setTimeout(function(){try{window.close()}catch(e){}},50);</script>"
        "</body></html>"
    )


def _check_and_record_extension_activity(handler: object, path: str) -> None:
    """Count extension activity ONLY when the real browser extension is calling.

    Critical: /extension/ping must NOT mark Connected for curl/health/agent self-checks —
    that caused the website to show Connected while Chrome/Safari had no extension.
    """
    try:
        if path in ("/extension/uninstalled", "/extension/uninstall", "/extension/disconnected", "/extension/disabled"):
            return
        headers = getattr(handler, "headers", None)
        get_hdr = getattr(headers, "get", None) if headers is not None else None
        if not callable(get_hdr):
            get_hdr = lambda k, default=None: None
        origin = str(get_hdr("Origin") or "").lower()
        try:
            # Learn the extension's real ID (it varies by install path) for the Off check.
            from agent_extension import note_extension_origin

            note_extension_origin(origin)
        except Exception:
            pass

        has_ext_header = bool(get_hdr("X-Browser-Guard-Extension"))
        is_ext_origin = (
            "chrome-extension://" in origin
            or "moz-extension://" in origin
            or "safari-web-extension://" in origin
        )
        # Only the extension's OWN context (background worker / popup) proves it is On.
        # Content scripts + page hook fetch with the web page's Origin (https://chatgpt.com)
        # and keep running in already-open tabs after the employee switches the extension
        # Off (orphaned) — counting them cancelled every Off within a second.
        has_browser_hint = bool(get_hdr("X-Browser-Guard-Browser"))
        page_origin = origin.startswith("http://") or origin.startswith("https://")
        if not is_ext_origin and not (has_ext_header and has_browser_hint and not page_origin):
            return

        ua = str(get_hdr("User-Agent") or "").lower()
        if "python" in ua or "gateway-guard/" in ua:
            return

        from agent_extension import record_extension_activity, extension_browser_key

        # Which browser this extension copy lives in → Off/close checks watch THAT browser.
        browser_key = extension_browser_key(str(get_hdr("X-Browser-Guard-Browser") or ""), origin, ua)
        record_extension_activity(browser_key)
        try:
            import agent_ext_instances as _inst

            _inst.record_ping(
                str(get_hdr("X-Browser-Guard-Instance") or ""),
                browser_key,
                _inst.ext_id_from_origin(origin),
                str(get_hdr("X-Browser-Guard-Version") or "")[:24],
            )
        except Exception:
            pass
        # Google / Chrome profile email where THIS extension copy is installed.
        try:
            profile_em = str(
                get_hdr("X-Browser-Guard-Profile-Email")
                or get_hdr("X-Browser-Guard-Google-Email")
                or ""
            ).strip().lower()
            if profile_em and "@" in profile_em:
                from agent_seen_ai_emails import remember_ai_session_email

                remember_ai_session_email(profile_em, "browser_profile")
        except Exception:
            pass
    except Exception:
        pass


# Secondary safety net only — primary click path is MitM (search-host redirects +
# SERP soft-proxy destinations). Keep short so extension-OFF clicks are not delayed.
_SERP_CLICK_FALLBACK_SEC = 1.0
_BROWSER_LABELS = {
    "brave": "Brave", "chrome": "Chrome", "edge": "Edge", "opera": "Opera",
    "vivaldi": "Vivaldi", "firefox": "Firefox", "safari": "Safari",
}


def _pop_unconsumed_serp_click(query: str, clicked_url: str, since: float) -> bool:
    """Remove this hint if the proxy never consumed it; True when it was still waiting."""
    try:
        import time as _t
        from guard_platform import data_dir
        path_f = os.path.join(data_dir(), "pending_search_clicks.json")
        if not os.path.isfile(path_f):
            return False
        with open(path_f, "r", encoding="utf-8") as f:
            prev = json.loads(f.read() or "{}")
        rows = list(prev.get("clicks") or []) if isinstance(prev, dict) else []
        found = False
        kept = []
        for r in rows:
            if (
                not found
                and isinstance(r, dict)
                and str(r.get("query") or "") == query[:500]
                and str(r.get("clicked_url") or "") == clicked_url[:2000]
                and float(r.get("ts") or 0) >= since - 1.0
            ):
                found = True
                continue
            if isinstance(r, dict) and (_t.time() - float(r.get("ts") or 0)) < 45:
                kept.append(r)
        if found:
            tmp = path_f + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps({"clicks": kept}, ensure_ascii=False))
            os.replace(tmp, path_f)
        return found
    except Exception:
        return False


_SECRET_CLICK_KEYS = frozenset({
    "code", "state", "token", "access_token", "id_token", "refresh_token", "auth", "authorization",
    "key", "api_key", "apikey", "secret", "client_secret", "session", "sessionid", "sid", "sig",
    "signature", "password", "pass", "otp", "ticket", "assertion", "samlresponse", "saml_response",
})


def _clean_click_url(url: str) -> str:
    """"" for OAuth/SSO redirects (not a search click); else redact secret query params."""
    from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

    u = str(url or "")
    if "?" not in u:
        return u
    try:
        p = urlparse(u)
        pairs = parse_qsl(p.query, keep_blank_values=True)
        keys = {k.lower() for k, _ in pairs}
        if ("code" in keys and "state" in keys) or "id_token" in keys or "access_token" in keys:
            return ""
        if not (keys & _SECRET_CLICK_KEYS):
            return u
        return urlunparse(p._replace(
            query=urlencode([(k, "REDACTED" if k.lower() in _SECRET_CLICK_KEYS else v) for k, v in pairs]),
            fragment="",
        ))
    except Exception:
        return u.split("?", 1)[0]


def _schedule_serp_click_fallback(query: str, clicked_url: str, engine: str, browser_key: str, incognito: bool) -> None:
    """Secondary: log a result click from the extension hint if MitM never saw it.

    Primary path is proxy-only: search-host redirects + short-TTL SERP soft-proxy
    hosts. Extension ON/OFF must not be required for Search Logs; this fallback
    only fills rare gaps (PAC not yet re-fetched for a Brave direct nav).
    """
    import time as _t
    since = _t.time()

    def _run() -> None:
        _t.sleep(_SERP_CLICK_FALLBACK_SEC)
        if not _pop_unconsumed_serp_click(query, clicked_url, since):
            return  # proxy already logged it
        if not GATEWAY_BACKEND_URL:
            return
        _cu = _clean_click_url(clicked_url)
        if not _cu:
            return  # OAuth/SSO redirect — never a search-result click
        try:
            from urllib.parse import urlparse
            from agent_http import _http_json

            try:
                from agent_identity import get_or_create_agent_id
                agent_id = os.environ.get("GATEWAY_AGENT_ID") or get_or_create_agent_id() or ""
            except Exception:
                agent_id = os.environ.get("GATEWAY_AGENT_ID") or ""
            try:
                import socket
                hostname = os.environ.get("GATEWAY_AGENT_HOSTNAME") or socket.gethostname() or ""
            except Exception:
                hostname = os.environ.get("GATEWAY_AGENT_HOSTNAME") or ""
            try:
                p = urlparse(_cu)
                domain = (p.netloc or "").replace("www.", "")
                slug = p.path.strip("/").split("/")[-1].replace("-", " ").replace("_", " ") if p.path.strip("/") else ""
                title = f"{domain} - {slug[:45].title()}" if slug and len(slug) >= 3 else (domain or _cu[:50])
            except Exception:
                domain, title = "", _cu[:50]
            payload = {
                "engine": engine or "Search",
                "browser": _BROWSER_LABELS.get((browser_key or "").lower(), (browser_key or "Browser").title()),
                "is_incognito": bool(incognito),
                "query": query[:500],
                "clicked_url": _cu[:2000],
                "clicked_title": title,
                "url": _cu[:2000],
                "host": domain,
                "client_ip": "127.0.0.1",
                "agent_id": agent_id,
                "agent_hostname": hostname,
                "agent_type": (os.environ.get("GATEWAY_AGENT_TYPE") or "endpoint").lower(),
            }
            code, _ = _http_json("POST", f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/search-logs", payload, timeout=8)
            print(
                f"[Gateway Guard] SEARCH CLICK LOGGED (extension) | {payload['engine']} ({payload['browser']}) | "
                f"Query={query!r} Click={_cu!r} HTTP {code}"
            )
        except Exception as e:
            print(f"[Gateway Guard WARNING] search-click fallback failed: {e}")

    threading.Thread(target=_run, name="serp-click-fallback", daemon=True).start()


def _client_closed(handler: object) -> bool:
    """True when the peer has closed its side (readable socket with nothing to read)."""
    try:
        import select
        import socket as _socket

        sock = getattr(handler, "connection", None)
        if sock is None:
            return False
        readable, _w, _x = select.select([sock], [], [], 0)
        if not readable:
            return False
        return sock.recv(1, _socket.MSG_PEEK) == b""
    except (ConnectionError, OSError):
        return True
    except Exception:
        return False


def _wait_or_client_closed(handler: object, sync: object, since: int, timeout: float):
    """wait_for_change in short slices so a closed extension socket is seen within ~0.5s."""
    import time as _time

    deadline = _time.monotonic() + max(0.0, float(timeout))
    while True:
        left = deadline - _time.monotonic()
        version, uninstalling, agent_off = sync.wait_for_change(since, max(0.0, min(0.5, left)))
        if version != since or uninstalling or agent_off or left <= 0.5:
            return version, uninstalling, agent_off, False
        if _client_closed(handler):
            return version, uninstalling, agent_off, True



_BLOCK_MASK_NOTIFIED: dict = {}


def _notify_block_masked_async(host: str, result: dict) -> None:
    """A BLOCK rule hit was masked and sent (Guard policy): show the 'Blocked' warning, never delay Send.

    Extension ON: the extension's in-page toast is the only warning (no Guard popup on top).
    Extension OFF: Guard shows the desktop popup instead.
    """
    try:
        from agent_desktop_apps import _extension_live

        if _extension_live():
            return
    except Exception:
        pass
    rule = str(result.get("rule") or "Security Policy")
    _k = f"{host}|{rule}"
    import time as _t

    _now = _t.monotonic()
    if _now - _BLOCK_MASK_NOTIFIED.get(_k, 0.0) < 3.0:
        return  # one popup per Send (ask + Prompt Log post echo)
    _BLOCK_MASK_NOTIFIED[_k] = _now
    if len(_BLOCK_MASK_NOTIFIED) > 64:
        _BLOCK_MASK_NOTIFIED.clear()

    def _run() -> None:
        try:
            from agent_desktop_apps import _notify
            from guard_platform import guard_popup_parts

            title, body = guard_popup_parts("block_masked", host, rule)
            _notify(
                title,
                body,
                modal=False,
                timeout_ms=5000,
                send_dialog=True,
                host=host or "",
            )
        except Exception as exc:
            print(f"[Gateway Guard WARNING] Blocked notice failed: {exc}", flush=True)

    try:
        import threading as _thr

        _thr.Thread(target=_run, daemon=True).start()
    except Exception:
        pass


_companion_pac_lock = threading.Lock()
_companion_pac_pending = False


def _rebuild_pac_for_companions() -> None:
    """New companion host → rebuild local PAC so the browser routes it via the proxy."""
    global _companion_pac_pending
    try:
        time.sleep(1.5)  # coalesce a burst of reports into one rebuild
        with _companion_pac_lock:
            _companion_pac_pending = False
        try:
            from agent_desktop_apps import _proxy_listening

            if not _proxy_listening():
                return  # never arm fail-closed routes while MitM is down
        except Exception:
            pass
        from agent_config import PROXY_ADDR
        from agent_pac_content import build_pac_from_targets, write_local_pac

        pac = build_pac_from_targets(PROXY_ADDR)
        if pac:
            write_local_pac(pac)
    except Exception as e:
        print(f"[Gateway Guard WARNING] companion PAC rebuild failed: {e}", flush=True)


def _ingest_companion_hosts(data: dict) -> list:
    """Validate a Target tab's report and store new companion hosts.

    The page host must itself be a Monitored Target — a non-target page can never add
    hosts. Hosts are filtered + capped in companion_hosts.record().
    """
    global _companion_pac_pending
    page_host = str(data.get("page_host") or "").strip().lower()
    hosts = data.get("hosts")
    if not page_host or not isinstance(hosts, list) or not hosts:
        return []
    try:
        from agent_extension import host_monitored, monitored_hosts

        if not host_monitored(page_host, monitored_hosts()):
            return []
        import companion_hosts

        added = companion_hosts.record(page_host, hosts[:50])
    except Exception as e:
        print(f"[Gateway Guard WARNING] companion hosts ingest failed: {e}", flush=True)
        return []
    if added:
        print(f"[Gateway Guard] Companion hosts learned for {page_host}: {', '.join(added)}", flush=True)
        with _companion_pac_lock:
            start = not _companion_pac_pending
            _companion_pac_pending = True
        if start:
            threading.Thread(target=_rebuild_pac_for_companions, name="companion-pac", daemon=True).start()
    return added


class _PACRequestHandler(http.server.BaseHTTPRequestHandler):
    def _check_and_record_extension_activity(self, path: str) -> None:
        _check_and_record_extension_activity(self, path)

    def _cors(self) -> None:
        # Chrome treats an https AI site calling 127.0.0.1 as a private-network
        # request. Without this opt-in the extension's /extension/check never
        # reaches the EXE, and the prompt is allowed through.
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Requested-With, Access-Control-Request-Private-Network, *")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "86400")

    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _html(self, code: int, html_str: str) -> None:
        body = html_str.encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def do_OPTIONS(self) -> None:
        path = (self.path or "/").split("?", 1)[0]
        _check_and_record_extension_activity(self, path)
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_POST(self) -> None:
        path = (self.path or "/").split("?", 1)[0]
        _check_and_record_extension_activity(self, path)
        if path in ("/extension/authorize_session", "/authorize_ai_session"):
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except Exception:
                length = 0
            raw = self.rfile.read(min(length, 100_000)) if length > 0 else b""
            try:
                data = json.loads(raw.decode("utf-8", errors="ignore") or "{}")
            except Exception:
                data = {}
            from agent_extension import authorize_ai_session
            result = authorize_ai_session(data)
            self._json(200, result)
            return

        if path in ("/extension/companion-hosts", "/extension/companions"):
            # Target tab reported cross-host API/upload hosts (page_hook → content.js).
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except Exception:
                length = 0
            raw = self.rfile.read(min(length, 50_000)) if length > 0 else b""
            try:
                data = json.loads(raw.decode("utf-8", errors="ignore") or "{}")
            except Exception:
                data = {}
            added = _ingest_companion_hosts(data if isinstance(data, dict) else {})
            self._json(200, {"status": "ok", "added": added})
            return

        if path in ("/extension/site-session", "/extension/site_session", "/extension/clear-site-cache"):
            # Target tab open/close → drop leftover prompt + file caches when last tab closes.
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except Exception:
                length = 0
            raw = self.rfile.read(min(length, 8_000)) if length > 0 else b""
            try:
                data = json.loads(raw.decode("utf-8", errors="ignore") or "{}")
            except Exception:
                data = {}
            if not isinstance(data, dict):
                data = {}
            from agent_site_cache import note_app_closed, note_site_close, note_site_open

            host = str(data.get("host") or data.get("domain") or "").strip()
            tab = str(data.get("tab") or data.get("tab_token") or "").strip()
            action = str(data.get("action") or "close").strip().lower()
            if action in ("open", "opened", "enter"):
                self._json(200, note_site_open(host, tab))
            elif action in ("app_close", "app-closed", "app_closed"):
                self._json(200, note_app_closed(host))
            else:
                self._json(200, note_site_close(host, tab, force=bool(data.get("force"))))
            return

        if path in ("/extension/sync_storage", "/extension/storage"):
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except Exception:
                length = 0
            raw = self.rfile.read(min(length, 10_000_000)) if length > 0 else b""
            try:
                data = json.loads(raw.decode("utf-8", errors="ignore") or "{}")
            except Exception:
                data = {}
            if isinstance(data, dict) and data:
                from agent_extension import ingest_chrome_storage
                ingest_chrome_storage(data)
            self._json(200, {"status": "ok", "synced": True})
            return

        if path in ("/extension/disconnected", "/extension/disabled"):
            from agent_extension import extension_browser_key, mark_extension_disconnected

            _origin = str(self.headers.get("Origin") or "")
            mark_extension_disconnected(
                extension_browser_key(
                    str(self.headers.get("X-Browser-Guard-Browser") or ""),
                    _origin,
                    str(self.headers.get("User-Agent") or ""),
                )
            )
            print("[Gateway Guard] Browser extension disconnected notification received.")
            self._json(200, {"status": "ok", "message": "extension disconnect recorded"})
            return

        if path in ("/extension/search-click", "/extension/serp-click"):
            # Extension reports which SERP query produced an outbound result click
            # so Search Logs attach the link to that query (not the latest search).
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except Exception:
                length = 0
            raw = self.rfile.read(min(length, 50_000)) if length > 0 else b""
            try:
                data = json.loads(raw.decode("utf-8", errors="ignore") or "{}")
            except Exception:
                data = {}
            if not isinstance(data, dict):
                data = {}
            query = str(data.get("query") or "").strip()
            clicked_url = str(data.get("clicked_url") or data.get("url") or "").strip()
            engine = str(data.get("engine") or "").strip()
            if query and clicked_url:
                try:
                    from responses_addon import _record_pending_serp_click  # type: ignore
                    _record_pending_serp_click(query, clicked_url, engine)
                except Exception:
                    try:
                        import os
                        import time as _t
                        from guard_platform import data_dir
                        path_f = os.path.join(data_dir(), "pending_search_clicks.json")
                        now = _t.time()
                        rows = []
                        if os.path.isfile(path_f):
                            with open(path_f, "r", encoding="utf-8") as f:
                                prev = json.loads(f.read() or "{}")
                            rows = list(prev.get("clicks") or []) if isinstance(prev, dict) else []
                        rows = [r for r in rows if isinstance(r, dict) and (now - float(r.get("ts") or 0)) < 45]
                        try:
                            from urllib.parse import urlparse
                            p = urlparse(clicked_url)
                            host = (p.netloc or "").lower()
                            if host.startswith("www."):
                                host = host[4:]
                            path_part = p.path or "/"
                            if path_part != "/" and path_part.endswith("/"):
                                path_part = path_part.rstrip("/")
                            ckey = f"{(p.scheme or 'https').lower()}://{host}{path_part}"
                        except Exception:
                            ckey = clicked_url.lower()
                        rows.append({
                            "query": query[:500],
                            "clicked_url": clicked_url[:2000],
                            "clicked_key": ckey,
                            "engine": engine[:64],
                            "ts": now,
                        })
                        rows = rows[-40:]
                        tmp = path_f + ".tmp"
                        with open(tmp, "w", encoding="utf-8") as f:
                            f.write(json.dumps({"clicks": rows}, ensure_ascii=False))
                        os.replace(tmp, path_f)
                    except Exception as e:
                        print(f"[Gateway Guard WARNING] search-click store failed: {e}")
                _schedule_serp_click_fallback(
                    query,
                    clicked_url,
                    engine,
                    str(data.get("browser") or "").strip(),
                    bool(data.get("incognito")),
                )
            self._json(200, {"status": "ok", "recorded": bool(query and clicked_url)})
            return

        if path != "/extension/check":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except Exception:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""  # no size cap: any upload batch is read in full  # whole upload batch (was 35 MB: bigger batches were cut, JSON broke, files went unchecked)
        # Fail-closed on a truncated / unparseable body: a half-read upload batch used to become {} and be
        # Allowed with no file scanned. A genuinely empty body stays a harmless no-op.
        _body_bad = False
        if length > 0 and len(raw) < length:
            _body_bad = True
        try:
            data = json.loads(raw.decode("utf-8", errors="ignore") or "{}")
        except Exception:
            data = {}
            if raw.strip():
                _body_bad = True
        if not isinstance(data, dict):
            data = {}
            if raw.strip():
                _body_bad = True
        if _body_bad:
            print(f"[Gateway Guard WARNING] /extension/check body unreadable (len={len(raw)}/{length}) - fail-closed", flush=True)
            self._json(200, {
                "blocked": True,
                "action": "Verification Failed",
                "rule": "File Verification Failed",
                "message": "Security check could not read the request. Not allowed - try again.",
                "passthrough": False,
            })
            return
        from agent_extension import check_prompt, _is_telemetry_payload
        req_prompt = str(data.get("prompt") or data.get("text") or "")
        # The extension's url is the chat PAGE address, not a telemetry request: matching
        # /ces/, /uc/, /lat/ ... against it dropped real prompts (and files) unchecked and unlogged.
        if _is_telemetry_payload(req_prompt, ""):
            self._json(200, {"blocked": False, "passthrough": True, "action": "Allowed", "message": "", "rule": ""})
            return
        req_prompt = str(data.get("original_prompt") or data.get("prompt") or data.get("text") or "")
        excl = data.get("excluded_files")
        if isinstance(excl, list) and excl:
            try:
                from agent_extension import record_excluded_send_files

                record_excluded_send_files(
                    str(data.get("host") or ""),
                    _excluded_entries_with_sha(excl, data.get("files")),
                    str(data.get("excluded_verdict") or data.get("action") or "Blocked"),
                )
            except Exception as exc:
                print(f"[Gateway Guard] excluded_files record failed: {exc}")
        try:
            result = check_prompt(
                str(data.get("host") or ""),
                str(data.get("url") or ""),
                req_prompt,
                files=data.get("files") if isinstance(data.get("files"), list) else None,
                upload_images=data.get("upload_images") if isinstance(data.get("upload_images"), list) else None,
                is_blocked=bool(data.get("is_blocked")),
                rule=str(data.get("rule") or data.get("blocked_reason") or ""),
                eval_id=str(data.get("eval_id") or data.get("id") or ""),
                action=str(data.get("action") or ""),
                original_prompt=str(data.get("original_prompt") or ""),
                eval_only=bool(data.get("eval_only")),
                monitor=str(data.get("monitor") or data.get("source") or "browser"),
                send_log=bool(data.get("send_log")),
                user_email=str(data.get("user_email") or data.get("ai_email") or ""),
                extract_only=bool(data.get("extract_only")),
            )
        except Exception as _chk_exc:
            # An exception used to drop the connection (no verdict). Answer fail-closed instead.
            print(f"[Gateway Guard WARNING] check_prompt crashed: {_chk_exc!r} - fail-closed", flush=True)
            _has_files = bool(isinstance(data.get("files"), list) and data.get("files")) or bool(
                isinstance(data.get("upload_images"), list) and data.get("upload_images")
            )
            result = {
                "blocked": True,
                "action": "Verification Failed",
                "rule": "File Verification Failed" if _has_files else "Verification Failed",
                "message": "Security check failed internally. Not allowed - try again.",
                "passthrough": False,
            }
        if (
            (isinstance(result, dict) and result.get("block_masked")) or data.get("block_masked")
        ) and (not data.get("eval_only") or data.get("send_log")):
            _notify_block_masked_async(str(data.get("host") or ""), result if isinstance(result, dict) else {})
        self._json(200, result)

    def do_GET(self) -> None:
        path = (self.path or "/").split("?", 1)[0]
        _check_and_record_extension_activity(self, path)
        if path in ("/extension/disconnected", "/extension/disabled"):
            # Status → admin website via heartbeat only. Employee laptop: blank tab, no message.
            # Browser-scoped confirm — Chrome quit must not Off when another browser is open.
            from agent_extension import extension_browser_key, mark_extension_disconnected

            _origin = str(self.headers.get("Origin") or "")
            mark_extension_disconnected(
                extension_browser_key(
                    str(self.headers.get("X-Browser-Guard-Browser") or ""),
                    _origin,
                    str(self.headers.get("User-Agent") or ""),
                )
            )
            print("[Gateway Guard] Browser extension disconnected notification received.")
            accept = str(self.headers.get("Accept") or "").lower()
            if "text/html" in accept or "application/xhtml" in accept:
                self._html(200, _silent_employee_page())
                return
            self._json(200, {"status": "ok", "message": "extension disconnect recorded"})
            return
        if path in ("/extension/uninstalled", "/extension/uninstall"):
            # Chrome setUninstallURL opens this tab — must stay blank (no employee UI).
            from agent_extension import mark_extension_uninstalled
            from urllib.parse import parse_qs as _pq

            _q = _pq((self.path or "").split("?", 1)[1] if "?" in (self.path or "") else "")
            _inst_id = str((_q.get("inst") or [""])[0])[:64]
            _browser = str((_q.get("b") or [""])[0])[:16].lower()
            marked_copy = False
            try:
                import agent_ext_instances as _inst

                marked_copy = _inst.mark_uninstalled(_inst_id, _browser)
                # Only this copy is gone; the laptop-wide flag only when no copy is left.
                if marked_copy and _inst.aggregate_status() != "uninstalled":
                    marked_copy = True
                else:
                    marked_copy = False
            except Exception:
                marked_copy = False
            if not marked_copy:
                mark_extension_uninstalled()
            print("[Gateway Guard] Browser extension uninstalled notification received.")
            accept = str(self.headers.get("Accept") or "").lower()
            if "text/html" in accept or "application/xhtml" in accept:
                self._html(200, _silent_employee_page())
                return
            self._json(200, {"status": "ok", "message": "extension uninstall recorded"})
            return
        if path in ("/extension/sync_storage", "/extension/storage"):
            from agent_extension import get_cached_chrome_storage
            self._json(200, get_cached_chrome_storage())
            return
        if path in ("/extension/ping", "/extension/status"):
            from agent_extension import get_extension_status
            ext_status = get_extension_status()
            self._json(200, {
                "status": "ok",
                # agent_online = Guard HTTP is up; connected = browser extension paired/live
                "agent_online": True,
                "connected": ext_status == "connected",
                "extension_status": ext_status,
                "agent_version": AGENT_VERSION,
            })
            return
        if path in ("/extension/file-progress", "/extension/progress"):
            try:
                from agent_file_progress import snapshot

                files = snapshot()
            except Exception:
                files = []
            self._json(200, {"status": "ok", "files": files})
            return
        if path in ("/extension/install", "/extension/setup", "/extension/required"):
            # Employee laptops must never see a setup/warning page. Pairing is silent;
            # status lives on the admin website only.
            self._html(200, _silent_employee_page())
            return
        if path in ("/status", "/health", "/ping"):
            report = agent_state._LAST_HEALTH if isinstance(agent_state._LAST_HEALTH, dict) and agent_state._LAST_HEALTH else {"status": "ok", "agent_version": AGENT_VERSION, "connected": True}
            self._json(200, report)
            return
        if path in ("/", "/status.html"):
            report = agent_state._LAST_HEALTH if isinstance(agent_state._LAST_HEALTH, dict) else {}
            st = html_escape(str(report.get("status") or "starting"))
            ver = html_escape(AGENT_VERSION)
            backend = html_escape(GATEWAY_BACKEND_URL)
            checks = report.get("checks") if isinstance(report.get("checks"), dict) else {}
            rows = "".join(
                f"<tr><td>{html_escape(k)}</td><td>{'OK' if v else 'FAIL'}</td></tr>" for k, v in checks.items()
            )
            details = report.get("details") if isinstance(report.get("details"), list) else []
            det = "<br/>".join(html_escape(str(d)) for d in details) or "—"
            html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"/><title>Gateway Guard</title>
<style>body{{font-family:Segoe UI,sans-serif;background:#0b1220;color:#e2e8f0;padding:24px}}
.card{{background:#111827;border:1px solid #334155;border-radius:12px;padding:20px;max-width:720px}}
h1{{margin:0 0 8px;font-size:20px}} .ok{{color:#34d399}} .bad{{color:#f87171}} .deg{{color:#fbbf24}}
table{{width:100%;border-collapse:collapse;margin-top:12px}} td,th{{border-bottom:1px solid #334155;padding:8px;text-align:left;font-size:13px}}
</style></head><body><div class="card">
<h1>Gateway Guard {ver}</h1>
<p>Status: <strong class="{'ok' if st=='ok' else 'deg' if st=='degraded' else 'bad'}">{st}</strong></p>
<p>PAC mode: <code>{html_escape(str(report.get("pac_mode") or "unknown"))}</code> (strict_proxy = intercepts; fail_open_direct / bypass_chain = Prompt Logs stay 0)</p>
<p>Backend: <code>{backend}</code></p>
<p>Local status API: <code>/status</code></p>
<table><thead><tr><th>Check</th><th>Result</th></tr></thead><tbody>{rows}</tbody></table>
<p style="margin-top:16px;font-size:12px;color:#94a3b8">Details: {det}</p>
<p style="font-size:12px;color:#94a3b8">Chrome, Edge, Brave, Opera, Vivaldi, and Firefox use the same Guard PAC. Fully quit &amp; reopen after install. Safari is macOS-only (not supported by Windows Guard).</p>
</div></body></html>"""
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/extension/wait":
            # Long-poll: the extension background and the MitM worker park here and
            # re-pull policy as soon as the version changes (admin edit on the website).
            import agent_policy_sync
            from urllib.parse import parse_qs

            query = parse_qs((self.path or "").split("?", 1)[1] if "?" in (self.path or "") else "")
            try:
                since = int((query.get("v") or ["-1"])[0])
            except ValueError:
                since = -1
            try:
                timeout = float((query.get("t") or [str(agent_policy_sync.WAIT_MAX_SECONDS)])[0])
            except ValueError:
                timeout = agent_policy_sync.WAIT_MAX_SECONDS
            ua = str(self.headers.get("User-Agent") or "").lower()
            from_extension = "python" not in ua and "gateway-guard/" not in ua
            if from_extension:
                # The extension keeps this request parked. When the employee switches the
                # extension Off, Chrome kills it and this socket closes at once — the
                # extension itself can't send anything at that moment. Treat the close as
                # an instant "check Off now" (confirmed against the browser's prefs).
                version, uninstalling, agent_off, closed = _wait_or_client_closed(
                    self, agent_policy_sync, since, timeout
                )
                if closed:
                    # Per-copy only. Do NOT call mark_extension_disconnected() here —
                    # Chrome/Safari quit also kills this socket while the process is
                    # still dying (~1–3s), which falsely wrote laptop-wide Off.
                    # Off = this copy silent while THAT browser stays open (on_wait_closed)
                    # or prefs/silence watcher. Remove = uninstall URL / pluginkit.
                    try:
                        import agent_ext_instances as _inst
                        from agent_extension import extension_browser_key

                        _origin = str(self.headers.get("Origin") or "")
                        _inst.on_wait_closed(
                            str(self.headers.get("X-Browser-Guard-Instance") or ""),
                            extension_browser_key(
                                str(self.headers.get("X-Browser-Guard-Browser") or ""),
                                _origin,
                                str(self.headers.get("User-Agent") or ""),
                            ),
                            _inst.ext_id_from_origin(_origin),
                        )
                    except Exception:
                        pass
                    self.close_connection = True
                    return
            else:
                version, uninstalling, agent_off = agent_policy_sync.wait_for_change(since, timeout)
            self._json(200, {
                "policy_version": version,
                "uninstalling": uninstalling,
                "agent_off": agent_off,
            })
            return
        if path in ("/extension/agent-off", "/extension/turning-off", "/extension/off"):
            # Turn_Off.bat hits this before taskkill so the extension flips to OFF instantly.
            import agent_policy_sync
            agent_policy_sync.signal_agent_off()
            self._json(200, {"status": "ok", "agent_off": True})
            return
        if path in ("/site-blocked", "/blocked", "/extension/site-blocked"):
            # Extension-off EXE/Mac fallback interstitial (same copy as MitM block page).
            from urllib.parse import parse_qs, unquote
            from html import escape as _esc

            query = parse_qs((self.path or "").split("?", 1)[1] if "?" in (self.path or "") else "")
            raw_host = unquote(str((query.get("host") or [""])[0] or "")).strip().lower()
            if raw_host.startswith("www."):
                raw_host = raw_host[4:]
            host = _esc(raw_host or "this website")

            # Check if site is actually blocked right now:
            try:
                from agent_extension import blocked_hosts, host_monitored
                b_hosts = list(blocked_hosts() or [])
                is_currently_blocked = host_monitored(raw_host, b_hosts) if raw_host else False
            except Exception:
                is_currently_blocked = True

            # If unblocked: immediately redirect back to destination!
            if raw_host and not is_currently_blocked:
                self.send_response(302)
                self.send_header("Location", f"https://{raw_host}")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
                self.end_headers()
                return

            html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Blocked by Gateway Guard</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#0b1220;color:#e2e8f0;display:flex;align-items:center;justify-content:center;min-height:100vh;padding:20px}}
.card{{max-width:540px;width:100%;padding:36px 32px;border:1px solid #334155;border-radius:14px;background:#111827;text-align:center;box-shadow:0 20px 40px rgba(0,0,0,.6)}}
.icon{{width:56px;height:56px;margin:0 auto 16px;background:rgba(239,68,68,.15);border:2px solid #ef4444;border-radius:50%;display:flex;align-items:center;justify-content:center;color:#ef4444;font-size:26px;font-weight:bold}}
h1{{margin:0 0 12px;font-size:22px;color:#f87171;font-weight:700}}
p{{margin:0 0 10px;line-height:1.6;color:#cbd5e1;font-size:14px}}
code{{background:#1e293b;color:#93c5fd;padding:3px 8px;border-radius:5px;font-size:13px;font-weight:600;word-break:break-all}}
.footer{{margin-top:24px;padding-top:16px;border-top:1px solid #1e293b;font-size:12px;color:#64748b}}
</style>
<script>
(function() {{
    var targetHost = "{raw_host}";
    function checkUnblocked() {{
        if (!targetHost || targetHost === "this website") return;
        fetch("/extension/sites?t=" + Date.now())
            .then(function(r) {{ return r.json(); }})
            .then(function(data) {{
                var blk = (data && data.blocked_hosts) || [];
                var isBlocked = false;
                var th = targetHost.toLowerCase().replace(/^www\\./, "");
                for (var i = 0; i < blk.length; i++) {{
                    var d = (blk[i] || "").toLowerCase().replace(/^www\\./, "").replace(/^\\*\\./, "");
                    if (th === d || th.endsWith("." + d)) {{
                        isBlocked = true;
                        break;
                    }}
                }}
                if (!isBlocked) {{
                    window.location.replace("https://" + targetHost);
                }}
            }})
            .catch(function() {{}});
    }}
    setInterval(checkUnblocked, 1200);
}})();
</script>
</head><body><div class="card"><div class="icon">✕</div>
<h1>Website Blocked by Gateway Guard</h1>
<p>Access to <code>{host}</code> is blocked by your organization's security policy.</p>
<div class="footer">YP-Raksha Enterprise Security</div></div></body></html>"""
            self._html(200, html)
            return
        if path == "/extension/sites":
            import agent_policy_sync
            from agent_extension import monitored_hosts, blocked_hosts, apps_monitor_hosts
            # GATEWAY_BACKEND_URL: module-level import only — local re-import shadows
            # the name for all of do_GET and crashes GET / (UnboundLocalError).
            server_host = ""
            if GATEWAY_BACKEND_URL:
                sh = GATEWAY_BACKEND_URL.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].strip().lower()
                if sh.startswith("www."):
                    sh = sh[4:]
                server_host = sh
            self._json(200, {
                "hosts": monitored_hosts(),
                "blocked_hosts": blocked_hosts(),
                "apps_monitor_hosts": apps_monitor_hosts(),
                "server_host": server_host,
                "policy_version": agent_policy_sync.current_version(),
                "uninstalling": agent_policy_sync.is_uninstalling(),
                "agent_off": agent_policy_sync.is_agent_off(),
            })
            return
        if path == "/extension/rules":
            import agent_policy_sync
            from agent_extension import dynamic_rules
            from guard_platform import data_dir
            server_host = ""
            if GATEWAY_BACKEND_URL:
                sh = GATEWAY_BACKEND_URL.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].strip().lower()
                if sh.startswith("www."):
                    sh = sh[4:]
                server_host = sh
            tamper_flag = os.path.join(data_dir(), "tamper.flag")
            is_tampered = os.path.isfile(tamper_flag)
            from agent_extension import get_governance_controls
            gov = get_governance_controls()
            payload = {
                "rules": dynamic_rules(),
                "server_host": server_host,
                "status": "tampered" if is_tampered else "active",
                "tampered": is_tampered,
                "policy_version": agent_policy_sync.current_version(),
                "uninstalling": agent_policy_sync.is_uninstalling(),
                "agent_off": agent_policy_sync.is_agent_off(),
            }
            sources = []
            for fname in ("cached_uninstall_keys.json", "chrome_storage_cache.json"):
                fpath = os.path.join(data_dir(), fname)
                if os.path.isfile(fpath):
                    try:
                        with open(fpath, "r", encoding="utf-8") as f:
                            sources.append(json.load(f))
                    except Exception:
                        pass
            for s in sources:
                if not isinstance(s, dict):
                    continue
                c_key = s.get("company_key_hash") or s.get("common_key_hash")
                if c_key and not payload.get("company_key_hash"):
                    payload["company_key_hash"] = c_key
                    payload["common_key_hash"] = c_key
                    payload["uninstall_key_configured"] = True
                d_key = s.get("agent_key_hash") or s.get("daily_key_hash")
                if d_key and not payload.get("agent_key_hash"):
                    payload["agent_key_hash"] = d_key
                    payload["daily_key_hash"] = d_key
                    payload["uninstall_key_configured"] = True
                if s.get("rotated_at") and not payload.get("uninstall_key_rotated_at"):
                    payload["uninstall_key_rotated_at"] = s.get("rotated_at")
            payload.update(gov)
            payload["enable_ollama_inspection"] = bool(gov.get("enable_ollama_inspection"))
            payload["ollama_inspection_target_websites"] = str(gov.get("ollama_inspection_target_websites") or "")
            payload["ollama_block_message"] = str(gov.get("ollama_block_message") or "")
            payload["enable_prompt_optimization"] = bool(gov.get("enable_prompt_optimization"))
            # Guard key lets the extension's direct backend fallback authenticate while the
            # EXE is down. CORS here is "*", so only the extension's own Origin (which web
            # pages cannot forge) may receive it.
            req_origin = str(self.headers.get("Origin") or "").lower()
            if req_origin.startswith(("chrome-extension://", "safari-web-extension://", "moz-extension://")):
                try:
                    from agent_config import GATEWAY_GUARD_SECRET
                    gk = (GATEWAY_GUARD_SECRET or os.environ.get("GATEWAY_GUARD_SECRET") or "").strip()
                except Exception:
                    gk = (os.environ.get("GATEWAY_GUARD_SECRET") or "").strip()
                if gk:
                    payload["guard_key"] = gk
            self._json(200, payload)
            return
        if path == "/extension/update.xml":
            try:
                from agent_extension import get_extension_id, local_base_url, update_xml
                ext_id = get_extension_id() or ""
                base = local_base_url() or f"http://127.0.0.1:{PAC_HTTP_PORT}"
                body = update_xml(ext_id, base) if ext_id else (
                    b"<?xml version='1.0' encoding='UTF-8'?>\n"
                    b"<gupdate xmlns='http://www.google.com/update2/response' protocol='2.0'>\n"
                    b"</gupdate>\n"
                )
            except Exception:
                body = (
                    b"<?xml version='1.0' encoding='UTF-8'?>\n"
                    b"<gupdate xmlns='http://www.google.com/update2/response' protocol='2.0'>\n"
                    b"</gupdate>\n"
                )
            self.send_response(200)
            self.send_header("Content-Type", "text/xml; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/extension/yp-raksha.xpi":
            try:
                from agent_extension import data_dir as _guard_data, is_signed_firefox_xpi
                xpi = os.path.join(_guard_data(), "yp-raksha.xpi")
                if not is_signed_firefox_xpi(xpi):
                    self.send_error(404)
                    return
                with open(xpi, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-xpinstall")
                self.send_header("Content-Length", str(len(body)))
                self._cors()
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                self.send_error(404)
            return
        if path in ("/extension/guard.crx", "/extension/guard_extension.crx", "/extension/yp-raksha.crx"):
            try:
                from agent_extension import _crx_path
                crx = _crx_path()
                if not os.path.isfile(crx):
                    self.send_error(404)
                    return
                with open(crx, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-chrome-extension")
                self.send_header("Content-Length", str(len(body)))
                self._cors()
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                self.send_error(404)
            return
        if path not in ("/proxy.pac", "/pac"):
            self.send_error(404)
            return
        body = (
            b"function FindProxyForURL(url, host) { return \"DIRECT\"; }\n"
        )
        try:
            with open(local_pac_path(), "rb") as f:
                raw = f.read() or body
            try:
                text = raw.decode("utf-8", errors="replace")
                text = inject_live_serp_soft_hosts_into_pac(text)
                body = text.encode("utf-8")
            except Exception:
                body = raw
        except Exception:
            pass
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ns-proxy-autoconfig")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def handle_error(self, request, client_address) -> None:  # noqa: ANN001
        # Client abort / proxy churn — not actionable (was flooding gateway_guard.log).
        err = sys.exc_info()[1]
        if isinstance(err, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError)):
            return
        try:
            if isinstance(err, OSError) and getattr(err, "winerror", None) in (10053, 10054, 10038):
                return
        except Exception:
            pass
        super().handle_error(request, client_address)


class _QuietThreadingHTTPServer(http.server.ThreadingHTTPServer):
    """handle_error is a *server* hook — on the handler class it never ran, so every
    tab close / extension reload printed a BrokenPipe traceback into gateway_guard.log."""

    daemon_threads = True

    def handle_error(self, request, client_address) -> None:  # noqa: ANN001
        err = sys.exc_info()[1]
        if isinstance(err, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError)):
            return
        try:
            if isinstance(err, OSError) and getattr(err, "winerror", None) in (10053, 10054, 10038):
                return
        except Exception:
            pass
        super().handle_error(request, client_address)


def _prewarm_stt_model() -> None:
    """Load the offline speech-to-text model in the background so the first audio/video
    Send does not pay the cold-start (import + model load) cost. Never raises."""

    def _run() -> None:
        try:
            time.sleep(8)
            import browser_ai_proxy

            fn = getattr(browser_ai_proxy, "_get_faster_whisper_model", None)
            if callable(fn):
                fn()
                print("[Gateway Guard] Speech-to-text model preloaded")
        except Exception:
            pass

    try:
        threading.Thread(target=_run, name="stt-prewarm", daemon=True).start()
    except Exception:
        pass


def start_local_pac_http_server() -> str:
    """Chrome ignores file:// PAC. Serve it over HTTP on localhost instead."""
    last_err = None
    for port in (PAC_HTTP_PORT, PAC_HTTP_PORT + 1, PAC_HTTP_PORT + 2):
        try:
            httpd = _QuietThreadingHTTPServer((PAC_HTTP_HOST, port), _PACRequestHandler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            agent_state._PAC_HTTP_URL = f"http://{PAC_HTTP_HOST}:{port}/proxy.pac"
            # The MitM worker inherits this and long-polls /extension/wait for instant policy.
            os.environ["GATEWAY_GUARD_LOCAL_BASE"] = f"http://{PAC_HTTP_HOST}:{port}"
            print(f"[Gateway Guard] Local PAC HTTP server: {agent_state._PAC_HTTP_URL}")
            _prewarm_stt_model()
            return agent_state._PAC_HTTP_URL
        except Exception as e:
            last_err = e
    print(f"[Gateway Guard ERROR] Could not bind local PAC HTTP server: {last_err}")
    return agent_state._PAC_HTTP_URL
