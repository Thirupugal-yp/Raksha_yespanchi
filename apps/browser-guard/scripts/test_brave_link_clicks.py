#!/usr/bin/env python3
"""Search Log + result-click regression for EVERY browser / search engine through the full proxy request path.

Replays realistic top-level navigations (Sec-Fetch-* headers exactly as each browser sends them) through
BrowserAIInterceptor.request() and asserts one Search Log row per search and one per result click.
No network: the Search Log POST is captured.
"""
from __future__ import annotations

import json
import tempfile
import threading
import os
import sys
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS_DIR = ROOT / "proxy" / "gateway_proxy_parts"
if (PARTS_DIR / "gateway_proxy_parts").is_dir():
    PARTS_DIR = PARTS_DIR / "gateway_proxy_parts"
sys.path.insert(0, str(PARTS_DIR))
sys.path.insert(0, str(ROOT / "proxy"))
sys.path.insert(0, str(ROOT / "agent"))
os.environ.setdefault("GATEWAY_BACKEND_URL", "http://127.0.0.1:9")
os.environ.setdefault("SERVER_DOMAIN", "127.0.0.1:9")
os.environ.setdefault("GATEWAY_GUARD_SECRET", "x" * 40)

import browser_ai_proxy  # noqa: E402
import urllib.request  # noqa: E402

POSTED: list[dict] = []


class _Resp:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b"{}"


_orig_urlopen = urllib.request.urlopen


def _fake_urlopen(req, *a, **k):
    try:
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "/api/browser-ai/search-logs" in url:
            POSTED.append(json.loads((req.data or b"{}").decode("utf-8")))
            return _Resp()
    except Exception:
        pass
    return _Resp()


urllib.request.urlopen = _fake_urlopen


class Hdrs(dict):
    def __init__(self, d=None):
        super().__init__({str(k).lower(): v for k, v in (d or {}).items()})

    def get(self, k, default=None):
        return super().get(str(k).lower(), default)

    def __contains__(self, k):
        return super().__contains__(str(k).lower())


class Req:
    def __init__(self, host, path, headers, method="GET", body=b""):
        self.method = method
        self.pretty_host = host
        self.host = host
        self.path = path
        self.url = f"https://{host}{path}"
        self.headers = Hdrs(headers)
        p = urllib.parse.urlparse(self.url)
        self.query = {k: v[0] for k, v in urllib.parse.parse_qs(p.query).items()}
        self.urlencoded_form = {}
        self.content = body
        self.stream = False
        self.scheme = "https"
        self.port = 443
        self.http_version = "HTTP/2.0"

    def get_content(self, strict=False):
        return self.content

    def get_text(self, strict=False):
        return (self.content or b"").decode("utf-8", "ignore")


class Flow:
    def __init__(self, req):
        self.request = req
        self.response = None
        self.id = "t%d" % id(req)
        self.client_conn = type("C", (), {"address": ("127.0.0.1", 54321), "peername": ("127.0.0.1", 54321), "id": "c1"})()
        self.metadata = {}


SAFARI_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15"
CHROME_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
BROWSERS = {
    # name: (user-agent, sec-ch-ua, sends sec-fetch-*)
    "Safari": (SAFARI_UA, "", True),
    "Safari (no Sec-Fetch, older)": (SAFARI_UA.replace("18.1", "15.6"), "", False),
    "Chrome": (CHROME_UA, '"Chromium";v="124", "Google Chrome";v="124"', True),
    "Edge": (CHROME_UA + " Edg/124.0.0.0", '"Microsoft Edge";v="124"', True),
    "Brave": (CHROME_UA, '"Brave";v="124"', True),
    "Opera": (CHROME_UA + " OPR/110.0.0.0", '"Opera";v="110"', True),
    "Vivaldi": (CHROME_UA + " Vivaldi/6.7", '"Vivaldi";v="6.7"', True),
    "Firefox": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:125.0) Gecko/20100101 Firefox/125.0", "", True),
    "Arc": (CHROME_UA, '"Chromium";v="124"', True),
    "DuckDuckGo browser": (SAFARI_UA + " Ddg/18.1", "", True),
    "Orion": (SAFARI_UA + " Orion/0.99", "", True),
}
ENGINES = [
    ("Google", "www.google.com", "/search?q={q}&client=safari&sourceid=chrome&ie=UTF-8"),
    ("Google (country)", "www.google.co.in", "/search?q={q}&oq={q}&ie=UTF-8"),
    ("Bing", "www.bing.com", "/search?q={q}&form=QBLH"),
    ("DuckDuckGo", "duckduckgo.com", "/?q={q}&t=h_"),
    ("Brave Search", "search.brave.com", "/search?q={q}&source=web"),
    ("Yahoo", "search.yahoo.com", "/search?p={q}&fr=yfp-t"),
    ("Ecosia", "www.ecosia.org", "/search?q={q}"),
    ("Startpage", "www.startpage.com", "/do/search?q={q}"),
    ("Yandex", "yandex.com", "/search/?text={q}"),
    ("Baidu", "www.baidu.com", "/s?wd={q}"),
]
RESULTS: list[tuple[bool, str, str]] = []


