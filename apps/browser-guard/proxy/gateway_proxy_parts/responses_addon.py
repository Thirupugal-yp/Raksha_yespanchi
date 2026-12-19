
if "GATEWAY_BACKEND_URL" not in globals():
    for _mod_name in ("config_caches_rules", "helpers_prompts", "uploads_detect", "file_policy", "extract_office_backend", "responses_inject"):
        try:
            _mod = __import__(_mod_name)
            for _k in dir(_mod):
                if not _k.startswith("__"):
                    globals()[_k] = getattr(_mod, _k)
        except Exception:
            pass
    if "GATEWAY_BACKEND_URL" not in globals():
        import os as _os
        GATEWAY_BACKEND_URL = (
            (_os.environ.get("SERVER_DOMAIN") or _os.environ.get("GATEWAY_BACKEND_URL") or "")
            .strip()
            .rstrip("/")
        )

def _upload_start_real_name(raw_text: str, raw_bytes: bytes = b"") -> str:
    """Real file name from a tiny Google-style resumable-upload START body ("File name=<name>")."""
    try:
        from uploads_detect import upload_start_real_name_from_body

        return upload_start_real_name_from_body(raw_text, raw_bytes)
    except Exception:
        return ""


def _set_websocket_message_payload(msg, new_text: str) -> None:
    if not isinstance(new_text, str):
        return
    try:
        msg.content = new_text.encode("utf-8")
    except Exception:
        pass
    try:
        from mitmproxy.websocket import Opcode
        if getattr(msg, "is_text", False) or getattr(msg, "type", None) == Opcode.TEXT:
            msg.text = new_text
    except Exception:
        pass


def mask_sensitive_value(val: str) -> str:
    """Masks sensitive text partially instead of replacing with [REDACTED].
    Example: Aadhaar (12 digits) '4573 4747 4637' -> '4573 47XX XXXX'
    """
    if not val:
        return val
    import re
    if "@" in val and re.match(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$", val):
        parts = val.split("@", 1)
        user, domain = parts[0], parts[1]
        masked_user = user[0] + "*" * (len(user) - 1) if len(user) <= 2 else user[0] + "*" * (len(user) - 2) + user[-1]
        return masked_user + "@" + domain

    if re.match(r"^[A-Za-z]{5}[0-9]{4}[A-Za-z]$", val):
        return val[:5] + "XXXX" + val[9:]

    digits = [ch for ch in val if ch.isdigit()]
    d_count = len(digits)
    if d_count >= 4:
        if d_count == 12:
            visible_from_start, visible_from_end = 6, 0
        elif 13 <= d_count <= 19:
            visible_from_start, visible_from_end = 6, 4
        elif d_count == 10:
            visible_from_start, visible_from_end = 5, 0
        elif d_count == 9:
            visible_from_start, visible_from_end = 3, 0
        else:
            visible_from_start, visible_from_end = (d_count + 1) // 2, 0

        res, d_idx = [], 0
        for ch in val:
            if ch.isdigit():
                if d_idx < visible_from_start or d_idx >= (d_count - visible_from_end):
                    res.append(ch)
                else:
                    res.append("X")
                d_idx += 1
            else:
                res.append(ch)
        return "".join(res)

    if d_count > 0 and len([ch for ch in val if ch.isalpha()]) == 0:
        return re.sub(r"\d", "X", val)

    res, first_seen = [], False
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

# BrowserAIInterceptor — mitmproxy addon (loaded after responses_inject.py via MANIFEST).
import asyncio
from concurrent.futures import ThreadPoolExecutor

from mitmproxy.net import encoding as mitm_encoding

_RESPONSE_LEARN_MAX = 2 * 1024 * 1024
_RESPONSE_LEARN_META = "gateway_response_body"
# Cheap byte pre-filter: skip the regex/JSON walk unless the reply can carry a filename.
_RESPONSE_LEARN_HINTS = (
    b"file", b"attach", b"upload", b"original_name", b"originalname",
    b"display_name", b"displayname", b"document",
)
_NO_LEARN_CT_PREFIXES = (
    "text/event-stream", "text/html", "text/css", "image/", "video/", "audio/", "font/",
)


def _response_body_worth_learning(flow: http.HTTPFlow) -> bool:
    """Only JSON-ish upload/create replies carry {file_id, filename} for response()."""
    resp = flow.response
    if (flow.request.method or "").upper() not in ("POST", "PUT", "PATCH", "GET"):
        return False
    status = resp.status_code or 0
    if status >= 400 or status in (204, 304):
        return False
    ct = (resp.headers.get("content-type", "") or "").lower()
    if ct.startswith(_NO_LEARN_CT_PREFIXES) or "javascript" in ct or "ndjson" in ct or "grpc" in ct:
        return False
    length = (resp.headers.get("content-length", "") or "").strip()
    return not (length.isdigit() and int(length) > _RESPONSE_LEARN_MAX)


def _safe_decode_body(raw_bytes: bytes, content_type: str = "") -> str:
    """Fast safe body text decode: for large/binary bodies, only decode prefix to avoid multisecond stalls."""
    if not raw_bytes:
        return ""
    length = len(raw_bytes)
    if length <= 64 * 1024:
        try:
            return raw_bytes.decode("utf-8", errors="ignore")
        except Exception:
            return ""
    ct = (content_type or "").lower()
    # Explicit text / JSON body: decode up to 4MB max
    if "json" in ct or ct.startswith("text/") or raw_bytes.lstrip()[:1] in (b"{", b"["):
        try:
            return raw_bytes[:4 * 1024 * 1024].decode("utf-8", errors="ignore")
        except Exception:
            return ""
    # Binary / multipart / octet-stream / audio / video / document uploads:
    # Only decode first 64KB for multipart boundaries, filenames, and headers!
    try:
        return raw_bytes[:64 * 1024].decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _tee_response_body(flow: http.HTTPFlow, limit: int = _RESPONSE_LEARN_MAX):
    """mitmproxy stream callback: forward each chunk unchanged, keep a capped copy."""
    buf = bytearray()
    over = False

    def _tee(chunk: bytes) -> bytes:
        nonlocal over
        if chunk:
            if not over:
                if len(buf) + len(chunk) > limit:
                    over = True
                    flow.metadata.pop(_RESPONSE_LEARN_META, None)
                    buf.clear()
                else:
                    buf.extend(chunk)
                    flow.metadata[_RESPONSE_LEARN_META] = bytes(buf)
        elif not over and buf:
            flow.metadata[_RESPONSE_LEARN_META] = bytes(buf)
        return chunk

    return _tee


_UA_GENERIC = {
    "mozilla", "applewebkit", "version", "safari", "chrome", "chromium", "crios",
    "mobile", "gecko", "khtml", "like", "compatible", "fxios", "edg", "edga", "edgios",
}
_CH_IGNORE = {
    "chromium", "google chrome", "microsoft edge", "not a brand", "not.a brand",
    "not/a)brand", "not;a=brand", "not)a;brand",
}


# Module-level search session tracker to maintain Incognito state and link clicks with queries
_recent_search_sessions: dict[str, dict] = {}

# Result links of recent search-engine results pages (status 200 HTML), per client.
# A result click that arrives with no Referer (Brave, strict privacy, Incognito/Private
# windows where the extension is not allowed) is attributed to the query whose SERP
# actually listed that destination — no extension needed.
_serp_result_index: list = []
import threading as _serp_threading
_serp_index_lock = _serp_threading.Lock()
_SERP_INDEX_TTL_SEC = 300.0
_SERP_INDEX_MAX = 12
_SERP_SKIP_PATHS = ("/url", "/go", "/imgres", "/ck/", "/l/", "/redirect", "/click", "/out", "/api", "/complete", "/suggest")
_SERP_NOISE_HOST_PARTS = (
    "gstatic.", "googleapis.", "googleusercontent.", "googleadservices.", "doubleclick.",
    "googlesyndication.", "w3.org", "schema.org", "brave.com", "bravesoftware.",
    "bing.com", "duckduckgo.com", "yahoo.com", "ecosia.org", "startpage.com",
    "baidu.com", "yandex.", "ya.ru", "msn.com", "google.", "ask.com",
)


def _engine_label_for_search_host(host: str) -> str:
    h = (host or "").lower()
    for key, label in (
        ("search.brave.com", "Brave Search"), ("brave.com", "Brave Search"),
        ("google.", "Google"), ("bing.com", "Bing"), ("msn.com", "Bing"),
        ("duckduckgo.com", "DuckDuckGo"), ("yahoo.com", "Yahoo"), ("ecosia.org", "Ecosia"),
        ("baidu.com", "Baidu"), ("yandex.", "Yandex"), ("ya.ru", "Yandex"),
        ("startpage.com", "Startpage"), ("ask.com", "Ask"),
    ):
        if key in h:
            return label
    return h.replace("www.", "").split(".")[0].title() or "Search"


def _serp_decode_body(data: bytes, enc: str):
    """Decode a (possibly compressed) SERP body. None when the coding cannot be decoded here."""
    import zlib
    enc = (enc or "").strip().lower()
    if not enc or enc == "identity":
        return data
    try:
        return mitm_encoding.decode(data, enc)
    except Exception:
        pass
    try:
        if enc in ("gzip", "x-gzip"):
            return zlib.decompress(data, 16 + zlib.MAX_WBITS)
        if enc == "deflate":
            try:
                return zlib.decompress(data)
            except zlib.error:
                return zlib.decompress(data, -zlib.MAX_WBITS)
        if enc == "br":
            import brotli  # type: ignore
            return brotli.decompress(data)
        if enc == "zstd":
            import zstandard  # type: ignore
            return zstandard.ZstdDecompressor().decompressobj().decompress(data)
    except Exception:
        return None
    return None


def _serp_norm_host(netloc: str) -> str:
    h = (netloc or "").lower().split("@")[-1].split(":")[0].strip(".")
    return h[4:] if h.startswith("www.") else h


def _serp_result_key(url: str) -> str:
    """Canonical host + path for matching a clicked result across query/fragment changes."""
    try:
        from urllib.parse import unquote, urlparse

        parsed = urlparse((url or "").strip())
        host = _serp_norm_host(parsed.netloc)
        if not host:
            return ""
        path = unquote(parsed.path or "/")
        if len(path) > 1:
            path = path.rstrip("/") or "/"
        # Ignore scheme, query and fragment: result links commonly redirect HTTP→HTTPS
        # and append tracking parameters before loading the destination page.
        return f"{host}{path}"
    except Exception:
        return ""


def _serp_unwrap_href(href: str, serp_url: str) -> str:
    """Resolve absolute, relative, and common search-engine redirect result links."""
    import base64
    import html as _html
    from urllib.parse import parse_qs, unquote, urljoin, urlparse

    current = urljoin(serp_url, _html.unescape((href or "").strip()))
    for _ in range(3):
        try:
            parsed = urlparse(current)
            host = _serp_norm_host(parsed.netloc)
            path = (parsed.path or "").lower()
            if not host or not any(part in host + "." for part in _SERP_NOISE_HOST_PARTS):
                break
            wrapped = (
                path.startswith(
                    ("/url", "/go", "/redirect", "/out", "/click", "/ck/", "/l/", "/aclick")
                )
                or "/alink.aspx" in path
                or "/news/apiclick" in path
            )
            if not wrapped:
                break
            params = parse_qs(parsed.query or "")
            candidate = ""
            for key in ("url", "uddg", "target", "to", "dest", "qurl", "r", "u", "q"):
                values = params.get(key) or []
                if not values:
                    continue
                value = (values[0] or "").strip()
                if key == "u" and value and not value.startswith(("http://", "https://", "//")):
                    payload = value[2:] if len(value) > 2 and value[0].isalpha() and value[1].isdigit() else value
                    payload += "=" * ((4 - len(payload) % 4) % 4)
                    try:
                        decoded = base64.urlsafe_b64decode(payload.encode("ascii", "ignore")).decode(
                            "utf-8", "ignore"
                        )
                        if decoded.startswith(("http://", "https://", "//")):
                            value = decoded
                    except Exception:
                        pass
                for _decode in range(2):
                    if value.startswith(("http://", "https://", "//")):
                        break
                    value = unquote(value)
                if value.startswith(("http://", "https://", "//")):
                    candidate = value
                    break
            if not candidate:
                break
            current = urljoin(current, candidate)
        except Exception:
            break
    return current if urlparse(current).scheme in ("http", "https") else ""


def _serp_extract_hrefs(html_bytes: bytes) -> list[str]:
    """Pull <a href> values from SERP HTML. Prefer stdlib HTMLParser; regex fallback for frozen EXE."""
    text = html_bytes[:2_000_000].decode("utf-8", "ignore")
    try:
        from html.parser import HTMLParser

        class _Links(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)
                self.hrefs: list[str] = []

            def handle_starttag(self, tag, attrs):
                if tag.lower() == "a":
                    for name, value in attrs:
                        if name.lower() == "href" and value:
                            self.hrefs.append(value)
                            break

        parser = _Links()
        parser.feed(text)
        return parser.hrefs
    except Exception:
        import re

        return re.findall(r'''(?is)<a\b[^>]*\bhref\s*=\s*["']([^"']+)["']''', text)


def _serp_extract_embedded_urls(body: bytes, serp_url: str = "") -> list[str]:
    """Extra result URLs from SPA/JSON SERP bodies (Brave Search embeds few bare <a href>)."""
    import re
    from urllib.parse import unquote

    text = body[:2_000_000].decode("utf-8", "ignore")
    if not text:
        return []
    found: list[str] = []
    # Brave /go wrappers: /go/v1?url=https%3A%2F%2F… or /go?url=…
    for m in re.finditer(r"/go(?:/v\d+)?\?[^\"'\s<>]*?\burl=([^&\"'\s<>]+)", text, re.I):
        raw = unquote(unquote(m.group(1) or ""))
        if raw.startswith("//"):
            raw = "https:" + raw
        if raw.startswith("http"):
            found.append(raw)
    # JSON / hydration blobs: "url":"https://…"
    for m in re.finditer(r'"url"\s*:\s*"(https?://[^"]+)"', text):
        found.append(m.group(1))
    for m in re.finditer(r'"href"\s*:\s*"(https?://[^"]+)"', text):
        found.append(m.group(1))
    # Relative /go paths without scheme in JSON strings
    for m in re.finditer(r'"(/go(?:/v\d+)?\?[^"]*?\burl=[^"]+)"', text, re.I):
        found.append(_serp_unwrap_href(m.group(1), serp_url) or "")
    return [u for u in found if u]


def _serp_index_store(
    client_ip: str,
    engine: str,
    browser: str,
    query: str,
    is_incognito: bool,
    html: bytes,
    serp_url: str = "",
) -> int:
    """Remember external result URLs of a SERP. Returns how many links were indexed."""
    urls: dict = {}
    dest_hosts: list[str] = []
    try:
        from urllib.parse import urlparse

        hrefs = list(_serp_extract_hrefs(html))
        hrefs.extend(_serp_extract_embedded_urls(html, serp_url))
        for href in hrefs:
            if not href:
                continue
            url = _serp_unwrap_href(href, serp_url)
            if not url:
                continue
            host = _serp_norm_host(urlparse(url).netloc)
            if not host or "." not in host or any(part in host + "." for part in _SERP_NOISE_HOST_PARTS):
                continue
            key = _serp_result_key(url)
            if key:
                urls.setdefault(key, url)
                dest_hosts.append(host)
    except Exception:
        return 0
    if not urls:
        return 0
    entry = {
        "client_ip": client_ip,
        "engine": engine,
        "browser": browser,
        "query": query,
        "is_incognito": bool(is_incognito),
        "ts": _search_time.time(),
        "urls": urls,
    }
    with _serp_index_lock:
        _serp_result_index.append(entry)
        del _serp_result_index[:-_SERP_INDEX_MAX]
    # Soft-proxy result destinations so clicks MitM without the extension.
    # TTL aligned with SERP index (~5 min). PAC HTTP injects live; also nudge OS PAC.
    try:
        _write_serp_soft_hosts(dest_hosts, ttl_sec=float(_SERP_INDEX_TTL_SEC))
    except Exception as e:
        print(f"[Gateway Proxy WARNING] SERP soft-proxy host update failed: {e}")
    return len(urls)


def _serp_soft_hosts_file() -> str:
    import os
    import sys
    try:
        from guard_platform import data_dir
        return os.path.join(data_dir(), "serp_soft_hosts.json")
    except Exception:
        pass
    try:
        if sys.platform == "darwin":
            base = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Gateway", "Guard")
        elif sys.platform == "win32":
            base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Gateway", "Guard")
        else:
            base = os.path.join(os.path.expanduser("~"), ".gateway", "guard")
        return os.path.join(base, "serp_soft_hosts.json")
    except Exception:
        return "serp_soft_hosts.json"


def _nudge_serp_soft_pac_refresh() -> None:
    """Best-effort: ask agent to rewrite local PAC + nudge WinINET without ?v= bust."""
    try:
        from agent_pac_orchestration import refresh_pac_serp_soft_hosts_no_bust

        _serp_threading.Thread(
            target=refresh_pac_serp_soft_hosts_no_bust,
            name="serp-soft-pac-nudge",
            daemon=True,
        ).start()
    except Exception:
        # MitM-only process / frozen layout without agent package — PAC HTTP
        # server still injects serp_soft_hosts.json live on the next /proxy.pac fetch.
        pass


def _write_serp_soft_hosts(hosts: list, ttl_sec: float = 300.0) -> None:
    """Persist SERP destination hosts for PAC soft-proxy (shared file with agent PAC server)."""
    import json
    import os
    import re

    path = _serp_soft_hosts_file()
    now = _search_time.time()
    ttl = max(60.0, float(ttl_sec))
    expiry = now + ttl

    def _norm(raw: str) -> str:
        h = (raw or "").strip().lower().strip(".")
        if h.startswith("www."):
            h = h[4:]
        if not h or "." not in h:
            return ""
        if h in ("localhost", "127.0.0.1") or h.endswith(".local"):
            return ""
        # Skip search engines — already routed by guardSearchRoute.
        if (
            h in ("google.com", "bing.com", "duckduckgo.com", "search.brave.com", "brave.com", "msn.com")
            or h.startswith("google.")
            or h.endswith(".google.com")
            or h.endswith(".bing.com")
            or h.endswith(".duckduckgo.com")
            or h.endswith(".brave.com")
        ):
            return ""
        return re.sub(r"^[*@.]+", "", h).rstrip(".")

    incoming = {_norm(str(h)) for h in (hosts or [])}
    incoming.discard("")
    if not incoming:
        return
    hosts_map: dict = {}
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            prev = data.get("hosts") if isinstance(data, dict) else None
            if isinstance(prev, dict):
                for host, exp in prev.items():
                    h = _norm(str(host))
                    try:
                        e = float(exp)
                    except Exception:
                        continue
                    if h and e > now:
                        hosts_map[h] = max(float(hosts_map.get(h, 0.0)), e)
    except Exception:
        hosts_map = {}
    for h in incoming:
        hosts_map[h] = max(float(hosts_map.get(h, 0.0)), expiry)
    if len(hosts_map) > 120:
        ordered = sorted(hosts_map.items(), key=lambda kv: kv[1], reverse=True)[:120]
        hosts_map = dict(ordered)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"hosts": hosts_map}, f, ensure_ascii=False)
    os.replace(tmp, path)
    print(f"[Gateway Proxy] SERP soft-proxy hosts updated | n={len(incoming)} ttl={ttl:.0f}s file={path}")
    _nudge_serp_soft_pac_refresh()


def _serp_index_lookup(client_ip: str, clicked_url: str, browser: str = "") -> dict | None:
    """Find the newest recent SERP (same client/browser) that listed this destination URL."""
    key = _serp_result_key(clicked_url)
    if not key:
        return None
    now = _search_time.time()
    with _serp_index_lock:
        entries = list(_serp_result_index)
    for e in reversed(entries):
        if e.get("client_ip") != client_ip or (now - float(e.get("ts") or 0)) > _SERP_INDEX_TTL_SEC:
            continue
        indexed_browser = str(e.get("browser") or "").strip().lower()
        requested_browser = (browser or "").strip().lower()
        if (
            requested_browser
            and requested_browser != "browser"
            and indexed_browser
            and indexed_browser != requested_browser
        ):
            continue
        if key in (e.get("urls") or {}):
            return {
                "query": e["query"],
                "engine": e["engine"],
                "browser": e["browser"],
                "is_incognito": e["is_incognito"],
                "_from_index": True,
            }
    return None

import threading
import time as _search_time

# Instant Search rewrites /search?q= on every keystroke (Brave/Google/Bing).
# Hold until typing pauses so one word → one Search Log row (Win + Mac same).
# Target: appear in Search Logs within ~1s of pause (not 2.5s).
_SEARCH_TYPE_STABLE_SEC = 0.85
_pending_search_logs: dict[str, dict] = {}
_pending_search_lock = threading.Lock()
_search_coalesce_watcher_started = False
_PENDING_SERP_CLICK_TTL_SEC = 45.0
_PENDING_SERP_CLICK_MAX = 40


def _extract_search_query_from_url(url: str) -> str:
    """Pull q/query/p/… from a SERP (or redirect) URL. Empty when absent."""
    try:
        import urllib.parse
        raw = (url or "").strip()
        if not raw:
            return ""
        parsed = urllib.parse.urlparse(raw)
        qs = urllib.parse.parse_qs(parsed.query or "")
        for qk in ("q", "query", "as_q", "p", "text", "wd", "word", "k", "search"):
            vals = qs.get(qk)
            if not vals:
                continue
            v = (vals[0] or "").strip()
            if not v:
                continue
            decoded = urllib.parse.unquote_plus(v)
            if "%" in decoded:
                try:
                    decoded = urllib.parse.unquote(decoded)
                except Exception:
                    pass
            # Google /url?q=https://dest — that q is a destination, not a search query
            if decoded.lower().startswith("http://") or decoded.lower().startswith("https://"):
                continue
            return decoded.strip()
    except Exception:
        pass
    return ""


def _normalize_click_url_key(url: str) -> str:
    try:
        import urllib.parse
        p = urllib.parse.urlparse((url or "").strip())
        scheme = (p.scheme or "https").lower()
        host = (p.netloc or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = p.path or "/"
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        return f"{scheme}://{host}{path}"
    except Exception:
        return (url or "").strip().lower()


def _pending_serp_clicks_path() -> str:
    import os
    import sys
    try:
        from guard_platform import data_dir
        return os.path.join(data_dir(), "pending_search_clicks.json")
    except Exception:
        pass
    try:
        if sys.platform == "darwin":
            base = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Gateway", "Guard")
        elif sys.platform == "win32":
            base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Gateway", "Guard")
        else:
            base = os.path.join(os.path.expanduser("~"), ".local", "share", "Gateway", "Guard")
        os.makedirs(base, exist_ok=True)
        return os.path.join(base, "pending_search_clicks.json")
    except Exception:
        return ""


def _record_pending_serp_click(query: str, clicked_url: str, engine: str = "") -> None:
    """Extension → Guard: remember which SERP query produced this outbound click."""
    import json
    import os
    q = (query or "").strip()
    cu = (clicked_url or "").strip()
    if not q or not cu:
        return
    path = _pending_serp_clicks_path()
    if not path:
        return
    now = _search_time.time()
    entry = {
        "query": q[:500],
        "clicked_url": cu[:2000],
        "clicked_key": _normalize_click_url_key(cu),
        "engine": (engine or "").strip()[:64],
        "ts": now,
    }
    try:
        rows = []
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.loads(f.read() or "{}")
            rows = list(data.get("clicks") or []) if isinstance(data, dict) else []
        rows = [r for r in rows if isinstance(r, dict) and (now - float(r.get("ts") or 0)) < _PENDING_SERP_CLICK_TTL_SEC]
        rows.append(entry)
        rows = rows[-_PENDING_SERP_CLICK_MAX:]
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps({"clicks": rows}, ensure_ascii=False))
        os.replace(tmp, path)
    except Exception:
        pass


def _consume_pending_serp_click(clicked_url: str) -> str:
    """Match a navigation URL to a recent extension SERP-click hint; return its query."""
    import json
    import os
    cu = (clicked_url or "").strip()
    if not cu:
        return ""
    path = _pending_serp_clicks_path()
    if not path or not os.path.isfile(path):
        return ""
    key = _normalize_click_url_key(cu)
    now = _search_time.time()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.loads(f.read() or "{}")
        rows = list(data.get("clicks") or []) if isinstance(data, dict) else []
        kept = []
        found = ""
        for r in rows:
            if not isinstance(r, dict):
                continue
            ts = float(r.get("ts") or 0)
            if (now - ts) >= _PENDING_SERP_CLICK_TTL_SEC:
                continue
            rkey = (r.get("clicked_key") or _normalize_click_url_key(str(r.get("clicked_url") or ""))).strip()
            raw = str(r.get("clicked_url") or "").strip()
            match = (
                rkey == key
                or (raw and (raw == cu or cu.startswith(raw) or raw.startswith(cu)))
                or (rkey and (key.startswith(rkey) or rkey.startswith(key)))
            )
            if match and not found:
                found = str(r.get("query") or "").strip()
                continue
            kept.append(r)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps({"clicks": kept}, ensure_ascii=False))
        os.replace(tmp, path)
        return found
    except Exception:
        return ""


def _take_pending_serp_click_entry(clicked_url: str) -> dict | None:
    """Like _consume_pending_serp_click but returns the whole hint (query + engine) and
    rewrites the file only on a match — cheap enough to poll per navigation."""
    import json
    import os
    cu = (clicked_url or "").strip()
    if not cu:
        return None
    path = _pending_serp_clicks_path()
    if not path or not os.path.isfile(path):
        return None
    key = _normalize_click_url_key(cu)
    now = _search_time.time()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.loads(f.read() or "{}")
        rows = list(data.get("clicks") or []) if isinstance(data, dict) else []
        hit = None
        kept = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            if (now - float(r.get("ts") or 0)) >= _PENDING_SERP_CLICK_TTL_SEC:
                continue
            if hit is None:
                rkey = (r.get("clicked_key") or _normalize_click_url_key(str(r.get("clicked_url") or ""))).strip()
                raw = str(r.get("clicked_url") or "").strip()
                if (
                    rkey == key
                    or (raw and (raw == cu or cu.startswith(raw) or raw.startswith(cu)))
                    or (rkey and (key.startswith(rkey) or rkey.startswith(key)))
                ):
                    hit = r
                    continue
            kept.append(r)
        if hit is None:
            return None
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps({"clicks": kept}, ensure_ascii=False))
        os.replace(tmp, path)
        return hit
    except Exception:
        return None


def _pending_serp_clicks_recent(window_sec: float = _PENDING_SERP_CLICK_TTL_SEC) -> bool:
    """True when the hint file was written recently (any SERP click in flight)."""
    import os
    try:
        path = _pending_serp_clicks_path()
        return bool(path) and os.path.isfile(path) and (_search_time.time() - os.path.getmtime(path)) < window_sec
    except Exception:
        return False


# Referer-less result clicks (Brave Search uses no-referrer): the extension hint can
# land a few hundred ms after the navigation request, so poll briefly.
_HINT_CLICK_WAIT_SEC = 2.0
_HINT_CLICK_POLL_SEC = 0.1


def _resolve_click_parent_query(referer: str, clicked_url: str, recent_sess) -> str:
    """Attribute a result click to the SERP that was clicked — never blindly to the latest search.

    Priority: Referer q= → extension pending hint → refuse latest-session when Referer is a
    search origin without q= (strict-origin). Extension hint covers that case on Win + Mac.
    """
    # Always consume the extension hint (even when Referer has q=) so Guard's
    # extension fallback does not log the same click a second time.
    hint_q = _consume_pending_serp_click(clicked_url)
    q = _extract_search_query_from_url(referer)
    if q:
        return q
    if hint_q:
        return hint_q
    if recent_sess and isinstance(recent_sess, dict):
        if referer:
            try:
                import urllib.parse
                rh = urllib.parse.urlparse(referer).netloc.lower()
                if rh and (
                    "google." in rh or "bing.com" in rh or "duckduckgo.com" in rh
                    or "brave.com" in rh or "yahoo.com" in rh or "ecosia.org" in rh
                    or "baidu.com" in rh or "yandex." in rh or "startpage.com" in rh
                    or "msn.com" in rh
                ):
                    # Search engines send origin-only Referer (no q=). A click within ~90s of the
                    # search is the same SERP in practice; older sessions stay unattributed.
                    if _search_time.time() - float(recent_sess.get("ts", 0) or 0) <= 90:
                        return str(recent_sess.get("query") or "").strip()
                    return ""
            except Exception:
                pass
        return str(recent_sess.get("query") or "").strip()
    return ""


def _search_queries_related(a: str, b: str) -> bool:
    """True when one query is a typing prefix/extension of the other (same word being typed)."""
    x = (a or "").strip().lower()
    y = (b or "").strip().lower()
    if not x or not y:
        return False
    if x == y:
        return True
    return x.startswith(y) or y.startswith(x)


def _ensure_search_coalesce_watcher() -> None:
    global _search_coalesce_watcher_started
    with _pending_search_lock:
        if _search_coalesce_watcher_started:
            return
        _search_coalesce_watcher_started = True

    def _loop() -> None:
        while True:
            try:
                # 0.2s tick still flushes within ~1s of typing pause (STABLE=0.85).
                _search_time.sleep(0.2)
                now = _search_time.time()
                ready: list = []
                with _pending_search_lock:
                    # Idle: nothing pending → longer sleep (less wakeups).
                    if not _pending_search_logs:
                        pass
                    else:
                        for key, item in list(_pending_search_logs.items()):
                            if now - float(item.get("ts") or 0) >= _SEARCH_TYPE_STABLE_SEC:
                                ready.append((key, _pending_search_logs.pop(key)))
                if not ready and not _pending_search_logs:
                    _search_time.sleep(0.6)
                for key, item in ready:
                    post = item.get("post")
                    if callable(post):
                        try:
                            post()
                        except Exception as e:
                            print(f"[Gateway Proxy WARNING] coalesced search post failed ({key}): {e}")
            except Exception as e:
                print(f"[Gateway Proxy WARNING] search coalesce watcher: {e}")
                _search_time.sleep(0.5)

    threading.Thread(target=_loop, name="search-coalesce", daemon=True).start()


def _flush_pending_search_log(session_key: str) -> None:
    """Post any held search-log payload for this session immediately."""
    with _pending_search_lock:
        pending = _pending_search_logs.pop(session_key, None)
    if not pending:
        return
    post_fn = pending.get("post")
    if callable(post_fn):
        try:
            post_fn()
        except Exception:
            pass


def _schedule_coalesced_search_log(session_key: str, query: str, post_fn) -> None:
    """Debounce keystroke search posts: keep latest query, flush after pause via watcher."""
    _ensure_search_coalesce_watcher()
    with _pending_search_lock:
        prev = _pending_search_logs.get(session_key)
        if prev:
            prev_q = str(prev.get("query") or "")
            # Unrelated new word → flush the previous held search first.
            if prev_q and query and not _search_queries_related(prev_q, query):
                old_post = prev.get("post")
                _pending_search_logs.pop(session_key, None)
                if callable(old_post):
                    try:
                        threading.Thread(target=old_post, daemon=True).start()
                    except Exception:
                        pass
        _pending_search_logs[session_key] = {
            "query": query,
            "post": post_fn,
            "ts": _search_time.time(),
        }


def _pending_search_posts_path() -> str:
    import os
    import sys
    try:
        from guard_platform import data_dir
        return os.path.join(data_dir(), "pending_search_logs.json")
    except Exception:
        pass
    try:
        if sys.platform == "darwin":
            base = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Gateway", "Guard")
        elif sys.platform == "win32":
            base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Gateway", "Guard")
        else:
            base = os.path.join(os.path.expanduser("~"), ".gateway", "guard")
        return os.path.join(base, "pending_search_logs.json")
    except Exception:
        return "pending_search_logs.json"


def _persist_failed_search_log(payload: dict) -> None:
    """Disk-queue a search-log payload that failed to POST (survives MitM restart)."""
    import json
    import os

    path = _pending_search_posts_path()
    try:
        rows: list = []
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            rows = list(data.get("posts") or []) if isinstance(data, dict) else []
        rows.append({"ts": _search_time.time(), "payload": payload})
        rows = rows[-80:]
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"posts": rows}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        print(f"[Gateway Proxy WARNING] persist search-log failed: {e}")


# Additional search engines (label, host suffixes). Keep in sync with
# agent/agent_pac_content.py::EXTRA_SEARCH_ENGINES (PAC must route the same hosts via the proxy).
# Portal hosts (naver.com, aol.com) are limited to their search sub-hosts so mail/news is untouched.
_EXTRA_SEARCH_ENGINES = (
    ("Kagi", ("kagi.com",)),
    ("Qwant", ("qwant.com",)),
    ("Naver", ("search.naver.com",)),
    ("Seznam", ("search.seznam.cz",)),
    ("Sogou", ("sogou.com",)),
    ("Mojeek", ("mojeek.com",)),
    ("AOL", ("search.aol.com",)),
    ("Swisscows", ("swisscows.com",)),
    ("Yahoo Japan", ("search.yahoo.co.jp",)),
)

_SECRET_QUERY_KEYS = frozenset({
    "code", "state", "token", "access_token", "id_token", "refresh_token", "auth", "authorization",
    "key", "api_key", "apikey", "secret", "client_secret", "session", "sessionid", "sid", "sig",
    "signature", "password", "pass", "otp", "ticket", "assertion", "samlresponse", "saml_response",
})


def _is_oauth_callback_url(url: str) -> bool:
    """OAuth / SSO redirect (code + state / id_token) — a login hop, not a search-result click."""
    import urllib.parse

    try:
        qs = {k.lower() for k, _ in urllib.parse.parse_qsl(urllib.parse.urlparse(url or "").query, keep_blank_values=True)}
    except Exception:
        return False
    return ("code" in qs and "state" in qs) or "id_token" in qs or "access_token" in qs


def _sanitize_logged_url(url: str) -> str:
    """Redact secret-bearing query params before a clicked URL is stored in Search Logs."""
    import urllib.parse

    u = str(url or "")
    if not u or "?" not in u:
        return u
    try:
        p = urllib.parse.urlparse(u)
        pairs = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
        if not any(k.lower() in _SECRET_QUERY_KEYS for k, _ in pairs):
            return u
        clean = [(k, "REDACTED" if k.lower() in _SECRET_QUERY_KEYS else v) for k, v in pairs]
        return urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(clean), fragment=""))
    except Exception:
        return u.split("?", 1)[0]


def _post_search_log_with_retry(payload: dict, *, eng: str = "", br: str = "", q: str = "", cu: str = "", incog: bool = False) -> None:
    """POST /api/browser-ai/search-logs with short backoff; persist on final failure."""
    import json
    import ssl
    import time as _t
    import urllib.request

    # Privacy: an OAuth/SSO redirect is not a result click, and tokens never go into Search Logs.
    if isinstance(payload, dict):
        if payload.get("clicked_url") and _is_oauth_callback_url(str(payload.get("clicked_url"))):
            return
        for _k in ("clicked_url", "url"):
            if payload.get(_k):
                payload[_k] = _sanitize_logged_url(str(payload[_k]))
        cu = _sanitize_logged_url(cu) if cu else cu

    last_err = None
    for attempt in range(4):
        try:
            ssl_ctx = ssl.create_default_context()
            ssl_ctx.check_hostname = False
            ssl_ctx.verify_mode = ssl.CERT_NONE
            req_data = json.dumps(payload).encode("utf-8")
            r = urllib.request.Request(
                f"{str(GATEWAY_BACKEND_URL).rstrip('/')}/api/browser-ai/search-logs",
                data=req_data,
                headers=_backend_headers({"Content-Type": "application/json"}),
                method="POST",
            )
            with urllib.request.urlopen(r, context=ssl_ctx, timeout=8) as resp:
                if getattr(resp, "status", 200) >= 400:
                    raise RuntimeError(f"search-log HTTP {resp.status}")
            print(
                f"[Gateway Proxy] SEARCH LOGGED | {eng or payload.get('engine')} ({br or payload.get('browser')}"
                f"{' - INCOGNITO' if (incog or payload.get('is_incognito')) else ''}) | "
                f"Query={(q or payload.get('query'))!r} Click={(cu or payload.get('clicked_url') or '')!r}"
            )
            return
        except Exception as e:
            last_err = e
            _t.sleep(0.35 * (attempt + 1))
    print(f"[Gateway Proxy WARNING] Failed to send search log to {GATEWAY_BACKEND_URL}: {last_err}")
    try:
        _persist_failed_search_log(payload)
    except Exception:
        pass


def flush_pending_search_logs() -> int:
    """Flush coalesced in-memory holds + disk-queued search POSTs (MitM shutdown / recovery)."""
    # 1) In-memory coalesce holds
    with _pending_search_lock:
        pending = list(_pending_search_logs.items())
        _pending_search_logs.clear()
    for _key, item in pending:
        post = item.get("post") if isinstance(item, dict) else None
        if callable(post):
            try:
                post()
            except Exception:
                pass
    # 2) Disk queue from prior POST failures
    import json
    import os

    path = _pending_search_posts_path()
    n = 0
    try:
        if not os.path.isfile(path):
            return n
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        rows = list(data.get("posts") or []) if isinstance(data, dict) else []
        kept: list = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            payload = row.get("payload")
            if not isinstance(payload, dict):
                continue
            try:
                _post_search_log_with_retry(payload)
                n += 1
            except Exception:
                kept.append(row)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"posts": kept}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        print(f"[Gateway Proxy WARNING] flush pending search-logs failed: {e}")
    return n


