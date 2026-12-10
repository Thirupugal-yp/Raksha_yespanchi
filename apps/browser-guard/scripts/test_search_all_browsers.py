#!/usr/bin/env python3
"""Search Log + result-click regression for EVERY browser / search engine through the full proxy request path.

Replays realistic top-level navigations (Sec-Fetch-* headers exactly as each browser sends them) through
BrowserAIInterceptor.request() and asserts one Search Log row per search and one per result click.
No network: the Search Log POST is captured.
"""
from __future__ import annotations

import json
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
    ("Kagi", "kagi.com", "/search?q={q}"),
    ("Qwant", "www.qwant.com", "/?q={q}&t=web"),
    ("Naver", "search.naver.com", "/search.naver?query={q}"),
    ("Sogou", "www.sogou.com", "/web?query={q}"),
    ("Mojeek", "www.mojeek.com", "/search?q={q}"),
    ("AOL", "search.aol.com", "/aol/search?q={q}"),
    ("Swisscows", "swisscows.com", "/en/web?query={q}"),
    ("Yahoo Japan", "search.yahoo.co.jp", "/search?p={q}"),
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


ic = browser_ai_proxy.BrowserAIInterceptor()


def run(host, path, headers):
    f = Flow(Req(host, path, headers))
    ic.request(f)
    return f


def check(ok, name, detail=""):
    RESULTS.append((ok, name, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


# Cookie-less Safari window (signed-out normal window) must NOT be labelled INCOGNITO
browser_ai_proxy._recent_search_sessions.clear()
POSTED.clear()
run("www.google.com", "/search?q=safarinocookie&client=safari", headers_for("Safari", "www.google.com", cookie=False))
rows = drain(wait=1.4)
check(len(rows) == 1 and rows[0].get("query") == "safarinocookie" and not rows[0].get("is_incognito"),
      "safari cookie-less normal window not mislabelled INCOGNITO", f"rows={[(r.get('query'), r.get('is_incognito')) for r in rows]}")
if os.environ.get("QUICK"):
    sys.exit(0 if all(r[0] for r in RESULTS) else 1)

n = 0
for b in BROWSERS:
    for eng, host, tpl in ENGINES:
        n += 1
        q = f"probe{n}x"
        browser_ai_proxy._recent_search_sessions.clear()
        POSTED.clear()
        run(host, tpl.format(q=q), headers_for(b, host))
        rows = drain(wait=1.4)  # Brave/Instant search coalesces ~0.85s
        qs = [r.get("query") for r in rows]
        ok = qs == [q]
        check(ok, f"search  {b:28} {eng:17}", f"rows={qs} browser_label={rows[0].get('browser') if rows else None!r}")

# Safari typing (instant keystrokes) -> ONE row for the final word
browser_ai_proxy._recent_search_sessions.clear()
POSTED.clear()
for part in ("h", "he", "hel", "hell", "hello"):
    run("www.google.com", f"/search?q={part}&client=safari", headers_for("Safari", "www.google.com"))
    time.sleep(0.12)
rows = drain(wait=1.4)
check([r.get("query") for r in rows][-1:] == ["hello"], "safari instant keystrokes (final word logged last)", f"rows={[r.get('query') for r in rows]}")

# Result link clicks (Google /url redirect, with and without Referer)
for b in ("Safari", "Chrome", "Edge", "Firefox"):
    browser_ai_proxy._recent_search_sessions.clear()
    POSTED.clear()
    run("www.google.com", "/search?q=python+tutorial&client=safari", headers_for(b, "www.google.com"))
    drain(wait=1.2)
    dest = f"https://docs.python.org/3/tutorial/{b.lower()}/"
    h = headers_for(b, "www.google.com")
    h["referer"] = "https://www.google.com/"
    run("www.google.com", "/url?sa=t&url=" + urllib.parse.quote(dest, safe=""), h)
    rows = drain(wait=0.3)
    check(len(rows) == 1 and rows[0].get("clicked_url") == dest and rows[0].get("query") == "python tutorial",
          f"google click redirect {b}", f"rows={[(r.get('query'), r.get('clicked_url')) for r in rows]}")
    # direct link (no /url redirect): top-level navigation to the destination with Referer = SERP origin only
    POSTED.clear()
    h2 = headers_for(b, "docs.python.org")
    h2["referer"] = "https://www.google.com/"
    h2["sec-fetch-site"] = "cross-site"
    run("docs.python.org", f"/3/library/{b.lower()}/", h2)
    rows = drain(wait=0.3)
    check(len(rows) == 1 and (rows[0].get("clicked_url") or "").startswith("https://docs.python.org"),
          f"direct result click (origin-only Referer) {b}", f"rows={[(r.get('query'), r.get('clicked_url')) for r in rows]}")

fails = [r for r in RESULTS if not r[0]]
print(f"\nSummary: {len(RESULTS) - len(fails)} pass, {len(fails)} fail")
sys.exit(1 if fails else 0)