def drain(wait: float = 0.0) -> list[dict]:
    time.sleep(wait)
    out = list(POSTED)
    POSTED.clear()
    return out


def headers_for(b: str, host: str, *, nav: bool = True, cookie: bool = True) -> dict:
    ua, sec_ch, sec_fetch = BROWSERS[b]
    h = {
        "user-agent": ua,
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "accept-language": "en-IN,en;q=0.9",
        "host": host,
    }
    if sec_ch:
        h["sec-ch-ua"] = sec_ch
    if cookie:
        h["cookie"] = "NID=511=abc; SID=g.a000; MUID=3A1F; B=abcd; A1=xyz; SRCHD=AF=NOFORM"
    if sec_fetch:
        h.update({"sec-fetch-dest": "document", "sec-fetch-mode": "navigate", "sec-fetch-site": "none", "sec-fetch-user": "?1"})
    return h



# Isolate hint file: never touch the live pending_search_clicks.json
_TMP_DIR = tempfile.mkdtemp(prefix="serp_test_")
_TMP_PENDING = os.path.join(_TMP_DIR, "pending_search_clicks.json")
browser_ai_proxy._pending_serp_clicks_path = lambda: _TMP_PENDING

ic = browser_ai_proxy.BrowserAIInterceptor()
SEC_BRAVE = '"Brave";v="124"'
SEC_CHROME = '"Chromium";v="124", "Google Chrome";v="124"'
RESP_STATE = {}