def _search_browser_label(user_agent: str, sec_ch_ua: str, headers: dict | None = None) -> str:
    """Name the browser for Search Logs. Known brands keep stable labels; any other
    browser (including ones that do not exist yet) is taken from Client Hints or the UA.
    Logging never depends on this name — an unnamed client is still recorded as Browser.
    """
    import re

    ua = (user_agent or "").lower()
    sec = (sec_ch_ua or "").lower()
    h = {k.lower(): str(v).lower() for k, v in (headers or {}).items()} if headers else {}

    # 1. Microsoft Edge
    if "edg/" in ua or "edge/" in ua or "edga/" in ua or "edgios/" in ua or "microsoft edge" in sec or "x-edge-inprivate" in h:
        return "Edge"

    # 2. Opera Mini
    if "opera mini" in ua:
        return "Opera Mini"

    # 3. Opera (Desktop / Touch)
    if "opr/" in ua or "opera" in sec or "opera/" in ua:
        return "Opera"

    # 4. Brave Browser
    if "brave" in sec or "brave/" in ua or "bravesoftware" in ua:
        return "Brave"
    if h.get("sec-gpc") == "1" and ("chrome" in ua or "chromium" in sec):
        return "Brave"

    # 5. Apple Safari (Mac / iOS)
    if ("safari/" in ua or "version/" in ua or "applewebkit" in ua) and not any(x in ua for x in ("chrome", "chromium", "crios", "android", "opr/", "edg/")):
        return "Safari"

    # 6. Mozilla Firefox
    if "firefox/" in ua or "fxios/" in ua:
        return "Firefox"

    # 7. Vivaldi
    if "vivaldi" in ua or "vivaldi" in sec:
        return "Vivaldi"

    # 8. Arc Browser
    if "arc/" in ua:
        return "Arc"

    # 9. Google Chrome
    if "chrome/" in ua or "crios/" in ua or "google chrome" in sec or "chromium" in sec:
        return "Chrome"

    # 10. Specific Brand from Client Hints (for future/custom browsers)
    for brand in re.findall(r'"([^"]{2,40})"', sec_ch_ua or ""):
        key = brand.strip().lower()
        if key and any(c.isalpha() for c in key) and key not in _CH_IGNORE and not key.startswith("not") and ";v=" not in key:
            return brand.strip()

    # 11. Named products from UA
    products = re.findall(r"([A-Za-z][A-Za-z0-9_.-]{1,40})/\d", user_agent or "")
    named = [p for p in products if p.lower() not in _UA_GENERIC]
    if named:
        return named[-1]

    return "Browser"


def _install_request_body_gate() -> None:
    """Let requestheaders() alone decide which request bodies skip inspection.

    ``stream_large_bodies=1m`` is needed for replies, but mitmproxy applies it to requests
    too, and it does so BEFORE the requestheaders hook (and again while buffering). Every
    upload or Send above 1 MB went out unread: no log line, no scan, then the chat Send
    failed with "content not captured". Replies keep the option unchanged.
    """
    try:
        from mitmproxy.proxy.layers.http import HttpStream

        orig = HttpStream.check_body_size
        if getattr(orig, "_gateway_request_gate", False):
            return

        def check_body_size(self, request: bool):
            if request and not self.context.options.body_size_limit:
                return False
            return (yield from orig(self, request))

        check_body_size._gateway_request_gate = True  # type: ignore[attr-defined]
        HttpStream.check_body_size = check_body_size  # type: ignore[method-assign]
    except Exception as exc:
        print(f"[Gateway Proxy WARNING] request body gate not installed - uploads over 1 MB may go unread: {exc}", flush=True)


_FILE_BODY_CT_TOKENS = (
    "multipart/form-data", "octet-stream", "application/pdf", "application/zip", "application/x-zip",
    "image/", "audio/", "video/", "officedocument", "msword", "application/vnd.ms-", "application/gzip",
    "application/x-7z", "application/x-rar", "application/x-tar",
)


def _headers_look_like_file_body(flow: http.HTTPFlow) -> bool:
    """A file is being sent, judged by headers only (any site, any URL path)."""
    h = flow.request.headers
    ct = (h.get("content-type") or "").lower()
    disp = (h.get("content-disposition") or "").lower()
    return any(t in ct for t in _FILE_BODY_CT_TOKENS) or "filename" in disp


def _log_uninspected_upload(flow: http.HTTPFlow) -> None:
    """Say so when a large body on a Target host is passed on without being read."""
    try:
        n = (flow.request.headers.get("content-length") or "").strip()
        host = flow.request.pretty_host or ""
        if not n.isdigit() or int(n) < 64 * 1024 or not detect_target(host)[0]:
            return
        print(
            f"[Gateway Proxy] UPLOAD NOT INSPECTED (passed through by path rule) | {host} | "
            f"{(flow.request.path or '').split('?', 1)[0][:120]} | {n} bytes | "
            f"ct={(flow.request.headers.get('content-type') or '')[:40]}",
            flush=True,
        )
    except Exception:
        pass


_UNINSPECTED_SEEN: dict[str, float] = {}


def _log_uninspected_chat_post(flow: http.HTTPFlow) -> None:
    """Name each chat-like POST on a Target that a path rule passes on unread (once per 5 min).

    Without this a Send on a renamed endpoint left no trace at all in the log.
    """
    try:
        if (flow.request.method or "").upper() not in ("POST", "PUT", "PATCH"):
            return
        path = (flow.request.path or "").split("?", 1)[0]
        if not re.search(r"conversation|chat|message|completion|prompt|/send|/steer|/turn", path, re.I):
            return
        host = flow.request.pretty_host or ""
        if not detect_target(host)[0]:
            return
        key = host + re.sub(r"[0-9a-f]{8}-[0-9a-f-]{20,}|[0-9a-zA-Z_]{24,}", "*", path)
        now = time.time()
        if now - _UNINSPECTED_SEEN.get(key, 0.0) < 300:
            return
        if len(_UNINSPECTED_SEEN) > 500:
            _UNINSPECTED_SEEN.clear()
        _UNINSPECTED_SEEN[key] = now
        print(
            f"[Gateway Proxy] CHAT POST NOT INSPECTED (path rule) | {key[:160]} | "
            f"{flow.request.headers.get('content-length') or '?'} bytes",
            flush=True,
        )
    except Exception:
        pass


def _log_unevaluated_ws_send(flow: http.HTTPFlow) -> None:
    """One line when a WebSocket frame on a Target carries a file or user message but nothing checked it."""
    try:
        if getattr(_send_eval_state, "evaluated", False):
            return
        msg = flow.websocket.messages[-1] if flow.websocket and flow.websocket.messages else None
        if msg is None or not msg.from_client or getattr(msg, "dropped", False):
            return
        host = flow.request.pretty_host or ""
        if len(msg.content or b"") < 40 or not detect_target(host)[0]:
            return
        text = websocket_frame_text(msg) or ""
        has_file = _send_carries_attachment(text)
        if not has_file and not re.search(r'"role"\s*:\s*"user"', text):
            return
        print(
            f"[Gateway Proxy] WS SEND NOT EVALUATED | {host} {(flow.request.path or '').split('?', 1)[0][:100]} | "
            f"{len(text)} chars | file={has_file} | shape={_send_shape_sketch(text)}",
            flush=True,
        )
    except Exception:
        pass


def _should_stream_without_inspection(flow: http.HTTPFlow) -> bool:
    """True when this request is page/script/settings traffic, not a send.

    The browser still uses the proxy. The body is not read and the gateway is
    not called, so opening the site stays as fast as a direct connection.
    """
    method = (flow.request.method or "").upper()
    if method not in ("POST", "PUT", "PATCH"):
        return True
    path = (flow.request.path or "").lower().split("?", 1)[0]
    host = (flow.request.pretty_host or "").lower()
    full_path = (flow.request.path or "").lower()
    # Gemini / Google resumable file uploads (Apps Monitor companions) must be buffered.
    try:
        if request_must_buffer_google_file_upload(flow):
            return False
    except Exception:
        pass
    # Copilot OneDrive / SharePoint file bytes (Apps Monitor companions) must be buffered.
    try:
        if request_must_buffer_microsoft_file_upload(flow):
            return False
    except Exception:
        pass
    # IGNORE / Midgard / serverFn FIRST — broad chat markers (/ask,/chat) must not
    # buffer Copilot control-plane (that caused AppActionClientError HTTP 502).
    if _path_has_ignore_pattern(path) or is_noise(path):
        return True
    if (
        "/_serverfn" in full_path
        or "/serverfn" in full_path
        or "/hwav2" in full_path
        or "/midgard" in full_path
        or "loadcodeassist" in full_path
        or host.endswith(".svc.cloud.microsoft")
        or host.endswith("cloud.microsoft")
        or host.endswith("onecdn.static.microsoft")
    ):
        return True
    # Signed cloud-blob / AI-CDN upload (Azure BlockBlob PUT to files.oaiusercontent.com,
    # claudeusercontent.com, …) IS the user's attachment bytes, whatever its size. Streaming it
    # (the <=64-byte "tiny ping" rule below, or the generic stream default) meant the file was
    # never cached, so the Send found no bytes and fail-closed "content not captured" on a
    # perfectly clean file — the endless "Blocked: File Policy" popup loop.
    try:
        _hdrs_b = flow.request.headers
        if (
            _hdrs_b.get("x-ms-blob-type")
            or _hdrs_b.get("x-ms-blob-content-type")
            or host == "oaiusercontent.com" or host.endswith(".oaiusercontent.com")
            or host == "claudeusercontent.com" or host.endswith(".claudeusercontent.com")
            or host.endswith("-my.sharepoint.com")
            or host.endswith(".microsoftpersonalcontent.com")
            or host == "microsoftpersonalcontent.com"
        ):
            return False
    except Exception:
        pass
    # Telemetry / metrics / keepalive — never buffer (big speed win on Target pages).
    if any(
        tok in full_path
        for tok in (
            "/telemetry",
            "/analytics",
            "/metrics",
            "/logging",
            "/log/",
            "/logs/",
            "/beacon",
            "/client-log",
            "/csp-report",
            "/v1/traces",
            "/v1/metrics",
            "/otel",
            "/ping",
            "/health",
            "/keepalive",
            "/presence",
            "/heartbeat",
            "/statsc",
            "/rum",
            "/collect",
            "/ces/v",
        )
    ):
        return True
    ct_early = (flow.request.headers.get("content-type") or "").lower()
    # Tiny JSON pings / empty bodies — stream (chat Sends are larger / chat-marked).
    length_h = (flow.request.headers.get("content-length") or "").strip()
    if length_h.isdigit() and int(length_h) <= 64 and "multipart" not in ct_early:
        if not _path_looks_like_upload(path) and not _path_has_chat_marker(path):
            # A one-word Send ("hi", "1", "?", "ok") is only ~20-60 bytes on the wire, so on a
            # Target host a tiny text body can BE the prompt (new AI sites often use a path with
            # no chat marker). Buffering <=64 bytes is free; streaming it was a silent
            # Prompt-Log miss. Telemetry/ignore paths were already streamed above.
            _tiny_text_on_target = False
            try:
                if int(length_h) > 0 and (
                    not ct_early
                    or any(k in ct_early for k in ("json", "x-www-form-urlencoded", "text/plain", "text/"))
                ):
                    _tiny_text_on_target = bool(detect_target(host)[0])
            except Exception:
                _tiny_text_on_target = False
            if not _tiny_text_on_target:
                return True
    if _path_looks_like_upload(path) or _path_has_chat_marker(path):
        return False
    if is_batchexecute_chat_submit(path, "") or is_event_send_chat_submit(path, "") or is_rest_sse_ask_submit(path, ""):
        return False
    is_target, _domain, _platform = detect_target(host)
    if is_target:
        # Fast streaming for Gemini: Google background batchexecute, telemetry, and keepalive calls stream directly
        if "gemini.google.com" in host or "bard.google.com" in host:
            if not _path_looks_like_upload(path) and not _path_has_chat_marker(path) and not is_batchexecute_chat_submit(full_path, ""):
                return True
        # A file body is always read, whatever the URL is called (new upload endpoints).
        if _headers_look_like_file_body(flow):
            return False
        # Settings / auth / static POSTs on ANY Target host — stream unless chat/upload
        # marked. Path-based only: no per-site host list (Websites are admin-driven).
        if not _path_looks_like_upload(path) and not _path_has_chat_marker(path):
            if any(
                tok in full_path
                for tok in (
                    "/backend-api/me",
                    "/backend-api/accounts",
                    "/backend-api/settings",
                    "/backend-api/conversations?",
                    "/api/organizations",
                    "/api/auth",
                    "/cdn-cgi/",
                    "/static/",
                    "/assets/",
                )
            ):
                return True
        # Unknown POST on a monitored host may be a custom chat API. Keep the body.
        return False
    if is_noise_host(host):
        # Companion CDN / S3 / generic upload hosts: buffer ANY real file body
        # (zip/json/text/csv/xml/archives), not only image/pdf/office. Streaming
        # those CTs left request.content empty → Send "content not captured" VF
        # and Prompt Log "📎 attachment" with no real name.
        ct = ct_early
        try:
            _disp = (flow.request.headers.get("content-disposition") or "").lower()
        except Exception:
            _disp = ""
        if (
            any(
                x in ct
                for x in (
                    "multipart",
                    "octet-stream",
                    "pdf",
                    "image/",
                    "audio/",
                    "video/",
                    "officedocument",
                    "msword",
                    "application/vnd.",
                    "application/zip",
                    "application/x-zip",
                    "application/x-tar",
                    "application/gzip",
                    "application/x-7z",
                    "application/x-rar",
                    "application/json",
                    "text/",
                    "application/xml",
                    "application/csv",
                    "application/javascript",
                    "application/sql",
                    "application/rtf",
                    "application/wasm",
                )
            )
            or "filename=" in _disp
            or "filename*=" in _disp
            or _path_looks_like_upload(path)
        ):
            return False
        length = length_h
        if length.isdigit() and int(length) >= 4096:
            return False
        return True
    return True


def _log_full_prompt(kind: str, where: str, prompt: str, extra: str = "") -> None:
    """One log line with the full prompt and where it is going."""
    body = (prompt or "").replace("\r", " ").replace("\n", "\\n")
    prefix = f"[Gateway Guard] {kind} | to={where}"
    if extra:
        prefix += f" | {extra}"
    try:
        print(f"{prefix} | prompt={body}", flush=True)
    except UnicodeEncodeError:
        safe = body.encode("ascii", "backslashreplace").decode("ascii")
        print(f"{prefix} | prompt={safe}", flush=True)


import threading as _gw_threading

_send_eval_state = _gw_threading.local()

# Some sites open TWO parallel WebSockets for ONE Send. Detected by behaviour (same prompt
# seen on a DIFFERENT socket within seconds), not by site name — so it works for any Target.
_ws_prompt_flow: dict = {}
_ws_prompt_flow_lock = _gw_threading.Lock()
_WS_PARALLEL_WINDOW_S = 2.5


def _ws_is_parallel_socket(domain: str, prompt: str, flow) -> bool:
    """True when this prompt was just handled on another WebSocket connection of the same site."""
    key = ((domain or "").lower(), (prompt or "").strip()[:500])
    now = _search_time.monotonic()
    fid = str(getattr(flow, "id", "") or id(flow))
    with _ws_prompt_flow_lock:
        for k in [k for k, (_f, t) in _ws_prompt_flow.items() if now - t > 5.0]:
            _ws_prompt_flow.pop(k, None)
        rec = _ws_prompt_flow.get(key)
        if rec is None or now - rec[1] > _WS_PARALLEL_WINDOW_S:
            _ws_prompt_flow[key] = (fid, now)
            return False
        return rec[0] != fid
_orig_evaluate_prompt_coalesced = evaluate_prompt_coalesced  # noqa: F821 — defined in an earlier part


def evaluate_prompt_coalesced(*args, **kwargs):  # noqa: F811 — marks "this request was evaluated"
    _send_eval_state.evaluated = True
    prompt = kwargs.get("prompt") or (args[2] if len(args) > 2 else "") or ""
    refused = refuse_send_of_personal_account(kwargs.get("domain") or (args[1] if len(args) > 1 else "") or "", prompt)
    if refused:
        return False, "Corporate AI Workspace Policy", "Blocked", prompt, refused
    dec = _orig_evaluate_prompt_coalesced(*args, **kwargs)
    # WARN leaves text unchanged; REDACT may rewrite later. Toast both here so MitM-owned
    # hits are never silent. Deduped via HUD stamp / extension eval record.
    try:
        allowed, rule, action, _fwd, reply = dec[0], dec[1], dec[2], dec[3], dec[4]
        act = str(action or "").lower()
        if allowed and act in ("warned", "warn", "alert", "redacted", "redact"):
            dom = kwargs.get("domain") or (args[1] if len(args) > 1 else "") or ""
            prompt = kwargs.get("prompt") or (args[2] if len(args) > 2 else "") or ""
            kind = "Warned" if act.startswith("warn") or act == "alert" else "Redacted"
            _notify_warn_redact(dom, kind, rule or "", reply or "", prompt=prompt)
    except Exception as _e:
        print(f"[Gateway Proxy WARNING] warn/redact notification skipped: {_e}")
    return dec


def refuse_send_of_personal_account(domain: str, send_key: str) -> str:
    """Message to show when the current request's login is not a company account ("" = may Send)."""
    flow = getattr(_send_eval_state, "flow", None)
    if flow is None:
        return ""
    email, msg = corporate_account_block(flow, domain)
    if email:
        host = flow.request.pretty_host or domain
        platform = detect_target(domain or host)[2] or detect_target(host)[2] or domain or host
        log_corporate_account_block(email, domain or host, platform, get_client_ip(flow), host, send_key[:500])
        print(f"[Gateway Proxy] BLOCKED personal account | {host} | @{email.rsplit('@', 1)[1]}", flush=True)
    return msg


_orig_get_remembered_guard_decision = get_remembered_guard_decision  # noqa: F821 — defined in an earlier part


def get_remembered_guard_decision(domain, prompt, *args, **kwargs):  # noqa: F811
    """A verdict given to a company login must not let the same text out from a personal one."""
    flow = getattr(_send_eval_state, "flow", None)
    if flow is not None and corporate_account_block(flow, domain)[0]:
        return None
    return _orig_get_remembered_guard_decision(domain, prompt, *args, **kwargs)


# Target-host Sends that NO normal path evaluated (silent miss) — kept in memory for the
# log line, the regression gate and tests. Bounded; never holds more than the last 200.
_PREDICT_SKIPS: list = []
_PREDICT_SKIP_LOG_AT: dict = {}


def _record_predict_skip(
    transport: str, domain: str, path: str, prompt: str, reason: str, rescued: bool = False,
) -> None:
    """Record + (rate-limited) log one missed Send. Logs length only, never the text."""
    try:
        entry = {
            "ts": __import__("time").time(),
            "transport": transport,
            "domain": domain or "",
            "path": (path or "").split("?", 1)[0][:120],
            "prompt_len": len((prompt or "").strip()),
            "reason": reason,
            "rescued": bool(rescued),
        }
        _PREDICT_SKIPS.append(entry)
        del _PREDICT_SKIPS[:-200]
        key = (transport, entry["domain"], reason, entry["path"])
        if entry["ts"] - _PREDICT_SKIP_LOG_AT.get(key, 0.0) < 20.0:
            return
        _PREDICT_SKIP_LOG_AT[key] = entry["ts"]
        print(
            f"[Gateway Proxy] PREDICT SKIP {'(rescued) ' if rescued else ''}| {transport} {entry['domain']} "
            f"path={entry['path']!r} reason={reason} prompt_len={entry['prompt_len']}",
            flush=True,
        )
    except Exception:
        pass


def _log_skipped_chat_send(flow: http.HTTPFlow) -> None:
    """One diagnostic line when a chat-shaped POST to a Target domain was never evaluated."""
    if getattr(_send_eval_state, "evaluated", False) or flow.response is not None:
        return
    req = flow.request
    if (req.method or "").upper() not in ("POST", "PUT", "PATCH") or req.stream:
        return
    host = req.pretty_host or ""
    is_target, domain, _platform = detect_target(host)
    if not is_target:
        return
    path = (req.path or "").split("?", 1)[0]
    try:
        raw = req.get_content(strict=False) or b""
    except Exception:
        raw = req.raw_content or b""
    head = raw[:4096].decode("utf-8", errors="replace")
    # DeepSeek page-open pow / device handshakes are not chat Sends — silence the diag spam.
    try:
        if is_control_handshake_request(path, head):
            return
    except Exception:
        pass
    # Error reports / telemetry are never chat Sends (Gemini /jserror, /cspreport, …).
    _pl = path.lower()
    if any(m in _pl for m in ("jserror", "cspreport", "/telemetry", "/analytics", "/rum", "/metrics",
                              "mark_viewed", "/event_logging", "/client/settings/report",
                              "/safebrowsing/")):
        return
    looks_chat = _path_has_chat_marker(path.lower()) or any(
        k in head for k in ('"messages"', '"prompt"', '"parts"', '"query', '"message"', '"input"')
    )
    if not looks_chat:
        return
    keys = ""
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(data, dict):
            keys = ",".join(list(data.keys())[:20])
    except Exception:
        keys = "<non-json>"
    print(
        f"[Gateway Proxy] Chat send NOT evaluated | {domain} {path} | "
        f"ct={req.headers.get('content-type', '')!s:.60} enc={req.headers.get('content-encoding', '')} "
        f"len={len(raw)} keys={keys}",
        flush=True,
    )


def _proto_blocked_response(flow: http.HTTPFlow, rule_triggered: str, reply_text: str = "") -> None:
    """Connect/gRPC-web clients (Claude desktop) need a protocol error, not a JSON chat
    body with HTTP 200 — that just broke the client silently. Connect unary error:
    HTTP 403 + {"code","message"}; gRPC-web: grpc-status trailers in headers."""
    import json as _json

    msg = (reply_text or "").strip() or (
        f"Blocked by YP-Raksha security policy ({rule_triggered or 'Guard Rule'})."
    )
    ct = (flow.request.headers.get("content-type", "") or "").lower()
    if ct.startswith("application/grpc"):
        flow.response = http.Response.make(
            200,
            b"",
            {
                "Content-Type": ct.split(";", 1)[0] or "application/grpc-web+proto",
                "grpc-status": "7",  # PERMISSION_DENIED
                "grpc-message": msg[:500],
                "X-Gateway-Blocked": "prompt",
            },
        )
        return
    flow.response = http.Response.make(
        403,
        _json.dumps({"code": "permission_denied", "message": msg}).encode("utf-8"),
        {"Content-Type": "application/json", "Cache-Control": "no-store", "X-Gateway-Blocked": "prompt"},
    )


# ── Claude Code / Anthropic Messages API (api.anthropic.com/v1/messages) ──────────
# Every request carries the WHOLE conversation (and tool output). Scanning it all
# would re-block on any old message forever. Only the newest user turn counts:
# what the user typed + files they attached with @file (Read-tool result reminders).
import re as _cc_re

_CC_READ_RESULT = _cc_re.compile(
    r"Result of calling the Read tool:\s*(.*?)\s*</system-reminder>", _cc_re.S
)
_CC_LINE_NO = _cc_re.compile(r"^\s*\d+\t", _cc_re.M)
_cc_recent: dict[str, tuple[float, tuple]] = {}
_CC_RECENT_TTL = 60.0


def _is_claude_code_messages_call(flow) -> bool:
    host = (flow.request.pretty_host or "").lower()
    path = (flow.request.path or "").split("?", 1)[0].lower()
    return (
        (flow.request.method or "").upper() == "POST"
        and (host == "api.anthropic.com" or host.endswith(".api.anthropic.com"))
        and path.rstrip("/") == "/v1/messages"
    )


def _claude_code_latest_user_text(data) -> str:
    msgs = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(msgs, list) or not msgs:
        return ""
    last = msgs[-1]
    if not isinstance(last, dict) or str(last.get("role", "")).lower() != "user":
        return ""
    content = last.get("content")
    if isinstance(content, str):
        blocks = [{"type": "text", "text": content}]
    elif isinstance(content, list):
        blocks = content
    else:
        return ""
    out: list[str] = []
    for b in blocks:
        if not isinstance(b, dict):
            continue
        kind = b.get("type")
        if kind == "text":
            txt = str(b.get("text") or "")
            if txt.lstrip().startswith("<system-reminder>"):
                # Only @file attachments; other reminders are app context, not user input.
                for m in _CC_READ_RESULT.finditer(txt):
                    out.append(_CC_LINE_NO.sub("", m.group(1)))
                continue
            out.append(txt)
        elif kind == "document":
            src = b.get("source") or {}
            if isinstance(src, dict) and src.get("type") == "text":
                out.append(str(src.get("data") or ""))
        # tool_result / image / thinking: tool output, never user input.
    return "\n".join(x.strip() for x in out if x and x.strip()).strip()


# Claude app / Claude Code background turns the APP writes itself (never typed by the
# user): next-prompt suggestions and the "session status" summaries it builds while a
# task runs. They used to land in Prompt Logs as soon as the Claude app opened.
_CC_SIDE_REQUEST_RES = (
    _cc_re.compile(r"^\s*\[SUGGESTION MODE:", _cc_re.I),
    # Status can be "working", "blocked", "in-progress", etc. — allow hyphen/mixed tokens.
    _cc_re.compile(
        r"^\s*Current state:\s*.{1,48}\n\s*Tool calls so far:",
        _cc_re.I,
    ),
    # Next-step box ("The app wrote this question; the user does not see it. Fill the
    # next-step box …") — app-built, logged as a user prompt before this pattern.
    _cc_re.compile(
        r"^\s*The app wrote this (?:question|prompt|message)[^\n]{0,40}the user does not see it",
        _cc_re.I,
    ),
)


def _is_claude_code_side_request(prompt: str) -> bool:
    head = (prompt or "")[:400]
    if _cc_re.search(r"^\s*\[SUGGESTION MODE:", head, _cc_re.I):
        return True
    return any(r.search(head) for r in _CC_SIDE_REQUEST_RES)


def _handle_claude_code_messages(flow) -> None:
    """Evaluate the newest user turn; block with an Anthropic-shaped error. Fail-open."""
    import json as _json

    try:
        data = _json.loads(flow.request.get_text(strict=False) or "{}")
    except Exception:
        return
    prompt = _claude_code_latest_user_text(data)
    if not prompt:
        return  # agent/tool turn — nothing the user typed
    key = prompt[:4000]
    now = _search_time.time()
    hit = _cc_recent.get(key)
    side_request = _is_claude_code_side_request(prompt)
    if hit and now - hit[0] < _CC_RECENT_TTL:
        decision = hit[1]  # side requests (titles, topic checks) — no duplicate rows
    else:
        try:
            # App-generated turns: rules still apply (block stays enforced), but
            # evaluation_only keeps them out of Prompt Logs.
            decision = send_to_backend(
                detect_target("claude.ai")[2] or "Claude", "claude.ai", prompt, get_client_ip(flow), flow.request.url, "POST",
                evaluation_only=side_request,
            )
        except Exception as e:
            print(f"[Gateway Proxy] Claude Code eval failed (allowed): {e}")
            return
        _cc_recent[key] = (now, decision)
        if len(_cc_recent) > 200:
            for k in sorted(_cc_recent, key=lambda k: _cc_recent[k][0])[:100]:
                _cc_recent.pop(k, None)
        print(
            f"[Gateway Proxy] CLAUDE CODE{' (app side-request, not logged)' if side_request else ''} "
            f"| action={decision[2]} rule={decision[1] or '-'} "
            f"| chars={len(prompt)} | prompt={prompt[:80]!r}"
        )
    allowed, rule, action, _redacted, reply, _err = decision
    if allowed:
        return
    msg = reply or f"Blocked by YP-Raksha security policy ({rule or 'rule'})."
    flow.response = http.Response.make(
        400,
        _json.dumps(
            {"type": "error", "error": {"type": "invalid_request_error", "message": msg}}
        ).encode("utf-8"),
        {"Content-Type": "application/json", "Cache-Control": "no-store", "X-Gateway-Blocked": "prompt"},
    )


# ── Gemini web / Ask Gemini (Gemini in Chrome) WebChannel send ─────────────────
# Prompts no longer go through StreamGenerate: they are WebChannel POSTs to
# geminiweb-pa.clients6.google.com/v1/processSession with a form body
#   count=N&ofs=0&req0___data__=<b64 protobuf>&req1___data__=<b64 protobuf>
# The typed text is a protobuf string field inside one reqN. Guard never looked at
# this host, so no Gemini prompt was ever captured/blocked.
import base64 as _gm_b64
import urllib.parse as _gm_url

