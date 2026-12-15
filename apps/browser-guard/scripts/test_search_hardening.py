#!/usr/bin/env python3
"""Search Logs hardening: extra engines (PAC + proxy in sync), OAuth/token click privacy, PAC shape."""
import os
import sys

BG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(BG, "agent"))
sys.path.insert(0, os.path.join(BG, "proxy", "gateway_proxy_parts"))

import agent_pac_content as pac  # noqa: E402
import responses_addon as ra  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


print("== 1. Engine tables stay in sync (PAC <-> proxy)")
check("same extra engines", [(l, tuple(h)) for l, h in pac.EXTRA_SEARCH_ENGINES] == [(l, tuple(h)) for l, h in ra._EXTRA_SEARCH_ENGINES])
is_host = ra.BrowserAIInterceptor._is_search_engine_host
for label, hosts in ra._EXTRA_SEARCH_ENGINES:
    for h in hosts:
        check(f"proxy knows {h}", is_host(h))
        check(f"PAC routes {h}", pac._is_pac_search_engine_host(h))
for h in ("mail.naver.com", "aol.com", "example.com", "gemini.google.com"):
    check(f"not a search engine: {h}", not is_host(h) or h.startswith("gemini"))
    check(f"PAC does not route: {h}", not pac._is_pac_search_engine_host(h))

print("\n== 2. PAC JS contains every engine and returns the search route")
js = "\n".join(pac._search_engine_pac_lines("127.0.0.1:18103", mitm_healthy=True))
for _l, hosts in pac.EXTRA_SEARCH_ENGINES:
    for h in hosts:
        check(f"PAC js has {h}", f'host === "{h}"' in js)
check("PAC js is balanced", js.count("(") == js.count(")") and js.strip().endswith("}"))
check("healthy -> PROXY-only", 'var guardSearchRoute = "PROXY 127.0.0.1:18103";' in js)
js_down = "\n".join(pac._search_engine_pac_lines("127.0.0.1:18103", mitm_healthy=False))
check("down -> PROXY; DIRECT", "PROXY 127.0.0.1:18103; DIRECT" in js_down)

print("\n== 3. Search query extraction for new engines")
for url, want in (
    ("https://kagi.com/search?q=hello+world", "hello world"),
    ("https://search.naver.com/search.naver?query=seoul", "seoul"),
    ("https://www.sogou.com/web?query=beijing", "beijing"),
    ("https://search.yahoo.co.jp/search?p=tokyo", "tokyo"),
    ("https://www.qwant.com/?q=privacy", "privacy"),
):
    check(f"query from {url[:40]}", ra._extract_search_query_from_url(url) == want, ra._extract_search_query_from_url(url))

print("\n== 4. Bing/MSN NTP synthetic queries (Windows Edge default noise)")
syn = ra.BrowserAIInterceptor._is_bing_ntp_synthetic_query
ntp_form = ra.BrowserAIInterceptor._is_bing_ntp_form
serp = ra.BrowserAIInterceptor._is_bing_committed_search_path
is_host = ra.BrowserAIInterceptor._is_search_engine_host
check("always drop q=topstories", syn("topstories"))
check("enterprise dropped on MSN host", syn("ENTERPRISE", host="www.msn.com"))
check("enterprise kept on real Bing user search", not syn("enterprise", form="QBLH", host="www.bing.com"))
check("weather kept on real Bing (not NTP context)", not syn("weather", form="QBRE", host="www.bing.com"))
check("weather dropped with HPNtp form", syn("weather", form="HPNtp", host="www.bing.com"))
check("keep multi-word enterprise …", not syn("enterprise github"))
check("junk still empty-only (Google weather OK)", not ra.BrowserAIInterceptor._is_junk_search_query("weather"))
check("NTP form HPNtp", ntp_form("HPNtp"))
check("NTP form MSNTHP", ntp_form("MSNTHP"))
check("real form QBLH kept", not ntp_form("QBLH"))
check("real form EDGNT1 kept", not ntp_form("EDGNT1"))
check("/search is SERP", serp("/search"))
check("bare / is not SERP", not serp("/"))
check("search.yahoo.com is search host", is_host("search.yahoo.com"))
check("mail.yahoo.com is NOT search host", not is_host("mail.yahoo.com"))
check("finance.yahoo.com is NOT search host", not is_host("finance.yahoo.com"))
check("rds.yahoo click host still search-related", is_host("rds.yahoo.com"))

print("\n== 5. Clicked URL privacy")
oauth = "https://bolt.new/oauth2?code=OoVJhif1Nm0l8cNPVmwZQp41B0G3PwdHJHfLRrtTiGA&state=6ffe3b6d"
check("OAuth callback detected", ra._is_oauth_callback_url(oauth))
check("normal result is not OAuth", not ra._is_oauth_callback_url("https://docs.python.org/3/?q=x"))
s = ra._sanitize_logged_url("https://x.com/a?token=SECRET&q=hello&sid=abc")
check("token + sid redacted", "SECRET" not in s and "abc" not in s and "q=hello" in s, s)
check("clean URL untouched", ra._sanitize_logged_url("https://x.com/a?q=1") == "https://x.com/a?q=1")

posted = []


class _Boom(Exception):
    pass


import urllib.request  # noqa: E402

_orig = urllib.request.urlopen


def _fake(req, *a, **k):
    posted.append(req.data)
    raise _Boom("stop")


urllib.request.urlopen = _fake
ra._persist_failed_search_log = lambda p: None
try:
    ra._post_search_log_with_retry({"query": "bolt", "clicked_url": oauth, "url": oauth})
    check("OAuth click row is dropped (never posted)", not posted)
    ra._post_search_log_with_retry({"query": "x", "clicked_url": "https://x.com/a?token=SECRET", "url": "https://x.com/a?token=SECRET"})
    check("token never reaches the backend payload", posted and b"SECRET" not in posted[0])
finally:
    urllib.request.urlopen = _orig

print(f"\nFinal: Passed={passed}, Failed={failed}")
sys.exit(1 if failed else 0)