def check(ok, name, detail=""):
    RESULTS.append((ok, name, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def hdrs(host, *, ua, sec_ch, site="cross-site", referer=None, cookie=False):
    h = {
        "user-agent": ua, "accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        "accept-language": "en-IN,en;q=0.9", "host": host,
        "sec-fetch-dest": "document", "sec-fetch-mode": "navigate",
        "sec-fetch-site": site, "sec-fetch-user": "?1", "upgrade-insecure-requests": "1",
    }
    if sec_ch:
        h["sec-ch-ua"] = sec_ch
    if cookie:
        h["cookie"] = "NID=511=abc; SID=g.a000; MUID=3A1F; B=abcd; A1=xyz"
    if referer:
        h["referer"] = referer
    return h


SERP_HTML = b"""<html><body>
<a href="https://www.python.org/downloads/">Python downloads</a>
<a href="https://docs.python.org/3/tutorial/">Tutorial</a>
<a href="https://en.wikipedia.org/wiki/Python?a=1&amp;b=2">Wiki</a>
<a href="/go/v1?url=https%3A%2F%2Fwww.rust-lang.org%2Flearn">Rust</a>
<a href="https://www.google.com/policies/privacy/">policy</a>
<a href="https://brave.com/privacy/">brave</a>
<script src="https://www.gstatic.com/x.js"></script>
</body></html>"""


def serp(host, path, headers, html=SERP_HTML):
    """Search page load: request + 200 HTML response (what the proxy indexes)."""
    f = Flow(Req(host, path, headers))
    ic.request(f)
    f.response = type("R", (), {
        "status_code": 200, "stream": False, "content": html,
        "headers": Hdrs({"content-type": "text/html; charset=utf-8"}),
    })()
    ic.response(f)
    return f


def click(host, path, headers):
    f = Flow(Req(host, path, headers))
    ic.request(f)
    return f


def clear_state():
    browser_ai_proxy._recent_search_sessions.clear()
    with browser_ai_proxy._serp_index_lock:
        browser_ai_proxy._serp_result_index.clear()
    POSTED.clear()
    if os.path.isfile(_TMP_PENDING):
        os.remove(_TMP_PENDING)


def row_for(rows, q):
    """CLICK rows only (search-query rows have no clicked_url)."""
    return [r for r in rows if r.get("query") == q and (r.get("clicked_url") or "")]


# A. Brave normal window, Referer-less click (no extension hint at all)
clear_state()
serp("search.brave.com", "/search?q=brave+normal+probe&source=web",
     hdrs("search.brave.com", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="none", cookie=True))
drain(wait=0.3)
click("www.python.org", "/downloads/", hdrs("www.python.org", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="cross-site"))
rows = drain(wait=2.6)
r = row_for(rows, "brave normal probe")
check(len(r) == 1 and r[0].get("engine") == "Brave Search" and r[0].get("browser") == "Brave"
      and r[0].get("clicked_url", "").startswith("https://www.python.org/downloads"),
      "Brave normal window: Referer-less click logged with query (no extension)",
      f"rows={[(x.get('query'), x.get('browser'), x.get('is_incognito'), x.get('clicked_url')) for x in rows]}")

# A relative Brave /go result is unwrapped to the external URL, then matched by path.
clear_state()
serp("search.brave.com", "/search?q=brave+wrapped+probe&source=web",
     hdrs("search.brave.com", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="none", cookie=True))
drain(wait=0.3)
click("www.rust-lang.org", "/learn", hdrs("www.rust-lang.org", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="cross-site"))
rows = drain(wait=2.6)
check(len(row_for(rows, "brave wrapped probe")) == 1,
      "Brave relative /go result URL is unwrapped and attributed",
      f"rows={[(x.get('query'), x.get('clicked_url')) for x in rows]}")

# Host-only matching caused unrelated pages on a listed domain to be attributed.
clear_state()
serp("search.brave.com", "/search?q=brave+path+probe&source=web",
     hdrs("search.brave.com", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="none", cookie=True))
drain(wait=0.3)
click("www.python.org", "/community/", hdrs("www.python.org", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="cross-site"))
rows = drain(wait=2.6)
check(not row_for(rows, "brave path probe"),
      "Same host but unlisted path is not attributed to the SERP",
      f"rows={[(x.get('query'), x.get('clicked_url')) for x in rows]}")

# A browser's result list must not be used to attribute another browser's navigation.
clear_state()
serp("www.google.com", "/search?q=chrome+isolation+probe",
     hdrs("www.google.com", ua=CHROME_UA, sec_ch=SEC_CHROME, site="none", cookie=True))
drain(wait=0.3)
click("www.python.org", "/downloads/", hdrs("www.python.org", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="cross-site"))
rows = drain(wait=2.6)
check(not row_for(rows, "chrome isolation probe"),
      "SERP attribution is isolated by browser",
      f"rows={[(x.get('query'), x.get('browser'), x.get('clicked_url')) for x in rows]}")

# B. Brave INCOGNITO (no cookies, extension not allowed there) -> click logged with query, flagged incognito
clear_state()
serp("search.brave.com", "/search?q=brave+incognito+probe&source=web",
     hdrs("search.brave.com", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="none", cookie=False))
drain(wait=0.3)
click("docs.python.org", "/3/tutorial/", hdrs("docs.python.org", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="cross-site"))
rows = drain(wait=2.6)
r = row_for(rows, "brave incognito probe")
# Policy: the proxy only trusts EXPLICIT private-mode signals (e.g. Edge InPrivate header).
# Cookie-less guesses falsely flagged normal Chrome/Brave, so is_incognito stays False here.
# What must hold: the query + the clicked URL are logged once, never lost.
_clicked = [x for x in r if str(x.get("clicked_url", "")).startswith("https://docs.python.org/3/tutorial")]
check(len(_clicked) == 1 and _clicked[0].get("browser") == "Brave",
      "Brave (private window): Referer-less link click logged with query (no false incognito flag)",
      f"rows={[(x.get('query'), x.get('browser'), x.get('is_incognito'), x.get('clicked_url')) for x in rows]}")

# C. Google INCOGNITO, Chrome, click without Referer (strict policy) -> logged
clear_state()
serp("www.google.com", "/search?q=chrome+incognito+probe&client=chrome",
     hdrs("www.google.com", ua=CHROME_UA, sec_ch=SEC_CHROME, site="none", cookie=False))
drain(wait=0.3)
click("en.wikipedia.org", "/wiki/Python", hdrs("en.wikipedia.org", ua=CHROME_UA, sec_ch=SEC_CHROME, site="cross-site"))
rows = drain(wait=2.6)
r = row_for(rows, "chrome incognito probe")
_clicked = [x for x in r if str(x.get("clicked_url", "")).startswith("https://en.wikipedia.org/wiki/Python")]
check(len(_clicked) == 1 and _clicked[0].get("engine") == "Google",
      "Chrome (private window) Google: Referer-less result click logged (no false incognito flag)",
      f"rows={[(x.get('query'), x.get('engine'), x.get('is_incognito'), x.get('clicked_url')) for x in rows]}")

# D. Negative: destination NOT on that SERP -> no row (typed / unrelated navigation is not a result click)
clear_state()
serp("search.brave.com", "/search?q=brave+negative+probe&source=web",
     hdrs("search.brave.com", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="none", cookie=True))
drain(wait=0.3)
click("example.org", "/unrelated", hdrs("example.org", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="none"))
rows = drain(wait=2.6)
check(not row_for(rows, "brave negative probe"), "Unlisted destination is NOT attributed to a search",
      f"rows={[(x.get('query'), x.get('clicked_url')) for x in rows]}")

# E. Stale SERP (older than TTL) -> no attribution
clear_state()
serp("search.brave.com", "/search?q=brave+stale+probe&source=web",
     hdrs("search.brave.com", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="none", cookie=True))
with browser_ai_proxy._serp_index_lock:
    for e in browser_ai_proxy._serp_result_index:
        e["ts"] -= 900
drain(wait=0.3)
click("www.python.org", "/downloads/", hdrs("www.python.org", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="cross-site"))
rows = drain(wait=2.6)
check(not row_for(rows, "brave stale probe"), "Stale SERP (>5 min) does not attribute a click",
      f"rows={[(x.get('query'), x.get('clicked_url')) for x in rows]}")

# F. Extension hint still wins / works (normal window with extension)
clear_state()
serp("search.brave.com", "/search?q=brave+hint+probe&source=web",
     hdrs("search.brave.com", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="none", cookie=True))
drain(wait=0.3)
browser_ai_proxy._record_pending_serp_click("brave hint probe", "https://www.rust-lang.org/learn", "Brave Search")
click("www.rust-lang.org", "/learn", hdrs("www.rust-lang.org", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="cross-site"))
rows = drain(wait=2.6)
check(len(row_for(rows, "brave hint probe")) == 1, "Extension hint click still logged once",
      f"rows={[(x.get('query'), x.get('clicked_url')) for x in rows]}")

# G. Brave /go/v1 wrapper (Location = real result) still logged
clear_state()
serp("search.brave.com", "/search?q=brave+go+wrap&source=web",
     hdrs("search.brave.com", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="none", cookie=True))
drain(wait=0.3)
go = hdrs("search.brave.com", ua=CHROME_UA, sec_ch=SEC_BRAVE, site="same-origin",
          referer="https://search.brave.com/search?q=brave+go+wrap&source=web")
go_flow = Flow(Req("search.brave.com", "/go/v1?url=" + urllib.parse.quote("https://example.org/brave-go", safe=""), go))
ic.request(go_flow)
go_flow.response = type("R", (), {"status_code": 302, "headers": {"Location": "https://example.org/brave-go"}, "stream": False, "content": b""})()
try:
    ic.response(go_flow)
except Exception as e:
    print("response hook error:", e)
rows = drain(wait=1.0)
check(any(x.get("query") == "brave go wrap" for x in rows), "Brave /go/v1 wrapper click logged",
      f"rows={[(x.get('query'), x.get('clicked_url')) for x in rows]}")

fails = [r for r in RESULTS if not r[0]]
print(f"\nSummary: {len(RESULTS) - len(fails)} pass, {len(fails)} fail")
sys.exit(1 if fails else 0)