_gm_surface = {"glic": 0.0, "app": 0.0}  # last seen Ask-Gemini panel vs Gemini tab
_GM_TEXT_RE = _cc_re.compile(r"[A-Za-z\u0080-￿]")
_GM_LANG_RE = _cc_re.compile(r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")
_GM_ID_RE = _cc_re.compile(r"^[0-9A-Fa-f-]{16,}$|^[A-Za-z0-9_\-!./+=]{24,}$|^c_[0-9a-f]+$|^r_[0-9a-f]+$|^rc_[0-9a-f]+$")
_gm_recent: dict[str, tuple[float, tuple]] = {}


def _note_gemini_surface(flow) -> None:
    """batchexecute carries source-path=/glic (Ask Gemini panel) or /app (Gemini tab)."""
    try:
        if "gemini.google.com" not in (flow.request.pretty_host or "").lower():
            return
        q = _gm_url.parse_qs(_gm_url.urlparse(flow.request.url).query)
        sp = (q.get("source-path") or [""])[0].lower()
        if not sp and (flow.request.method or "").upper() == "GET":
            # Opening the page is itself the surface signal. Without this, a Gemini TAB
            # opened right after using the Ask-Gemini panel kept the stale "glic is newer"
            # state until its first batchexecute, so an immediate message was tagged App.
            dest = (flow.request.headers.get("Sec-Fetch-Dest", "") or "").lower()
            if dest in ("", "document", "iframe", "frame"):
                npath = (flow.request.path or "").split("?", 1)[0].lower()
                if npath.startswith("/glic"):
                    sp = "/glic"
                elif npath in ("/", "/app") or npath.startswith(
                    ("/app/", "/gem/", "/gems", "/u/", "/chat", "/share", "/prompts")
                ):
                    sp = "/app"
        if sp.startswith("/glic"):
            _gm_surface["glic"] = _search_time.time()
        elif sp.startswith("/app"):
            _gm_surface["app"] = _search_time.time()
    except Exception:
        pass


def _gemini_req_surface(flow) -> str:
    """'ask' = Ask Gemini side panel in Chrome, 'web' = gemini.google.com tab, '' = not Gemini.

    Used to keep Gemini Ask Monitor/Block separate from the website's Monitor/Block.
    """
    try:
        host = (flow.request.pretty_host or "").lower()
        if not ("gemini.google.com" in host or "bard.google.com" in host
                or host.endswith("clients6.google.com") or host.endswith("googleapis.com")):
            return ""
        path = (flow.request.path or "").lower()
        if "gemini.google.com" in host and path.split("?", 1)[0].startswith("/glic"):
            return "ask"
        if "source-path=%2fglic" in path or "source-path=/glic" in path:
            return "ask"
        ref = (flow.request.headers.get("Referer", "") or "").lower()
        if "gemini.google.com/glic" in ref:
            return "ask"
        if "gemini.google.com" in ref or "gemini.google.com" in host:
            if "gemini.google.com/glic" not in ref and (
                "gemini.google.com" in host or "/app" in ref or ref.rstrip("/").endswith("gemini.google.com")
            ):
                # A tab page / its own calls. Ask-panel calls without a /glic Referer fall
                # through to the recent-surface hint below.
                if "gemini.google.com" in host:
                    return "web"
        g, a = _gm_surface["glic"], _gm_surface["app"]
        now = _search_time.time()
        if g > a and now - g < 600:
            return "ask"
        if a and now - a < 600:
            return "web"
        return "web" if ("gemini.google.com" in host or "gemini.google.com" in ref) else ""
    except Exception:
        return ""


def _bind_gemini_surface(flow) -> None:
    try:
        _client_ua_tls.gemini_surface = _gemini_req_surface(flow)
    except Exception:
        pass


def _is_gemini_webchannel_send(flow) -> bool:
    host = (flow.request.pretty_host or "").lower()
    path = (flow.request.path or "").split("?", 1)[0].lower()
    return (
        (flow.request.method or "").upper() == "POST"
        and host == "geminiweb-pa.clients6.google.com"
        and path.startswith("/v1/processsession")
    )


def _pb_strings(buf: bytes, depth: int = 0, out: list | None = None, path: tuple = ()) -> list:
    """Walk protobuf wire format; collect (field_path, utf8_string) from length-delimited fields."""
    out = [] if out is None else out
    i, n = 0, len(buf)
    while i < n and depth < 12:
        key, shift = 0, 0
        while i < n:
            b = buf[i]; i += 1
            key |= (b & 0x7F) << shift; shift += 7
            if not b & 0x80:
                break
        wt, field = key & 7, key >> 3
        if wt == 0:
            while i < n and buf[i] & 0x80:
                i += 1
            i += 1
        elif wt == 1:
            i += 8
        elif wt == 5:
            i += 4
        elif wt == 2:
            ln, shift = 0, 0
            while i < n:
                b = buf[i]; i += 1
                ln |= (b & 0x7F) << shift; shift += 7
                if not b & 0x80:
                    break
            chunk = buf[i:i + ln]; i += ln
            if len(chunk) != ln:
                return out
            before = len(out)
            _pb_strings(chunk, depth + 1, out, path + (field,))
            if len(out) == before:  # not a (useful) sub-message → try as text
                try:
                    txt = chunk.decode("utf-8")
                    if txt and all(c.isprintable() or c in "\n\t" for c in txt):
                        out.append((path + (field,), txt))
                except UnicodeDecodeError:
                    pass
        else:
            return out  # not protobuf
    return out


# Typed text sits at field path …2 → 9 → 1 in the send message (seen live).
# Ask Gemini ALSO attaches page context in the same send (tab title, "screenshot.png");
# picking the longest string logged the title and let "pin 613002" through.
_GM_PROMPT_PATH = (2, 9, 1)
# The message that opens the session has its own text slot, beside the attached files
# (…1 → 4: upload path, type, name). Read as page context, a prompt typed there had no row.
_GM_FIRST_PROMPT_PATH = (1, 8, 5, 1, 1, 1)


def _gemini_webchannel_parts(body: str) -> tuple[str, list[str]]:
    """(typed_prompt, other_human_strings) from a processSession send."""
    try:
        form = _gm_url.parse_qs(body or "", keep_blank_values=False)
    except Exception:
        return "", []
    typed: list[str] = []
    other: list[str] = []
    for k, vals in form.items():
        if not (k.startswith("req") and k.endswith("___data__")):
            continue
        for v in vals:
            try:
                raw = _gm_b64.b64decode(v + "=" * (-len(v) % 4))
            except Exception:
                continue
            for p, s in _pb_strings(raw):
                t = s.strip()
                if not t:
                    continue
                if p[-len(_GM_PROMPT_PATH):] == _GM_PROMPT_PATH or p == _GM_FIRST_PROMPT_PATH:
                    # The typed message slot: take it exactly as typed. Number-only
                    # prompts ("9876543210", "613002") have no letters and were dropped
                    # by the ID filters below → no predict, no rule, no Redact/Block.
                    typed.append(t)
                    continue
                if not _GM_TEXT_RE.search(t) and not _cc_re.search(r"\d{4,}", t):
                    continue  # no letters and no long number → noise
                if _GM_LANG_RE.match(t) or _GM_ID_RE.match(t):
                    continue  # en-US, uuids, tokens, conversation ids
                if " " not in t and len(t) > 40:
                    continue  # opaque blob
                other.append(t)
    if typed:
        _gm_context_seen.update(o for o in other if o not in typed)
        return max(typed, key=len), [o for o in other if o not in typed]
    # No typed text: Ask Gemini sends page context on panel open / tab change
    # ("chrome://newtab/", "screenshot.png", "browser_agent", the tab title).
    # Not a prompt — return it all as context only (silent rule check, no log row).
    return "", other


_gm_context_seen: set = set()


def _pb_encode_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _pb_replace(buf: bytes, old: bytes, new: bytes, depth: int = 0) -> tuple[bytes, bool]:
    """Replace a length-delimited string == old with new, fixing every enclosing length."""
    out = bytearray()
    i, n, changed = 0, len(buf), False
    while i < n:
        start = i
        key, shift = 0, 0
        while i < n:
            b = buf[i]; i += 1
            key |= (b & 0x7F) << shift; shift += 7
            if not b & 0x80:
                break
        wt = key & 7
        if wt == 0:
            while i < n and buf[i] & 0x80:
                i += 1
            i += 1
            out += buf[start:i]
        elif wt == 1:
            i += 8; out += buf[start:i]
        elif wt == 5:
            i += 4; out += buf[start:i]
        elif wt == 2:
            key_bytes = buf[start:i]
            ln, shift = 0, 0
            while i < n:
                b = buf[i]; i += 1
                ln |= (b & 0x7F) << shift; shift += 7
                if not b & 0x80:
                    break
            chunk = buf[i:i + ln]; i += ln
            if len(chunk) != ln:
                return buf, False
            if chunk == old:
                chunk, sub = new, True
            elif depth < 12:
                chunk, sub = _pb_replace(chunk, old, new, depth + 1)
            else:
                sub = False
            changed = changed or sub
            out += key_bytes + _pb_encode_varint(len(chunk)) + chunk
        else:
            return buf, False  # not protobuf — leave untouched
    return (bytes(out), True) if changed else (buf, False)


def _gm_replace_one(raw: bytes, old: str, new: str) -> tuple[bytes, bool]:
    """Replace one protobuf string. The parser strips text, so the wire string may
    carry the user's leading/trailing whitespace ("pin 613002\\n"): match on the
    stripped value too, keeping that whitespace around the masked text."""
    nb, ok = _pb_replace(raw, old.encode("utf-8"), new.encode("utf-8"))
    if ok:
        return nb, True
    o, w = (old or "").strip(), (new or "").strip()
    if not o:
        return raw, False
    for _p, s in _pb_strings(raw):
        if s != o and s.strip() == o:
            nb2, ok2 = _pb_replace(nb, s.encode("utf-8"), s.replace(o, w, 1).encode("utf-8"))
            if ok2:
                nb, ok = nb2, True
    return nb, ok


def _gemini_rewrite_strings(body: str, repl: list[tuple[str, str]]) -> str | None:
    """Return the form body with every (old → new) string replaced in EVERY
    ___data__ field (WebChannel batches/retransmits the same send in req0, req1 …).
    Fail-closed: None unless every pair was found and replaced at least once."""
    repl = [(o, n) for o, n in (repl or []) if o and n is not None and o != n]
    if not repl:
        return None
    try:
        pairs = _gm_url.parse_qsl(body or "", keep_blank_values=True)
    except Exception:
        return None
    hit = [False] * len(repl)
    rebuilt = []
    for k, v in pairs:
        if k.endswith("___data__"):
            try:
                raw = _gm_b64.b64decode(v + "=" * (-len(v) % 4))
                changed = False
                for idx, (o, n) in enumerate(repl):
                    raw, ok = _gm_replace_one(raw, o, n)
                    if ok:
                        hit[idx] = changed = True
                if changed:
                    v = _gm_b64.b64encode(raw).decode("ascii")
            except Exception:
                pass
        rebuilt.append((k, v))
    return _gm_url.urlencode(rebuilt) if all(hit) else None


def _gemini_rewrite_prompt(body: str, old: str, new: str) -> str | None:
    """Return the form body with the typed prompt replaced (Redact), or None."""
    return _gemini_rewrite_strings(body, [(old, new)])


def _gm_mask_context(context: list[str]) -> list[tuple[str, str]] | None:
    """Full-mask page-context / history strings that hit a BLOCK rule.
    [] = nothing to mask, None = a hit that cannot be masked (stay a hard Block)."""
    out: list[tuple[str, str]] = []
    for c in context or []:
        if _local_block_hit([c]) is None:
            continue
        try:
            masked, still = full_mask_prompt(c)
        except Exception:
            return None
        if still or not masked or masked == c:
            return None
        out.append((c, masked))
    return out


def _gemini_webchannel_prompt(body: str) -> str:
    return _gemini_webchannel_parts(body)[0]


def _local_block_hit(texts: list[str]):
    """Admin BLOCK rules over page-context strings (no extra log row)."""
    try:
        for r in get_guard_rules():
            if (r.get("action") or "BLOCK").upper() != "BLOCK":
                continue
            for t in texts:
                if rule_matches_prompt(r, t):
                    return r
    except Exception:
        pass
    return None


_gm_blocked: dict[bytes, float] = {}  # blocked text → time (catch WebChannel re-sends)


def _gm_resend_of_blocked(body: str) -> bool:
    now = _search_time.time()
    for k in [k for k, t in _gm_blocked.items() if now - t > 120]:
        _gm_blocked.pop(k, None)
    if not _gm_blocked:
        return False
    try:
        form = _gm_url.parse_qs(body or "")
    except Exception:
        return False
    for key, vals in form.items():
        if not key.endswith("___data__"):
            continue
        for v in vals:
            try:
                raw = _gm_b64.b64decode(v + "=" * (-len(v) % 4))
            except Exception:
                continue
            # Only the typed-message slot counts. A raw substring check matched b"ok"
            # inside every page-context send Ask Gemini makes on tab/app switch →
            # endless "Blocked" popups after one blocked prompt.
            for p, txt in _pb_strings(raw):
                if p[-len(_GM_PROMPT_PATH):] == _GM_PROMPT_PATH and txt.strip().encode("utf-8") in _gm_blocked:
                    return True
    return False


def _gm_block_response(flow, msg: str, *, desktop_finish: bool = False) -> None:
    """Gemini prompt/policy Block. desktop_finish only for file paths (rare here)."""
    import json as _json

    try:
        note_guard_block(flow.request.pretty_host or "gemini.google.com")
    except Exception:
        pass

    text = (msg or "").strip() or "Blocked by YP-Raksha security policy."
    host = ""
    try:
        host = flow.request.pretty_host or ""
    except Exception:
        host = ""
    desktop = False
    try:
        desktop = bool(_is_desktop_app_traffic(host))
    except Exception:
        desktop = False
    # File Block on desktop Gemini: finish with Guard text. Prompt Block: silent done
    # (no in-chat inject) so thinking stops without a bubble.
    if desktop and desktop_finish:
        body = _json.dumps({
            "status": "OK",
            "done": True,
            "message": text,
            "text": text,
            "candidates": [{
                "content": {"parts": [{"text": text}], "role": "model"},
                "finishReason": "STOP",
            }],
            "error": None,
            "gateway_blocked": True,
        }, ensure_ascii=False)
        flow.response = http.Response.make(
            200,
            body.encode("utf-8"),
            {
                "Content-Type": "application/json; charset=utf-8",
                "Cache-Control": "no-store",
                "X-Gateway-Blocked": "file",
            },
        )
        print(f"[Gateway Proxy] GEMINI WebChannel desktop file finish inject | {(host or '').lower()}")
        return
    if desktop:
        body = _json.dumps({
            "status": "OK",
            "done": True,
            "message": "",
            "text": "",
            "candidates": [{
                "content": {"parts": [{"text": ""}], "role": "model"},
                "finishReason": "STOP",
            }],
            "error": None,
            "gateway_blocked": True,
        }, ensure_ascii=False)
        flow.response = http.Response.make(
            200,
            body.encode("utf-8"),
            {
                "Content-Type": "application/json; charset=utf-8",
                "Cache-Control": "no-store",
                "X-Gateway-Blocked": "prompt",
            },
        )
        print(f"[Gateway Proxy] GEMINI WebChannel desktop silent complete | {(host or '').lower()}")
        return

    flow.response = http.Response.make(
        403,
        _json.dumps({"error": {"code": 403, "status": "PERMISSION_DENIED", "message": text}}).encode("utf-8"),
        {"Content-Type": "application/json", "Cache-Control": "no-store", "X-Gateway-Blocked": "prompt"},
    )


def _ws_file_block_as_reply(msg, content: str, domain: str, block_msg: str) -> bool:
    """File Block on Copilot/Gemini WS: never instruct the model to echo a blocked msg.

    Product policy is hard-drop + Guard warning (caller drops the frame). Returning False
    keeps secrets and filenames off the wire; OS/extension warning is shown separately.
    """
    try:
        _notify_warn_redact(
            domain or "",
            "Blocked",
            "File Policy",
            (block_msg or "").strip() or BLOCK_REPLY_FALLBACK,
        )
    except Exception:
        pass
    print(f"[Gateway Proxy] FILE BLOCK hard-drop (no AI reply instruction) | {domain}")
    return False


BLOCK_REPLY_FALLBACK = "Blocked by YP-Raksha Security Policy. Your message was not sent."


def _notify_warn_redact(host: str, action: str, rule: str, reply_text: str = "", prompt: str = "") -> None:
    """Proxy-owned toast for Warn / Redact / Block→mask (browser + desktop apps).

    Hard Block notifies in make_blocked_response. Desktop apps no longer use keypad
    Prompt predict — MitM must toast here on rule match while full-redacting the wire.
    Titles/bodies always use guard_popup_parts (same as desktop agent HUD).

    Browser Warn + Redact must always toast when MitM owns the hit. Skip only when the
    extension already predicted the same prompt (in-page bubble owns UX) or a Guard HUD
    is already on screen.
    """
    try:
        from guard_platform import guard_popup_parts

        act = str(action or "").lower()
        rule = rule or "Security Policy"
        try:
            desktop = bool(_is_desktop_app_traffic(host))
        except Exception:
            desktop = False
        if act.startswith("redact"):
            try:
                from config_caches_rules import is_block_reply
                _blk_reply = is_block_reply(reply_text)
            except Exception:
                _blk_reply = False
            if _blk_reply:
                title, msg = guard_popup_parts("block", host, rule, "Your message was not sent.")
            elif is_block_masked_reply(reply_text):
                title, msg = guard_popup_parts("block_masked", host, rule)
            else:
                # Browser + desktop: Redact always shows a warning toast (never silent).
                title, msg = guard_popup_parts(
                    "redact", host, rule, (reply_text or "").strip()
                )
        elif act.startswith("warn") or act == "alert":
            title, msg = guard_popup_parts(
                "warn", host, rule, (reply_text or "").strip()
            )
        else:
            return

        # Extension already showed in-page bubble for this exact prompt → no 2nd toast.
        # Allowed / empty action means the extension MISSED the rule — MitM must still notify.
        if not desktop and prompt:
            try:
                from config_caches_rules import get_extension_eval_record, detect_target

                _is_t, _dom, _plat = detect_target(host or "")
                _dom = _dom or (host or "")
                _rec = get_extension_eval_record(_dom, prompt) if _dom else None
                if _rec is not None:
                    _eact = str(_rec.get("action") or "").strip().lower()
                    _owned = bool(_rec.get("is_blocked")) or _eact in (
                        "warned", "warn", "alert",
                        "blocked", "block",
                        "redacted", "redact",
                        "bot answered", "replied", "verification failed",
                    )
                    if _owned:
                        return
            except Exception:
                pass

        # MitM Warn/Redact must toast even when extension is Connected but missed the Send.
        # Keep focus + one-HUD-per-Send gates from notify_if_no_inpage_ui.
        try:
            from guard_platform import should_show_guard_notice

            if not should_show_guard_notice(host or ""):
                return
        except Exception:
            return
        if _guard_hud_recent():
            return
        _show_desktop_notification(title, msg, host)
    except Exception:
        pass


def _gemini_popup(decision: tuple, prompt: str, ask_panel: bool = False) -> None:
    """Gemini's own UI only spins on a 403 — tell the user why with a desktop popup.

    Called on EVERY send (new decision, cached retry and re-send of a blocked prompt).
    Block / Block→full-mask / Warn / Redact always notify (Ask panel and web).
    """
    try:
        from guard_platform import guard_popup_parts

        allowed, rule, action, _red, reply, _err = decision
        act = str(action or "").lower()
        rule = rule or "Security Policy"
        host = "gemini.google.com"
        if not allowed or act.startswith("block"):
            title, msg = guard_popup_parts("block", host, rule, reply or "")
        elif act.startswith("redact") and is_block_masked_reply(reply):
            # Block→mask: always warn (Ask + web + desktop) — never silent.
            title, msg = guard_popup_parts("block_masked", host, rule)
        elif act.startswith("redact"):
            title, msg = guard_popup_parts("redact", host, rule)
        elif act.startswith("warn") or act == "alert":
            title, msg = guard_popup_parts("warn", host, rule, reply or "")
        else:
            return
        # Extension already predicted this prompt → in-page owns UX.
        if prompt:
            try:
                from config_caches_rules import get_extension_eval_record

                if (
                    get_extension_eval_record("gemini.google.com", prompt) is not None
                    or get_extension_eval_record(host, prompt) is not None
                ):
                    return
            except Exception:
                pass
        if _guard_hud_recent():
            return
        _show_desktop_notification(title, msg, host)
    except Exception:
        pass


def _gemini_send_gate(flow) -> str:
    """Apply the right toggle set for this Gemini send. Returns 'block', 'skip' or 'check'.

    Desktop Gemini app -> Target Apps (apps_monitor / block_app)
    Ask Gemini panel   -> Target Apps "Gemini Ask" (ask_monitor / block_ask)
    gemini.google.com  -> Target Websites (monitored / block_site)
    """
    surface = _gemini_req_surface(flow) or "web"
    try:
        _client_ua_tls.gemini_surface = surface
    except Exception:
        pass
    try:
        is_app = classify_client_monitor("gemini.google.com") == "app"
    except Exception:
        is_app = False
    blocked, _d, _p = detect_site_block("gemini.google.com")
    if blocked:
        return "block"
    if is_app:
        on = is_apps_monitor_enabled("gemini.google.com")
    elif surface == "ask":
        on = is_ask_monitor_enabled("gemini.google.com")
    else:
        on = is_web_monitored("gemini.google.com")
    return "check" if on else "skip"


def _handle_gemini_webchannel(flow) -> None:
    import json as _json

    _gate = _gemini_send_gate(flow)
    if _gate == "block":
        print(f"[Gateway Proxy] GEMINI send blocked by {getattr(_client_ua_tls, 'gemini_surface', '')} Block toggle")
        _gm_block_response(flow, "Access to this Gemini surface is blocked by company policy.")
        return
    if _gate == "skip":
        return  # Monitor OFF for this surface (website / Ask / app are independent)

    body = flow.request.get_text(strict=False) or ""
    if _gm_resend_of_blocked(body):
        print("[Gateway Proxy] GEMINI re-send of a blocked prompt — blocked again")
        # No popup: the original Send already showed one; WebChannel retries are not new Sends.
        _gm_block_response(flow, "This prompt was blocked by company security policy.")
        return
    prompt, context = _gemini_webchannel_parts(body)
    if not prompt:
        # Context-only send: no Prompt Log row, but never let a BLOCK value slip by.
        hit_rule = _local_block_hit(context) if context else None
        if hit_rule is not None:
            # Guard policy: Block → full mask & send. An empty 403 here left Gemini
            # spinning on "thinking" forever, so mask the context and forward it.
            ctx_pairs = _gm_mask_context(context)
            new_body = _gemini_rewrite_strings(body, ctx_pairs) if ctx_pairs else None
            if new_body is not None:
                flow.request.set_text(new_body)
                print(f"[Gateway Proxy] GEMINI page context masked in-flight | rule={hit_rule.get('name', 'rule')}")
                return
            print(f"[Gateway Proxy] GEMINI page context blocked | rule={hit_rule.get('name', 'rule')}")
            _gm_block_response(flow, _security_reply_text(hit_rule.get("name", "rule"), hit_rule.get("warning_message", "")))
        return  # keep-alive / ack / session setup / page context
    now = _search_time.time()
    hit = _gm_recent.get(prompt)
    if hit and now - hit[0] < 30:
        decision = hit[1]  # WebChannel retries the same send
        _gemini_popup(decision, prompt)  # same prompt sent again → popup again
    else:
        ask_panel = str(getattr(_client_ua_tls, "gemini_surface", "") or "") == "ask"
        # Monitor tag is decided by the CLIENT PROCESS (never forced here):
        #   - Gemini in Chrome (Ask Gemini side panel / gemini.google.com tab) → Chrome process → Browser
        #   - Gemini desktop app → Gemini process → App (same as ChatGPT / Claude / Copilot desktop)
        # The old force_monitor="app" for the panel made Chrome prompts show as App, and flipped
        # whenever a background Gemini tab polled /app (timestamp race) → inconsistent Monitor column.
        prev = getattr(_client_ua_tls, "force_monitor", "")
        try:
            decision = send_to_backend(
                detect_target("gemini.google.com")[2] or "Gemini", "gemini.google.com", prompt, get_client_ip(flow),
                "https://gemini.google.com/glic" if ask_panel else "https://gemini.google.com/app", "POST",
                extracted_text="\n".join(context),
            )
            if decision[0] and context:
                hit_rule = _local_block_hit(context)
                if hit_rule is not None:
                    if not BLOCK_TEXT_MASK_SEND or _gm_mask_context(context) is None:
                        decision = (
                            False, hit_rule.get("name", "rule"), "Blocked", prompt,
                            _security_reply_text(hit_rule.get("name", "rule"), hit_rule.get("warning_message", "")), "",
                        )
                    else:
                        # Context (history / page text) carries a BLOCK value: masked at
                        # rewrite time below, the typed prompt keeps its own decision.
                        _red0 = decision[3] if str(decision[2]).lower().startswith("redact") else prompt
                        decision = (True, hit_rule.get("name", "rule"), "Redacted", _red0 or prompt, BLOCK_MASK_NOTICE, "")
        except Exception as e:
            print(f"[Gateway Proxy] Gemini eval failed (allowed): {e}")
            return
        finally:
            _client_ua_tls.force_monitor = prev
        # Guard policy: text Block → full mask + warning (Ask panel AND web — never AI "blocked msg").
        try:
            _a, _r, _ac, _rp, _rep, _er = decision
            _conv = _block_as_full_mask((_a, _r, _ac, _rp, _rep), prompt, "gemini.google.com")
            if _conv[2] == "Redacted" and is_block_masked_reply(_conv[4]):
                decision = (True, _conv[1], "Redacted", _conv[3], _conv[4], _er)
        except Exception as e:
            print(f"[Gateway Proxy] Gemini block->mask skipped: {e}")
        _gm_recent[prompt] = (now, decision)
        if len(_gm_recent) > 200:
            _gm_recent.clear()
        _gemini_popup(decision, prompt, ask_panel=ask_panel)
        print(
            f"[Gateway Proxy] GEMINI {'ASK PANEL (Chrome)' if ask_panel else 'WEB'} | action={decision[2]} "
            f"rule={decision[1] or '-'} | prompt={prompt[:80]!r}"
            + (f" | context={len(context)}" if context else "")
        )
    allowed, rule, _action, _red, reply, _err = decision
    if allowed:
        repl: list[tuple[str, str]] = []
        if str(_action).lower().startswith("redact") and _red and _red != prompt:
            repl.append((prompt, _red))
        elif _optimized(_red, prompt) != prompt:  # Prompt Optimization: the shortened text goes instead
            repl.append((prompt, _optimized(_red, prompt)))
        ctx_pairs = _gm_mask_context(context) if context else []
        if ctx_pairs is None:
            _gm_blocked[prompt.encode("utf-8")] = _search_time.time()
            _gm_block_response(flow, reply or f"Blocked by YP-Raksha security policy ({rule or 'rule'}).")
            return
        repl.extend(p for p in ctx_pairs if p[0] != prompt)
        if repl:
            new_body = _gemini_rewrite_strings(body, repl)
            if new_body is not None:
                flow.request.set_text(new_body)
                print(f"[Gateway Proxy] GEMINI redacted in-flight | {len(repl)} string(s) | {len(prompt)}→{len(_red or prompt)} chars")
            else:
                # Could not rewrite safely → never leak the raw sensitive text.
                _gm_blocked[prompt.encode("utf-8")] = _search_time.time()
                _gm_block_response(
                    flow,
                    ("" if is_block_masked_reply(reply) else (reply or "")) or "Sensitive details could not be hidden — message blocked.",
                )
        return  # Allowed / Warned pass through (Warned is logged by the backend)
    _gm_blocked[prompt.encode("utf-8")] = _search_time.time()
    _gm_block_response(flow, reply or f"Blocked by YP-Raksha security policy ({rule or 'rule'}).")


_KILL_SW_JS = """// YP-Raksha: Service Worker disabled on this site so Guard's page checks load.
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (event) {
  event.waitUntil((async function () {
    try { await self.registration.unregister(); } catch (e) {}
    try {
      var cs = await self.clients.matchAll({ type: 'window' });
      cs.forEach(function (c) { try { c.navigate(c.url); } catch (e) {} });
    } catch (e) {}
  })());
});
"""


def _desktop_app_target(host: str):
    """(domain, platform) when this request is DESKTOP-APP traffic for a Target App with
    Apps Monitor ON; None otherwise (browser tabs never match)."""
    try:
        from extract_office_backend import classify_client_monitor

        if classify_client_monitor(host or "") != "app":
            return None
        dom, plat = get_apps_target(host or "")
        if dom:
            return dom, plat
    except Exception:
        pass
    return None


def _is_target_service_worker_script(flow) -> bool:
    """Browser fetching/updating a Service Worker script on a popup-only Target site."""
    try:
        if (flow.request.headers.get("service-worker") or "").lower() != "script":
            return False
        h = (flow.request.pretty_host or "").lower().strip(".")
        if h.startswith("www."):
            h = h[4:]
        if any(h == d or h.endswith("." + d) for d in _INPAGE_UI_HOSTS):
            return False
        hit, _d, _p = detect_target(h)
        return bool(hit)
    except Exception:
        return False


def _is_target_document_html(flow, host: str) -> bool:
    """Top-level HTML navigation to a Target site (any AI host including ChatGPT/Claude)."""
    req, resp = flow.request, flow.response
    if (req.method or "").upper() != "GET" or resp is None or int(resp.status_code or 0) != 200:
        return False
    if "text/html" not in (resp.headers.get("content-type", "") or "").lower():
        return False
    dest = (req.headers.get("sec-fetch-dest") or "").lower()
    if dest and dest != "document":
        return False
    try:
        if int(resp.headers.get("content-length") or 0) > 8_000_000:
            return False
    except ValueError:
        pass
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    is_target, _dom, _plat = detect_target(h)
    return bool(is_target)


def _wants_guard_clear_script(flow, host: str) -> bool:
    """Top-level HTML page of a Target site that Guard handles with popup-only blocks."""
    if not _is_target_document_html(flow, host):
        return False
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    # ChatGPT/Claude show Guard's message in-chat — skip clear-composer helper there.
    if any(h == d or h.endswith("." + d) for d in _INPAGE_UI_HOSTS):
        return False
    return True


def _wants_guard_browser_controls(flow, host: str) -> bool:
    """Inject clipboard/drag/screenshot helpers on Target HTML when extension is Off."""
    if not _is_target_document_html(flow, host):
        return False
    try:
        fn = globals().get("browser_page_controls_needed")
        if not callable(fn):
            from config_caches_rules import browser_page_controls_needed as fn
        return bool(fn(host))
    except Exception:
        return False


_OPAQUE_ID_RES = (
    # prefix + separator + long hex: asdk_app_697d…, connector_947e…, conv_ab12…
    re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[_\-.:][A-Za-z0-9]+)*[_\-.:][0-9a-fA-F]{16,}"),
    # UUID (optionally prefixed): 01a26df5-c803-7613-9432-b56adc491e75, thread_<uuid>
    re.compile(r"(?:[A-Za-z][A-Za-z0-9]*[_\-:])?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"),
    # Mixed-case provider keys (sk-proj-…, ghp_…) are NOT here on purpose: a pasted secret is
    # exactly what Guard Rules must still see.
)


def _is_opaque_id_token(s: str) -> bool:
    """True for a single machine identifier (never user-typed content)."""
    t = (s or "").strip()
    if not t or len(t) > 200 or any(c.isspace() for c in t):
        return False
    return any(rx.fullmatch(t) for rx in _OPAQUE_ID_RES)


# Desktop apps that send the chat over their own direct connection (Gemini for Mac: native gRPC to
# Google, proxy settings ignored) while files still upload through Guard. Their files are checked
# and refused at upload, because there is no later Send to stop.
_UNSEEN_SEND_APPS = ("gemini", "google gemini")
_PARTIAL_UPLOADS: dict[str, tuple[float, bytearray]] = {}
_PARTIAL_UPLOADS_LOCK = threading.Lock()
_UNSEEN_UPLOAD_NAMES: dict[str, tuple[float, str]] = {}


def _unseen_send_app(flow) -> str:
    try:
        peer = flow.client_conn.peername
        if str(peer[0]) not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return ""
        proc = _norm_proc_name(_process_name_for_local_port(int(peer[1])) or "")
    except Exception:
        return ""
    return proc if any(proc == a or proc.startswith((a + " ", a + ".")) for a in _UNSEEN_SEND_APPS) else ""


def _note_unseen_upload_start(flow) -> None:
    """Resumable START request: the only one that names the file."""
    if "start" not in (flow.request.headers.get("x-goog-upload-command") or "").lower():
        return
    app = _unseen_send_app(flow)
    if not app:
        return
    raw = flow.request.content or b""
    name = _filename_from_multipart_or_headers(b"", flow.request.headers, "") or _upload_start_real_name(
        raw.decode("utf-8", errors="ignore"), raw)
    _UNSEEN_UPLOAD_NAMES[app] = (time.time(), name if _is_real_user_upload_name(name or "") else "")


def _check_unseen_send_upload(flow, domain, platform, client_ip, raw_bytes, content_type, fname):
    """(rule, message) when a file from such an app must not be uploaded, else None."""
    app = _unseen_send_app(flow)
    cmd = (flow.request.headers.get("x-goog-upload-command") or "").lower()
    if not app or not raw_bytes or ("start" in cmd and "upload" not in cmd):
        return None
    data = bytes(raw_bytes)
    upload_id = (flow.request.query.get("upload_id") or "") if cmd else ""
    if upload_id:
        # A big file arrives in pieces; only the whole file can be read.
        offset = flow.request.headers.get("x-goog-upload-offset") or "0"
        offset = int(offset) if offset.isdigit() else 0
        now = time.time()
        with _PARTIAL_UPLOADS_LOCK:
            for k in [k for k, v in _PARTIAL_UPLOADS.items() if now - v[0] > 3600]:
                _PARTIAL_UPLOADS.pop(k, None)
            buf = _PARTIAL_UPLOADS.get(upload_id, (now, bytearray()))[1]
            gap = offset > len(buf)
            if not gap:
                buf[offset:] = data
            _PARTIAL_UPLOADS[upload_id] = (now, buf)
            if "finalize" in cmd:
                _PARTIAL_UPLOADS.pop(upload_id, None)
                data = bytes(buf)
        if gap:
            return "File Verification Failed", FILE_NOT_READ_MESSAGE
        if "finalize" not in cmd:
            return None
    name = fname if _is_real_user_upload_name(fname or "") else ""
    seen = _UNSEEN_UPLOAD_NAMES.get(app)
    if not name and seen and time.time() - seen[0] < 600:
        name = seen[1]
    shown = name or "this file (the app does not tell Guard its name)"
    name = name or "attachment"
    content_type = flow.request.headers.get("x-goog-upload-content-type") or content_type
    scan = _scan_upload_for_rules(
        data, content_type, "", name, None, platform=platform, domain=domain, skip_backend=not is_ollama_inspection_enabled(domain))
    text, hit, rule, action, _ex, _im, evaluated, err = scan
    act = (action or "").upper()
    # This app's message cannot be masked later either, so Redact is refused like Block.
    if hit and act in ("BLOCK", "REDACT"):
        kind, reason = "Blocked", rule or "Guard Rule (file content)"
    elif err or not evaluated:
        kind, reason = "Verification Failed", "File Verification Failed"
    else:
        print(f"[Gateway Proxy] APP UPLOAD CHECKED | {app} | {name} | {len(data)} bytes | Allowed", flush=True)
        _log_passed_upload(flow, domain, platform, client_ip, name, data, content_type, scan)
        return None
    print(f"[Gateway Proxy] APP UPLOAD REFUSED | {app} | {name} | {len(data)} bytes | {kind} ({reason})", flush=True)
    meta = {"scan_guard_decided": True, "scan_guard_action": kind, "is_blocked": True}
    if kind != "Blocked":
        meta["action"] = kind
    _run_file_post(lambda: post_upload_intercept(
        platform=platform, prompt=name, client_ip=client_ip, domain=domain, url=flow.request.url,
        method=flow.request.method, file_name=name, raw_bytes=data, content_type=content_type,
        is_blocked=True, blocked_reason=reason, extracted_text=text, scan_guard=meta), name)
    return reason, f"{kind}:\n\u2022 {shown}\n\nThe file was not uploaded. Remove it, then send again."


# Products whose files are judged while they upload — Gemini site, Gemini Ask, Copilot
# website/app alike (Send may never reach Guard with the file bytes). Every other site
# is judged on Send. Match by host family + platform label (not exact "gemini"/"copilot"
# only — admin may name the Target "Google Gemini" / "Microsoft Copilot").
_CHECK_AT_UPLOAD_HOST_SUFFIXES = (
    "gemini.google.com",
    "bard.google.com",
    "copilot.microsoft.com",
    "copilot.cloud.microsoft",
    "copilot.com",
)


# Files of every other site are judged on Send (as before); only Gemini and Copilot at upload.
# Switch this on to judge picked files at upload on every browser Target.
_JUDGE_PICKED_FILES_ON_EVERY_SITE = False


def _judges_picked_files(domain: str) -> bool:
    """Browser tab of any Target without the extension: files the person picked are judged at upload."""
    if not _JUDGE_PICKED_FILES_ON_EVERY_SITE:
        return False
    try:
        return (
            bool(detect_target(domain or "")[0])
            and not extension_connected_in_this_browser()
            and not _is_desktop_app_traffic(domain)
        )
    except Exception:
        return False


def _platform_is_gemini_or_copilot(platform: str, domain: str = "") -> bool:
    """True for Gemini / Copilot Targets (never GitHub Copilot)."""
    d = (domain or "").lower().strip(".")
    if d.startswith("www."):
        d = d[4:]
    if any(d == s or d.endswith("." + s) for s in _CHECK_AT_UPLOAD_HOST_SUFFIXES):
        return True
    plat = (platform or "").strip().lower()
    if not plat:
        return False
    if "gemini" in plat or "bard" in plat:
        return True
    if "copilot" in plat and "github" not in plat:
        return True
    return plat in ("gemini", "copilot")


