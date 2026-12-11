#!/usr/bin/env python3
"""Search Logs across browsers x search engines: query, engine, browser label, incognito, result click.

Search is captured by the Guard proxy (browser independent), so every browser that goes through the
proxy must produce a Search Log row for every supported engine - typed, Enter-submitted, and clicked.
"""
import json
import os
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

import responses_addon as ra  # noqa: E402
from responses_addon import BrowserAIInterceptor  # noqa: E402

_dir = tempfile.mkdtemp(prefix="guard-serp-")
ra._pending_serp_clicks_path = lambda: os.path.join(_dir, "pending_search_clicks.json")

passed = failed = 0


def test(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print(f"  [FAIL] {name} | {detail}")


class H:
    def __init__(self, d):
        self._d = {k.lower(): v for k, v in d.items()}
    def get(self, k, default=""): return self._d.get(k.lower(), default)
    def __iter__(self): return iter(self._d)
    def items(self): return self._d.items()
    def keys(self): return self._d.keys()
    def values(self): return self._d.values()
    def __getitem__(self, k): return self._d.get(k.lower(), "")
    def __contains__(self, k): return k.lower() in self._d


class Req:
    def __init__(self, host, path, headers, method="GET"):
        self.pretty_host = self.host = host
        self.path = path
        self.url = f"https://{host}{path}"
        self.headers = H(headers)
        self.method = method
        self.query = {k: v[0] for k, v in urllib.parse.parse_qs(path.split("?", 1)[1]).items()} if "?" in path else {}


class Flow:
    def __init__(self, host, path, headers):
        self.request = Req(host, path, headers)
        self.response = None
        self.client_conn = type("Conn", (), {"peername": ("127.0.0.1", 54321)})()


rows = []


class Capture:
    def __init__(self, req, **kw):
        if "/api/browser-ai/search-logs" in getattr(req, "full_url", ""):
            rows.append(json.loads(req.data.decode("utf-8")))
        self.status = 200
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self): return b"{}"


urllib.request.urlopen = Capture
ra.urllib.request.urlopen = Capture

BROWSERS = {
    "Chrome": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36", ""),
    "Edge": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0", ""),
    "Brave": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36", '"Brave";v="130", "Chromium";v="130", "Not_A Brand";v="24"'),
    "Firefox": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0", ""),
    "Safari": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15", ""),
    "Opera": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 OPR/115.0.0.0", ""),
    "Vivaldi": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Vivaldi/7.0", ""),
}
ENGINES = [
    ("Google", "www.google.com", "/search?q={q}"),
    ("Google", "www.google.co.in", "/search?q={q}"),
    ("Bing", "www.bing.com", "/search?q={q}&form=QBLH"),
    ("DuckDuckGo", "duckduckgo.com", "/?q={q}&t=h_"),
    ("Brave Search", "search.brave.com", "/search?q={q}&source=web"),
    ("Yahoo", "search.yahoo.com", "/search?p={q}"),
    ("Ecosia", "www.ecosia.org", "/search?q={q}"),
    ("Startpage", "www.startpage.com", "/do/search?query={q}"),
    ("Yandex", "yandex.com", "/search/?text={q}"),
    ("Baidu", "www.baidu.com", "/s?wd={q}"),
    ("Kagi", "kagi.com", "/search?q={q}"),
    ("Qwant", "www.qwant.com", "/?q={q}"),
]


def hdrs(ua, ch, extra=None):
    h = {"user-agent": ua, "sec-fetch-dest": "document", "sec-fetch-mode": "navigate", "sec-fetch-user": "?1"}
    if ch:
        h["sec-ch-ua"] = ch
    h.update(extra or {})
    return h


it = BrowserAIInterceptor()
n = 0
for bname, (ua, ch) in BROWSERS.items():
    for ename, host, tmpl in ENGINES:
        n += 1
        query = f"zephyr{n} budget plan"
        rows.clear()
        it._maybe_record_search_engine(Flow(host, tmpl.format(q=urllib.parse.quote_plus(query)), hdrs(ua, ch)), host)
        for _ in range(40):
            if rows:
                break
            time.sleep(0.05)
        r = rows[-1] if rows else {}
        tag = f"{bname}/{ename}({host})"
        test(f"{tag}: query", r.get("query") == query, f"got={r.get('query')!r}")
        test(f"{tag}: engine", r.get("engine") == ename, f"got={r.get('engine')!r}")
        test(f"{tag}: browser", r.get("browser") == bname, f"got={r.get('browser')!r}")
        test(f"{tag}: not incognito", r.get("is_incognito") is False, f"got={r.get('is_incognito')!r}")

print("\nincognito / private windows")
for bname, hd in [("Edge", {"ms-inprivate": "1"}), ("Chrome", {"sec-fetch-site": "none", "cookie": ""})]:
    ua, ch = BROWSERS[bname]
    rows.clear()
    q = f"private{bname} lookup"
    it._maybe_record_search_engine(Flow("www.bing.com", f"/search?q={urllib.parse.quote_plus(q)}", hdrs(ua, ch, hd)), "www.bing.com")
    time.sleep(0.4)
    if bname == "Edge":
        test("Edge InPrivate flagged", bool(rows) and rows[-1].get("is_incognito") is True, str(rows[-1:] ))

print("\nresult click attribution (referer = SERP)")
for bname, (ua, ch) in BROWSERS.items():
    for ename, host, tmpl in ENGINES[:6]:
        n += 1
        query = f"clickq{n} laptop review"
        rows.clear()
        it._maybe_record_search_engine(Flow(host, tmpl.format(q=urllib.parse.quote_plus(query)), hdrs(ua, ch)), host)
        time.sleep(0.15)
        rows.clear()
        dest = f"example-{n}.org"
        ref = f"https://{host}{tmpl.format(q=urllib.parse.quote_plus(query))}"
        it._maybe_record_search_engine(Flow(dest, "/article", hdrs(ua, ch, {"referer": ref, "sec-fetch-site": "cross-site"})), dest)
        for _ in range(40):
            if any(dest in str(r.get("clicked_url") or r.get("target_url") or "") for r in rows):
                break
            time.sleep(0.05)
        hit = [r for r in rows if dest in str(r.get("clicked_url") or r.get("target_url") or "")]
        test(f"click {bname}/{ename}", bool(hit) and hit[-1].get("query") == query, f"rows={rows[-2:]}")

print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
sys.exit(0 if failed == 0 else 1)