def _checks_files_at_upload(domain: str) -> bool:
    """Gemini site + Ask + Copilot website/app: predict + log files at upload time."""
    h = (domain or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    if not h:
        return False
    # Upload CDN hosts (Google resumable / OneDrive) — bytes land here, not on the UI host.
    try:
        if _host_is_gemini_upload_api(h) or _host_is_microsoft_file_upload_api(h):
            try:
                ok, dom, plat = detect_target(h)
            except Exception:
                ok, dom, plat = False, "", ""
            if ok and _platform_is_gemini_or_copilot(plat, dom or h):
                return True
            try:
                if is_apps_monitor_enabled(h):
                    _ad, _ap = get_apps_target(h)
                    if _platform_is_gemini_or_copilot(_ap, _ad or h):
                        return True
            except Exception:
                pass
    except Exception:
        pass
    try:
        ok, dom, plat = detect_target(h)
    except Exception:
        ok, dom, plat = False, "", ""
    if ok and _platform_is_gemini_or_copilot(plat, dom or h):
        return True
    # Apps Monitor only (UI host not on the browser Target map).
    try:
        if is_apps_monitor_enabled(h):
            _ad, _ap = get_apps_target(h)
            return _platform_is_gemini_or_copilot(_ap, _ad or h)
    except Exception:
        pass
    # Caller may pass the UI platform name with a CDN bind domain already resolved.
    return _platform_is_gemini_or_copilot(plat, dom or h) if (dom or plat) else False


_UPLOAD_ID_NAMES: dict[str, tuple[float, str]] = {}
_UPLOAD_ID_NAMES_LOCK = threading.Lock()


def _note_resumable_start(flow) -> None:
    """A resumable upload names its file only in the START request; the bytes follow without it."""
    h = flow.request.headers
    if "start" not in (h.get("x-goog-upload-command") or "").lower():
        return
    raw = flow.request.content or b""
    name = _filename_from_multipart_or_headers(b"", h, "") or _upload_start_real_name(
        raw.decode("utf-8", errors="ignore"), raw)
    if _is_real_user_upload_name(name or ""):
        flow.metadata["yp_upload_start_name"] = name


def _bind_resumable_name(flow) -> None:
    """START response: the server hands out the upload id the byte requests will carry."""
    name = flow.metadata.get("yp_upload_start_name")
    if not name or flow.response is None:
        return
    url = flow.response.headers.get("x-goog-upload-url") or flow.response.headers.get("location") or ""
    m = re.search(r"[?&]upload_id=([^&]+)", url)
    if m:
        now = time.time()
        with _UPLOAD_ID_NAMES_LOCK:
            for k in [k for k, v in _UPLOAD_ID_NAMES.items() if now - v[0] > 3600]:
                _UPLOAD_ID_NAMES.pop(k, None)
            _UPLOAD_ID_NAMES[urllib.parse.unquote(m.group(1))] = (now, name)


def _whole_upload_body(flow, raw: bytes) -> bytes | None:
    """The complete file, or None while more pieces follow or when one was missed."""
    h = flow.request.headers
    cmd = (h.get("x-goog-upload-command") or "").lower()
    ranged = re.match(r"bytes (\d+)-(\d+)/(\d+)", (h.get("content-range") or "").strip().lower())
    if cmd:
        if "upload" not in cmd and "finalize" not in cmd:
            return None
        key = flow.request.query.get("upload_id") or ""
        offset = h.get("x-goog-upload-offset") or "0"
        start, last = (int(offset) if offset.isdigit() else 0), "finalize" in cmd
    elif ranged:
        first, end, total = (int(x) for x in ranged.groups())
        key, start, last = flow.request.url, first, end + 1 >= total
    else:
        return raw
    if not key or (start == 0 and last):
        return raw if last else None
    flow.metadata["yp_upload_piece"] = True
    key, now = f"site|{key}", time.time()
    with _PARTIAL_UPLOADS_LOCK:
        for k in [k for k, v in _PARTIAL_UPLOADS.items() if now - v[0] > 3600]:
            _PARTIAL_UPLOADS.pop(k, None)
        buf = bytearray() if start == 0 else _PARTIAL_UPLOADS.get(key, (now, bytearray()))[1]
        if start > len(buf):  # a piece Guard never saw: the check on Send decides
            _PARTIAL_UPLOADS.pop(key, None)
            return None
        buf[start:] = raw
        if not last:
            _PARTIAL_UPLOADS[key] = (now, buf)
            return None
        _PARTIAL_UPLOADS.pop(key, None)
        return bytes(buf)


_PICKED_CONTENT: dict[str, float] = {}  # site + content of picked files: a retried upload has no new pick


def _upload_site_key(domain: str, sha: str) -> str:
    return f"{(detect_target(domain)[2] or domain or '').lower()}|{sha}"


def _check_picked_upload(flow, domain, platform, client_ip, raw_bytes, content_type, fname):
    """(rule, message) when a file the person picked must not be uploaded, else None (any other site).

    Only picked files are judged here. Whatever else a page uploads (telemetry, its own images), a
    file sent in pieces and an unreadable one are left to the check on Send, as before.
    """
    import hashlib

    h, raw = flow.request.headers, bytes(raw_bytes or b"")
    cmd = (h.get("x-goog-upload-command") or "").lower()
    ranged = re.match(r"bytes (\d+)-(\d+)/(\d+)", (h.get("content-range") or "").strip().lower())
    if not raw or (cmd and not ("finalize" in cmd and (h.get("x-goog-upload-offset") or "0") == "0")):
        return None
    if ranged and not (ranged.group(1) == "0" and int(ranged.group(2)) + 1 >= int(ranged.group(3))):
        return None
    files = iter_multipart_file_parts(raw, content_type)
    in_form = bool(files)  # else a body with the right name only may be the call that announces the file
    if not files:
        payload, ctype, name = extract_upload_file_payload(raw, content_type, fname or "")
        files = [(name or fname or "", payload or raw, ctype or content_type)]
    origin = urllib.parse.urlsplit(h.get("origin") or h.get("referer") or "").hostname or ""
    sites = list(dict.fromkeys(n for n in (detect_target(domain)[2] or platform, detect_target(origin)[2]) if n))
    passed, refused = [], None
    for name, body, ctype in files:
        if not body:
            continue
        real = _is_real_user_upload_name(name or "")
        content = _upload_site_key(domain, hashlib.sha256(body).hexdigest())
        picked = ""
        for wait in ((0.0, 0.15, 0.35) if real else (0.0,)):  # the page reports the pick just before it uploads
            time.sleep(wait)
            picked = next((n for n in (take_picked_name(flow, s, len(body), name if real else "", in_form) for s in sites) if n), "")
            if picked or not _PAGES_WITH_HELPER.get(origin):
                break
        if not picked and time.time() - _PICKED_CONTENT.get(content, 0.0) > 3600:
            continue
        if picked:
            trust_attached_name(picked)
            if len(_PICKED_CONTENT) > 5000:
                _PICKED_CONTENT.clear()
            _PICKED_CONTENT[content] = time.time()
        name = name if real else picked or "attachment"
        entry = {"raw_bytes": body, "content_type": ctype, "file_name": name}
        _queue_entry_bg_extract(entry)
        scan = _scan_upload_for_rules(body, ctype, "", name, entry, platform=platform, domain=domain, skip_backend=not is_ollama_inspection_enabled(domain))
        hit, rule, act = scan[1], scan[2], (scan[3] or "").upper()
        if hit and act in ("BLOCK", "REDACT"):
            kind, rule = ("Blocked" if act == "BLOCK" else "Redacted"), rule or "Guard Rule (file content)"
            print(f"[Gateway Proxy] UPLOAD REFUSED | {domain} | {name} | {len(body)} bytes | {kind} ({rule})", flush=True)
            flow.metadata["yp_upload_refused"] = True
            _consume_pending_name(domain, name)
            if not _log_upload_row(flow, domain, platform, client_ip, name, body, ctype, scan, kind, entry):
                flow.metadata["yp_upload_retry"] = True
            refused = refused or (rule, f"{kind}:\n\u2022 {name}\n\nThe file was not uploaded. Remove it, then send again.")
        elif picked and not scan[7]:
            passed.append((name, body, ctype, scan))
    for name, body, ctype, scan in passed:
        if refused:  # the whole request stops, so its clean files did not leave either
            _log_upload_row(flow, domain, platform, client_ip, name, body, ctype, scan, held=True)
        else:
            _log_passed_upload(flow, domain, platform, client_ip, name, body, ctype, scan)
    return refused


def _peek_pending_upload_name_any(domain: str, body: bytes = b"", ctype: str = "") -> str:
    """Pending real name for this host or any upload-family alias (Gemini START→CDN)."""
    domains = [domain]
    try:
        domains.extend(upload_domain_aliases(domain) or [])
    except Exception:
        pass
    seen: set[str] = set()
    for d in domains:
        key = (d or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        try:
            pending = peek_pending_upload_name_for_domain(d) or ""
        except Exception:
            pending = ""
        if (
            _is_real_user_upload_name(pending)
            and _pending_name_fits(pending, body or b"", ctype or "")
        ):
            return pending
    return ""


def _check_upload_before_it_leaves(flow, domain, platform, client_ip, raw_bytes, content_type, fname):
    """(rule, message) when a file holds Block/Redact content and must not be uploaded, else None.

    Anything it cannot decide (a piece missing, an unreadable file) is left to the check on Send.
    """
    data = _whole_upload_body(flow, bytes(raw_bytes or b""))
    if not data:
        return None
    goog_type = flow.request.headers.get("x-goog-upload-content-type") or ""
    upload_id = flow.request.query.get("upload_id") or ""
    with _UPLOAD_ID_NAMES_LOCK:
        started_as = _UPLOAD_ID_NAMES.get(upload_id, (0.0, ""))[1]
    fname = started_as or fname
    files = iter_multipart_file_parts(data, content_type)
    in_form = bool(files)
    if not _is_real_user_upload_name(fname or "") and len(files) < 2:
        fname = _picked_name_for(flow, domain, platform, files[0][1] if files else data) or fname
    if not files:
        payload, ctype, name = extract_upload_file_payload(data, goog_type or content_type, fname or "")
        files = [(name or fname or "", payload or data, ctype or goog_type or content_type)]
    passed: list = []
    for name, body, ctype in files:
        if not _is_real_user_upload_name(name or ""):
            name = fname if len(files) == 1 and _is_real_user_upload_name(fname or "") else ""
            waiting = "" if name else _peek_pending_upload_name_any(domain, body, ctype or "")
            name = name or waiting
        if not body or (not name and is_json_api_metadata_body(body)):
            continue
        try:
            from config_caches_rules import strip_sharepoint_drive_item_prefix as _sp_strip

            name = _sp_strip(name or "") or name
        except Exception:
            pass
        if not _is_real_user_upload_name(name or ""):
            try:
                pending = _peek_pending_upload_name_any(domain, body, ctype or "")
                # Never borrow another file's name (e.g. .png pending onto a PDF PUT).
                if pending:
                    name = pending
            except Exception:
                pass
        # Gemini/Copilot resumable bodies often omit Content-Disposition — still log Allowed
        # immediately with a type label (never wait for Send / bare "attachment").
        if not _is_real_user_upload_name(name or ""):
            try:
                name = _invent_upload_log_name(body, ctype or goog_type or content_type or "", name or "") or name
            except Exception:
                pass
        shown = name if _is_real_user_upload_name(name or "") else (name or "this file")
        entry = {"raw_bytes": body, "content_type": ctype, "file_name": name or "attachment"}
        _queue_entry_bg_extract(entry)
        scan = _scan_upload_for_rules(
            body, ctype, "", entry["file_name"], entry, platform=platform, domain=domain, skip_backend=not is_ollama_inspection_enabled(domain))
        hit, rule, act = scan[1], scan[2], (scan[3] or "").upper()
        if hit and act in ("BLOCK", "REDACT"):
            kind, rule = ("Blocked" if act == "BLOCK" else "Redacted"), rule or "Guard Rule (file content)"
            print(f"[Gateway Proxy] UPLOAD REFUSED | {domain} | {shown} | {len(body)} bytes | {kind} ({rule})", flush=True)
            flow.metadata["yp_upload_refused"] = True
            if name:
                _consume_pending_name(domain, name)  # or the next Send waits for a file that is gone
            if not _log_upload_row(flow, domain, platform, client_ip, entry["file_name"], body, ctype, scan, kind, entry):
                flow.metadata["yp_upload_retry"] = True
            return rule, f"{kind}:\n\u2022 {shown}\n\nThe file was not uploaded. Remove it, then send again."
        # Incomplete / errored extract must not freeze Allowed — Send (or a later full scan) decides.
        if not (len(scan) >= 8 and scan[7]):
            passed.append((entry["file_name"], body, ctype, scan))
    if extension_connected_in_this_browser():
        return None  # the extension logs the Send with its files
    h = flow.request.headers
    in_pieces = bool(h.get("x-goog-upload-command") or h.get("content-range"))
    # Gemini push.clients6 / content-push resumable often has upload_id without goog-command.
    try:
        _up = str((flow.request.query or {}).get("upload_protocol") or "").lower()
    except Exception:
        _up = ""
    resumable = bool(upload_id) or _up == "resumable"
    for name, body, ctype, scan in passed:
        real = _is_real_user_upload_name(name)
        # Skip pure metadata announces — never skip real file bytes on Gemini/Copilot upload APIs.
        if (
            not in_pieces
            and not in_form
            and not resumable
            and (not real or ("json" in (content_type or "").lower() and is_json_api_metadata_body(body)))
        ):
            continue
        _log_passed_upload(flow, domain, platform, client_ip, name, body, ctype, scan)
    return None


_PICKED_BY_UPLOAD: dict[str, str] = {}  # a refused upload is retried: same id, same name


def _picked_name_for(flow, domain, platform, body: bytes) -> str:
    upload_id = flow.request.query.get("upload_id") or ""
    name = _PICKED_BY_UPLOAD.get(upload_id, "") if upload_id else ""
    if not name:
        name = take_picked_name(flow, detect_target(domain)[2] or platform, len(body))
        if name:
            trust_attached_name(name)
        if name and upload_id:
            if len(_PICKED_BY_UPLOAD) > 2000:
                _PICKED_BY_UPLOAD.clear()
            _PICKED_BY_UPLOAD[upload_id] = name
    return name


# A nameless upload's row waits a moment: the site gets a token for the file (the upload's reply)
# and sends it back with the name in its next call (Gemini ProcessFile).
_NAME_WAIT_S = 6.0
_ROWS_WITHOUT_NAME: dict[str, dict] = {}  # token -> {"name", "event", "ts"}


def _note_upload_token(flow) -> None:
    wait = flow.metadata.get("yp_row_wait")
    if not wait or flow.response is None or flow.response.stream:
        return
    token = (flow.response.get_text(strict=False) or "").strip()
    if re.fullmatch(r"[\w/.:+=-]{16,400}", token):
        _ROWS_WITHOUT_NAME[token] = wait


def _learn_name_for_waiting_row(flow) -> None:
    """A request that carries the token of a nameless upload, followed by the file's name."""
    if not _ROWS_WITHOUT_NAME or flow.request.method != "POST" or getattr(flow.request, "stream", False):
        return
    raw = flow.request.content or b""
    if not raw or len(raw) > 256 * 1024:
        return
    text = urllib.parse.unquote(raw.decode("utf-8", errors="ignore"))
    for token, wait in list(_ROWS_WITHOUT_NAME.items()):
        if time.time() - wait["ts"] > 60:
            _ROWS_WITHOUT_NAME.pop(token, None)
            continue
        at = text.find(token)
        if at < 0:
            continue
        tail = re.sub(r'\\+"', '"', text[at + len(token):at + len(token) + 3000])
        tail = tail.partition('"')[2]  # past the quote that closes the token
        for quoted in re.findall(r'"([^"]{1,255})"', tail):
            try:
                quoted = json.loads(f'"{quoted}"') if "\\" in quoted else quoted
            except ValueError:
                pass
            if re.search(r"\.\w{1,10}$", quoted) and "/" not in quoted:
                trust_attached_name(quoted)
                wait["name"] = quoted
                break
        _ROWS_WITHOUT_NAME.pop(token, None)
        wait["event"].set()


_PAGES_WITH_HELPER: dict[str, bool] = {}  # hosts whose page reports picked files

# Uploads that already have their Prompt Log row: upload key -> time, and content hash -> time.
_UPLOAD_ROWS: dict[str, float] = {}
_LOGGED_AT_UPLOAD: dict[str, list] = {}
_UPLOAD_ROWS_LOCK = threading.Lock()


def _first_time(seen: dict, key: str, ttl: float) -> bool:
    """True once per key until ttl has passed."""
    now = time.time()
    with _UPLOAD_ROWS_LOCK:
        if now - seen.get(key, 0.0) <= ttl:
            return False
        for k in [k for k, t in seen.items() if now - t > 86400]:
            seen.pop(k, None)
        seen[key] = now
        return True


def _log_upload_row(flow, domain, platform, client_ip, name, body, ctype, scan, kind="", entry=None, held=False) -> bool:
    """One Prompt Log row for a file judged while it uploads. False when this is a retry of it.

    kind: "Blocked" / "Redacted" = the file did not leave; "" = it did (Allowed or Warned).
    held: clean, but stopped together with another file of the same request.
    """
    import hashlib

    text, hit, rule, action, _ex, images, evaluated, err = scan
    rule = rule or ("Guard Rule (file content)" if kind else "")
    sha = hashlib.sha256(body).hexdigest()
    # The page sends a refused file again by itself, with the same upload id. A person who picks the
    # file again gets a new id, and a new row.
    upload_id = flow.request.query.get("upload_id") or ""
    key = f"{upload_id or (flow.request.path.split('?', 1)[0] if kind else flow.id)}|{domain}|{name}|{sha}"
    if upload_id or kind:
        if not _first_time(_UPLOAD_ROWS, key, 3600.0 if upload_id else 60.0):
            return False
    else:
        # Passed: the caller logs each file of a request once, twins included.
        flow.metadata["yp_row_no"] = n = int(flow.metadata.get("yp_row_no") or 0) + 1
        key = f"{key}|{n}"
    partial = bool(kind and text and entry and entry.get("_early_text") == text)
    if kind:
        meta = {"scan_guard_decided": True, "scan_guard_action": kind, "is_blocked": True,
                "status": f"{kind} - not uploaded ({rule})"}
        if kind != "Blocked":
            meta["action"] = kind
    else:
        meta = _file_scan_guard_metadata(
            text, images, hit, rule, (action or "").upper(),
            scan_evaluated=evaluated, scan_eval_error=(err or ""))
        if not hit:
            meta.update(scan_guard_decided=True, scan_guard_action="Allowed", scan_rule_triggered="")
        if held:
            meta.update(scan_guard_decided=True, scan_guard_action="Held", action="Held", status="Allowed (held - not sent)",
                        is_warned=False, scan_rule_triggered="", multi_file_send_blocked=True)
        elif err:
            meta["status"] = "Allowed - file could not be read"
        else:
            with _UPLOAD_ROWS_LOCK:  # an unread file is judged again on Send
                if len(_LOGGED_AT_UPLOAD) > 5000:
                    _LOGGED_AT_UPLOAD.clear()
                _LOGGED_AT_UPLOAD.setdefault(_upload_site_key(domain, sha), []).append(time.time())
    if partial:
        meta["file_text_partial"] = True
    meta["file_row_id"] = hashlib.sha256(f"upload|{key}|{time.time()}".encode()).hexdigest()[:32]
    url, method = flow.request.url, flow.request.method
    shown_platform = detect_target(domain)[2] or platform

    def _send_row() -> bool:
        reply: dict = {}
        ok = post_upload_intercept(
            platform=shown_platform, prompt=name, client_ip=client_ip, domain=domain, url=url, method=method,
            file_name=name, raw_bytes=body, content_type=ctype, is_blocked=bool(kind),
            blocked_reason=rule if kind else "", extracted_text=text, upload_images=images or None,
            scan_guard=meta, reply=reply)
        if ok and partial:
            threading.Thread(target=_post_rest_of_file_text, args=(entry, reply.get("log_id") or "", name),
                             daemon=True, name="gateway-file-log-rest").start()
        return ok

    def _post() -> None:
        if not _send_row():
            meta["file_row_repost"] = True
            _retry_file_post_later(_send_row, name)

    _run_file_post(_post, name)
    return True


def _log_passed_upload(flow, domain, platform, client_ip, name, body, ctype, scan) -> None:
    """Row (and warning popup) for a Gemini / Copilot file that may be uploaded.

    Their Send does not always reach Guard with its files, so waiting for it lost these rows.
    """
    # Prefer START/pending name immediately so Allowed Prompt Log is not "attachment".
    if not _is_real_user_upload_name(name or ""):
        try:
            with _UPLOAD_ID_NAMES_LOCK:
                started = _UPLOAD_ID_NAMES.get(flow.request.query.get("upload_id") or "", (0.0, ""))[1]
            if _is_real_user_upload_name(started or ""):
                name = started
        except Exception:
            pass
    if not _is_real_user_upload_name(name or ""):
        try:
            pending = _peek_pending_upload_name_any(domain, body or b"", ctype or "")
            if pending:
                name = pending
        except Exception:
            pass
    if not _is_real_user_upload_name(name or ""):
        try:
            name = _invent_upload_log_name(body, ctype or "", name or "") or name
        except Exception:
            pass
    if not _is_real_user_upload_name(name) and flow.request.headers.get("x-goog-upload-command"):
        wait = flow.metadata["yp_row_wait"] = {"name": "", "event": threading.Event(), "ts": time.time()}

        def _when_named() -> None:
            wait["event"].wait(_NAME_WAIT_S)
            got = wait["name"] or name
            if not _is_real_user_upload_name(got or ""):
                try:
                    got = _peek_pending_upload_name_any(domain, body or b"", ctype or "") or got
                except Exception:
                    pass
            if not _is_real_user_upload_name(got or ""):
                try:
                    got = _invent_upload_log_name(body, ctype or "", got or "") or got
                except Exception:
                    pass
            _post_passed_upload(flow, domain, platform, client_ip, got or name, body, ctype, scan)

        job = (globals().get("wrap_client_ctx") or (lambda fn: fn))(_when_named)
        threading.Thread(target=job, daemon=True, name="gateway-file-name-wait").start()
        return
    _post_passed_upload(flow, domain, platform, client_ip, name, body, ctype, scan)


def maybe_log_allowed_upload_after_judge(
    entry: dict,
    *,
    scanned: str = "",
    hit: bool = False,
    rule: str = "",
    action: str = "",
    images=None,
    evaluated: bool = True,
    err: str = "",
) -> None:
    """Prompt Log backfill for Gemini/Copilot Allowed files judged after extract finished.

    Upload-time HOLD skips the row when OCR/extract is still running; Send may never
    carry the file. Once `_judge_upload_now` finishes Allowed/Warned, post the row once.
    """
    import hashlib

    domain = str((entry or {}).get("domain") or "").strip().lower()
    body = (entry or {}).get("raw_bytes") or b""
    body = bytes(body) if isinstance(body, (bytes, bytearray)) else b""
    if not domain or not body or not _checks_files_at_upload(domain):
        return
    name = str((entry or {}).get("file_name") or "").strip() or "attachment"
    try:
        from config_caches_rules import strip_sharepoint_drive_item_prefix as _sp

        name = _sp(name) or name
    except Exception:
        pass
    if not _is_real_user_upload_name(name):
        try:
            name = _peek_pending_upload_name_any(domain, body, str(entry.get("content_type") or "")) or name
        except Exception:
            pass
        if not _is_real_user_upload_name(name):
            try:
                name = _invent_upload_log_name(body, str(entry.get("content_type") or ""), name) or name
            except Exception:
                pass
    sha = hashlib.sha256(body).hexdigest()
    key = _upload_site_key(domain, sha)
    with _UPLOAD_ROWS_LOCK:
        if _LOGGED_AT_UPLOAD.get(key):
            return
        if len(_LOGGED_AT_UPLOAD) > 5000:
            _LOGGED_AT_UPLOAD.clear()
        _LOGGED_AT_UPLOAD.setdefault(key, []).append(time.time())
    act = (action or "").upper()
    scan = (
        scanned or "",
        bool(hit),
        rule or "",
        act,
        False,
        images,
        bool(evaluated),
        err or "",
    )
    meta = _file_scan_guard_metadata(
        scanned or "",
        images,
        bool(hit),
        rule or "",
        act,
        scan_evaluated=bool(evaluated),
        scan_eval_error=(err or ""),
    )
    if not hit:
        meta.update(scan_guard_decided=True, scan_guard_action="Allowed", scan_rule_triggered="")
    meta["file_row_id"] = hashlib.sha256(f"judge|{domain}|{sha}|{time.time()}".encode()).hexdigest()[:32]
    platform = detect_target(domain)[2] or domain
    url = str((entry or {}).get("url") or f"https://{domain}/")
    ctype = str((entry or {}).get("content_type") or "")

    def _post() -> None:
        ok = post_upload_intercept(
            platform=platform,
            prompt=name,
            client_ip="",
            domain=domain,
            url=url,
            method="POST",
            file_name=name,
            raw_bytes=body,
            content_type=ctype,
            is_blocked=False,
            blocked_reason="",
            extracted_text=scanned or "",
            upload_images=images or None,
            scan_guard=meta,
        )
        if ok:
            print(
                f"[Gateway Proxy] UPLOAD LOGGED | {domain} | {name} | {len(body)} bytes | "
                f"{f'Warned ({rule})' if hit else 'Allowed'}",
                flush=True,
            )

    _run_file_post(_post, name)


def _post_passed_upload(flow, domain, platform, client_ip, name, body, ctype, scan) -> None:
    try:
        from config_caches_rules import strip_sharepoint_drive_item_prefix

        name = strip_sharepoint_drive_item_prefix(name) or name
    except Exception:
        pass
    # Incomplete extract (OCR still running / scan error) must not freeze an Allowed row —
    # a later Pin hit on the same PDF used to create Allowed then Blocked duplicates.
    # Gemini/Copilot: judge-after-extract backfills the Prompt Log via maybe_log_allowed_upload_after_judge.
    if len(scan) >= 8 and scan[7]:
        print(
            f"[Gateway Proxy] UPLOAD HOLD (scan incomplete) | {domain} | {name} | {scan[7][:120]}",
            flush=True,
        )
        return
    if not _log_upload_row(flow, domain, platform, client_ip, name, body, ctype, scan):
        return
    hit, rule, action = scan[1], scan[2], (scan[3] or "").upper()
    print(f"[Gateway Proxy] UPLOAD LOGGED | {domain} | {name} | {len(body)} bytes | "
          f"{f'Warned ({rule})' if hit else 'Allowed'}", flush=True)
    if hit and action in ("WARN", "ALERT"):
        _notify_warn_redact(flow.request.pretty_host or domain, "Warned", rule or "policy", "", prompt=name)


_SENDS_WITH_LOGGED_FILES: dict[str, float] = {}


def send_files_logged_at_upload(domain: str, raw_text: str, mark: bool = False) -> bool:
    """This Send's files all had their row at upload. Asked again for the same Send (a later safety
    net, a network retry), the used-up cache must not read as files that were never captured."""
    import hashlib

    key = hashlib.sha256(f"{domain}|{raw_text or ''}".encode("utf-8", "ignore")).hexdigest()
    if mark:
        if len(_SENDS_WITH_LOGGED_FILES) > 2000:
            _SENDS_WITH_LOGGED_FILES.clear()
        _SENDS_WITH_LOGGED_FILES[key] = time.time()
        return True
    return bool(raw_text) and time.time() - _SENDS_WITH_LOGGED_FILES.get(key, 0.0) < 120


def drop_files_logged_at_upload(domain: str, rows: list) -> list:
    """Files of a Send that still need judging and a row of their own."""
    import hashlib

    if not rows or not (_checks_files_at_upload(domain) or _judges_picked_files(domain)):
        return rows
    keep = []
    for r in rows:
        key = _upload_site_key(domain, hashlib.sha256(r.get("raw_bytes") or b"").hexdigest())
        with _UPLOAD_ROWS_LOCK:
            logged = list(_LOGGED_AT_UPLOAD.get(key) or [])
        # Copilot OneDrive PUTs can finish tens of seconds before Send — keep a wide
        # window so Send does not re-judge and double-log Allowed then Blocked.
        if not any(abs(float(r.get("ts") or 0.0) - t) <= 180.0 for t in logged):
            keep.append(r)
    return keep


class BrowserAIInterceptor:

    def requestheaders(self, flow: http.HTTPFlow) -> None:
        """Let page, script, and settings calls pass through without buffering.

        A full-site lock must not be streamed. Otherwise the page opens and
        only the chat calls die, so the block page never appears.
        """
        try:
            # Claude Code: buffer ONLY /v1/messages (we read the newest user turn);
            # every other api.anthropic.com call streams straight through.
            _h = (flow.request.pretty_host or "").lower()
            try:
                if is_browser_background_request(_h, flow.request.path or "", flow.request.headers.get("content-type", "")):
                    flow.request.stream = True  # pass straight through, never buffered
                    return
            except NameError:
                pass
            if _h == "api.anthropic.com" or _h.endswith(".api.anthropic.com"):
                flow.request.stream = not _is_claude_code_messages_call(flow)
                return
            if _is_gemini_webchannel_send(flow):
                flow.request.stream = False  # need the body (small form POST)
                return
            if (
                is_site_status_request(flow) or is_block_event_request(flow) or _is_target_service_worker_script(flow)
                or (flow.request.path or "").startswith("/__yp_guard/")
            ):
                flow.request.stream = False  # answered by request() below, never upstream
                return
            try:
                bind_client_conn(flow)  # app vs browser decides which Block applies
                _bind_gemini_surface(flow)  # Gemini Ask panel has its own Block
            except Exception:
                pass
            blocked, _, _ = detect_site_block(flow.request.pretty_host or "")
            if blocked:
                flow.request.stream = False
                return
            # Copilot Midgard serverFn + Gemini Ask control-plane: always stream via
            # Guard (no body buffer / no DLP mutate) — buffering caused HTTP 502.
            path_l = (flow.request.path or "").lower()
            host_l = (flow.request.pretty_host or "").lower()
            if (
                "/_serverfn" in path_l
                or "/serverfn" in path_l
                or "/hwav2" in path_l
                or "loadcodeassist" in path_l
                or host_l.endswith(".svc.cloud.microsoft")
                or host_l.endswith("onecdn.static.microsoft")
            ):
                flow.request.stream = True
                return
            try:
                if request_must_buffer_google_file_upload(flow):
                    flow.request.stream = False
                    return
            except Exception:
                pass
            if _should_stream_without_inspection(flow):
                flow.request.stream = True
                _log_uninspected_upload(flow)
                _log_uninspected_chat_post(flow)
            elif _headers_look_like_file_body(flow):
                host_u = flow.request.pretty_host or ""
                is_t, dom, _p = detect_target(host_u)
                note_upload_started(flow.id, dom if is_t else (_resolve_upload_bind_domain(flow, host_u) or ""))
        except Exception:
            return

    def error(self, flow: http.HTTPFlow) -> None:
        """Upload cancelled / connection lost: a Send must not keep waiting for it."""
        note_upload_finished(flow.id)

    def __init__(self):
        print(f"[Gateway Proxy] Started. Backend: {GATEWAY_BACKEND_URL}")
        print(
            "[Gateway Proxy] Config refresh: background every 60s "
            "(targets/rules/controls; admin edits wake ~1s) — request path is memory-only (instant Block/Monitor)."
        )
        _ensure_background_config_refresh()

    def _apply_http_prompt(
        self,
        flow: http.HTTPFlow,
        domain: str,
        platform: str,
        prompt: str,
        client_ip: str,
        raw_text: str,
    ) -> None:
        """Common predict + block/warn for Target domains only (Prompt Logs).

        Search engines and unrelated sites must never reach predict / Prompt History.
        """
        # This Send used the typed text — a later file-only Send must not reuse it.
        try:
            consume_composer_caption(domain)
        except Exception:
            pass
        host = flow.request.pretty_host
        prompt = (prompt or "").strip()
        if not prompt:
            return
        try:
            begin_prompt_send()
        except Exception:
            pass
        # Responses-API wire (ChatGPT app / Codex, any client on it): only the user's own
        # typed words are a prompt. Agent loop steps resend the whole history ending in a
        # tool output, and the app writes its own turns (titles, injected skills) — those
        # logged tool output / skill files as "prompts" and masked them (corrupting the agent).
        try:
            from helpers_prompts import responses_api_user_prompt

            r_kind, r_text = responses_api_user_prompt(raw_text or "", flow.request.url)
        except Exception:
            r_kind, r_text = "", ""
        if r_kind in ("continuation", "side"):
            _send_eval_state.evaluated = True  # nothing typed — no full-body scan / mask either
            return
        if r_kind == "user":
            if not r_text:
                _send_eval_state.evaluated = True  # files-only Send: file policy owns it
                return
            prompt = r_text
        # Hard gate: Browser Monitor Target OR (desktop app + Apps Monitor ON).
        # Apps Monitor alone must NOT treat browser tabs as monitored Targets.
        try:
            bind_client_ua(str(flow.request.headers.get("User-Agent", "") or ""))
        except Exception:
            bind_client_ua("")
        try:
            from extract_office_backend import classify_client_monitor
            from config_caches_rules import is_apps_monitor_enabled

            mon = classify_client_monitor(domain or host or "")
        except Exception:
            mon = "browser"
        try:
            is_t, canon, _plat = detect_target(domain or host or "")
            if canon:
                domain = canon
            if mon == "app":
                if not is_apps_monitor_enabled(domain or host or ""):
                    return
                # Desktop Apps Monitor ON — predict even when Browser Monitor is OFF.
            elif not is_t:
                return
        except Exception:
            return
        if self._is_search_engine_host((host or "").lower().strip(".")):
            # Search Logs already recorded separately — never Prompt-predict a SERP.
            return
        if is_typeahead_channel(host, flow.request.path or ""):
            # Keystroke autosuggest ("h", "hi", …) — the real Send gets its own row.
            return
        # Same-text browser double-fire: reuse decision (never silent skip).
        if is_duplicate_event(domain, prompt, ttl=DEDUPE_TTL, mark=False):
            self._apply_duplicate_http_prompt(flow, domain, platform, prompt, client_ip, raw_text)
            return

        _log_full_prompt("PROMPT", flow.request.url or domain, prompt, f"via={platform}")

        allowed, rule_triggered, action, redacted_prompt, reply_text = evaluate_prompt_coalesced(
            platform=platform,
            domain=domain,
            prompt=prompt,
            client_ip=client_ip,
            url=flow.request.url,
            method=flow.request.method,
        )
        # Mark only after evaluate so a failed first attempt can retry.
        mark_duplicate_event(domain, prompt)
        clear_composer_state(domain)

        if not allowed:
            if (action or "").lower() in ("bot answered", "replied"):
                print(f"[Gateway Proxy] Reply Bot answered for {domain}")
            else:
                print(f"[Gateway Proxy] BLOCKED prompt to {domain} -> Rule: {rule_triggered}")
            make_blocked_response(flow, rule_triggered, host, reply_text=reply_text)
        elif action == "Warned":
            # WARN leaves text unchanged — still must toast (old !=prompt check skipped it).
            _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=prompt)
            if redacted_prompt and redacted_prompt != prompt:
                self._maybe_rewrite_redacted_http(
                    flow, domain, host, action, rule_triggered, prompt, redacted_prompt, raw_text, reply_text,
                )
        elif redacted_prompt and redacted_prompt != prompt:
            # Redact mask, or Prompt Optimization (Allowed + shorter forward_prompt).
            act_l = str(action or "").lower()
            if act_l in ("allowed", "allow", ""):
                print(
                    f"[Gateway Proxy] PROMPT OPTIMIZE rewrite | {domain} | {len(prompt)}→{len(redacted_prompt)} chars",
                    flush=True,
                )
            self._maybe_rewrite_redacted_http(
                flow, domain, host, action or "Allowed", rule_triggered, prompt, redacted_prompt, raw_text, reply_text,
            )

    def _maybe_handle_proto_send(self, flow: http.HTTPFlow, host: str) -> bool:
        """Predict + Block/Redact for binary protobuf chat sends on Target domains.

        Returns True when this request was a protobuf call on a Target (handled or
        deliberately skipped), so the JSON path does not run on binary bytes.
        """
        req = flow.request
        if (req.method or "").upper() not in ("POST", "PUT", "PATCH"):
            return False
        ct = req.headers.get("content-type", "") or ""
        if not proto_is_content_type(ct):
            return False
        is_t, domain, platform = detect_target(host or "")
        if not is_t:
            return False
        path = req.path or ""
        if not proto_method_may_send(path):
            return True  # read-only RPC (Get/List/Stream/Report…): no user text to check
        try:
            raw = req.get_content(strict=False) or b""
        except Exception:
            raw = req.raw_content or b""
        decoded = proto_decode_body(raw, ct)
        if decoded is None:
            print(
                f"[Gateway Proxy] Proto send unreadable (compressed/unknown) | {domain} {path.split('?', 1)[0]} | len={len(raw)}",
                flush=True,
            )
            return False
        texts = proto_user_texts(decoded)
        if not texts:
            return True
        rules = []
        try:
            rules = list(get_guard_rules() or [])
        except Exception:
            rules = []
        prompt = texts[0]
        # Other text fields that hit a Guard Rule are part of what is checked too.
        extra = [t for t in texts[1:] if t not in prompt and any(rule_matches_prompt(r, t) for r in rules)]
        full_prompt = "\n".join([prompt] + extra)

        try:
            bind_client_ua(str(req.headers.get("User-Agent", "") or ""))
        except Exception:
            pass
        client_ip = get_client_ip(flow)
        try:
            begin_prompt_send()
        except Exception:
            pass
        if is_duplicate_event(domain, full_prompt, ttl=DEDUPE_TTL, mark=False):
            # Retransmit of the same send still enforces. A later identical Send logs again.
            try:
                _dup_dec = get_remembered_guard_decision(domain, full_prompt)
                log_repeat_prompt_if_new_send(
                    platform, domain, full_prompt, client_ip, req.url, req.method,
                    decision=_dup_dec,
                )
            except Exception:
                pass
        _log_full_prompt("PROMPT", req.url or domain, full_prompt, f"via={platform} | protobuf")
        allowed, rule_triggered, action, redacted_prompt, reply_text = evaluate_prompt_coalesced(
            platform=platform,
            domain=domain,
            prompt=full_prompt,
            client_ip=client_ip,
            url=req.url,
            method=req.method,
        )
        mark_duplicate_event(domain, full_prompt)
        if not allowed:
            if (action or "").lower() in ("bot answered", "replied"):
                print(f"[Gateway Proxy] Reply Bot answered for {domain}")
            else:
                print(f"[Gateway Proxy] BLOCKED prompt to {domain} (protobuf) -> Rule: {rule_triggered}")
            _proto_blocked_response(flow, rule_triggered, reply_text)
            return True
        if action != "Redacted":
            if (action or "").lower() in ("warned", "warn", "alert"):
                try:
                    _notify_warn_redact(host or domain, action, rule_triggered, reply_text, prompt=full_prompt)
                except Exception:
                    pass
            return True  # Allowed / Warned: forward (warn toast above)

        # REDACT rule + Block→mask (evaluate_prompt_coalesced already converted BLOCK).
        # Mask EVERY string field that still hits a BLOCK/REDACT regex — not only texts[0].
        # (Claude.app embeds locale/model ids + the typed prompt in the same protobuf.)
        mask_rules = [
            r for r in rules
            if (r.get("action") or "").upper() in ("REDACT", "BLOCK") and r.get("regex") is not None
        ]
        block_mask = False
        try:
            block_mask = bool(is_block_masked_reply(reply_text))
        except Exception:
            block_mask = False

        def _full_x(m) -> str:
            v = m.group(0)
            return "".join("X" if ch.isalnum() else ch for ch in v)

        def _mask(text: str) -> str:
            out = text or ""
            stripped = out.strip()
            # Whole evaluated prompt (or the primary field) → use server redacted_prompt.
            if redacted_prompt and stripped and stripped in (prompt.strip(), full_prompt.strip()):
                if stripped == full_prompt.strip():
                    return redacted_prompt
                if stripped == prompt.strip() and not extra:
                    return redacted_prompt if len(redacted_prompt) == len(prompt) or prompt in full_prompt else redacted_prompt
            for r in mask_rules:
                try:
                    act_u = (r.get("action") or "").upper()
                    if act_u == "BLOCK" or block_mask:
                        out = r["regex"].sub(_full_x, out)
                    else:
                        out = r["regex"].sub(lambda m: mask_sensitive_value(m.group(0)), out)
                except Exception:
                    pass
            return out

        new_decoded = proto_rewrite_texts(decoded, _mask)
        new_body = proto_encode_body(new_decoded)
        # Fail closed: every BLOCK/REDACT hit must be gone from what we forward.
        leaked = False
        check = proto_decode_body(new_body, ct)
        if check is None:
            leaked = True
        else:
            for t in proto_user_texts(check):
                if any(rule_matches_prompt(r, t) for r in mask_rules):
                    leaked = True
                    break
        if leaked or new_body == raw:
            print(f"[Gateway Proxy] REDACT inject miss (protobuf) — BLOCKING | {domain} | rule={rule_triggered}")
            _proto_blocked_response(
                flow,
                rule_triggered or "Redaction failed",
                ("" if block_mask else (reply_text or "").strip())
                or "Sensitive content could not be redacted safely. Request blocked by YP-Raksha.",
            )
            return True
        req.content = new_body
        try:
            _notify_warn_redact(host or domain, action, rule_triggered, reply_text, prompt=full_prompt)
        except Exception:
            pass
        print(
            f"[Gateway Proxy] REDACTED rewrite OK | {domain} -> Rule: {rule_triggered} "
            f"(protobuf{', block→mask' if block_mask else ''})"
        )
        return True

    def _maybe_rewrite_redacted_http(
        self,
        flow: http.HTTPFlow,
        domain: str,
        host: str,
        action: str,
        rule_triggered: str,
        prompt: str,
        redacted_prompt: str,
        raw_text: str,
        reply_text: str = "",
        *,
        confident_send: bool | None = None,
    ) -> None:
        """Log + toast already ran; rewrite wire body only on finished Sends (not typing sync)."""
        act_l = str(action or "").strip().lower()
        if not redacted_prompt or redacted_prompt == prompt:
            return
        if act_l not in ("redacted", "redact", "allowed", "allow", "warned", "warn"):
            return
        raw_bytes = flow.request.content or b""
        try:
            ok = should_redact_rewrite_request(
                flow.request.path or "",
                raw_text or "",
                raw_bytes,
                host or "",
                domain or "",
                prompt or "",
                confident_send=confident_send,
            )
        except Exception:
            ok = confident_send is not False
        if not ok:
            return
        self._rewrite_or_fail_closed(
            flow, domain, host, action, rule_triggered, prompt, redacted_prompt, raw_text, reply_text
        )

    def _maybe_rewrite_redacted_ws(
        self,
        flow: http.HTTPFlow,
        msg,
        host: str,
        domain: str,
        action: str,
        rule_triggered: str,
        content: str,
        prompt: str,
        redacted_prompt: str,
        reply_text: str = "",
        *,
        confident_send: bool | None = None,
    ) -> None:
        act_l = str(action or "").strip().lower()
        if not redacted_prompt or redacted_prompt == prompt:
            return
        if act_l not in ("redacted", "redact", "allowed", "allow", "warned", "warn"):
            return
        ws_bytes = (content or "").encode("utf-8", errors="ignore")
        try:
            ok = should_redact_rewrite_request(
                flow.request.path or "",
                content or "",
                ws_bytes,
                host or "",
                domain or "",
                prompt or "",
                confident_send=confident_send,
            )
        except Exception:
            ok = confident_send is not False
        if not ok:
            return
        self._rewrite_ws_or_fail_closed(
            flow, msg, host, domain, action, rule_triggered,
            content, prompt, redacted_prompt, reply_text,
        )

    def _rewrite_or_fail_closed(
        self,
        flow: http.HTTPFlow,
        domain: str,
        host: str,
        action: str,
        rule_triggered: str,
        prompt: str,
        redacted_prompt: str,
        raw_text: str,
        reply_text: str = "",
    ) -> None:
        """Apply Warn/Redact/Optimize body rewrite. REDACT must never forward the original text."""
        act_l = str(action or "").strip().lower()
        if act_l in ("redacted", "redact", "warned", "warn"):
            _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=prompt)
        ok = False
        try:
            ok = bool(inject_warned_into_request(flow, raw_text, prompt, redacted_prompt))
        except Exception as e:
            print(f"[Gateway Proxy WARNING] rewrite failed | {domain}: {e}")
            ok = False
        if ok:
            try:
                body = (flow.request.content or b"").decode("utf-8", errors="ignore")
                # Inject claimed success but original still present without mask → treat as miss.
                if (
                    prompt
                    and redacted_prompt
                    and prompt != redacted_prompt
                    and prompt in body
                    and redacted_prompt not in body
                ):
                    ok = False
            except Exception:
                pass
        if ok:
            label = "PROMPT OPTIMIZE" if act_l in ("allowed", "allow") else str(action or "REWRITE").upper()
            print(f"[Gateway Proxy] {label} rewrite OK | {domain} -> Rule: {rule_triggered or '-'}")
            return
        if act_l in ("redacted", "redact"):
            # Fail closed: never send unredacted sensitive content.
            print(f"[Gateway Proxy] REDACT inject miss — BLOCKING | {domain} | rule={rule_triggered}")
            make_blocked_response(
                flow,
                rule_triggered or "Redaction failed",
                host,
                reply_text=("" if is_block_masked_reply(reply_text) else (reply_text or "").strip())
                or "Sensitive content could not be redacted safely. Request blocked by YP-Raksha.",
            )
            return
        # Warned / Prompt Optimization: fail-open — keep original on the wire.
        print(
            f"[Gateway Proxy WARNING] {action or 'rewrite'} inject miss | {domain} | forwarding original (fail-open)",
            flush=True,
        )

    def _rewrite_ws_or_fail_closed(
        self,
        flow: http.HTTPFlow,
        msg,
        host: str,
        domain: str,
        action: str,
        rule_triggered: str,
        content: str,
        prompt: str,
        redacted_prompt: str,
        reply_text: str = "",
    ) -> None:
        """WebSocket Warn/Redact rewrite. REDACT never lets original text through."""
        _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=prompt)
        p_strip = (prompt or "").strip()
        r_strip = (redacted_prompt or "").strip()

        # If payload was already redacted by the client extension/hook, allow it through without dropping!
        if action == "Redacted":
            if (r_strip and r_strip in content) or ("[REDACTED]" in content) or ("[redacted]" in content):
                if not p_strip or p_strip not in content:
                    print(f"[Gateway Proxy] REDACT WS already sanitized | {domain}")
                    return

        new_content = inject_warned_prompt(content, prompt, redacted_prompt)
        if not new_content and p_strip and p_strip in content:
            new_content = content.replace(p_strip, r_strip)
        try:
            from config_caches_rules import is_block_reply
            if is_block_reply(reply_text) and p_strip:
                import json as _j
                base = new_content or content
                p_esc = _j.dumps(p_strip)[1:-1]
                r_esc = _j.dumps(r_strip)[1:-1]
                if p_esc in base:
                    base = base.replace(p_esc, r_esc)
                if p_strip in base:
                    base = base.replace(p_strip, r_strip)
                if p_strip in base or p_esc in base:
                    print(f"[Gateway Proxy] BLOCK->REPLY WS original still present — dropping | {domain}")
                    _drop_websocket_outbound(msg)
                    inject_websocket_reply(flow, host, BLOCK_REPLY_FALLBACK)
                    return
                new_content = base if base != content else new_content
        except Exception:
            pass
        if not new_content and p_strip:
            try:
                import json
                p_esc = json.dumps(p_strip)[1:-1]
                r_esc = json.dumps(r_strip)[1:-1]
                if p_esc and p_esc in content:
                    new_content = content.replace(p_esc, r_esc)
            except Exception:
                pass

        if action == "Redacted":
            target_txt = new_content or content
            for r in get_guard_rules():
                if (r.get("action") or "").upper() == "REDACT" and r.get("pattern"):
                    try:
                        pat = r.get("pattern", "")
                        while pat.startswith("^"):
                            pat = pat[1:]
                        while pat.endswith("$"):
                            pat = pat[:-1]
                        if pat:
                            target_txt = re.sub(
                                pat,
                                lambda m: mask_sensitive_value(m.group(0)),
                                target_txt,
                                flags=re.IGNORECASE,
                            )
                    except Exception:
                        pass
            new_content = target_txt if target_txt != content else new_content
            if new_content and new_content != content:
                if content.endswith("\x1e") and not new_content.endswith("\x1e"):
                    new_content += "\x1e"
                _set_websocket_message_payload(msg, new_content)
                print(f"[Gateway Proxy] REDACT WS rewrite OK | {domain}")
                return

            if not p_strip or p_strip not in content or "[REDACTED]" in content or "[redacted]" in content:
                print(f"[Gateway Proxy] REDACT WS content already safe | {domain}")
                return

            print(f"[Gateway Proxy] REDACT WS inject miss — BLOCKING | {domain}")
            _drop_websocket_outbound(msg)
            inject_websocket_reply(
                flow,
                host,
                ("" if is_block_masked_reply(reply_text) else (reply_text or "").strip())
                or "Sensitive content could not be redacted safely. Request blocked by YP-Raksha.",
            )
            return
        if new_content:
            if content.endswith("\x1e") and not new_content.endswith("\x1e"):
                new_content += "\x1e"
            _set_websocket_message_payload(msg, new_content)

    def _apply_duplicate_http_prompt(
        self,
        flow: http.HTTPFlow,
        domain: str,
        platform: str,
        prompt: str,
        client_ip: str,
        raw_text: str,
    ) -> None:
        """ChatGPT/Claude often double-fire the same Send — never silent-allow the retry."""
        # Remembered verdict IS an evaluation — keep the "Chat send NOT evaluated" diag quiet.
        _send_eval_state.evaluated = True
        host = flow.request.pretty_host
        decision = get_remembered_guard_decision(domain, prompt)
        if decision is None:
            decision = evaluate_prompt_coalesced(
                platform=platform,
                domain=domain,
                prompt=prompt,
                client_ip=client_ip,
                url=flow.request.url,
                method=flow.request.method,
            )
        allowed, rule_triggered, action, redacted_prompt, reply_text = decision
        try:
            log_repeat_prompt_if_new_send(
                platform, domain, prompt, client_ip, flow.request.url, flow.request.method,
                decision=decision,
            )
        except Exception:
            pass
        if not allowed:
            print(f"[Gateway Proxy] BLOCKED duplicate prompt to {domain} -> Rule: {rule_triggered}")
            make_blocked_response(flow, rule_triggered, host, reply_text=reply_text)
        elif action == "Warned":
            # WARN leaves text unchanged — still must toast (old !=prompt check skipped it).
            _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=prompt)
            if redacted_prompt and redacted_prompt != prompt:
                self._maybe_rewrite_redacted_http(
                    flow, domain, host, action, rule_triggered, prompt, redacted_prompt, raw_text, reply_text,
                )
        elif redacted_prompt and redacted_prompt != prompt:
            self._maybe_rewrite_redacted_http(
                flow, domain, host, action or "Allowed", rule_triggered, prompt, redacted_prompt, raw_text, reply_text,
            )
    def _file_send_maybe_block(
        self,
        flow: http.HTTPFlow,
        domain: str,
        platform: str,
        client_ip: str,
        raw_text: str,
        content_type: str,
        path: str,
        user_prompt_hint: str = "",
        raw_bytes: bytes = b"",
    ) -> tuple[bool, int, bool]:
        """Scan attached/cached files on Send. Returns (blocked, files_processed, caption_consumed)."""
        rewrite_out: dict = {}
        should_block_file, file_block_msg, redact_notice, n_processed, caption_consumed = enforce_file_send_policy(
            platform=platform,
            domain=domain,
            host=flow.request.pretty_host,
            client_ip=client_ip,
            url=flow.request.url,
            method=flow.request.method,
            raw_text=raw_text,
            raw_bytes=raw_bytes if raw_bytes else (flow.request.content or b""),
            user_prompt_hint=user_prompt_hint,
            content_type=content_type,
            file_name_hint=(
                extract_filename_from_upload(flow, raw_text)
                or extract_attachment_filename_from_send(raw_text)
            ),
            path=path,
            rewrite_out=rewrite_out,
        )
        if should_block_file:
            # Prefer a clear rule label so the toast matches desktop File-check wording.
            _msg_l = (file_block_msg or "").lower()
            if "redacted:" in _msg_l and "blocked:" not in _msg_l:
                _file_rule = "Data Redaction"
            elif "blocked:" in _msg_l or "block upload" in _msg_l:
                _file_rule = "File Block"
            else:
                _file_rule = "File Policy"
            make_blocked_response(
                flow, _file_rule, flow.request.pretty_host, reply_text=file_block_msg,
                desktop_finish=True,
            )
            return True, n_processed, caption_consumed
        # Per-file Send filter: Blocked/Redact files stripped, the rest of the Send goes out.
        rewritten = (rewrite_out.get("rewritten_text") or "") if isinstance(rewrite_out, dict) else ""
        if rewritten:
            try:
                flow.request.content = rewritten.encode("utf-8")
                raw_text = rewritten
                print(f"[Gateway Proxy] FILE SEND rewritten (not-sent files removed) | {domain}")
            except Exception as e:
                print(f"[Gateway Proxy WARNING] FILE SEND rewrite failed: {e}")
        if redact_notice:
            caption = extract_prompt_universal(
                flow.request.content or b"", content_type, host=flow.request.pretty_host, url=flow.request.url,
            ) or ""
            caption = (caption or "").strip()
            try:
                new_content = inject_file_redact_notice(raw_text, redact_notice, caption)
                if new_content:
                    flow.request.content = new_content.encode("utf-8")
                    print(f"[Gateway Proxy] FILE REDACT notice injected | {domain}")
                else:
                    print(f"[Gateway Proxy WARNING] FILE REDACT inject miss | {domain}")
            except Exception as e:
                print(f"[Gateway Proxy WARNING] FILE REDACT inject failed: {e}")
            # Same OK toast as text Redact when extension is OFF / desktop (browser in-page owns it otherwise).
            try:
                _notify_warn_redact(
                    flow.request.pretty_host or domain,
                    "Redacted",
                    "Data Redaction",
                    reply_text=redact_notice or "",
                )
            except Exception:
                pass
        return False, n_processed, caption_consumed

    def _check_file_upload_dlp(
        self,
        flow: http.HTTPFlow,
        domain: str,
        platform: str,
        client_ip: str,
        raw_bytes: bytes,
        raw_text: str,
        content_type: str,
        fname: str,
    ) -> tuple[bool, str, str, str]:
        """Check if a file upload violates corporate policies (Block Upload or Guard DLP Rules).
        Returns (should_block, blocked_reason, reply_warning, extracted_text).

        Never blocks non-Target hosts — normal websites/apps must stay unaffected.
        """
        # Fail-open for anything that is not an admin Target Website / Apps Target
        # (or a CDN bind of one). Apps Monitor alone must still judge Gemini/Copilot uploads.
        try:
            is_t, _, _ = detect_target(domain or "")
            if not is_t:
                host_u = ""
                try:
                    host_u = (flow.request.pretty_host or "").lower()
                except Exception:
                    host_u = ""
                _app = _desktop_app_target(domain or host_u)
                if _app:
                    is_t = True
                    if not (platform or "").strip():
                        platform = _app[1] or platform
                elif is_apps_monitor_enabled(domain or "") or is_apps_monitor_enabled(host_u):
                    _ad, _ap = get_apps_target(domain or host_u)
                    if _ad and _platform_is_gemini_or_copilot(_ap, _ad):
                        is_t = True
                        if not (platform or "").strip():
                            platform = _ap or platform
            if not is_t:
                return False, "", "", ""
        except Exception:
            return False, "", "", ""

        refused_login = refuse_send_of_personal_account(domain, f"upload|{fname}|{len(raw_bytes or b'')}")
        if refused_login:
            return True, "Corporate AI Workspace Policy", refused_login, ""

        # 1. Master Block Upload — only on upload_target_websites (or ALL Targets)
        if controls_active("block_upload") and _upload_site_applies(domain or ""):
            warn = (get_control_settings().get("upload_warning") or "").strip() or "File uploads are blocked by corporate upload policy."
            return True, "Block Upload", warn, ""

        # 1b. File-type policy (extension ON or OFF — proxy enforces on upload path too)
        try:
            violates, fmsg = file_extension_violates(domain or "", fname or "")
            if violates:
                return True, "Restricted File Type", fmsg, ""
        except Exception:
            pass

        # 1c. Apps whose chat Send never reaches Guard: this upload is the only chance to check.
        try:
            held = _check_unseen_send_upload(flow, domain, platform, client_ip, raw_bytes, content_type, fname)
            if held:
                flow.metadata["yp_upload_refused"] = True
                return True, held[0], held[1], ""
        except Exception as exc:
            print(f"[Gateway Proxy WARNING] upload-time check failed - file not allowed | {domain}: {exc}", flush=True)
            return True, "File Verification Failed", FILE_NOT_READ_MESSAGE, ""

        # 1d. Gemini and Copilot, app and website alike: a Block/Redact file never leaves.
        if _checks_files_at_upload(domain) and not _unseen_send_app(flow):
            try:
                refused = _check_upload_before_it_leaves(
                    flow, domain, platform, client_ip, raw_bytes, content_type, fname)
                if refused:
                    return True, refused[0], refused[1], ""
            except Exception as exc:
                print(f"[Gateway Proxy WARNING] upload-time check failed - checked on Send instead | {domain}: {exc}", flush=True)

        elif _judges_picked_files(domain):
            try:
                refused = _check_picked_upload(flow, domain, platform, client_ip, raw_bytes, content_type, fname)
                if refused:
                    return True, refused[0], refused[1], ""
            except Exception as exc:
                print(f"[Gateway Proxy WARNING] upload-time check failed - checked on Send instead | {domain}: {exc}", flush=True)

        # 2. Every other upload goes through untouched (desktop apps, what a page sends on its own).
        # Text is extracted in the background right after caching (cache_upload_file) and the
        # verdict is decided + logged only on Send.
        return False, "", "", ""

    def _detect_search_browser(self, flow: http.HTTPFlow) -> str:
        """Label the browser. Any current or future browser is still search-logged."""
        hdrs = dict(flow.request.headers) if hasattr(flow.request, "headers") else {}
        return _search_browser_label(
            flow.request.headers.get("user-agent", "") or "",
            flow.request.headers.get("sec-ch-ua", "") or "",
            headers=hdrs,
        )

    @staticmethod
    def _decode_bing_click_u(u_val: str) -> str:
        """Decode Bing/Edge result redirect `u=a1…` (base64url) to the destination URL."""
        import base64
        import urllib.parse

        raw = (u_val or "").strip()
        if not raw:
            return ""
        # Plain URL sometimes appears without a1 prefix
        if raw.startswith("http://") or raw.startswith("https://"):
            return raw
        # a1 / a1aHR0… — strip leading letter+digit marker then pad base64
        payload = raw
        if len(raw) > 2 and raw[0].isalpha() and raw[1].isdigit():
            payload = raw[2:]
        pad = "=" * ((4 - (len(payload) % 4)) % 4)
        for candidate in (payload + pad, payload):
            try:
                decoded = base64.urlsafe_b64decode(candidate.encode("ascii", errors="ignore")).decode(
                    "utf-8", errors="ignore"
                )
                decoded = (decoded or "").strip()
                if decoded.startswith("http://") or decoded.startswith("https://"):
                    return decoded
                # Sometimes nested once
                if decoded and not decoded.startswith("http"):
                    again = urllib.parse.unquote(decoded)
                    if again.startswith("http"):
                        return again
            except Exception:
                continue
        return ""

    @staticmethod
    def _is_committed_search_navigation(flow: http.HTTPFlow) -> bool:
        """True only for top-level address-bar / Enter navigations — not page widgets or prefetch.

        Edge/Bing SERP + MSN NTP fire dozens of subresource requests that carry `q=`
        (related searches, cards, suggest). Google mostly uses dedicated suggest paths;
        Bing reuses `/search?q=` so we must gate on Sec-Fetch document navigate.
        """
        method = (flow.request.method or "GET").upper()
        if method not in ("GET", "HEAD"):
            return False
        dest = (flow.request.headers.get("sec-fetch-dest") or "").lower().strip()
        mode = (flow.request.headers.get("sec-fetch-mode") or "").lower().strip()
        user = (flow.request.headers.get("sec-fetch-user") or "").strip()
        # Explicit user activation on a document navigation (typed + Enter / link open)
        if dest == "document" and mode in ("navigate", "nested-navigate"):
            return True
        # Legacy clients without Sec-Fetch — allow; modern Edge/Chrome always send them.
        if not dest and not mode:
            return True
        # sec-fetch-user: ?1 means user-initiated navigation even if dest is odd
        if user == "?1":
            if mode in ("navigate", "nested-navigate", ""):
                return True
        return False

    @staticmethod
    def _is_user_search_navigation(flow: http.HTTPFlow) -> bool:
        """True for typed/clicked SERP navigations — not NTP / feed auto-loads.

        Modern Chromium always sends Sec-Fetch-*. Auto new-tab feed cards navigate with
        synthetic q= but omit sec-fetch-user; real address-bar / Enter searches include
        sec-fetch-user: ?1 (structured-header boolean true).
        """
        if not BrowserAIInterceptor._is_committed_search_navigation(flow):
            return False
        dest = (flow.request.headers.get("sec-fetch-dest") or "").lower().strip()
        mode = (flow.request.headers.get("sec-fetch-mode") or "").lower().strip()
        user = (flow.request.headers.get("sec-fetch-user") or "").strip()
        if dest or mode:
            return user == "?1"
        return True

    # Back-compat alias (Bing NTP fix + tests)
    _is_bing_user_search_navigation = _is_user_search_navigation

    @staticmethod
    def _is_instant_search_xhr(flow: http.HTTPFlow) -> bool:
        """True for Instant Search keystroke rewrites (/search?q= via xhr/fetch), not document nav."""
        method = (flow.request.method or "GET").upper()
        if method not in ("GET", "HEAD"):
            return False
        dest = (flow.request.headers.get("sec-fetch-dest") or "").lower().strip()
        mode = (flow.request.headers.get("sec-fetch-mode") or "").lower().strip()
        if dest in ("document", "nested-document", "iframe", "frame", "embed", "object"):
            return False
        if mode in ("navigate", "nested-navigate"):
            return False
        # Legacy clients with no Sec-Fetch — not treated as Instant XHR (use user-nav path).
        if not dest and not mode:
            return False
        return mode in ("cors", "no-cors", "same-origin", "") or dest in ("empty", "")

    @staticmethod
    def _is_eligible_search_query_request(flow: http.HTTPFlow) -> bool:
        """User Enter/click SERP, or Instant Search xhr while typing (coalesced later)."""
        return (
            BrowserAIInterceptor._is_user_search_navigation(flow)
            or BrowserAIInterceptor._is_instant_search_xhr(flow)
        )

    @staticmethod
    def _is_bing_committed_search_path(path_l: str) -> bool:
        """Paths that represent a real Bing/Edge search results page (not NTP/MSN cards)."""
        p = (path_l or "").split("?", 1)[0]
        if p in ("/search", "/images/search", "/videos/search", "/news/search", "/shop", "/maps"):
            return True
        if p.startswith("/images/search") or p.startswith("/videos/search") or p.startswith("/news/search"):
            return True
        if p.startswith("/maps") and ("/search" in p or p == "/maps"):
            return True
        return False

    @staticmethod
    def _is_bing_ntp_form(form: str) -> bool:
        """Bing/MSN new-tab / homepage feed form codes (not address-bar / search-box).

        Keep this narrow: real Bing box searches often use QBLH/QBRE/EDGE*; a broad
        ``hp*`` prefix would also drop legitimate homepage search-box submits.
        """
        f = (form or "").strip().lower()
        if not f:
            return False
        if f.startswith(("msn", "ntp", "hnws", "anaheim", "hpntp", "hpend", "hpcm")):
            return True
        return False

    @staticmethod
    def _is_search_engine_host(h: str) -> bool:
        """Search hosts for Search Logs only (never Prompt Logs / DLP)."""
        h = (h or "").lower().strip(".")
        if not h:
            return False
        if h.startswith("google.") or h.startswith("www.google.") or h.endswith(".google.com") or ".google.co." in h or ".google." in h:
            # Keep gemini/aistudio/etc. out of Search Logs — those are Prompt Targets.
            if any(
                x in h
                for x in (
                    "gemini.",
                    "aistudio.",
                    "bard.",
                    "notebooklm.",
                    "clients6.google",
                    "googleapis.com",
                    "gstatic.com",
                )
            ):
                return False
            return True
        if (
            h in ("bing.com", "www.bing.com", "duckduckgo.com", "html.duckduckgo.com", "search.brave.com", "brave.com", "ecosia.org", "www.ecosia.org", "startpage.com", "www.startpage.com", "ask.com", "www.ask.com", "baidu.com", "www.baidu.com", "yandex.com", "www.yandex.com", "yandex.ru", "ya.ru")
            or h.endswith(".bing.com")
            or "edgeservices.bing" in h
            or h.endswith(".duckduckgo.com")
            or h.endswith(".brave.com")
            or h.endswith(".ecosia.org")
            or h.endswith(".startpage.com")
            or h.endswith(".ask.com")
            or h.endswith(".baidu.com")
            or h.endswith(".yandex.com")
            or h.endswith(".yandex.ru")
            or h.endswith(".ya.ru")
        ):
            return True
        if h in ("msn.com", "www.msn.com") or h.endswith(".msn.com"):
            return True
        # Yahoo Search only — mail/finance/news.yahoo must not become Search Logs.
        if (
            h == "search.yahoo.com"
            or h.endswith(".search.yahoo.com")
            or h.startswith("search.yahoo.")
            or "rds.yahoo" in h
        ):
            return True
        for _lbl, _hosts in _EXTRA_SEARCH_ENGINES:
            if any(h == x or h.endswith("." + x) for x in _hosts):
                return True
        return False

    # Unambiguous Edge/MSN feed tokens — never a real typed search worth logging.
    _BING_NTP_ALWAYS_DROP_QUERIES = frozenset({
        "topstories",
        "foodanddrink",
    })
    # Feed verticals that are also plausible real one-word searches — drop only
    # when host/form looks like NTP/MSN (so "weather" typed in Bing still logs).
    _BING_NTP_CONTEXT_DROP_QUERIES = frozenset({
        "enterprise",
        "weather",
        "sports",
        "money",
        "finance",
        "entertainment",
        "lifestyle",
        "health",
        "travel",
        "autos",
        "video",
        "shopping",
        "windows",
        "news",
        "movies",
        "gaming",
        "music",
    })
    # Union kept for tests / SERP index quick checks.
    _BING_NTP_SYNTHETIC_QUERIES = _BING_NTP_ALWAYS_DROP_QUERIES | _BING_NTP_CONTEXT_DROP_QUERIES

    @staticmethod
    def _is_junk_search_query(q: str) -> bool:
        """Drop empty queries. Valid short queries like 'c', 'ai', 'go' are kept."""
        t = (q or "").strip()
        if not t:
            return True
        return False

    @staticmethod
    def _is_bing_ntp_host(host: str) -> bool:
        h = (host or "").lower().strip(".")
        return bool(
            h.endswith("msn.com")
            or h == "msn.com"
            or "edgeservices.bing" in h
            or h.startswith("ntp.")
        )

    @staticmethod
    def _is_bing_ntp_synthetic_query(q: str, form: str = "", host: str = "") -> bool:
        """True for Edge/MSN new-tab feed tokens — always for topstories; others only in NTP context."""
        t = (q or "").strip().lower()
        if not t:
            return False
        if t in BrowserAIInterceptor._BING_NTP_ALWAYS_DROP_QUERIES:
            return True
        if t not in BrowserAIInterceptor._BING_NTP_CONTEXT_DROP_QUERIES:
            return False
        if BrowserAIInterceptor._is_bing_ntp_form(form):
            return True
        if BrowserAIInterceptor._is_bing_ntp_host(host):
            return True
        return False

    def _maybe_log_hinted_click(self, flow: http.HTTPFlow, host: str, h_lower: str, browser: str, client_ip: str) -> None:
        """Log a Referer-less search result click once the extension hint for it shows up."""
        try:
            import urllib.parse

            if (flow.request.method or "GET").upper() != "GET":
                return
            hdr = flow.request.headers
            sec_dest = (hdr.get("sec-fetch-dest") or "").lower()
            sec_mode = (hdr.get("sec-fetch-mode") or "").lower()
            sec_site = (hdr.get("sec-fetch-site") or "").lower()
            sec_purpose = (hdr.get("sec-purpose") or hdr.get("purpose") or "").lower()
            accept_hdr = (hdr.get("accept") or "").lower()
            if "prefetch" in sec_purpose or "prerender" in sec_purpose:
                return
            if sec_dest in ("nested-document", "frame", "iframe", "embed", "object"):
                return
            is_nav = sec_dest == "document" or sec_mode == "navigate" or (not sec_dest and "text/html" in accept_hdr)
            if not is_nav:
                return
            # A SERP click is normally cross-site. Brave (and some strict modes) may send
            # sec-fetch-site=none with no Referer — still accept when the extension already
            # posted a pending SERP hint for this destination.
            hint_waiting = _pending_serp_clicks_recent()
            if sec_site in ("same-origin", "same-site"):
                return
            # Proxy-side evidence: this destination was listed on a recent results page of this client.
            index_hint = _serp_index_lookup(client_ip, flow.request.url or "", browser)
            if sec_site and sec_site != "cross-site" and not hint_waiting and not index_hint:
                return
            if not sec_site and not hint_waiting and not index_hint:
                # No Fetch-Metadata (old Safari): only check when a hint or SERP evidence exists.
                return
            if self._is_search_engine_host(h_lower):
                return
            path_clean = (flow.request.path or "").lower().split("?", 1)[0]
            if any(path_clean.endswith(ext) for ext in (
                ".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
                ".woff", ".woff2", ".ttf", ".webp", ".map", ".json", ".xml",
            )):
                return

            clicked_url = (flow.request.url or "").strip()
            if not clicked_url:
                return
            req_url = flow.request.url
        except Exception:
            return

        def _wait_and_log() -> None:
            try:
                import json
                import ssl
                import urllib.request

                deadline = _search_time.time() + _HINT_CLICK_WAIT_SEC
                hint = _take_pending_serp_click_entry(clicked_url)
                while hint is None and _search_time.time() < deadline:
                    _search_time.sleep(_HINT_CLICK_POLL_SEC)
                    hint = _take_pending_serp_click_entry(clicked_url)
                if not hint and index_hint:
                    hint = index_hint
                if not hint:
                    return
                query = str(hint.get("query") or "").strip()[:500]
                engine = str(hint.get("engine") or "").strip() or "Search"
                if not query:
                    return

                event_key = f"click:{client_ip}:{clicked_url}"
                if is_duplicate_event("search-engine-click", event_key, ttl=8):
                    return
                mark_duplicate_event("search-engine-click", event_key)

                sess_key = f"{client_ip}:{browser}:{engine}"
                sess = _recent_search_sessions.get(sess_key) or _recent_search_sessions.get(f"{client_ip}:{engine}") or _recent_search_sessions.get(client_ip)
                is_incognito = bool(
                    sess and (_search_time.time() - sess.get("ts", 0) < 600) and sess.get("is_incognito")
                )
                log_browser = browser
                if hint.get("_from_index"):
                    # Index evidence carries the flags of the SERP it came from (exact client + query).
                    is_incognito = bool(hint.get("is_incognito"))
                    log_browser = str(hint.get("browser") or browser)

                try:
                    p = urllib.parse.urlparse(clicked_url)
                    domain = p.netloc.replace("www.", "")
                    slug = p.path.strip("/").split("/")[-1].replace("-", " ").replace("_", " ") if p.path.strip("/") else ""
                    clicked_title = f"{domain} - {slug[:45].title()}" if slug and len(slug) >= 3 else (domain or clicked_url[:50])
                except Exception:
                    clicked_title = clicked_url[:50]

                # Held keystroke searches go first so the click lands under its query.
                _flush_pending_search_log(sess_key)
                for k in ("brave-search", "google-search", "bing-search"):
                    _flush_pending_search_log(f"{client_ip}:{k}")

                wire_fields = _agent_wire_fields() if "_agent_wire_fields" in globals() else {}
                payload = {
                    "engine": engine,
                    "browser": log_browser,
                    "is_incognito": is_incognito,
                    "query": query,
                    "clicked_url": clicked_url[:2000],
                    "clicked_title": clicked_title,
                    "url": req_url,
                    "host": host,
                    "client_ip": client_ip,
                    **wire_fields,
                }
                _post_search_log_with_retry(
                    payload,
                    eng=engine,
                    br=browser,
                    q=query,
                    cu=clicked_url,
                    incog=is_incognito,
                )
            except Exception as e:
                print(f"[Gateway Proxy WARNING] hinted search click failed: {e}")

        threading.Thread(target=_wait_and_log, name="serp-hint-click", daemon=True).start()

    def _maybe_record_search_engine(self, flow: http.HTTPFlow, host: str) -> None:
        """Capture search queries + result clicks for ANY browser (Chrome/Edge/Safari/Brave/Opera/Firefox/…).

        Engines: Google, Bing, DuckDuckGo, Brave Search, Yahoo, Ecosia, Baidu, Yandex, etc.
        Saves via POST /api/browser-ai/search-logs → Postgres / in-memory.
        """
        try:
            import urllib.parse
            import time

            h_lower = (host or "").lower().strip(".")
            referer = (flow.request.headers.get("referer", "") or flow.request.headers.get("referrer", "") or "").strip()
            ref_host = ""
            if referer:
                try:
                    ref_host = urllib.parse.urlparse(referer).netloc.lower().strip(".")
                except Exception:
                    ref_host = ""

            browser = self._detect_search_browser(flow)
            client_ip = get_client_ip(flow)
            method = (flow.request.method or "GET").upper()
            sess_valid = False
            recent_sess = None

            # ─────────────────────────────────────────────────────────────
            # CASE A: User is ON a search engine host (typing a search or redirect click)
            # ─────────────────────────────────────────────────────────────
            if self._is_search_engine_host(h_lower):
                engine = ""
                # Edge new-tab / MSN often fronts Bing — treat as Bing for Search Logs.
                if "google." in h_lower:
                    engine = "Google"
                elif (
                    "bing.com" in h_lower
                    or h_lower.endswith("msn.com")
                    or h_lower == "msn.com"
                    or "edgeservices.bing" in h_lower
                    or h_lower.endswith(".msn.com")
                ):
                    engine = "Bing"
                elif "duckduckgo.com" in h_lower:
                    engine = "DuckDuckGo"
                elif "search.brave.com" in h_lower or "brave.com" in h_lower:
                    engine = "Brave Search"
                elif (
                    "search.yahoo." in h_lower
                    or h_lower.endswith(".search.yahoo.com")
                    or h_lower == "search.yahoo.com"
                    or "rds.yahoo" in h_lower
                ):
                    engine = "Yahoo"
                elif "ecosia.org" in h_lower:
                    engine = "Ecosia"
                elif "baidu.com" in h_lower:
                    engine = "Baidu"
                elif "yandex." in h_lower or "ya.ru" in h_lower:
                    engine = "Yandex"
                elif "ask.com" in h_lower:
                    engine = "Ask"
                elif "startpage.com" in h_lower:
                    engine = "Startpage"
                else:
                    engine = ""
                    for _lbl, _hosts in _EXTRA_SEARCH_ENGINES:
                        if any(h_lower == x or h_lower.endswith("." + x) for x in _hosts):
                            engine = _lbl
                            break
                    if not engine:
                        engine = h_lower.replace("www.", "").split(".")[0].title()

                session_key = f"{client_ip}:{browser}:{engine}"
                recent_sess = _recent_search_sessions.get(session_key) or _recent_search_sessions.get(f"{client_ip}:{engine}") or _recent_search_sessions.get(client_ip)
                sess_valid = recent_sess and (time.time() - recent_sess.get("ts", 0) < 600)

                cookie = (flow.request.headers.get("cookie", "") or "").strip()
                is_incognito = False
                # Only trust *explicit* private-mode signals. Cookie heuristics (no SID / short
                # Cookie header) falsely marked normal Windows Chrome as INCOGNITO whenever the
                # user was logged out of Google/Bing — Admin Search Logs then looked empty vs Mac.
                if any(
                    flow.request.headers.get(h, "")
                    for h in ("x-edge-inprivate", "ms-inprivate", "x-inprivate", "x-incognito")
                ):
                    is_incognito = True
                elif sess_valid and recent_sess.get("is_incognito"):
                    is_incognito = True
                # Unused but keep cookie in scope for downstream click/session helpers.
                _ = cookie

                path = flow.request.path or ""
                path_l = path.lower().split("?", 1)[0]
                query_str = flow.request.query or {}
                searched_query = ""
                clicked_url = ""
                clicked_title = ""

                def _q(*keys: str) -> str:
                    for k in keys:
                        v = query_str.get(k, "")
                        if not v and hasattr(flow.request, "urlencoded_form") and flow.request.urlencoded_form:
                            v = flow.request.urlencoded_form.get(k, "")
                        if isinstance(v, (list, tuple)):
                            v = v[0] if v else ""
                        v = (v or "").strip()
                        if v:
                            decoded = urllib.parse.unquote_plus(v)
                            if "%" in decoded:
                                try:
                                    decoded = urllib.parse.unquote(decoded)
                                except Exception:
                                    pass
                            return decoded
                    return ""

                if engine == "Google":
                    # Skip autocomplete / suggest noise — keep /search and link redirects.
                    if "/complete/" not in path_l and not path_l.endswith("/complete/search"):
                        if not any(x in path_l for x in ("/gen_204", "/client_204", "/async/", "/csi", "/verify/")):
                            # Prefer /search. Bare / or /webhp only when user-initiated (not NTP noise).
                            is_search_path = path_l == "/search" or path_l.startswith("/search")
                            if path_l in ("/", "/webhp") and self._is_user_search_navigation(flow):
                                is_search_path = True
                            if is_search_path and self._is_eligible_search_query_request(flow):
                                raw_q = _q("q", "as_q", "query")
                                if raw_q and not self._is_junk_search_query(raw_q):
                                    searched_query = raw_q
                    # Result link click redirect: /url?url=… or /url?q=https://…
                    if path_l.startswith("/url") or "/url?" in (flow.request.path or "").lower() or path_l == "/url":
                        sec_dest = (flow.request.headers.get("sec-fetch-dest") or "").lower()
                        sec_purpose = (flow.request.headers.get("sec-purpose") or flow.request.headers.get("purpose") or "").lower()
                        if "prefetch" not in sec_purpose and "prerender" not in sec_purpose and sec_dest not in ("iframe", "nested-document", "frame"):
                            target = _q("url", "qurl", "dest", "target", "u", "q")
                            if target.startswith("//"):
                                target = "https:" + target
                            if target.startswith("http"):
                                tgt_l = target.lower()
                                if not any(ign in tgt_l for ign in ("doubleclick.net", "googleadservices", "googlesyndication", "accounts.google.", "accounts.youtube.", "/embed", "/checkconnection", "gstatic.com", "googleapis.com")):
                                    clicked_url = target
                                    searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)
                    # Image result click
                    if not clicked_url and ("/imgres" in path_l or path_l.startswith("/imgres")):
                        sec_dest = (flow.request.headers.get("sec-fetch-dest") or "").lower()
                        sec_purpose = (flow.request.headers.get("sec-purpose") or flow.request.headers.get("purpose") or "").lower()
                        if "prefetch" not in sec_purpose and "prerender" not in sec_purpose and sec_dest not in ("iframe", "nested-document", "frame"):
                            target = _q("imgurl", "imgrefurl", "url", "q")
                            if target.startswith("//"):
                                target = "https:" + target
                            if target.startswith("http"):
                                tgt_l = target.lower()
                                if not any(ign in tgt_l for ign in ("doubleclick.net", "googleadservices", "googlesyndication", "accounts.google.", "accounts.youtube.", "/embed", "/checkconnection", "gstatic.com", "googleapis.com")):
                                    clicked_url = target
                                    if not searched_query:
                                        searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)

                elif engine == "Bing":
                    if not any(
                        path_l.startswith(p)
                        for p in (
                            "/as/", "/suggestions/", "/fd/ls", "/notifications/", "/api/",
                            "/hp/", "/homepage", "/rewards", "/th/", "/ts/", "/rs/",
                            "/ans/", "/entityexplore", "/proactive", "/sa/", "/passport", "/msnicons",
                        )
                    ) and path_l not in ("/th", "/homepage", "/hp"):
                        # Real SERP only — bare "/" / any-q= on MSN was logging Edge NTP
                        # feed cards (q=topstories, q=enterprise) as user searches.
                        # User Enter/click OR Instant Search xhr (coalesced) — not auto NTP docs.
                        is_serp_path = self._is_bing_committed_search_path(path_l) or path_l.startswith("/search")
                        if is_serp_path and self._is_eligible_search_query_request(flow):
                            raw_q = _q("q", "query")
                            form_v = _q("form")
                            if (
                                raw_q
                                and not self._is_junk_search_query(raw_q)
                                and not self._is_bing_ntp_synthetic_query(raw_q, form=form_v, host=h_lower)
                                and not self._is_bing_ntp_form(form_v)
                            ):
                                searched_query = raw_q

                    # Edge/Bing result click redirects
                    if (
                        path_l.startswith("/ck/")
                        or "alink.aspx" in path_l
                        or path_l.startswith("/aclick")
                        or path_l.startswith("/news/apiclick")
                        or "r.msn.com" in h_lower
                        or path_l.startswith("/cl/")
                    ):
                        u_val = query_str.get("u", "") or query_str.get("url", "") or query_str.get("r", "")
                        if isinstance(u_val, (list, tuple)):
                            u_val = u_val[0] if u_val else ""
                        decoded = self._decode_bing_click_u(str(u_val or ""))
                        if not decoded:
                            decoded = _q("url", "r", "u")
                            if not (decoded.startswith("http")):
                                decoded = ""
                        if decoded.startswith("//"):
                            decoded = "https:" + decoded
                        if decoded.startswith("http"):
                            clicked_url = decoded
                            searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)

                elif engine == "DuckDuckGo":
                    # /ac/ = autocomplete. Require user nav or Instant xhr so widgets don't log.
                    if not path_l.startswith("/ac/") and self._is_eligible_search_query_request(flow):
                        raw_q = _q("q", "query")
                        if raw_q and not self._is_junk_search_query(raw_q):
                            searched_query = raw_q
                    if path_l.startswith("/l/") or path_l.startswith("/y.js") or "/l/?" in (flow.request.path or ""):
                        uddg = _q("uddg", "u", "to", "url")
                        if uddg.startswith("//"):
                            uddg = "https:" + uddg
                        if uddg.startswith("http"):
                            clicked_url = uddg
                            searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)

                elif engine == "Brave Search":
                    # Skip suggest / autocomplete / telemetry — those fire on every keystroke.
                    is_brave_noise = any(
                        x in path_l
                        for x in (
                            "/api/suggest", "/api/v", "/suggest", "/complete", "/ac/",
                            "/telemetry", "/metrics", "/analytics", "/bat/", "/cdn/",
                            "/static/", "/favicon", "/img/",
                        )
                    )
                    sec_dest = (flow.request.headers.get("sec-fetch-dest") or "").lower()
                    sec_mode = (flow.request.headers.get("sec-fetch-mode") or "").lower()
                    is_xhr_noise = sec_mode in ("cors", "no-cors") or sec_dest in (
                        "empty", "image", "script", "style", "font", "xmlhttprequest"
                    )
                    # Brave Instant often uses document navigations per keystroke — allow those
                    # via _is_eligible (user-nav) and coalesce later; skip pure asset xhr.
                    if not is_brave_noise and (
                        self._is_eligible_search_query_request(flow)
                        or (not is_xhr_noise and (path_l.startswith("/search") or path_l in ("/", "/serp")))
                    ):
                        if path_l.startswith("/search") or path_l in ("/", "/serp"):
                            raw_q = _q("q", "query")
                            if raw_q and not self._is_junk_search_query(raw_q):
                                searched_query = raw_q
                    target = _q("url", "u", "target", "to", "dest", "qurl")
                    if target.startswith("//"):
                        target = "https:" + target
                    is_brave_go = (
                        path_l.startswith("/go")
                        or path_l.startswith("/go/")
                        or "/go/v1" in path_l
                    )
                    is_brave_redirect = (
                        is_brave_go
                        or "/redirect" in path_l
                        or path_l.startswith("/out")
                        or path_l.startswith("/click")
                    )
                    if target.startswith("http") and is_brave_redirect:
                        clicked_url = target
                        searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)
                        # Soft-proxy destination so follow-up document nav stays on MitM.
                        try:
                            from urllib.parse import urlparse as _uparse

                            _th = _serp_norm_host(_uparse(target).netloc)
                            if _th:
                                _write_serp_soft_hosts([_th], ttl_sec=float(_SERP_INDEX_TTL_SEC))
                        except Exception:
                            pass
                    elif is_brave_go:
                        # /go/v1 with no ?url= — stash query; response Location fills clicked_url.
                        go_q = (
                            _extract_search_query_from_url(referer)
                            or _q("q", "query")
                            or (str(recent_sess.get("query") or "").strip() if sess_valid and recent_sess else "")
                        )
                        if go_q and not self._is_junk_search_query(go_q):
                            try:
                                flow.metadata["yp_brave_go_query"] = go_q[:500]
                                flow.metadata["yp_brave_go_browser"] = browser
                                flow.metadata["yp_brave_go_client_ip"] = client_ip
                                flow.metadata["yp_brave_go_incognito"] = bool(
                                    sess_valid and recent_sess and recent_sess.get("is_incognito")
                                )
                            except Exception:
                                pass

                elif engine == "Yahoo":
                    if self._is_eligible_search_query_request(flow):
                        raw_q = _q("p", "q", "query")
                        if raw_q and not self._is_junk_search_query(raw_q):
                            searched_query = raw_q
                    if "/RU=" in (flow.request.url or "") or path_l.startswith("/click") or "rds.yahoo" in h_lower:
                        ru = ""
                        full = flow.request.url or ""
                        if "/RU=" in full:
                            try:
                                part = full.split("/RU=", 1)[1]
                                part = part.split("/RK=", 1)[0].split("/RS=", 1)[0]
                                ru = urllib.parse.unquote(part)
                            except Exception:
                                ru = ""
                        if not ru:
                            ru = _q("RU", "url")
                        if ru.startswith("//"):
                            ru = "https:" + ru
                        if ru.startswith("http"):
                            clicked_url = ru
                            searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)

                elif engine == "Ecosia":
                    if self._is_eligible_search_query_request(flow):
                        raw_q = _q("q", "query")
                        if raw_q and not self._is_junk_search_query(raw_q):
                            searched_query = raw_q
                    target = _q("url", "target")
                    if target.startswith("//"):
                        target = "https:" + target
                    if target.startswith("http"):
                        clicked_url = target
                        searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)

                elif engine == "Baidu":
                    if self._is_eligible_search_query_request(flow):
                        raw_q = _q("wd", "word", "q")
                        if raw_q and not self._is_junk_search_query(raw_q):
                            searched_query = raw_q
                    if path_l.startswith("/link"):
                        target = _q("url")
                        if target.startswith("//"):
                            target = "https:" + target
                        if target.startswith("http"):
                            clicked_url = target
                            searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)

                elif engine == "Yandex":
                    if self._is_eligible_search_query_request(flow):
                        raw_q = _q("text", "q")
                        if raw_q and not self._is_junk_search_query(raw_q):
                            searched_query = raw_q
                    if path_l.startswith("/clck") or path_l.startswith("/redir"):
                        target = _q("url", "text")
                        if target.startswith("//"):
                            target = "https:" + target
                        if target.startswith("http"):
                            clicked_url = target
                            searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)

                elif engine == "Ask":
                    if self._is_eligible_search_query_request(flow):
                        raw_q = _q("q", "query")
                        if raw_q and not self._is_junk_search_query(raw_q):
                            searched_query = raw_q

                elif engine == "Startpage":
                    if self._is_eligible_search_query_request(flow):
                        raw_q = _q("query", "q")
                        if raw_q and not self._is_junk_search_query(raw_q):
                            searched_query = raw_q

                else:
                    if self._is_eligible_search_query_request(flow):
                        raw_q = _q("q", "query", "search", "search_query", "p", "text", "wd", "k")
                        if raw_q and not self._is_junk_search_query(raw_q):
                            searched_query = raw_q

            # ─────────────────────────────────────────────────────────────
            # CASE B: User clicked a result link and navigated into the destination website!
            # ("ena link touch panni ulla ponalum varanum")
            # ─────────────────────────────────────────────────────────────
            elif ref_host and self._is_search_engine_host(ref_host):
                sec_dest = (flow.request.headers.get("sec-fetch-dest") or "").lower()
                sec_mode = (flow.request.headers.get("sec-fetch-mode") or "").lower()
                sec_purpose = (flow.request.headers.get("sec-purpose") or flow.request.headers.get("purpose") or "").lower()
                accept_hdr = (flow.request.headers.get("accept") or "").lower()
                path_clean = (flow.request.path or "").lower().split("?", 1)[0]
                is_asset = any(path_clean.endswith(ext) for ext in (
                    ".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
                    ".woff", ".woff2", ".ttf", ".webp", ".map", ".json", ".xml"
                ))

                # Strictly require top-level document navigation triggered by a user click:
                # NEVER match iframes, sub-frames, or nested documents (e.g. YouTube embeds, ads, widgets)
                if sec_dest in ("nested-document", "frame", "iframe", "embed", "object"):
                    return
                # Never match browser prefetching / speculation rules
                if "prefetch" in sec_purpose or "prerender" in sec_purpose:
                    return

                # Exclude internal search engine / ad / CDN hosts from being treated as external search results
                if self._is_search_engine_host(h_lower) or any(ign in h_lower for ign in (
                    "doubleclick.net", "googleadservices.com", "googlesyndication.com",
                    "google-analytics.com", "gstatic.com", "googleapis.com", "googleusercontent.com",
                    "accounts.google.", "accounts.youtube.", "edgeservices.bing.com", "virtualearth.net",
                    "clarity.ms", "2mdn.net", "bingads",
                )):
                    return

                # Ignore embedded or utility endpoints
                if any(ep in path_clean for ep in ("/embed", "/checkconnection", "/gen_204", "/async", "/ping", "/beacon", "/collect")):
                    return

                # Top-level document navigation only
                is_nav = (
                    sec_dest == "document"
                    or sec_mode == "navigate"
                    or (not sec_dest and "text/html" in accept_hdr and method in ("GET", "HEAD"))
                )
                if not (method == "GET" and is_nav and not is_asset):
                    return

                # Detect search engine from referer host
                if "google." in ref_host:
                    engine = "Google"
                elif "bing.com" in ref_host or "msn.com" in ref_host:
                    engine = "Bing"
                elif "duckduckgo.com" in ref_host:
                    engine = "DuckDuckGo"
                elif "brave.com" in ref_host:
                    engine = "Brave Search"
                elif "yahoo.com" in ref_host:
                    engine = "Yahoo"
                elif "ecosia.org" in ref_host:
                    engine = "Ecosia"
                elif "baidu.com" in ref_host:
                    engine = "Baidu"
                elif "yandex." in ref_host or "ya.ru" in ref_host:
                    engine = "Yandex"
                elif "ask.com" in ref_host:
                    engine = "Ask"
                elif "startpage.com" in ref_host:
                    engine = "Startpage"
                else:
                    engine = ref_host.replace("www.", "").split(".")[0].title()

                clicked_url = flow.request.url
                searched_query = ""
                is_incognito = False

                session_key = f"{client_ip}:{browser}:{engine}"
                recent_sess = _recent_search_sessions.get(session_key) or _recent_search_sessions.get(f"{client_ip}:{engine}") or _recent_search_sessions.get(client_ip)
                sess_valid = bool(recent_sess and (time.time() - recent_sess.get("ts", 0) < 600))
                # Prefer Referer q= / extension SERP hint — never blindly attach to latest search
                searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess if sess_valid else None)
                if sess_valid and recent_sess and recent_sess.get("is_incognito"):
                    is_incognito = True
            # ─────────────────────────────────────────────────────────────
            # CASE C: result click that carries NO search Referer — Brave Search
            # sets no-referrer, so the destination request looks like any other
            # navigation. The extension's SERP-click hint names the query.
            # ─────────────────────────────────────────────────────────────
            else:
                self._maybe_log_hinted_click(flow, host, h_lower, browser, client_ip)
                return

            searched_query = (searched_query or "").strip()
            clicked_url = (clicked_url or "").strip()
            if not searched_query and not clicked_url:
                return

            # Keep search session state so subsequent clicks inherit query & incognito
            session_key = f"{client_ip}:{browser}:{engine}"
            if searched_query and not clicked_url:
                sess_data = {
                    "is_incognito": is_incognito,
                    "query": searched_query,
                    "engine": engine,
                    "ts": time.time(),
                }
                _recent_search_sessions[session_key] = sess_data
                _recent_search_sessions[f"{client_ip}:{engine}"] = sess_data
                _recent_search_sessions[client_ip] = sess_data
            elif searched_query and clicked_url:
                if sess_valid and recent_sess and recent_sess.get("is_incognito"):
                    is_incognito = True
            elif clicked_url and sess_valid and recent_sess:
                if recent_sess.get("is_incognito"):
                    is_incognito = True
                if not searched_query:
                    searched_query = _resolve_click_parent_query(referer, clicked_url, recent_sess)

            if searched_query and len(searched_query) > 500:
                searched_query = searched_query[:500]
            if clicked_url and len(clicked_url) > 2000:
                clicked_url = clicked_url[:2000]

            if clicked_url:
                try:
                    p = urllib.parse.urlparse(clicked_url)
                    domain = p.netloc.replace("www.", "")
                    slug = p.path.strip("/").split("/")[-1].replace("-", " ").replace("_", " ") if p.path.strip("/") else ""
                    if slug and len(slug) >= 3:
                        clicked_title = f"{domain} - {slug[:45].title()}"
                    else:
                        clicked_title = domain or clicked_url[:50]
                except Exception:
                    clicked_title = clicked_url[:50]

            # Duplicate event suppression:
            if clicked_url:
                event_key = f"click:{client_ip}:{clicked_url}"
                if is_duplicate_event("search-engine-click", event_key, ttl=8):
                    return
                mark_duplicate_event("search-engine-click", event_key)
            else:
                event_key = f"search:{engine}:{browser}:{client_ip}:{searched_query}"
                if is_duplicate_event("search-engine", event_key, ttl=2):
                    return
                mark_duplicate_event("search-engine", event_key)

            wire_fields = _agent_wire_fields() if "_agent_wire_fields" in globals() else {}
            payload_dict = {
                "engine": engine,
                "browser": browser,
                "is_incognito": is_incognito,
                "query": searched_query,
                "clicked_url": clicked_url,
                "clicked_title": clicked_title,
                "url": flow.request.url,
                "host": host,
                "client_ip": client_ip,
                **wire_fields,
            }

            def _post(payload=payload_dict, eng=engine, br=browser, q=searched_query, cu=clicked_url, incog=is_incognito):
                _post_search_log_with_retry(payload, eng=eng, br=br, q=q, cu=cu, incog=incog)

            # Clicks: flush any held keystroke search first, then log click immediately.
            if clicked_url:
                _flush_pending_search_log(session_key)
                _flush_pending_search_log(f"{client_ip}:brave-search")
                _flush_pending_search_log(f"{client_ip}:google-search")
                _flush_pending_search_log(f"{client_ip}:bing-search")
                threading.Thread(target=_post, daemon=True).start()
                return

            # Instant Search: /search?q= updates every keystroke → one row after ~0.85s pause.
            # Brave Instant uses document navigations per keystroke — always coalesce.
            # Google/Bing Instant is often xhr; full Enter/document navigate → log now.
            if searched_query and engine in ("Brave Search", "Google", "Bing"):
                coalesce_key = {
                    "Brave Search": f"{client_ip}:brave-search",
                    "Google": f"{client_ip}:google-search",
                    "Bing": f"{client_ip}:bing-search",
                }.get(engine, f"{client_ip}:search")
                sec_dest = (flow.request.headers.get("sec-fetch-dest") or "").lower()
                sec_mode = (flow.request.headers.get("sec-fetch-mode") or "").lower()
                is_committed = (
                    engine != "Brave Search"
                    and (
                        sec_dest in ("document", "nested-document")
                        or sec_mode == "navigate"
                    )
                )
                if is_committed:
                    _flush_pending_search_log(coalesce_key)
                    threading.Thread(target=_post, daemon=True).start()
                    return
                held = dict(payload_dict)

                def _delayed_post(p=held, eng=engine, br=browser, q=searched_query, incog=is_incognito):
                    _post(payload=p, eng=eng, br=br, q=q, cu="", incog=incog)

                _schedule_coalesced_search_log(coalesce_key, searched_query, _delayed_post)
                print(
                    f"[Gateway Proxy] SEARCH HOLD | {engine} ({browser}) | "
                    f"Query={searched_query!r} (flush ≤{_SEARCH_TYPE_STABLE_SEC}s)"
                )
                return

            threading.Thread(target=_post, daemon=True).start()

        except Exception as e:
            print(f"[Gateway Proxy WARNING] Search engine parse error: {e}")

    # ── HTTP Request Interception ──────────────

    def request(self, flow: http.HTTPFlow) -> None:
        """Run the guard; if a chat-shaped POST on a Target domain was never
        evaluated, say why in the log (no silent Prompt-Log misses)."""
        _send_eval_state.evaluated = False
        _send_eval_state.flow = flow
        # Site/app closed → drop leftover prompt/file caches before this request.
        try:
            from uploads_detect import drain_site_cache_clear_requests

            drain_site_cache_clear_requests()
        except Exception:
            pass
        try:
            bind_client_conn(flow)
            _bind_gemini_surface(flow)
        except Exception:
            pass
        try:
            if answer_signout_request(flow) or answer_browser_controls_request(flow):
                return
            note_account_of_token(flow)
            _learn_name_for_waiting_row(flow)
            # A 304 would show the copy cached before the control was switched on, without the helper.
            # Same for the replies that name the signed-in account.
            _bc_host = flow.request.pretty_host or ""
            _is_doc = (flow.request.headers.get("sec-fetch-dest") or "").lower() == "document"
            if (_is_doc and browser_page_controls_needed(_bc_host)) or (
                (_is_doc or _ACCOUNT_PATH_RE.search((flow.request.path or "").split("?", 1)[0]))
                and _corporate_rule_applies(_bc_host)
            ):
                for _h in ("If-None-Match", "If-Modified-Since"):
                    flow.request.headers.pop(_h, None)
        except Exception as _bc_exc:
            print(f"[Gateway Proxy WARNING] browser controls request: {_bc_exc}", flush=True)
        try:
            # Opt-in only — pin/conversation DBG spam broke log signal during live tests.
            import os as _dbg_os

            if _dbg_os.environ.get("YP_DBG_PIN", "").strip() in ("1", "true", "yes"):
                _dbg_raw = flow.request.content or b""
                _dbg_dec = flow.request.get_content(strict=False) or b""
                _dbg_hit = any(p in _dbg_raw or p in _dbg_dec for p in (b"613002", b"867676"))
                _dbg_host = (flow.request.pretty_host or "").lower()
                if _dbg_hit or (
                    "chatgpt.com" in _dbg_host
                    and b"conversation" in (flow.request.path or "").lower().encode()
                ):
                    print(
                        f"[DBG REQ] {flow.request.method} {_dbg_host}{(flow.request.path or '')[:90]} "
                        f"enc={flow.request.headers.get('Content-Encoding', '-')} "
                        f"ct={flow.request.headers.get('Content-Type', '-')[:40]} "
                        f"raw_len={len(_dbg_raw)} pin_in_body={_dbg_hit}",
                        flush=True,
                    )
        except Exception:
            pass
        try:
            self._request_impl(flow)
        except Exception as _req_exc:
            # A hook error must never surface as a proxy error or skip the safety nets
            # below: log it, fail open for this request, and let the nets still run.
            print(
                f"[Gateway Proxy WARNING] request hook error (fail-open, safety nets still run) | "
                f"{type(_req_exc).__name__}: {_req_exc}",
                flush=True,
            )
        finally:
            # Safety net: anything on a Target domain that no existing path evaluated
            # (unknown API shape, mail send, custom JSON) is scanned as a whole body.
            try:
                self._full_body_scan_fallback(flow)
            except Exception as _fbs_exc:
                print(f"[Gateway Proxy WARNING] full-body scan skipped | {_fbs_exc}", flush=True)
            # Prompt-predict net: a finished Send that still was not evaluated is predicted now.
            try:
                self._rescue_predict_http(flow)
            except Exception as _rp_exc:
                print(f"[Gateway Proxy WARNING] predict rescue skipped | {_rp_exc}", flush=True)
            try:
                _log_skipped_chat_send(flow)
            except Exception:
                pass
            note_upload_finished(flow.id)

    def _rescue_predict_http(self, flow: http.HTTPFlow) -> None:
        """Predict a finished chat Send on a Target host that no normal path evaluated.

        Same exclusions as the full-body scan gate (telemetry, drafts, typeahead, uploads,
        control handshakes, Gemini history batchexecute). Only fires on a CONFIDENT Send
        shape, or a strong structural user-text match, so telemetry never floods Prompt Logs.
        """
        gated = self._fbs_gate(flow)
        if gated is None:
            return
        domain, platform, raw, ctype, text = gated
        host = flow.request.pretty_host or ""
        path = flow.request.path or ""
        prompt = (extract_prompt_universal(raw, ctype, host=host, url=flow.request.url) or "").strip()
        if not prompt or prompt.startswith("[FILE UPLOAD"):
            return
        confident = _is_confident_chat_send(path, text, raw)
        if not confident:
            try:
                strong = (_structural_user_text(text, ctype, min_score=STRUCT_STRONG_SCORE) or "").strip()
            except Exception:
                strong = ""
            if not strong or strong != prompt or is_composer_typing_draft(domain, prompt):
                return
        if not _should_intercept_extracted_prompt(prompt, path, text, domain, host=host, raw_bytes=raw):
            return
        _record_predict_skip("HTTP", domain, path, prompt, "not_evaluated_by_normal_path", rescued=True)
        self._apply_http_prompt(flow, domain, platform, prompt, get_client_ip(flow), text)

    def _rescue_predict_ws(self, flow: http.HTTPFlow) -> None:
        """WebSocket twin of _rescue_predict_http (Copilot SignalR, chat hubs, any Target)."""
        if getattr(_send_eval_state, "evaluated", False):
            return
        ws = getattr(flow, "websocket", None)
        if not ws or not ws.messages:
            return
        msg = ws.messages[-1]
        if not msg.from_client or getattr(msg, "dropped", False):
            return
        host = flow.request.pretty_host
        if is_noise_host(host) or detect_site_block(host)[0]:
            return
        ws_path = flow.request.path or ""
        if is_typeahead_channel(host, ws_path):
            return
        is_target, domain, platform = detect_target(host)
        if not is_target or not domain or get_target_host_role(domain) == "file":
            return
        content = websocket_frame_text(msg)
        if not content or not content.strip() or _is_transport_ping(content):
            return
        if "gateway-reply" in ws_path.lower() or _is_gateway_inject_frame(content):
            return
        if "batchexecute" in ws_path.lower() and not is_batchexecute_chat_submit(ws_path, content):
            return
        if is_event_sync_noise_content(content):
            return
        ws_bytes = content.encode("utf-8", errors="ignore")
        prompt = (extract_prompt_universal(ws_bytes, "application/json", host=host, url=flow.request.url) or "").strip()
        if not prompt or prompt in ("{}", "[]", "ping", "pong"):
            return
        # Confident finished Send only — keystroke/draft frames are handled (debounced) by the main path.
        if not (_is_confident_chat_send(ws_path, content, ws_bytes) or is_event_send_chat_submit(ws_path, content)):
            return
        if not _should_intercept_extracted_prompt(prompt, ws_path, content, domain, host=host, raw_bytes=ws_bytes):
            return
        if _file_policy_applies_on_send(ws_path, content, ws_bytes, domain=domain, host=host):
            return  # file Sends are owned by the file policy
        if is_unsubmitted_chat_body(ws_path, content):
            return
        # Anything the main path evaluated is already marked duplicate — only true misses remain.
        if is_duplicate_event(domain, prompt, ttl=DEDUPE_TTL, mark=False):
            return
        _record_predict_skip("WS", domain, ws_path, prompt, "not_evaluated_by_normal_path", rescued=True)
        try:
            begin_prompt_send()
        except Exception:
            pass
        _log_full_prompt("PROMPT", flow.request.url or domain, prompt, f"via={platform} rescue=ws")
        allowed, rule_triggered, action, redacted_prompt, reply_text = evaluate_prompt_coalesced(
            platform=platform,
            domain=domain,
            prompt=prompt,
            client_ip=get_client_ip(flow),
            url=flow.request.url,
            method="WS",
        )
        mark_duplicate_event(domain, prompt)
        clear_composer_state(domain)
        if not allowed:
            _drop_websocket_outbound(msg)
            inject_websocket_reply(
                flow, host,
                (reply_text or "").strip()
                or ("Blocked by YP-Raksha Security Policy" + (f" ({rule_triggered})" if rule_triggered else "") + "."),
            )
        elif action == "Warned":
            _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=prompt)
        elif action == "Redacted" and redacted_prompt and redacted_prompt != prompt:
            self._maybe_rewrite_redacted_ws(
                flow, msg, host, domain, action, rule_triggered,
                content, prompt, redacted_prompt, reply_text,
            )

    # ── Full-body scan fallback ───────────────────────────────────────────────
    _FBS_MAX_BYTES = 256 * 1024
    # Paths that never carry a user Send. Substring match on lowercased path.
    # Keep chat/submit markers out of this list.
    # Copilot File unfurl / searchservice bodies are SharePoint metadata (SP0_ ids +
    # preview crumbs). Scanning them logged fake Blocked "prompts" and masked Pin hits
    # that were never typed chat — file policy already covers the real PDF bytes.
    _FBS_SKIP_PATH_MARKERS = (
        "/unfurl",
        "/searchservice/",
        "jserror", "cspreport", "telemetry", "analytics", "/rum", "metrics",
        "event_logging", "safebrowsing", "mark_viewed", "/beacon", "/collect",
        "/track", "heartbeat", "keepalive", "/ping", "autosave", "/draft",
        "typeahead", "/suggest",
        # Session / device / ads / cookie handshakes (Doubao, DeepAI, ByteDance, …)
        "ttwid", "/webid", "webid/", "/tobid", "tobid", "thrad-placement",
        "placement-proxy", "device_register", "device_id", "/mssdk",
        "fingerprint", "/passport/", "/sso/check", "risk_control", "antidirt",
        "/slardar", "/tea/", "/client_ab", "/abtest", "remote_config",
        "feature_gate", "feature_flag", "/cookie/check", "/set_cookie",
        "/get_cookie", "/boot/config", "/app_config", "/report/client",
        "/client_log", "/applog", "user_web_id", "/web_id", "web_push",
        "/cdn-cgi/", "challenge-platform", "/jsd/oneshot", "/captcha",
        "/verify_device", "/check_device", "create_pow", "pow_challenge",
        "/sentry", "/bugsnag", "/datadog", "/browser-intake",
        "/presence", "/online_status", "/long_poll", "/longpoll",
        "/im/poll", "/notify/poll", "/unread", "/mark_read",
    )

    @staticmethod
    def _fbs_enabled() -> bool:
        return os.environ.get("GATEWAY_FULL_BODY_SCAN", "1").strip().lower() not in ("0", "false", "no", "off")

    @staticmethod
    def _fbs_decide(text: str, domain: str) -> tuple:
        """Admin Guard Rules only; a text BLOCK follows the product policy (full-mask send)."""
        dec = decide_prompt_locally(text)
        try:
            return _block_as_full_mask(dec, text, domain)
        except Exception:
            return dec

    @staticmethod
    def _fbs_leaf_ok(s: str) -> bool:
        s = (s or "").strip()
        if not s:
            return False
        try:
            if _is_ignorable_json_leaf(s) or _is_internal_wire_text(s):
                return False
        except Exception:
            pass
        # Copilot SharePoint drive-item ids (SP0_… / SP0_…!s… Name.pdf) — never FBS leaves.
        try:
            if _is_sharepoint_item_id(s) or _is_opaque_wire_blob(s):
                return False
        except Exception:
            if re.match(r"^SP[0-9]_", s):
                return False
        # Bare numeric / hex session IDs must never enter FBS scan text.
        # Typed PINs still hit the normal chat extract path on real Sends.
        if s.isdigit():
            return False
        if re.fullmatch(r"[0-9a-fA-F]{8,64}", s):
            return False
        # Opaque identifiers with a readable prefix (asdk_app_697d4139…, connector_947e0d95…,
        # file-AbC123…, UUIDs). Digits inside the hex hit PIN/phone rules and turned app
        # background calls (ChatGPT /ps/apps/batch) into Blocked "prompts" + masked IDs.
        if _is_opaque_id_token(s):
            return False
        return True

    @classmethod
    def _fbs_scan_is_id_noise(cls, scan_text: str) -> bool:
        """True when the body is only IDs/tokens — never a user prompt to scan."""
        parts = [p.strip() for p in (scan_text or "").splitlines() if p.strip()]
        if not parts:
            return True
        for p in parts:
            if cls._fbs_leaf_looks_userish(p):
                return False
        return True

    @staticmethod
    def _fbs_leaf_looks_userish(s: str) -> bool:
        """Heuristic: natural / sensitive user text vs opaque tracking leaves."""
        t = (s or "").strip()
        if not t or t.isdigit():
            return False
        try:
            if _is_sharepoint_item_id(t) or _is_opaque_wire_blob(t):
                return False
        except Exception:
            if re.match(r"^SP[0-9]_", t):
                return False
        if re.fullmatch(r"[0-9a-fA-F]{8,64}", t):
            return False
        # Email / URL-ish
        if ("@" in t and "." in t) or t.startswith("http://") or t.startswith("https://"):
            return True
        # Multi-word natural language (Latin / CJK / Indic)
        if re.search(r"\s", t) and re.search(r"[A-Za-z\u4e00-\u9fff\u0900-\u097F]", t):
            return True
        # CJK without spaces
        if re.search(r"[\u4e00-\u9fff]{2,}", t):
            return True
        # Words with vowels (project, falcon, confidential, …)
        if re.search(r"[A-Za-z]{3,}", t) and re.search(r"[aeiouAEIOU]", t):
            return True
        # Alphanumeric secrets that include letters (EMP-12345, sk-…, pan-like)
        if re.search(r"[A-Za-z]", t) and re.search(r"\d", t) and len(t) >= 5:
            return True
        return False

    @classmethod
    def _fbs_collect(cls, node, out: list, depth: int = 0) -> None:
        if depth > 12 or node is None or isinstance(node, bool):
            return
        if isinstance(node, (str, int, float)):
            s = str(node)
            if cls._fbs_leaf_ok(s):
                out.append(s)
            return
        items = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
        for item in items:
            cls._fbs_collect(item, out, depth + 1)

    @classmethod
    def _fbs_map_strings(cls, node, fn, depth: int = 0):
        if depth > 12:
            return node
        if isinstance(node, str):
            return fn(node)
        if isinstance(node, list):
            return [cls._fbs_map_strings(x, fn, depth + 1) for x in node]
        if isinstance(node, dict):
            return {k: cls._fbs_map_strings(v, fn, depth + 1) for k, v in node.items()}
        return node

    def _fbs_gate(self, flow: http.HTTPFlow):
        """Return (domain, platform, raw_bytes, content_type, text) or None when the request must not be scanned."""
        if not self._fbs_enabled():
            return None
        if getattr(_send_eval_state, "evaluated", False) or flow.response is not None:
            return None
        req = flow.request
        if (req.method or "").upper() not in ("POST", "PUT", "PATCH") or getattr(req, "stream", False):
            return None
        host = req.pretty_host or ""
        is_target, domain, platform = detect_target(host)
        # Desktop-app traffic follows the Apps Monitor switch, like the normal predict path.
        try:
            from extract_office_backend import classify_client_monitor

            if classify_client_monitor(host) == "app":
                app_t = _desktop_app_target(host)
                if not app_t:
                    return None
                is_target, domain, platform = True, app_t[0], app_t[1]
        except Exception:
            pass
        if not is_target or not domain:
            return None

        path_full = req.path or ""
        path = path_full.split("?", 1)[0]
        path_l = path.lower()
        ctype = (req.headers.get("content-type", "") or "").lower()
        if is_browser_background_request(host, path_full, ctype) or is_noise_host(host):
            return None
        if _is_static_asset_request(path) or is_typeahead_channel(host, path):
            return None
        if any(m in path_l for m in self._FBS_SKIP_PATH_MARKERS):
            return None
        if "batchexecute" in path_l and (host or "").lower().endswith("gemini.google.com"):
            return None
        if _path_looks_like_upload(path_l):
            return None
        try:
            if get_target_host_role(domain) in ("file", "ui"):
                return None
        except Exception:
            pass
        # Text-like bodies only; uploads / binary stay with the file policy path.
        if not (
            "json" in ctype or "x-www-form-urlencoded" in ctype or ctype.startswith("text/") or ctype == ""
        ):
            return None
        if "multipart/" in ctype or "protobuf" in ctype or "grpc" in ctype or "octet-stream" in ctype:
            return None

        try:
            raw = req.get_content(strict=False)
        except Exception:
            raw = None
        if not raw or len(raw) > self._FBS_MAX_BYTES:
            return None
        if b"\x00" in raw[:1024]:
            return None
        try:
            text = raw.decode("utf-8")
        except Exception:
            return None
        if not text.strip():
            return None
        if is_control_handshake_request(path, text[:800]) or is_event_sync_noise_content(text):
            return None
        # Content-shape noise rules are written for JSON telemetry; applied to a form body
        # they mistake "a=b&c=d" (no spaces/digits) for a challenge blob.
        noise_body = text if (
            text.lstrip()[:1] in ("{", "[")
            or text.lstrip().startswith("count=")
            or "&ofs=" in text
            or "req0___data__" in text
        ) else ""
        if is_noise(path_full, noise_body) or _is_typing_or_draft_path(path, noise_body):
            return None
        return domain, platform, raw, ctype, text

    def _full_body_scan_fallback(self, flow: http.HTTPFlow) -> None:
        """Scan the whole request body against the admin Guard Rules when no other path did.

        Does not depend on knowing which field is the prompt. Fail-open on any internal
        error; REDACT/mask rewrites are fail-closed (a body we cannot sanitise is blocked).
        """
        gated = self._fbs_gate(flow)
        if gated is None:
            return
        domain, platform, raw, ctype, text = gated
        # Responses turns are evaluated through the user prompt and file paths.
        # Scanning the full body would also evaluate tool outputs and history.
        if chatgpt_conversation_turn(text, flow.request.url)[0] or responses_api_user_prompt(text, flow.request.url)[0]:
            return
        host = flow.request.pretty_host or ""
        stripped = text.lstrip()

        # Build scan text (+ how to rewrite) per body format.
        kind = "raw"
        parsed = None
        pairs = None
        scan_text = text
        if stripped[:1] in ("{", "["):
            try:
                parsed = json.loads(text)
                kind = "json"
            except Exception:
                parsed = None
        if kind == "raw" and ("x-www-form-urlencoded" in ctype or (
            "=" in text and "\n" not in text.strip() and " " not in text.strip() and "&" in text
        )):
            try:
                pairs = urllib.parse.parse_qsl(text, keep_blank_values=True)
                if pairs:
                    kind = "form"
            except Exception:
                pairs = None
        if kind == "json":
            leaves: list = []
            self._fbs_collect(parsed, leaves)
            scan_text = "\n".join(leaves)
        elif kind == "form":
            scan_text = "\n".join(v for _k, v in pairs if self._fbs_leaf_ok(v))
        if not scan_text.strip():
            return
        # Page-open session/tracking bodies are often pure IDs (webid/ttwid/…).
        # Never treat those as prompts — real Sends carry userish text or chat extract.
        if self._fbs_scan_is_id_noise(scan_text):
            return

        dec = self._fbs_decide(scan_text, domain)
        allowed, rule, action = dec[0], dec[1], str(dec[2] or "")
        action_l = action.lower()
        if allowed and action_l not in ("redacted", "warned"):
            return  # clean (or Allowed) -> forward untouched

        _send_eval_state.evaluated = True
        client_ip = get_client_ip(flow)
        url = flow.request.url
        method = flow.request.method
        raw_dec = decide_prompt_locally(scan_text)
        print(f"[Gateway Proxy] FULL-BODY SCAN {action.upper() or 'HIT'} | {domain} {flow.request.path[:80]} | rule={rule}", flush=True)

        # One log row per body (browsers retry the same Send).
        # Never post SharePoint/file-preview dumps as Prompt Log text (SP0_… Blocked rows).
        _fbs_log = (scan_text or "")[:4000]
        _fbs_head = (_fbs_log.split("\n", 1)[0] or "").strip()
        _fbs_skip_log = False
        try:
            _fbs_skip_log = bool(
                _is_sharepoint_item_id(_fbs_log)
                or _is_sharepoint_item_id(_fbs_head)
                or _fbs_head.startswith(("SP0_", "SP1_"))
                or _is_opaque_wire_blob(_fbs_head)
            )
        except Exception:
            _fbs_skip_log = _fbs_head.startswith(("SP0_", "SP1_"))
        log_key = "fbs|" + str(hash(scan_text))
        first = not is_duplicate_event(domain, log_key, ttl=DEDUPE_TTL, mark=False)
        if first and not _fbs_skip_log:
            mark_duplicate_event(domain, log_key)
            if not raw_dec[0] or str(raw_dec[2] or "").lower() == "blocked":
                _log_proxy_block_once(platform, domain, _fbs_log, client_ip, url, method)
            else:
                log_prompt_async(platform, domain, _fbs_log, client_ip, url, method)
        elif first and _fbs_skip_log:
            mark_duplicate_event(domain, log_key)

        if not allowed:  # hard block (rule could not be masked)
            make_blocked_response(flow, rule, host, reply_text=dec[4])
            return

        if action_l == "warned":
            _notify_warn_redact(host, "Warned", rule, dec[4], prompt=scan_text)
            return  # warn is fail-open, body forwarded unchanged

        # Redacted (incl. BLOCK->mask): rewrite only the string pieces that match.
        changed = 0
        hard_block = False

        def _leaf(s: str) -> str:
            nonlocal changed, hard_block
            if not self._fbs_leaf_ok(s):
                return s
            d = self._fbs_decide(s, domain)
            if not d[0]:
                hard_block = True
                return s
            if str(d[2] or "").lower() == "redacted" and d[3] and d[3] != s:
                changed += 1
                return d[3]
            return s

        new_text = None
        try:
            if kind == "json":
                new_obj = self._fbs_map_strings(parsed, _leaf)
                new_text = json.dumps(new_obj, ensure_ascii=False, separators=(",", ":"))
            elif kind == "form":
                new_pairs = [(k, _leaf(v)) for k, v in pairs]
                new_text = urllib.parse.urlencode(new_pairs)
            else:
                d = self._fbs_decide(text, domain)
                if d[0] and str(d[2] or "").lower() == "redacted" and d[3] and d[3] != text:
                    changed = 1
                    new_text = d[3]
        except Exception as exc:
            print(f"[Gateway Proxy WARNING] full-body rewrite failed | {domain}: {exc}", flush=True)
            new_text = None

        ok = bool(new_text) and changed > 0 and not hard_block
        if ok:
            # The rewritten body must not still violate a BLOCK rule.
            try:
                chk = []
                if kind == "json":
                    self._fbs_collect(json.loads(new_text), chk)
                    chk_text = "\n".join(chk)
                elif kind == "form":
                    chk_text = "\n".join(v for _k, v in urllib.parse.parse_qsl(new_text, keep_blank_values=True) if self._fbs_leaf_ok(v))
                else:
                    chk_text = new_text
                chk_dec = decide_prompt_locally(chk_text)
                if not chk_dec[0] or str(chk_dec[2] or "").lower() == "blocked":
                    ok = False
            except Exception:
                ok = False
        if ok:
            try:
                flow.request.content = new_text.encode("utf-8")
                _notify_warn_redact(host, "Redacted", rule, dec[4], prompt=scan_text)
                print(f"[Gateway Proxy] FULL-BODY REDACT rewrite OK | {domain} -> Rule: {rule} | pieces={changed}", flush=True)
                return
            except Exception as exc:
                print(f"[Gateway Proxy WARNING] full-body content set failed | {domain}: {exc}", flush=True)
        # Fail closed: never forward the original sensitive body.
        print(f"[Gateway Proxy] FULL-BODY REDACT miss - BLOCKING | {domain} | rule={rule}", flush=True)
        make_blocked_response(
            flow,
            rule or "Redaction failed",
            host,
            reply_text="Sensitive content could not be redacted safely. Request blocked by YP-Raksha.",
        )

    def _request_impl(self, flow: http.HTTPFlow) -> None:
        host = flow.request.pretty_host
        method = (flow.request.method or "").upper()
        set_request_chat_scope(flow.request.path or "")

        # Chrome/OS background calls (hints, autofill, UMA metrics) are never user
        # prompts/files — skip ALL DLP before any Gemini-family matching.
        try:
            if is_browser_background_request(
                host, flow.request.path or "", flow.request.headers.get("content-type", "")
            ):
                _send_eval_state.evaluated = True
                return
        except NameError:
            pass

        # Gemini web / Ask Gemini: remember which surface is active, and check the
        # real send (WebChannel processSession) — the generic path never saw it.
        _note_gemini_surface(flow)
        if _is_gemini_webchannel_send(flow):
            _send_eval_state.evaluated = True
            _handle_gemini_webchannel(flow)
            return
        # Gemini page background calls (batchexecute) are not sends any more — real
        # sends are processSession above. The generic send/file path read promo
        # image URLs in them as 4 "attached files" and Pin-matched digits in the
        # image hashes → Blocked file rows on every Gemini page load.
        # ProcessFile only registers an uploaded file: its name is not a prompt.
        if (host or "").lower() == "gemini.google.com" and (
            "/data/batchexecute" in (flow.request.path or "") or "/ProcessFile" in (flow.request.path or "")
        ):
            _send_eval_state.evaluated = True
            return
        # Web-app JS error reports (Ask Gemini /_/BardChatUi/jserror on every tab-context
        # failure). The stack "(<anonymous>:5:448702)" Pin-matched → Blocked popup while
        # typing. Never a user Send — skip before any extractor (query-string path too).
        _p0 = (flow.request.path or "").split("?", 1)[0].lower()
        if _p0.endswith("/jserror") or _p0.endswith("/cspreport"):
            _send_eval_state.evaluated = True
            return

        # Claude Code (api.anthropic.com/v1/messages): own isolated path — never the
        # generic extractors, which fall back to OLDER messages in the history.
        if _is_claude_code_messages_call(flow):
            _send_eval_state.evaluated = True
            _handle_claude_code_messages(flow)
            return

        # Block page asks "still blocked?" on its own origin — answer from the proxy map.
        if is_site_status_request(flow):
            make_site_status_response(flow)
            return
        # Page helper: "did Guard just block my Send?" (clears the type box).
        if is_block_event_request(flow):
            make_block_event_response(flow)
            return
        # A Service Worker serves the page from cache → Guard's page helper never loads
        # (Perplexity). Replace the worker script with a self-unregistering one.
        if _is_target_service_worker_script(flow):
            flow.response = http.Response.make(200, _KILL_SW_JS.encode("utf-8"), {
                "Content-Type": "application/javascript; charset=utf-8",
                "Cache-Control": "no-store",
            })
            print(f"[Gateway Proxy] service worker replaced (unregisters) | {flow.request.pretty_host}")
            return

        # Full-site lock FIRST (before Search Log parse) so Block lands in the same second.
        # A streamed GET used to skip this and leave the website half-open.
        blocked, b_domain, b_platform = detect_site_block(host)
        if blocked:
            client_ip = get_client_ip(flow)
            # Resolve to root target domain (e.g. ab.chatgpt.com -> chatgpt.com)
            canonical_dom = canonical_target_domain(b_domain) if "canonical_target_domain" in globals() else b_domain
            canonical_dom = canonical_dom or b_domain

            # Distinguish top-level user page navigations from background sub-resource traffic.
            # Background XHR/fetch, beacons, scripts, images, and telemetry endpoints (like ab.chatgpt.com)
            # must NOT create audit log entries every few seconds.
            sec_dest = (flow.request.headers.get("sec-fetch-dest") or "").lower()
            accept_hdr = (flow.request.headers.get("accept") or "").lower()
            is_doc_nav = sec_dest in ("document", "nested-document", "frame", "iframe") or (
                not sec_dest and "text/html" in accept_hdr and method in ("GET", "HEAD")
            )

            # 15-minute (900s) deduplication key per client IP & canonical domain
            dedupe_key = f"{client_ip}|site-block|{canonical_dom}"
            if is_doc_nav and not is_duplicate_event(canonical_dom, dedupe_key, ttl=BLOCK_DEDUPE_TTL):
                print(f"[Gateway Proxy] SITE BLOCKED | {client_ip} -> {host} ({canonical_dom})")
                import json as _json
                import threading as _thr
                _wire = _agent_wire_fields() if "_agent_wire_fields" in globals() else {}
                _meta = _agent_metadata_fields() if "_agent_metadata_fields" in globals() else {}
                _site_block_payload = _json.dumps({
                    "platform": b_platform,
                    "prompt": f"[SITE BLOCKED] Access denied to {canonical_dom}",
                    "client_ip": client_ip,
                    **_wire,
                    "metadata": {
                        "domain": canonical_dom,
                        "url": flow.request.url,
                        "method": flow.request.method,
                        "is_blocked": True,
                        "blocked_reason": "Block Entire Website",
                        **_meta,
                    },
                }).encode("utf-8")

                def _post_site_block(payload=_site_block_payload):
                    try:
                        req = urllib.request.Request(
                            f"{str(GATEWAY_BACKEND_URL).rstrip('/')}/api/browser-ai/intercept",
                            data=payload,
                            headers=_backend_headers({"Content-Type": "application/json"}),
                            method="POST",
                        )
                        urllib.request.urlopen(req, timeout=3)
                    except Exception:
                        pass

                _thr.Thread(target=_post_site_block, daemon=True).start()
            make_site_blocked_response(flow, canonical_dom, b_platform)
            return

        # Search engine query / result interception (only when site is not fully blocked).
        self._maybe_record_search_engine(flow, host)

        # The page can forge extension postMessages and request headers. Always
        # enforce prompt policy in the proxy; extension markers are not proof.

        # requestheaders already marked page/script/settings calls to stream.
        # Do not read the body — that would hold the site again.
        if getattr(flow.request, "stream", False):
            return

        # DeepSeek page-open pow / device handshakes — never file upload, never chat Send.
        # Pass a small body peek so {"target_path":"/api/v0/file/upload_file"} is caught too.
        try:
            _p_hs = (flow.request.path or "").split("?", 1)[0]
            _b_hs = ""
            try:
                _raw_hs = flow.request.content or b""
                if _raw_hs and len(_raw_hs) < 800:
                    _b_hs = _raw_hs.decode("utf-8", errors="replace")
            except Exception:
                _b_hs = ""
            if is_control_handshake_request(_p_hs, _b_hs):
                return
        except Exception:
            pass

        # Binary protobuf / Connect-RPC chat (Claude desktop + claude.ai PerformAction).
        try:
            if self._maybe_handle_proto_send(flow, host):
                return
        except Exception as exc:
            print(f"[Gateway Proxy WARNING] proto send handler failed | {host}: {exc}", flush=True)

        _note_unseen_upload_start(flow)
        _note_resumable_start(flow)
        # CDN / noise hosts (cdn.*, static.*) often carry file uploads. Cache via Referer
        # BEFORE noise early-return — otherwise extract→rules never see the bytes.
        if method in ("POST", "PUT", "PATCH") and is_noise_host(host):
            path_n = flow.request.path
            raw_bytes_n = flow.request.content or b""
            content_type_n = flow.request.headers.get("content-type", "")
            raw_text_n = _safe_decode_body(raw_bytes_n, content_type_n)
            try:
                hdr_early_n = _filename_from_multipart_or_headers(
                    raw_bytes_n, flow.request.headers, raw_text_n,
                )
                if hdr_early_n and _is_real_user_upload_name(hdr_early_n):
                    bind_hdr_n = _resolve_upload_bind_domain(flow, host)
                    if bind_hdr_n:
                        remember_pending_upload_name_for_domain(bind_hdr_n, hdr_early_n)
            except Exception:
                pass
            try:
                _gstart_n = _upload_start_real_name(raw_text_n, raw_bytes_n)
                if _gstart_n:
                    bind_st_n = _resolve_upload_bind_domain(flow, host)
                    if bind_st_n:
                        remember_pending_upload_name_for_domain(bind_st_n, _gstart_n)
                        print(
                            f"[Gateway Proxy] FILE NAME from upload-start (noise CDN) | {bind_st_n} | "
                            f"{_gstart_n} (await bytes)"
                        )
                    return
            except Exception:
                pass
            is_upload_n, upload_reason_n = detect_file_upload(flow, raw_text_n)
            if is_upload_n:
                fname_n = extract_filename_from_upload(flow, raw_text_n) or _filename_from_multipart_or_headers(raw_bytes_n, flow.request.headers, raw_text_n) or "attachment"
                bind = _resolve_upload_bind_domain(flow, host)
                # No Target Origin/Referer → passthrough (never break normal site/app uploads).
                if not bind:
                    return
                try:
                    _gname_dup = _upload_start_real_name(raw_text_n, raw_bytes_n)
                    if _gname_dup:
                        remember_pending_upload_name_for_domain(bind, _gname_dup)
                        print(f"[Gateway Proxy] FILE NAME from upload-start | {bind} | {_gname_dup} (await bytes)")
                        return
                except Exception:
                    pass
                should_block_n, b_reason_n, b_warn_n, ext_txt_n = self._check_file_upload_dlp(
                    flow, bind, bind, get_client_ip(flow),
                    raw_bytes_n, raw_text_n, content_type_n, fname_n,
                )
                if should_block_n:
                    make_blocked_response(
                        flow, b_reason_n, host, reply_text=b_warn_n, desktop_finish=True,
                    )
                    return
                if flow.metadata.get("yp_upload_piece"):
                    return
                confident_n = is_confident_file_upload(
                    fname=fname_n,
                    content_type=content_type_n,
                    raw_bytes=raw_bytes_n,
                    raw_text=raw_text_n,
                    upload_reason=upload_reason_n or "",
                    host=host,
                    path=path_n,
                )
                payload_ok_n = False
                _goog_byte_n = "google resumable" in (upload_reason_n or "").lower()
                _min_body_n = 1 if _goog_byte_n else 64
                if not confident_n and bind and len(raw_bytes_n) >= _min_body_n:
                    p_n, _, _ = extract_upload_file_payload(raw_bytes_n, content_type_n, fname_n or "")
                    if p_n and len(p_n) >= (1 if _goog_byte_n else 32):
                        payload_ok_n = True
                    elif raw_bytes_n.lstrip()[:1] not in (b"{", b"[") and len(raw_bytes_n) >= (1 if _goog_byte_n else 256):
                        payload_ok_n = True
                if bind and (confident_n or payload_ok_n):
                    try:
                        ingest_upload_filenames_from_body(raw_text_n, bind)
                    except Exception:
                        pass
                    file_ids = _extract_upload_flow_file_ids(flow, raw_text_n)
                    if file_ids and fname_n and _is_real_user_upload_name(fname_n):
                        for _fid in file_ids:
                            remember_upload_filename(_fid, fname_n)
                    cache_upload_file(
                        bind,
                        file_name=fname_n or "",
                        raw_bytes=raw_bytes_n,
                        content_type=content_type_n,
                        upload_reason=upload_reason_n or "",
                        file_id=file_ids[0] if file_ids else "",
                        file_ids=file_ids,
                        extracted_text=ext_txt_n,
                    )
                    print(
                        f"[Gateway Proxy] FILE CACHED via noise CDN bind | upload_host={host} -> "
                        f"target={bind} | {fname_n or ''} | {len(raw_bytes_n)} bytes"
                    )
            return

        if is_noise_host(host):
            return

        is_target, domain, platform = detect_target(host)
        # Desktop Target App (Apps Monitor ON): predict on the same pipeline as a Target
        # Website, but ONLY for app traffic - a browser tab on the same host stays untouched.
        is_desktop_app_target = False
        if not is_target:
            _app_t = _desktop_app_target(host)
            if _app_t:
                is_target, domain, platform = True, _app_t[0], _app_t[1]
                is_desktop_app_target = True
        path = flow.request.path
        client_ip = get_client_ip(flow)
        method = (flow.request.method or "").upper()

        # Do NOT brand-skip google.*/bing.*/yahoo.* here.
        # Search logged; non-targets continue to CDN bind.
        # Admin Target Websites on those hosts (clients6.google.com, notebooklm.google.com,
        # aistudio.google.com, bing Copilot, …) must still cache uploads + run Guard Rules.

        if is_target and domain:
            # Sticky bind for later CDN uploads that omit Referer (any admin-added domain).
            remember_client_target_domain(client_ip, domain, flow=flow)
            # Extension is mandatory on Target AI page navigations. Employees cannot
            # turn it off without admin uninstall — if they do, block the page and
            # Guard force-reinstalls via enterprise policy.
            try:
                sec_dest_ext = (flow.request.headers.get("sec-fetch-dest") or "").lower()
                accept_ext = (flow.request.headers.get("accept") or "").lower()
                is_doc_nav_ext = sec_dest_ext in ("document", "nested-document", "frame", "iframe") or (
                    not sec_dest_ext and "text/html" in accept_ext and method in ("GET", "HEAD")
                )
                if (
                    not is_desktop_app_target  # extension gate is for browser tabs only
                    and is_doc_nav_ext
                    and method in ("GET", "HEAD")
                    and "should_block_for_missing_extension" in globals()
                    and should_block_for_missing_extension()
                ):
                    print(f"[Gateway Proxy] EXTENSION REQUIRED | {client_ip} -> {host} ({domain})")
                    make_extension_required_response(flow, domain, platform)
                    return
            except Exception as ext_gate_ex:
                print(f"[Gateway Proxy WARNING] Extension gate: {ext_gate_ex}")

        if not is_target:
            # File CDNs are often NOT the chat Target Website. Bind via Referer/Origin
            # to the admin-added domain so extract→rules still run on Send (any AI site).
            is_upload_nt = False
            if method in ("POST", "PUT", "PATCH"):
                raw_bytes_nt = flow.request.content or b""
                content_type_nt = flow.request.headers.get("content-type", "")
                raw_text_nt = _safe_decode_body(raw_bytes_nt, content_type_nt)
                # Even tiny Google resumable START (no file bytes yet) carries the real name.
                try:
                    # Resolve the bind domain only when a real filename is on the wire —
                    # otherwise every analytics POST on the internet pays for it.
                    hdr_early = _filename_from_multipart_or_headers(
                        raw_bytes_nt, flow.request.headers, raw_text_nt,
                    )
                    if hdr_early and _is_real_user_upload_name(hdr_early):
                        bind_early = _resolve_upload_bind_domain(flow, host)
                        if bind_early:
                            remember_pending_upload_name_for_domain(bind_early, hdr_early)
                except Exception:
                    pass
                is_upload_nt, upload_reason_nt = detect_file_upload(flow, raw_text_nt)
                if is_upload_nt:
                    fname_nt = extract_filename_from_upload(flow, raw_text_nt) or _filename_from_multipart_or_headers(raw_bytes_nt, flow.request.headers, raw_text_nt) or "attachment"
                    bind = _resolve_upload_bind_domain(flow, host)
                    # Unrelated site/app upload (no Target bind) — never DLP-block or cache.
                    if not bind:
                        return
                    # Resumable-upload START ("File name=<real name>", no file bytes): learn the name, never cache
                    # it as a 52-byte "attachment" file with a fake Allowed verdict.
                    try:
                        _gname_nt = _upload_start_real_name(raw_text_nt, raw_bytes_nt)
                        if _gname_nt:
                            remember_pending_upload_name_for_domain(bind, _gname_nt)
                            print(f"[Gateway Proxy] FILE NAME from upload-start | {bind} | {_gname_nt} (await bytes)")
                            return
                    except Exception:
                        pass
                    should_block_nt, b_reason_nt, b_warn_nt, ext_txt_nt = self._check_file_upload_dlp(
                        flow, bind, bind, get_client_ip(flow),
                        raw_bytes_nt, raw_text_nt, content_type_nt, fname_nt,
                    )
                    if should_block_nt:
                        make_blocked_response(
                            flow, b_reason_nt, host, reply_text=b_warn_nt, desktop_finish=True,
                        )
                        return
                    if remember_file_create_handshake(raw_text_nt, bind or "", raw_bytes_nt, path):
                        return
                    try:
                        ingest_upload_filenames_from_body(raw_text_nt, bind or "")
                    except Exception:
                        pass
                    # Google/ChatGPT CDN: capture name from headers even before bytes land.
                    try:
                        hdr_name = _filename_from_multipart_or_headers(
                            raw_bytes_nt, flow.request.headers, raw_text_nt,
                        )
                        if bind and hdr_name and _is_real_user_upload_name(hdr_name):
                            remember_pending_upload_name_for_domain(bind, hdr_name)
                            if not fname_nt or not _is_real_user_upload_name(fname_nt):
                                fname_nt = hdr_name
                    except Exception:
                        pass
                    confident_nt = is_confident_file_upload(
                        fname=fname_nt,
                        content_type=content_type_nt,
                        raw_bytes=raw_bytes_nt,
                        raw_text=raw_text_nt,
                        upload_reason=upload_reason_nt or "",
                        host=host,
                        path=path,
                    )
                    payload_ok_nt = False
                    if not confident_nt and bind and len(raw_bytes_nt) >= 64:
                        p_nt, _, _ = extract_upload_file_payload(
                            raw_bytes_nt, content_type_nt, fname_nt or ""
                        )
                        if p_nt and len(p_nt) >= 32:
                            payload_ok_nt = True
                        elif raw_bytes_nt.lstrip()[:1] not in (b"{", b"[") and len(raw_bytes_nt) >= 256:
                            payload_ok_nt = True
                    if bind and (confident_nt or payload_ok_nt):
                        file_ids = _extract_upload_flow_file_ids(flow, raw_text_nt)
                        if file_ids and fname_nt and _is_real_user_upload_name(fname_nt):
                            for _fid in file_ids:
                                remember_upload_filename(_fid, fname_nt)
                        cache_upload_file(
                            bind,
                            file_name=fname_nt or "",
                            raw_bytes=raw_bytes_nt,
                            content_type=content_type_nt,
                            upload_reason=upload_reason_nt or "",
                            file_id=file_ids[0] if file_ids else "",
                            file_ids=file_ids,
                            extracted_text=ext_txt_nt,
                        )
                        print(
                            f"[Gateway Proxy] FILE CACHED via Referer bind | upload_host={host} -> "
                            f"target={bind} | {fname_nt or ''} | {len(raw_bytes_nt)} bytes"
                        )
            # Chat API on another domain, sent from an admin Target page (Origin/Referer).
            # Must look like a real user Send — never predict telemetry on random sites.
            origin_domain, origin_platform = ("", "")
            if method in ("POST", "PUT", "PATCH") and not is_upload_nt:
                origin_domain, origin_platform = _origin_target(flow)
            if not origin_domain:
                return
            peek_xd = ""
            try:
                peek_xd = extract_prompt_universal(
                    raw_bytes_nt, content_type_nt, host=host, url=flow.request.url,
                ) or ""
            except Exception:
                peek_xd = ""
            if not _should_intercept_extracted_prompt(
                peek_xd, path, raw_text_nt, origin_domain, host=host, raw_bytes=raw_bytes_nt,
            ):
                return
            is_target, domain, platform = True, origin_domain, origin_platform
            print(f"[Gateway Proxy] Cross-domain chat | {host} -> target={domain} (Origin/Referer)")

        host_role = get_target_host_role(domain) if domain else ""
        # ui = static/CDN UI host — skip only for pure static GETs with no body
        if host_role == "ui" and method not in ("POST", "PUT") and not flow.request.content:
            return

        # Keep control settings warm
        get_control_settings()

        # ── Universal GET: query-string prompts on any monitored domain ──
        if method == "GET":
            if host_role == "file":
                return
            path_q = (path or "").lower().split("?", 1)[0]
            if "/trpc/" in path_q or "trpc." in path_q or "/api/trpc" in path_q:
                return
            qs_prompt = extract_prompt_from_query_string(flow.request.url)
            if (
                qs_prompt
                and looks_like_user_prompt(qs_prompt)
                and not _is_typing_or_draft_path(path_q)
                and not any(m in path_q for m in ("suggest", "typeahead"))
                and (_is_confident_chat_send(path, "", b"") or _path_has_chat_marker(path_q))
            ):
                if is_duplicate_event(domain, qs_prompt, ttl=DEDUPE_TTL, mark=False):
                    self._apply_duplicate_http_prompt(flow, domain, platform, qs_prompt, client_ip, "")
                else:
                    self._apply_http_prompt(flow, domain, platform, qs_prompt, client_ip, "")
            return

        if method not in ("POST", "PUT", "PATCH"):
            return

        # File upload: block-all now, else cache for Send scan.
        raw_bytes = flow.request.content or b""
        content_type = flow.request.headers.get("content-type", "")

        raw_text = _safe_decode_body(raw_bytes, content_type)

        # Learn file_id → name for later nameless CDN uploads.
        try:
            ingest_upload_filenames_from_body(raw_text, domain or "")
        except Exception:
            pass
        # Gemini resumable START may have name header + empty body.
        try:
            hdr_name = _filename_from_multipart_or_headers(b"", flow.request.headers, raw_text or "")
            if hdr_name and _is_real_user_upload_name(hdr_name):
                remember_pending_upload_name_for_domain(domain, hdr_name)
        except Exception:
            pass

        # Gemini history/settings batchexecute must pass through BEFORE prompt extract.
        # Otherwise false extracts + block inject leave the sidebar spinning forever.
        if "batchexecute" in (path or "").lower() and not is_batchexecute_chat_submit(path, raw_text):
            return

        is_upload, upload_reason = detect_file_upload(flow, raw_text)
        # A PUT of raw file bytes (signed blob / CDN upload) has no typed text in it. Reading the
        # whole file as a chat prompt cost seconds per megabyte and held up every other upload.
        is_raw_file_put = (
            method == "PUT"
            and is_upload
            and raw_text.lstrip()[:1] not in ("{", "[")
            and not any(x in content_type.lower() for x in ("json", "multipart/", "form-urlencoded"))
        )
        # Extract user text first. host_role=file skips pure chat (uploads still handled above/below).
        peek_prompt = "" if is_raw_file_put else extract_prompt_universal(
            raw_bytes, content_type, host=host, url=flow.request.url,
        )
        if peek_prompt and looks_like_user_prompt(peek_prompt):
            note_composer_observation(domain, peek_prompt)
        has_prompt = not is_raw_file_put and _should_intercept_extracted_prompt(
            peek_prompt, path, raw_text, domain, host=host, raw_bytes=raw_bytes,
        )
        attachment_send = not is_raw_file_put and _send_carries_attachment(raw_text)

        path_lower = (path or "").lower().split("?", 1)[0]
        is_upload_endpoint = _path_looks_like_upload(path_lower)
        # Responses-API turn over HTTP (the ChatGPT app falls back to it whenever its WebSocket
        # drops). Its JSON content type made the whole Send look like an uploaded .json file, so
        # neither the prompt nor the attached files were checked.
        is_responses_turn = (
            path_lower.rstrip("/").endswith("/responses")
            and raw_text.lstrip()[:1] == "{"
            and '"input"' in raw_text
        )
        if is_responses_turn:
            is_upload, upload_reason, is_upload_endpoint = False, "", False
            if len(raw_bytes) > len(raw_text):  # decoded only in part: the newest message is at the end
                raw_text = raw_bytes.decode("utf-8", errors="ignore")
        # Monitored domain: catch real file bodies even when URL path is unfamiliar
        # (Claude/Gemini/custom AIs often use opaque /api/.../uuid upload URLs).
        # A JSON chat Send shares its Content-Type with a raw .json file. When the body is a
        # real Send, the type alone must not turn it into a "file" — that skipped the prompt.
        # Files sent with no typed text have no prompt either: judged by the prompt alone, that
        # Send was taken for File-API metadata and its files went out unchecked and unlogged.
        is_json_chat_send = bool(
            (has_prompt or (attachment_send and not is_upload_endpoint))
            and raw_text.lstrip()[:1] in ("{", "[")
            and (
                is_chat_path(path, host, raw_text)
                or _is_confident_chat_send(path, raw_text, raw_bytes)
            )
        )
        if not is_upload and not is_upload_endpoint and not is_responses_turn and len(raw_bytes) >= 64:
            low_head = raw_bytes[: min(len(raw_bytes), 24 * 1024)].lower()
            ct_l = (content_type or "").lower()
            if (
                b"filename=" in low_head
                or b"filename*=" in low_head
                or raw_bytes[:5] == b"%PDF-"
                or (raw_bytes[:2] == b"PK" and len(raw_bytes) >= 512)
                or raw_bytes.startswith((b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b"))
                or _looks_like_audio(raw_bytes, content_type, "")
                or _looks_like_image(raw_bytes, content_type, "")
                # json+protobuf is Google's RPC encoding, never a user's file.
                or (not is_json_chat_send and "json+protobuf" not in ct_l and ct_l.startswith((
                    "audio/", "image/", "video/", "text/",
                    "application/csv", "application/json", "application/xml",
                    "application/zip", "application/x-zip", "application/gzip",
                    "application/x-7z", "application/rtf", "application/javascript",
                    "application/sql", "application/octet-stream",
                )))
                or "officedocument" in ct_l
                or "msword" in ct_l
                or "application/vnd." in ct_l
            ):
                is_upload = True
                upload_reason = "binary/multipart body on monitored domain"
        # Voice Send as JSON with the site's STT transcript: the transcript IS the
        # user's message — predict now instead of caching the body as a file.
        voice_transcript = ""
        if (
            (is_upload or is_upload_endpoint or not (peek_prompt or "").strip())
            and raw_text.lstrip()[:1] in ("{", "[")
            and not is_event_sync_noise_content(raw_text)
        ):
            voice_transcript = (_extract_transcript_fields_from_json(raw_text) or "").strip()
        if voice_transcript:
            blocked, n_processed, _ = self._file_send_maybe_block(
                flow, domain, platform, client_ip, raw_text, content_type, path,
            )
            if blocked or n_processed > 0:
                return
            self._apply_http_prompt(flow, domain, platform, voice_transcript, client_ip, raw_text)
            return
        # A signed cloud-blob PUT (files.oaiusercontent.com …) is ALWAYS the user's file bytes —
        # a .json/.jsonl attachment must never be mistaken for File-API metadata and dropped.
        _is_blob_put = (upload_reason or "").lower().startswith("cloud blob storage upload")
        if (
            is_upload and not _is_blob_put and is_json_api_metadata_body(raw_bytes, host)
            # "config.json" sent as the raw request body is the file itself
            and not is_announced_upload_size(len(raw_bytes or b""))
        ):
            # File-API metadata (file create / library search / library attach): learn the
            # name binding only — it is not a file to scan and not a user prompt to log.
            try:
                remember_file_create_handshake(raw_text, domain or "", raw_bytes, path)
            except Exception:
                pass
            print(f"[Gateway Proxy] File-API metadata (not a file / not a prompt) | {domain} | {path[:80]}")
            return
        # Google resumable-upload START (Gemini): a tiny form-urlencoded body "File name=<real name>" with
        # NO file bytes. It used to be cached as a 52-byte "attachment" file with a bogus Allowed verdict
        # while the real chunk then lost its name/extension. Learn the real name and do not cache it.
        if is_upload and not _is_blob_put and len(raw_bytes or b"") <= 4096:
            try:
                _gname = _upload_start_real_name(raw_text, raw_bytes)
                if _gname:
                    remember_pending_upload_name_for_domain(domain or "", _gname)
                    try:
                        _gbind = _resolve_upload_bind_domain(flow, host)
                        if _gbind and _normalize_domain(_gbind) != _normalize_domain(domain):
                            remember_pending_upload_name_for_domain(_gbind, _gname)
                    except Exception:
                        pass
                    print(f"[Gateway Proxy] FILE NAME from upload-start | {domain} | {_gname} (await bytes)")
                    return
            except Exception as _gerr:
                print(f"[Gateway Proxy] upload-start name parse failed (continuing as file): {_gerr}")
        if is_upload:
            fname = extract_filename_from_upload(flow, raw_text) or _filename_from_multipart_or_headers(raw_bytes, flow.request.headers, raw_text) or "attachment"
            should_block, b_reason, b_warn, ext_txt = self._check_file_upload_dlp(
                flow, domain, platform, client_ip,
                raw_bytes, raw_text, content_type, fname,
            )
            if should_block:
                make_blocked_response(
                    flow, b_reason, host, reply_text=b_warn, desktop_finish=True,
                )
                return
            if flow.metadata.get("yp_upload_piece"):
                return  # part of a file that is judged whole: alone it is unreadable bytes
            if not _is_blob_put and remember_file_create_handshake(raw_text, domain or "", raw_bytes, path):
                return

            file_ids = _extract_upload_flow_file_ids(flow, raw_text)
            if file_ids and fname and _is_real_user_upload_name(fname) and len(file_ids) == 1:
                remember_upload_filename(file_ids[0], fname)
            elif file_ids and fname and _is_real_user_upload_name(fname):
                for _fid in file_ids:
                    remember_upload_filename(_fid, fname)
            cache_domains = [domain]
            # File CDN Target (e.g. files.claudeusercontent.com) must also land in the
            # chat Target queue so Send can extract + rule-check quickly.
            try:
                bind = _resolve_upload_bind_domain(flow, host)
                if bind and _normalize_domain(bind) != _normalize_domain(domain):
                    cache_domains.append(bind)
            except Exception:
                pass
            multi_parts: list[tuple[str, bytes, str]] = []
            try:
                multi_parts = iter_multipart_file_parts(raw_bytes, content_type)
            except Exception as mp_err:
                print(f"[Gateway Proxy WARNING] multi-file split failed | {domain} | {mp_err}")
                multi_parts = []
            cached_label = fname or ""
            for cache_dom in cache_domains:
                if multi_parts:
                    # Index-paired file ids are only trusted when the counts agree.
                    ids_align = len(file_ids) == len(multi_parts)
                    for i, (pname, pbytes, pct) in enumerate(multi_parts):
                        fid_part = file_ids[i] if ids_align else ""
                        if fid_part and pname and _is_real_user_upload_name(pname):
                            remember_upload_filename(fid_part, pname)
                        cache_upload_file(
                            cache_dom,
                            file_name=pname,
                            raw_bytes=pbytes,
                            # The part's own type — the request's multipart/form-data type
                            # made the part re-parse as a multipart body.
                            content_type=pct or "application/octet-stream",
                            upload_reason=upload_reason or "upload_endpoint",
                            file_id=fid_part,
                            file_ids=[fid_part] if fid_part else [],
                            extracted_text=ext_txt,
                            _split_ok=False,
                        )
                    cached_label = ", ".join(p[0] or f"attachment {k + 1}" for k, p in enumerate(multi_parts))
                else:
                    _cached_nm = cache_upload_file(
                        cache_dom,
                        file_name=fname or "",
                        raw_bytes=raw_bytes,
                        content_type=content_type,
                        upload_reason=upload_reason or "upload_endpoint",
                        file_id=file_ids[0] if file_ids else "",
                        file_ids=file_ids,
                        extracted_text=ext_txt,
                    )
                    if _cached_nm and _is_real_user_upload_name(_cached_nm):
                        cached_label = _cached_nm
            file_text = (ext_txt or "").strip()
            # Prefer post-cache real name (Gemini START pending) over wire "attachment".
            if not _is_real_user_upload_name(cached_label or ""):
                try:
                    cached_label = (
                        _peek_pending_upload_name_any(domain, raw_bytes or b"", content_type or "")
                        or _invent_upload_log_name(raw_bytes or b"", content_type or "", cached_label or "")
                        or cached_label
                    )
                except Exception:
                    pass
            _log_full_prompt(
                "FILE",
                flow.request.url or f"https://{domain}/",
                file_text or cached_label,
                f"file={cached_label}",
            )
            if file_text and not _is_api_metadata_envelope(file_text):
                try:
                    evaluate_prompt_coalesced(
                        platform=platform,
                        domain=domain,
                        prompt=file_text[:100000],
                        client_ip=client_ip,
                        url=flow.request.url,
                        method=method,
                    )
                except Exception as file_eval_err:
                    print(f"[Gateway Guard] FILE predict failed | {domain} | {file_eval_err}")
            # Upload/attach = cache only. Type detect → extract → Guard Rules →
            # Block/Allow/Warn runs on chat Send (any Target Website).
            # Exception: file + typed prompt in ONE multipart POST on a chat endpoint (not upload URL) is itself the Send.
            if not is_upload_endpoint and not _path_looks_like_upload(path) and "multipart/" in (content_type or "").lower():
                fields = multipart_text_fields(raw_bytes, content_type)
                fields_json = json.dumps(fields, ensure_ascii=False) if fields else ""
                typed = (
                    _structural_user_text(fields_json, "application/json", min_score=STRUCT_STRONG_SCORE)
                    if fields_json else None
                )
                if not typed and fields:
                    typed = fields.get("prompt") or fields.get("message") or fields.get("text") or fields.get("q")
                # Admin Guard Rules run on every typed prompt — a CV/long-document-shaped
                # paste is still user text. (File bodies are scanned by file_policy, not here.)
                if typed and looks_like_user_prompt(typed):
                    blocked, n_processed, _ = self._file_send_maybe_block(
                        flow, domain, platform, client_ip, fields_json or raw_text, "application/json", path,
                        user_prompt_hint=typed, raw_bytes=raw_bytes,
                    )
                    if blocked or n_processed > 0:
                        return
                    self._apply_http_prompt(flow, domain, platform, typed, client_ip, fields_json)
            return

        # host_role=file: this host is upload/CDN only — skip pure chat DLP unless path is a real chat endpoint
        if (
            host_role == "file"
            and not is_chat_path(path, host, raw_text)
            and not _file_policy_applies_on_send(path, raw_text, raw_bytes, domain=domain, host=host)
            and not attachment_send
        ):
            return

        # ── File Send: scan cached bytes; then still apply caption Guard Rules ──
        # Target chat submit with attachment markers or pending upload.
        if _file_policy_applies_on_send(path, raw_text, raw_bytes, domain=domain, host=host):
            blocked, n_processed, caption_consumed = self._file_send_maybe_block(
                flow, domain, platform, client_ip, raw_text, content_type, path,
                user_prompt_hint=peek_prompt, raw_bytes=raw_bytes,
            )
            if blocked:
                return
            if n_processed > 0:
                # File row(s) already logged with caption joined (Claude-style).
                return
            # Cache miss with attachment markers: fall through so prompt + rules still run.
            print(
                f"[Gateway Proxy] File Send markers without cache | {domain} | "
                "falling through to prompt evaluate (upload may have used another host)"
            )

        if is_event_sync_noise_content(raw_text):
            return

        # Only inspect real chat/prompt endpoints — ignore challenges & analytics.
        # Non-chat API paths must be confident chat Sends (messages/parts/prompt field),
        # never "any string found in the request body" (that flooded Prompt Log).
        if not is_chat_path(path, host, raw_text):
            if not (
                has_prompt
                and peek_prompt
                and len(peek_prompt.strip()) >= 1
                and not is_noise(path, raw_text)
                and _is_confident_chat_send(path, raw_text, raw_bytes)
            ):
                return

        if not _is_confident_chat_send(path, raw_text, raw_bytes) and not attachment_send:
            # Non-confident: require a known chat path + extracted user field.
            if not is_chat_path(path, host, raw_text):
                return
            if not (has_prompt and peek_prompt and len(peek_prompt.strip()) >= 1):
                return

        messages_parts_shaped = _looks_like_messages_parts_body(raw_text, raw_bytes)
        if not messages_parts_shaped:
            if is_noise(path):
                return
            if is_noise(path, raw_text):
                return
        elif "prepare" in (path or "").lower() or "autocomplet" in (path or "").lower():
            return

        # File attached + Send (fallback path when extract missed on first pass)
        if _file_policy_applies_on_send(path, raw_text, raw_bytes, domain=domain, host=host):
            blocked, n_processed, caption_consumed = self._file_send_maybe_block(
                flow, domain, platform, client_ip, raw_text, content_type, path,
                user_prompt_hint=peek_prompt, raw_bytes=raw_bytes,
            )
            if blocked:
                return
            if n_processed > 0:
                return
            # If no cache processed, continue so prompt evaluate can still block.

        prompt = extract_prompt_universal(raw_bytes, content_type, host=host, url=flow.request.url)
        if not prompt or len(prompt.strip()) < 1:
            if len(raw_bytes) > 8:
                print(f"[Gateway Proxy] No prompt extracted | {platform} ({domain}) path={path[:80]!r} bytes={len(raw_bytes)}")
            # Attachment-only send already logged above (real file markers only)
            if chat_carries_attachment(raw_text):
                return
            return
        # Same gate as early path — confident Send keeps number/symbol/short text.
        if not _should_intercept_extracted_prompt(
            prompt, path, raw_text, domain, host=host, raw_bytes=raw_bytes
        ):
            return
        # Skip duplicate FILE UPLOAD lines if extract_prompt somehow returned that
        if prompt.strip().startswith("[FILE UPLOAD"):
            return

        # ChatGPT/Perplexity: skip only in-progress draft bodies, not finished submits.
        if is_unsubmitted_chat_body(path, raw_text):
            return
        # Finished chat-shaped Sends: commit immediately (all Target domains).
        # Composer hold is ONLY for keystroke-as-HTTP sites (Grok/Copilot) — long waits
        # caused intermittent predict misses (hi / numbers / symbols / every AI).
        confident_send = _is_confident_chat_send(path, raw_text, raw_bytes)

        # Body-shape shortcut: if JSON body carries messages[]/prompt/query etc.
        # → treat as confident regardless of path recognition (fixes ChatGPT/Perplexity).
        if not confident_send and raw_text.lstrip().startswith(("{", "[")):
            try:
                _body_data = json.loads(raw_text)
                if _body_has_user_send_payload(_body_data):
                    confident_send = True
            except Exception:
                pass

        is_gemini_send = ("batchexecute" in (path or "").lower() or "streamgenerate" in (path or "").lower()) and is_batchexecute_chat_submit(path, raw_text)
        if is_gemini_send:
            confident_send = True

        if not confident_send:
            if len(prompt.strip()) <= 15 or is_composer_typing_draft(domain, prompt):
                stable = wait_if_composer_unstable(domain, prompt)
                if stable is None:
                    # Supersede fallback: never silently drop — commit whatever is latest.
                    with _composer_lock:
                        _fallback = _composer_draft.get(domain)
                    prompt = (_fallback[0] or prompt).strip() if _fallback else prompt
                    if not prompt:
                        return
                else:
                    prompt = stable
        elif not is_gemini_send and len(prompt.strip()) <= 48 and is_composer_typing_draft(domain, prompt):
            # Keystroke bodies marked confident — coalesce typing.
            stable = wait_if_composer_unstable(domain, prompt)
            if stable is None:
                with _composer_lock:
                    _fallback = _composer_draft.get(domain)
                prompt = (_fallback[0] or prompt).strip() if _fallback else prompt
                if not prompt:
                    return
            else:
                prompt = stable


        # Browser Target Prompts: MitM ALWAYS evaluates (proxy-owned). Extension may
        # have pre-checked; evaluate_prompt_coalesced dedupes via recent_extension_evals.
        # Collapse browser double-fire — MUST still enforce the same guard decision
        # (silent return here previously let the 2nd request bypass BLOCK).
        if is_duplicate_event(domain, prompt, ttl=DEDUPE_TTL, mark=False):
            self._apply_duplicate_http_prompt(flow, domain, platform, prompt, client_ip, raw_text)
            return

        _log_full_prompt("PROMPT", flow.request.url or domain, prompt, f"via={platform}")
        allowed, rule_triggered, action, redacted_prompt, reply_text = evaluate_prompt_coalesced(
            platform=platform,
            domain=domain,
            prompt=prompt,
            client_ip=client_ip,
            url=flow.request.url,
            method=flow.request.method,
        )
        mark_duplicate_event(domain, prompt)
        clear_composer_state(domain)

        if not allowed:
            if (action or "").lower() in ("bot answered", "replied"):
                print(f"[Gateway Proxy] Reply Bot answered for {domain}")
            else:
                print(f"[Gateway Proxy] BLOCKED prompt to {domain} -> Rule: {rule_triggered}")
            make_blocked_response(flow, rule_triggered, host, reply_text=reply_text)
        elif action == "Warned":
            # WARN leaves text unchanged — still must toast (old !=prompt check skipped it).
            _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=prompt)
        elif action == "Redacted" and redacted_prompt and redacted_prompt != prompt:
            self._maybe_rewrite_redacted_http(
                flow, domain, host, action, rule_triggered, prompt, redacted_prompt, raw_text, reply_text,
                confident_send=confident_send,
            )

    def responseheaders(self, flow: http.HTTPFlow) -> None:
        """Stream every server reply straight to the browser.

        Buffered, AI answers (SSE / chunked JSON) only appear after generation
        finishes. Replies response() may learn filenames from are copied (capped)
        while they stream.
        """
        resp = flow.response
        if resp is None or resp.stream or (resp.status_code or 0) == 101:
            return
        try:
            bind_client_conn(flow)
            mark_reply_to_personal_account(flow)
        except Exception as mark_ex:
            print(f"[Gateway Proxy WARNING] account mark: {mark_ex}", flush=True)
        # Brave Search /go/v1 → Location: real result URL (extension may not unwrap).
        try:
            go_q = ""
            try:
                go_q = str((flow.metadata or {}).get("yp_brave_go_query") or "").strip()
            except Exception:
                go_q = ""
            code = int(resp.status_code or 0)
            if go_q and 300 <= code < 400:
                loc = (resp.headers.get("Location") or resp.headers.get("location") or "").strip()
                if loc.startswith("//"):
                    loc = "https:" + loc
                elif loc and not loc.startswith("http"):
                    try:
                        import urllib.parse
                        loc = urllib.parse.urljoin(flow.request.url, loc)
                    except Exception:
                        loc = ""
                if loc.startswith("http"):
                    # Prefer external destinations (skip looping back to Brave SERP chrome).
                    loc_host = ""
                    try:
                        import urllib.parse
                        loc_host = (urllib.parse.urlparse(loc).netloc or "").lower()
                    except Exception:
                        loc_host = ""
                    if loc_host and "brave.com" not in loc_host and "bravesoftware" not in loc_host:
                        browser = str((flow.metadata or {}).get("yp_brave_go_browser") or "Brave")
                        client_ip = str((flow.metadata or {}).get("yp_brave_go_client_ip") or get_client_ip(flow))
                        is_incognito = bool((flow.metadata or {}).get("yp_brave_go_incognito"))
                        try:
                            _write_serp_soft_hosts(
                                [_serp_norm_host(loc_host)],
                                ttl_sec=float(_SERP_INDEX_TTL_SEC),
                            )
                        except Exception:
                            pass
                        event_key = f"click:{client_ip}:{loc}"
                        if not is_duplicate_event("search-engine-click", event_key, ttl=8):
                            mark_duplicate_event("search-engine-click", event_key)
                            try:
                                import urllib.parse
                                p = urllib.parse.urlparse(loc)
                                domain = (p.netloc or "").replace("www.", "")
                                slug = (
                                    p.path.strip("/").split("/")[-1].replace("-", " ").replace("_", " ")
                                    if p.path.strip("/") else ""
                                )
                                clicked_title = (
                                    f"{domain} - {slug[:45].title()}"
                                    if slug and len(slug) >= 3 else (domain or loc[:50])
                                )
                            except Exception:
                                clicked_title = loc[:50]
                            wire_fields = _agent_wire_fields() if "_agent_wire_fields" in globals() else {}
                            payload = {
                                "engine": "Brave Search",
                                "browser": browser,
                                "is_incognito": is_incognito,
                                "query": go_q[:500],
                                "clicked_url": loc[:2000],
                                "clicked_title": clicked_title,
                                "url": loc[:2000],
                                "host": (flow.request.pretty_host or ""),
                                "client_ip": client_ip,
                                **wire_fields,
                            }

                            def _post_brave_go(p=payload):
                                _post_search_log_with_retry(
                                    p,
                                    eng="Brave Search",
                                    br=str(p.get("browser") or "Brave"),
                                    q=str(p.get("query") or ""),
                                    cu=str(p.get("clicked_url") or ""),
                                    incog=bool(p.get("is_incognito")),
                                )

                            threading.Thread(target=_post_brave_go, daemon=True).start()
                        try:
                            flow.metadata.pop("yp_brave_go_query", None)
                        except Exception:
                            pass
        except Exception as go_ex:
            print(f"[Gateway Proxy WARNING] Brave /go Location parse: {go_ex}")
        # Claude Code replies are live SSE — never buffer or inspect them.
        _rh = (flow.request.pretty_host or "").lower()
        if _rh == "api.anthropic.com" or _rh.endswith(".api.anthropic.com"):
            resp.stream = True
            return
        # Browser Settings → Download block: enforced here by the EXE (with or without extension).
        try:
            is_dl, dl_name = response_is_file_download(flow)
            if is_dl:
                dl_site = download_block_host(flow)
                if dl_site:
                    make_download_blocked_response(flow, dl_site, dl_name)
                    return
        except Exception as dl_ex:
            print(f"[Gateway Proxy WARNING] download gate: {dl_ex}")
        host = (flow.request.pretty_host or "").lower()
        path = (flow.request.path or "").lower()
        # Target page HTML: buffer so response() can inject Guard-only page helpers
        # (clear-composer on non-ChatGPT/Claude; clipboard/drag/screenshot on all Targets).
        try:
            bind_client_conn(flow)  # which browser asks: each one may or may not have the extension
            want_clear = _wants_guard_clear_script(flow, host)
            want_bc = _wants_guard_browser_controls(flow, host)
            want_acc = _is_target_document_html(flow, host) and signout_site(host)
            want_pick = _is_target_document_html(flow, host) and (
                _judges_picked_files(host)
                or (_checks_files_at_upload(host) and not extension_connected_in_this_browser() and not _is_desktop_app_traffic(host))
            )
            if want_clear or want_bc or want_acc or want_pick:
                resp.stream = False
                if want_pick:
                    flow.metadata["yp_inject_pick"] = True
                if want_acc:
                    flow.metadata["yp_inject_account"] = True
                if want_clear:
                    flow.metadata["yp_inject_clear"] = True
                if want_bc:
                    flow.metadata["yp_inject_browser_controls"] = True
                return
        except Exception:
            pass
        if flow.metadata.get("yp_row_wait"):
            resp.stream = False  # one short line: the token that names this file later
            return
        try:
            if account_reply_wanted(flow):
                resp.stream = _tee_response_body(flow, limit=8 * 1024 * 1024)
                return
        except Exception as acc_ex:
            print(f"[Gateway Proxy WARNING] account reply: {acc_ex}", flush=True)
        if "gemini.google.com" in host or "bard.google.com" in host or "streamgenerate" in path:
            resp.stream = True
            return
        if self._serp_body_wanted(flow):
            _serp_tee = _tee_response_body(flow)

            def _serp_tee_with_index(chunk, _tee=_serp_tee, _self=self, _flow=flow):
                out = _tee(chunk)
                if not chunk:  # end of body: copy is complete, index the result links now
                    try:
                        _self._capture_serp_results(_flow)
                    except Exception as serp_ex:
                        print(f"[Gateway Proxy WARNING] SERP index skipped: {serp_ex}")
                return out

            resp.stream = _serp_tee_with_index
            return
        resp.stream = _tee_response_body(flow) if _response_body_worth_learning(flow) else True

    def _serp_body_wanted(self, flow: http.HTTPFlow) -> bool:
        """Search-results HTML that the proxy must keep a copy of (to index its result links)."""
        try:
            resp = flow.response
            if (flow.request.method or "").upper() != "GET" or (resp.status_code or 0) != 200:
                return False
            if not self._is_search_engine_host(_serp_norm_host(flow.request.pretty_host or "")):
                return False
            if (flow.request.path or "").lower().split("?", 1)[0].startswith(_SERP_SKIP_PATHS):
                return False
            return "html" in (resp.headers.get("content-type", "") or "").lower()
        except Exception:
            return False

    def _capture_serp_results(self, flow: http.HTTPFlow) -> None:
        """Index external result links from SERP HTML (and Brave JSON/SPA payloads)."""
        if flow.metadata.get("yp_serp_indexed"):
            return
        resp = flow.response
        if resp is None or (resp.status_code or 0) != 200:
            return
        if (flow.request.method or "").upper() != "GET":
            return
        host = _serp_norm_host(flow.request.pretty_host or "")
        if not self._is_search_engine_host(host):
            return
        path_l = (flow.request.path or "").lower().split("?", 1)[0]
        if path_l.startswith(_SERP_SKIP_PATHS):
            return
        ct = (resp.headers.get("content-type", "") or "").lower()
        is_brave = "brave.com" in host or host.endswith("brave.com")
        # Brave Search is SPA-heavy: also index JSON/API bodies that carry result URLs.
        if "html" not in ct and not (is_brave and ("json" in ct or "javascript" in ct or "text/plain" in ct)):
            return
        query = (_extract_search_query_from_url(flow.request.url) or "").strip()
        form_v = ""
        try:
            import urllib.parse as _up

            qs = _up.parse_qs(_up.urlparse(flow.request.url or "").query)
            form_v = (qs.get("form") or [""])[0]
            if not query:
                query = ((qs.get("q") or qs.get("query") or [""])[0] or "").strip()
        except Exception:
            form_v = ""
        if not query:
            # Brave XHR often omits q=; inherit the latest same-client Brave session.
            sess0 = _recent_search_sessions.get(get_client_ip(flow))
            if sess0 and str(sess0.get("engine") or "") in ("Brave Search", "Brave"):
                if (_search_time.time() - float(sess0.get("ts") or 0)) < 120:
                    query = str(sess0.get("query") or "").strip()
        if (
            not query
            or self._is_junk_search_query(query)
            or self._is_bing_ntp_synthetic_query(query, form=form_v, host=host)
        ):
            return
        teed = flow.metadata.get(_RESPONSE_LEARN_META)
        if teed is not None:
            enc = (resp.headers.get("content-encoding", "") or "").strip()
            raw = _serp_decode_body(teed, enc)
            if raw is None:
                print(f"[Gateway Proxy WARNING] SERP index skipped: cannot decode Content-Encoding={enc!r}")
                return
        elif resp.stream:
            return
        else:
            raw = resp.content or b""
        if not raw:
            return
        client_ip = get_client_ip(flow)
        browser = self._detect_search_browser(flow)
        sess = _recent_search_sessions.get(client_ip)
        is_incognito = bool(sess and sess.get("is_incognito") and sess.get("query") == query)
        engine = _engine_label_for_search_host(host)
        flow.metadata["yp_serp_indexed"] = True
        n = _serp_index_store(client_ip, engine, browser, query, is_incognito, raw, flow.request.url or "")
        print(f"[Gateway Proxy] SERP INDEXED | {engine} ({browser}) | Query={query!r} result-links={n}")

    def response(self, flow: http.HTTPFlow) -> None:
        """Learn real filenames from upload/create responses on ANY Target / CDN.

        Many sites (ChatGPT, Gemini, Copilot, custom AIs) omit the name on the
        byte PUT and only return {id, filename} after. Request-side cache then
        stays 'attachment' unless we bind here.
        """
        try:
            _bind_resumable_name(flow)
            _note_upload_token(flow)
        except Exception as exc:
            print(f"[Gateway Proxy WARNING] upload name not bound: {exc}", flush=True)
        try:
            self._capture_serp_results(flow)
        except Exception as serp_ex:
            print(f"[Gateway Proxy WARNING] SERP index skipped: {serp_ex}")
        try:
            self._learn_account(flow)
        except Exception as acc_ex:
            print(f"[Gateway Proxy WARNING] account not read: {acc_ex}", flush=True)
        if flow.metadata.pop("yp_inject_account", False):
            try:
                bind_client_conn(flow)
                personal, why = signout_account(flow)
                if personal:  # this very page named the user
                    make_signout_response(flow, personal, why)
                    return
                _inject_page_script(flow, _ACCOUNT_JS, "__ypRakshaAccount")
                if not any(k in flow.metadata for k in ("yp_inject_clear", "yp_inject_browser_controls", "yp_inject_pick")):
                    return
            except Exception as so_ex:
                print(f"[Gateway Proxy WARNING] sign-out helper: {so_ex}", flush=True)
        if flow.metadata.pop("yp_inject_pick", False):
            try:
                if _inject_page_script(flow, PICKED_FILES_JS, "__ypRakshaPicked"):
                    if len(_PAGES_WITH_HELPER) > 2000:
                        _PAGES_WITH_HELPER.clear()
                    _PAGES_WITH_HELPER[(flow.request.pretty_host or "").lower()] = True
                if not any(k in flow.metadata for k in ("yp_inject_clear", "yp_inject_browser_controls")):
                    return
            except Exception as pick_ex:
                print(f"[Gateway Proxy WARNING] file helper: {pick_ex}", flush=True)
        want_clear = flow.metadata.pop("yp_inject_clear", False)
        want_bc = flow.metadata.pop("yp_inject_browser_controls", False)
        if want_clear or want_bc:
            bind_client_conn(flow)
            host_inj = flow.request.pretty_host or ""
            if want_clear:
                try:
                    if inject_guard_clear_script(flow):
                        print(f"[Gateway Proxy] page helper added | {host_inj}")
                except Exception as inj_ex:
                    print(f"[Gateway Proxy WARNING] page helper inject: {inj_ex}")
            if want_bc:
                try:
                    if inject_guard_browser_controls(flow, host_inj):
                        print(f"[Gateway Proxy] browser controls injected | {host_inj}")
                except Exception as bc_ex:
                    print(f"[Gateway Proxy WARNING] browser controls inject: {bc_ex}")
            return
        try:
            host = flow.request.pretty_host
            method = (flow.request.method or "").upper()
            if method not in ("POST", "PUT", "PATCH", "GET"):
                return
            resp = flow.response
            if resp is None or (resp.status_code or 0) >= 400:
                return
            ct = (resp.headers.get("content-type", "") or "").lower()
            teed = flow.metadata.pop(_RESPONSE_LEARN_META, None)
            if teed is not None:
                enc = (resp.headers.get("content-encoding", "") or "").strip()
                raw = mitm_encoding.decode(teed, enc) if enc else teed
            elif resp.stream:
                return
            else:
                raw = resp.content or b""
            if not raw or len(raw) > _RESPONSE_LEARN_MAX:
                return
            _low = raw.lower()
            if not any(h in _low for h in _RESPONSE_LEARN_HINTS):
                return
            if not (
                "json" in ct
                or "text/" in ct
                or raw.lstrip()[:1] in (b"{", b"[")
            ):
                return
            try:
                text = raw.decode("utf-8", errors="ignore")
            except Exception:
                return
            if not text or len(text) < 8:
                return
            bind = ""
            ok, domain, _plat = detect_target(host)
            if ok and domain:
                bind = domain
            if not bind:
                bind = _resolve_upload_bind_domain(flow, host)
            if not bind:
                return
            # Only a NEW upload / create-file response may queue pending names. GET page
            # loads, chat history, conversation search and file-library listings return OLD
            # attachments — queueing those labeled the next upload with an old file's name.
            path_r = (flow.request.path or "").lower().split("?", 1)[0]
            is_new_upload_resp = (
                method in ("POST", "PUT", "PATCH")
                and _path_looks_like_upload(path_r)
                and not any(m in path_r for m in (
                    "search", "/conversations", "/history", "/library", "/recent", "/list",
                ))
            )
            ingest_upload_filenames_from_body(text, bind, queue_pending=is_new_upload_resp)
            if not is_new_upload_resp:
                return
            # Pair request-side name (headers / multipart) with response file_id.
            try:
                req_bytes = flow.request.content or b""
                req_text = ""
                try:
                    req_text = req_bytes.decode("utf-8", errors="ignore")
                except Exception:
                    req_text = ""
                req_name = _filename_from_multipart_or_headers(
                    req_bytes, flow.request.headers, req_text,
                )
                if not req_name or not _is_real_user_upload_name(req_name):
                    req_names = [
                        n for n in extract_all_attachment_filenames_from_send(req_text)
                        if _is_real_user_upload_name(n)
                    ]
                    req_name = req_names[0] if req_names else ""
                resp_ids = _extract_file_ids_from_chat(text)
                if req_name and resp_ids:
                    remember_upload_filename(resp_ids[0], req_name)
                    remember_pending_upload_name_for_domain(bind, req_name)
                    rename_recent_nameless_caches(bind, req_name, resp_ids[0])
                if resp_ids:
                    bind_upload_id_to_cache(bind, resp_ids[0], req_bytes)
            except Exception:
                pass
        except Exception:
            return

    @staticmethod
    def _learn_account(flow: http.HTTPFlow) -> None:
        resp = flow.response
        if resp is None:
            return
        carry_account_to_new_cookies(flow)
        if not account_reply_wanted(flow):
            return
        raw = flow.metadata.get(_RESPONSE_LEARN_META)
        if raw is not None:
            enc = (resp.headers.get("content-encoding", "") or "").strip()
            raw = mitm_encoding.decode(raw, enc) if enc else raw
        elif not resp.stream:
            raw = resp.content
        learn_account_from_reply(flow, raw or b"")

    # ── WebSocket Message Interception ─────────

    def websocket_message(self, flow: http.HTTPFlow) -> None:
        """Run the WS guard; a hook error never escapes, and a finished Send that no path
        evaluated is predicted by the rescue net (no silent Prompt-Log misses)."""
        _send_eval_state.evaluated = False
        _send_eval_state.flow = flow
        try:
            self._websocket_message_impl(flow)
        except Exception as _ws_exc:
            print(
                f"[Gateway Proxy WARNING] websocket hook error (fail-open, rescue still runs) | "
                f"{type(_ws_exc).__name__}: {_ws_exc}",
                flush=True,
            )
        try:
            self._rescue_predict_ws(flow)
        except Exception as _wr_exc:
            print(f"[Gateway Proxy WARNING] ws predict rescue skipped | {_wr_exc}", flush=True)
        _log_unevaluated_ws_send(flow)

    def _websocket_message_impl(self, flow: http.HTTPFlow) -> None:
        if not flow.websocket or not flow.websocket.messages:
            return

        msg = flow.websocket.messages[-1]
        # Debug-only (GATEWAY_DEBUG_WS=1). Previously logged every chatgpt WS frame.
        if __import__("os").environ.get("GATEWAY_DEBUG_WS") == "1":
            try:
                _dbg_ws = websocket_frame_text(msg) or ""
                _dbg_raw_ws = msg.content if isinstance(msg.content, (bytes, bytearray)) else str(msg.content).encode("utf-8", "ignore")
                _dbg_hit_ws = any(p in _dbg_raw_ws for p in (b"613002", b"867676")) or ("613002" in _dbg_ws or "867676" in _dbg_ws)
                if _dbg_hit_ws or "chatgpt" in (flow.request.pretty_host or "").lower():
                    print(
                        f"[DBG WS] from_client={msg.from_client} type={getattr(msg, 'type', '?')} "
                        f"host={flow.request.pretty_host} path={(flow.request.path or '')[:90]} "
                        f"len={len(_dbg_raw_ws)} pin_in_frame={_dbg_hit_ws}",
                        flush=True,
                    )
            except Exception:
                pass
        if not msg.from_client:
            return
        try:
            bind_client_conn(flow)
            _bind_gemini_surface(flow)
        except Exception:
            pass

        host = flow.request.pretty_host
        if is_noise_host(host):
            return
        blocked, b_domain, b_platform = detect_site_block(host)
        if blocked:
            msg.kill()
            print(f"[Gateway Proxy] SITE BLOCKED (websocket) -> {b_domain} ({b_platform})")
            return
        if is_typeahead_channel(host, flow.request.path or ""):
            return  # keystroke autosuggest — the real Send is evaluated on its own request
        is_target, domain, platform = detect_target(host)
        if not is_target:
            # WS chat hub on another domain, opened from an admin Target page.
            domain, platform = _origin_target(flow)
            if not domain or not _structural_user_text(
                websocket_frame_text(msg) or "", "application/json", min_score=STRUCT_STRONG_SCORE,
            ):
                return
            is_target = True

        host_role = get_target_host_role(domain) if domain else ""
        if host_role == "file":
            return

        content = websocket_frame_text(msg)
        if not content or len(content.strip()) < 1:
            return
        if responses_api_user_prompt(content, flow.request.url)[0] in ("continuation", "side"):
            return
        if _is_transport_ping(content):
            return

        ws_path = flow.request.path or ""
        if "gateway-reply" in ws_path.lower() or _is_gateway_inject_frame(content):
            return
        # History/settings batchexecute over WS — pass through before extract/inject.
        if "batchexecute" in ws_path.lower() and not is_batchexecute_chat_submit(ws_path, content):
            return

        if is_event_sync_noise_content(content):
            return

        client_ip = get_client_ip(flow)
        ws_bytes = content.encode("utf-8", errors="ignore")
        ws_has_prompt = False
        ws_prompt = extract_prompt_universal(
            ws_bytes, "application/json", host=host, url=flow.request.url,
        )
        ws_has_prompt = _should_intercept_extracted_prompt(
            ws_prompt, ws_path, content, domain, host=host, raw_bytes=ws_bytes,
        )
        if not ws_has_prompt and content.lstrip()[:1] in ("{", "["):
            ws_transcript = (_extract_transcript_fields_from_json(content) or "").strip()
            if ws_transcript:
                ws_prompt, ws_has_prompt = ws_transcript, True
        apply_files = _file_policy_applies_on_send(
            ws_path, content, ws_bytes, domain=domain, host=host,
        )
        if host_role == "file" and not apply_files and not ws_has_prompt:
            return
        if host_role == "file" and ws_has_prompt and not apply_files:
            # Pure chat frames on a file-role host — ignore
            return
        repeat_file_block = file_send_block_matches(domain, content)
        if repeat_file_block and _copilot_frame_is_user_send(content):
            if _ws_file_block_as_reply(msg, content, domain, repeat_file_block):
                return
            _drop_websocket_outbound(msg)
            inject_websocket_reply(flow, host, repeat_file_block, desktop_finish=True)
            return

        if apply_files:
            should_block_file, file_block_msg, _redact_notice, _n, _caption_consumed = enforce_file_send_policy(
                platform=platform,
                domain=domain,
                host=host,
                client_ip=client_ip,
                url=flow.request.url,
                method="WS",
                raw_text=content,
                raw_bytes=ws_bytes,
                user_prompt_hint=ws_prompt,
                content_type="application/json",
                path=ws_path,
            )
            if should_block_file:
                if _ws_file_block_as_reply(msg, content, domain, file_block_msg or ""):
                    return
                _drop_websocket_outbound(msg)
                inject_websocket_reply(
                    flow, host, (file_block_msg or "").strip(), desktop_finish=True,
                )
                return
            # File row logged — only allow a short user caption, never embedded doc text.
            if ws_has_prompt:
                pn = (ws_prompt or "").strip()
                if pn and len(pn) <= 320 and not _looks_like_document_body_dump(pn):
                    if not is_duplicate_event(domain, pn, ttl=DEDUPE_TTL, mark=False):
                        mark_duplicate_event(domain, ws_prompt)
                        allowed, rule_triggered, action, redacted_prompt, reply_text = evaluate_prompt_coalesced(
                            platform=platform,
                            domain=domain,
                            prompt=ws_prompt,
                            client_ip=client_ip,
                            url=flow.request.url,
                            method="WS",
                        )
                        if not allowed:
                            _drop_websocket_outbound(msg)
                            inject_websocket_reply(flow, host, (reply_text or "").strip())
                        elif action == "Warned":
                            _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=ws_prompt)
                        elif action == "Redacted" and redacted_prompt and redacted_prompt != ws_prompt:
                            self._maybe_rewrite_redacted_ws(
                                flow, msg, host, domain, action, rule_triggered,
                                content, ws_prompt, redacted_prompt, reply_text,
                            )
                    else:
                        decision = get_remembered_guard_decision(domain, pn) or evaluate_prompt_coalesced(
                            platform=platform,
                            domain=domain,
                            prompt=ws_prompt,
                            client_ip=client_ip,
                            url=flow.request.url,
                            method="WS",
                        )
                        allowed, rule_triggered, action, redacted_prompt, reply_text = decision
                        if not allowed:
                            _drop_websocket_outbound(msg)
                            inject_websocket_reply(flow, host, (reply_text or "").strip())
                        elif action == "Warned":
                            _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=ws_prompt)
                        elif action == "Redacted" and redacted_prompt and redacted_prompt != ws_prompt:
                            self._maybe_rewrite_redacted_ws(
                                flow, msg, host, domain, action, rule_triggered,
                                content, ws_prompt, redacted_prompt, reply_text,
                            )
            return

        # ── Universal WebSocket: domain-agnostic extract (same rule as HTTP) ──
        if ws_has_prompt:
            confident_ws = (
                _is_confident_chat_send(ws_path, content, ws_bytes)
                or is_event_send_chat_submit(ws_path, content)
            )
            # Finished Copilot/chat Send: do not debounce short prompts like "Emil id".
            if not confident_ws and (
                len(ws_prompt.strip()) <= 15 or is_composer_typing_draft(domain, ws_prompt)
            ):
                stable = wait_if_composer_unstable(domain, ws_prompt)
                if stable is None:
                    return
                ws_prompt = stable

            ws_p_clean = re.sub(r'[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]', '', ws_prompt or '').replace('\u00A0', ' ').strip()
            # Sites that open TWO parallel graphql/ws sockets for one Send — longer TTL
            # so the 2nd socket reuses the decision (no 2nd Prompt Log / no 2nd bubble).
            _is_pplx = _ws_is_parallel_socket(domain, ws_prompt, flow)
            _ws_dedupe_ttl = 2.5 if _is_pplx else DEDUPE_TTL
            if is_duplicate_event(domain, ws_prompt, ttl=_ws_dedupe_ttl, mark=False):
                decision = get_remembered_guard_decision(domain, ws_prompt) or evaluate_prompt_coalesced(
                    platform=platform,
                    domain=domain,
                    prompt=ws_prompt,
                    client_ip=client_ip,
                    url=flow.request.url,
                    method="WS",
                )
                allowed, rule_triggered, action, redacted_prompt, reply_text = decision
                if not _is_pplx:
                    try:
                        log_repeat_prompt_if_new_send(
                            platform, domain, ws_prompt, client_ip, flow.request.url, "WS",
                            decision=decision,
                        )
                    except Exception:
                        pass
                if not allowed:
                    # 2nd socket: drop ask, skip another inject if block UI already painted.
                    _drop_websocket_outbound(msg)
                    if not _is_pplx:
                        inject_websocket_reply(flow, host, (reply_text or "").strip())
                elif action == "Warned":
                    if _is_pplx:
                        _drop_websocket_outbound(msg)
                    else:
                        _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=ws_prompt)
                elif action == "Redacted" and redacted_prompt and redacted_prompt != ws_prompt:
                    if _is_pplx:
                        # Drop duplicate ask entirely — first socket already forwarded redacted text.
                        _drop_websocket_outbound(msg)
                    else:
                        self._maybe_rewrite_redacted_ws(
                            flow, msg, host, domain, action, rule_triggered,
                            content, ws_prompt, redacted_prompt, reply_text,
                            confident_send=confident_ws,
                        )
                elif _is_pplx:
                    # Allowed duplicate on 2nd socket — drop to avoid twin threads/bubbles.
                    _drop_websocket_outbound(msg)
                return

            try:
                begin_prompt_send()
            except Exception:
                pass
            _log_full_prompt("PROMPT", flow.request.url or domain, ws_prompt, f"via={platform}")
            mark_duplicate_event(domain, ws_prompt)
            allowed, rule_triggered, action, redacted_prompt, reply_text = evaluate_prompt_coalesced(
                platform=platform,
                domain=domain,
                prompt=ws_prompt,
                client_ip=client_ip,
                url=flow.request.url,
                method="WS",
            )
            if not allowed:
                _drop_websocket_outbound(msg)
                _ws_block = (reply_text or "").strip() or (
                    f"Blocked by YP-Raksha Security Policy"
                    + (f" ({rule_triggered})" if rule_triggered else "")
                    + "."
                )
                inject_websocket_reply(flow, host, _ws_block)
            elif action == "Warned":
                _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=ws_prompt)
            elif action == "Redacted" and redacted_prompt and redacted_prompt != ws_prompt:
                self._maybe_rewrite_redacted_ws(
                    flow, msg, host, domain, action, rule_triggered,
                    content, ws_prompt, redacted_prompt, reply_text,
                    confident_send=confident_ws,
                )
            return

        if is_event_sync_noise_content(content):
            return
        if not is_chat_path(ws_path, host, content):
            return

        ws_bytes_shaped = content.encode("utf-8", errors="ignore")
        messages_parts_shaped = _looks_like_messages_parts_body(content, ws_bytes_shaped)
        if not messages_parts_shaped and is_noise(ws_path, content):
            return

        # File attachment Send must hit Block Upload / file rules (finished Send only)
        if _file_policy_applies_on_send(
            ws_path, content, content.encode("utf-8", errors="ignore"), domain=domain, host=host,
        ):
            should_block_file, file_block_msg, _redact_notice, n_processed, caption_consumed = enforce_file_send_policy(
                platform=platform,
                domain=domain,
                host=host,
                client_ip=get_client_ip(flow),
                url=flow.request.url,
                method="WS",
                raw_text=content,
                raw_bytes=content.encode("utf-8", errors="ignore"),
                user_prompt_hint=ws_prompt if ws_has_prompt else "",
                content_type="application/json",
                path=flow.request.path or "",
            )
            if should_block_file:
                if _ws_file_block_as_reply(msg, content, domain, file_block_msg or ""):
                    return
                _drop_websocket_outbound(msg)
                inject_websocket_reply(flow, host, file_block_msg, desktop_finish=True)
                return
            if n_processed > 0:
                return
            # Cache miss: fall through so typed text still gets rules.

        # Copilot/Edge image or file frames must not fall through as garbled text prompts.
        if (
            (event_send_carries_binary_attach(content) or chat_carries_attachment(content) or messages_parts_carries_file(content))
            and not (
                ws_has_prompt
                and ws_prompt
                and looks_like_user_prompt(ws_prompt)
                and not _looks_like_document_body_dump(ws_prompt)
                and not _looks_like_filename_only(ws_prompt)
            )
        ):
            return

        if is_event_sync_noise_content(content):
            return

        prompt = extract_prompt_universal(content.encode("utf-8"), "application/json", host=host, url=flow.request.url)
        if not prompt or prompt.strip() in ("{}", "[]", "ping", "pong"):
            return
        if not looks_like_user_prompt(prompt):
            return

        ws_p_clean = re.sub(r'[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]', '', prompt or '').replace('\u00A0', ' ').strip()
        ws_bytes = content.encode("utf-8", errors="ignore")
        if not _should_intercept_extracted_prompt(
            prompt, flow.request.path, content, domain, host=host, raw_bytes=ws_bytes
        ):
            return

        if is_unsubmitted_chat_body(flow.request.path, content):
            return
        # Confident chat shapes: predict immediately (same as HTTP path).
        confident_ws = _is_confident_chat_send(flow.request.path, content, ws_bytes)
        if not confident_ws:
            if is_composer_typing_draft(domain, prompt):
                return
            stable = wait_if_composer_unstable(domain, prompt)
            if stable is None:
                return
            prompt = stable

        _is_pplx2 = _ws_is_parallel_socket(domain, prompt, flow)
        _ws_dedupe_ttl2 = 2.5 if _is_pplx2 else DEDUPE_TTL
        if is_duplicate_event(domain, prompt, ttl=_ws_dedupe_ttl2, mark=False):
            decision = get_remembered_guard_decision(domain, prompt)
            if decision is None:
                decision = evaluate_prompt_coalesced(
                    platform=platform,
                    domain=domain,
                    prompt=prompt,
                    client_ip=get_client_ip(flow),
                    url=flow.request.url,
                    method="WS",
                )
            allowed, rule_triggered, action, redacted_prompt, reply_text = decision
            if not _is_pplx2:
                try:
                    log_repeat_prompt_if_new_send(
                        platform, domain, prompt, get_client_ip(flow), flow.request.url, "WS",
                        decision=decision,
                    )
                except Exception:
                    pass
            if not allowed:
                _drop_websocket_outbound(msg)
                if not _is_pplx2:
                    _bm = (reply_text or "").strip() or (
                        f"Blocked by YP-Raksha Security Policy"
                        + (f" ({rule_triggered})" if rule_triggered else "")
                        + "."
                    )
                    inject_websocket_reply(flow, host, _bm)
            elif action == "Warned":
                if _is_pplx2:
                    _drop_websocket_outbound(msg)
                else:
                    _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=prompt)
            elif action == "Redacted" and redacted_prompt and redacted_prompt != prompt:
                if _is_pplx2:
                    _drop_websocket_outbound(msg)
                else:
                    self._maybe_rewrite_redacted_ws(
                        flow, msg, host, domain, action, rule_triggered,
                        content, prompt, redacted_prompt, reply_text,
                        confident_send=confident_ws,
                    )
            elif _is_pplx2:
                _drop_websocket_outbound(msg)
            return

        client_ip = get_client_ip(flow)
        try:
            begin_prompt_send()
        except Exception:
            pass
        print(f"[Gateway Proxy] WebSocket prompt | {client_ip} -> {platform} ({domain}) | {prompt[:80]!r}")
        allowed, rule_triggered, action, redacted_prompt, reply_text = evaluate_prompt_coalesced(
            platform=platform,
            domain=domain,
            prompt=prompt,
            client_ip=client_ip,
            url=flow.request.url,
            method="WS",
        )
        mark_duplicate_event(domain, prompt)
        clear_composer_state(domain)

        if not allowed:
            if (action or "").lower() in ("bot answered", "replied"):
                print(f"[Gateway Proxy] Reply Bot answered via WebSocket for {domain}")
            else:
                print(f"[Gateway Proxy] BLOCKED WebSocket to {domain} -> Rule: {rule_triggered or action}")
            block_msg = (reply_text or "").strip() or (
                f"Blocked by YP-Raksha Security Policy"
                + (f" ({rule_triggered})" if rule_triggered else "")
                + "."
            )
            # Drop outbound turn (site AI never sees it), inject reply for ANY target site.
            _drop_websocket_outbound(msg)
            inject_websocket_reply(flow, host, block_msg)
        elif action == "Warned":
            print(f"[Gateway Proxy] WARNED WebSocket prompt to {domain} -> Rule: {rule_triggered}")
            _notify_warn_redact(host, action, rule_triggered, reply_text, prompt=prompt)
        elif action == "Redacted" and redacted_prompt and redacted_prompt != prompt:
            print(f"[Gateway Proxy] {action.upper()} WebSocket prompt to {domain} -> Rule: {rule_triggered}")
            self._maybe_rewrite_redacted_ws(
                flow, msg, host, domain, action, rule_triggered,
                content, prompt, redacted_prompt, reply_text,
                confident_send=confident_ws,
            )


# Prompt checks can wait on the backend / AI Guard Bot for seconds. Run them off
# mitmproxy's single event loop so only that one request waits, not every tab.
_HOOK_POOL = ThreadPoolExecutor(max_workers=64, thread_name_prefix="gateway-hook")


def _off_event_loop(fn):
    async def _hook(*args):
        global _EVENT_LOOP
        loop = asyncio.get_running_loop()
        _EVENT_LOOP = loop
        await loop.run_in_executor(_HOOK_POOL, fn, *args)

    return _hook


# Desktop apps reach Guard through system HTTPS_PROXY (armed when a Target App is ON).
# Only AI / Target hosts are MitM'd for them; every other host is a plain TLS tunnel so
# Slack, Teams, banking, pinned-cert apps keep working untouched.
_AI_DESKTOP_HOSTS = (
    "chatgpt.com", "openai.com", "oaiusercontent.com",
    "claude.ai", "anthropic.com",
    "gemini.google.com", "bard.google.com", "geminiweb-pa.clients6.google.com",
    "generativelanguage.googleapis.com", "alkalimakersuite-pa.clients6.google.com",
    "copilot.microsoft.com", "copilot.cloud.microsoft", "copilot.com",
    "sydney.bing.com", "edgeservices.bing.com", "substrate.office.com",
    "m365copilotapp.svc.cloud.microsoft",
)


def _host_needs_guard(host: str) -> bool:
    h = (host or "").lower().strip(".")
    if not h:
        return True
    if any(h == d or h.endswith("." + d) for d in _AI_DESKTOP_HOSTS):
        return True
    try:
        if detect_target(h)[0]:
            return True
    except Exception:
        pass
    try:
        if is_apps_monitor_enabled(h) or is_ask_monitor_enabled(h):
            return True
    except Exception:
        pass
    return False


# Feature-flag / analytics endpoints of the AI desktop apps. They never carry prompts and some apps
# (Statsig SDKs, pinned clients) refuse the Guard CA there, which only produces TLS handshake errors in
# the log. Desktop (non-browser) clients get a plain TLS tunnel for them; browsers are unchanged.
_AI_DESKTOP_TELEMETRY_HOSTS = (
    "ab.chatgpt.com", "statsig.anthropic.com", "events.statsigapi.net", "api.statsig.com",
    "featuregates.org", "featureassets.org", "prodregistryv2.org", "beyondwickedmapping.org",
    "cdn.growthbook.io", "browser-intake-datadoghq.com", "http-intake.logs.datadoghq.com",
)


def _is_desktop_telemetry_host(host: str) -> bool:
    h = (host or "").lower().strip(".")
    return bool(h) and any(h == d or h.endswith("." + d) for d in _AI_DESKTOP_TELEMETRY_HOSTS)


def _tls_clienthello(data) -> None:
    """Passthrough (no MitM) for non-AI hosts and AI telemetry hosts coming from non-browser apps."""
    try:
        sni = (getattr(data.client_hello, "sni", "") or "").lower()
        if not sni or (_host_needs_guard(sni) and not _is_desktop_telemetry_host(sni)):
            return
        peer = data.context.client.peername
        if str(peer[0]) not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return  # remote clients: unchanged behaviour
        proc = _process_name_for_local_port(int(peer[1]))
        if not proc or _proc_is_browser(proc):
            return  # browsers keep the existing PAC + MitM path (search logs etc.)
        data.ignore_connection = True
    except Exception:
        return


# Desktop apps that refuse the Guard CA (own trust store / pinning / started before the CA
# existed) fail every TLS handshake to a MitM'd host — the app breaks and the log floods with
# "client does not trust the proxy's certificate". After a few such failures from the same
# NON-browser process for the same host, tunnel that (process, host) untouched for a while.
# Generic: no host or app list. Browsers are never exempted (a browser rejecting the CA is a
# broken install, not a reason to skip DLP).
_UNTRUSTED_FAILS: dict = {}          # (proc, sni, pid) -> [timestamps]
_UNTRUSTED_PASS: dict = {}           # (proc, sni, pid) -> until_ts
_UNTRUSTED_LOCK = threading.Lock()
_UNTRUSTED_THRESHOLD = 3
_UNTRUSTED_WINDOW_SEC = 300
_UNTRUSTED_PASS_SEC = 3600


_UNTRUSTED_PORT_KEY: dict = {}       # client port -> (proc, sni, pid), noted while the socket is open


def _untrusted_key(data, *, from_hello: bool = False) -> tuple[str, str, int] | None:
    try:
        conn = getattr(data, "conn", None) or getattr(getattr(data, "context", None), "client", None)
        sni = (getattr(conn, "sni", "") or getattr(getattr(data, "client_hello", None), "sni", "") or "").lower()
        peer = conn.peername
        if not sni or str(peer[0]) not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return None
        port = int(peer[1])
        if not from_hello:
            # Handshake already failed → socket is gone; use what clienthello saw.
            with _UNTRUSTED_LOCK:
                k = _UNTRUSTED_PORT_KEY.pop(port, None)
            if k:
                return k
        proc = _process_name_for_local_port(port) or ""
        if not proc or _proc_is_browser(proc):
            return None
        # The pid makes a restarted app a new client: it reads the trust store again, so it must
        # be checked again and not stay exempt for the rest of the hour.
        key = (proc.lower(), sni, process_id_for_local_port(port))
        if from_hello:
            with _UNTRUSTED_LOCK:
                if len(_UNTRUSTED_PORT_KEY) > 2000:
                    _UNTRUSTED_PORT_KEY.clear()
                _UNTRUSTED_PORT_KEY[port] = key
        return key
    except Exception:
        return None


def _tls_failed_client(data) -> None:
    """Count CA-rejection handshake failures per (non-browser process, host)."""
    try:
        err = str(getattr(getattr(data, "conn", None), "error", "") or "").lower()
        if err and not any(m in err for m in ("does not trust", "bad certificate", "unknown ca", "certificate unknown")):
            return
        key = _untrusted_key(data)
        if not key:
            return
        now = time.time()
        with _UNTRUSTED_LOCK:
            ts = [t for t in _UNTRUSTED_FAILS.get(key, []) if now - t <= _UNTRUSTED_WINDOW_SEC]
            ts.append(now)
            _UNTRUSTED_FAILS[key] = ts
            if len(ts) >= _UNTRUSTED_THRESHOLD and _UNTRUSTED_PASS.get(key, 0) < now:
                _UNTRUSTED_PASS[key] = now + _UNTRUSTED_PASS_SEC
                _UNTRUSTED_FAILS.pop(key, None)
                print(
                    f"[Gateway Proxy] {key[0]} does not trust the Guard CA for {key[1]} — "
                    f"NOT CHECKED until the app is quit and reopened (or {_UNTRUSTED_PASS_SEC // 60} min)",
                    flush=True,
                )
    except Exception:
        return


def _untrusted_passthrough(data) -> bool:
    key = _untrusted_key(data, from_hello=True)
    if not key:
        return False
    with _UNTRUSTED_LOCK:
        until = _UNTRUSTED_PASS.get(key, 0)
        if until and until < time.time():
            _UNTRUSTED_PASS.pop(key, None)
            return False
        return bool(until)


def _tls_clienthello_guarded(data) -> None:
    try:
        if _untrusted_passthrough(data):
            data.ignore_connection = True
            return
    except Exception:
        pass
    _tls_clienthello(data)


def _make_addon() -> BrowserAIInterceptor:
    _install_request_body_gate()
    addon = BrowserAIInterceptor()
    addon.tls_clienthello = _off_event_loop(_tls_clienthello_guarded)
    addon.tls_failed_client = _off_event_loop(_tls_failed_client)
    addon.request = _off_event_loop(addon.request)
    # response() runs regex/JSON walks over up to 2 MB — keep it off the event loop too.
    addon.response = _off_event_loop(addon.response)
    addon.websocket_message = _off_event_loop(addon.websocket_message)
    return addon


addons = [_make_addon()]
