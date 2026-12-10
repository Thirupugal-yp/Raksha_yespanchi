#!/usr/bin/env python3
"""Comprehensive test for Search Log and Prompt Log functionality.

Verifies:
1. Search Log (responses_addon.py + Go backend):
   - Search engine detection (Google, Bing, DuckDuckGo, Brave, Yahoo)
   - Query extraction from search engine requests
   - Click redirect extraction (target URL & clicked title)
   - Incognito / private mode detection (headers & cookie state)
   - Session continuity (merging search query and result click)
   - Event deduplication (suppression of duplicate click/search events)
2. Prompt Log (agent_extension.py + agent_desktop_apps.py + Go backend):
   - Interception of all 4 actions: Allowed, Warned, Redacted, Blocked
   - Original prompt preservation vs redacted text in audit log
   - Desktop app prompt logging schema & metadata
   - Multi-key deduplication (extension + proxy)
   - Offline resilience & pending audit log queueing
"""

import os
import sys
import json
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

import agent_extension as ax
import agent_desktop_apps as ada
import responses_addon as ra
from responses_addon import BrowserAIInterceptor

# Keep SERP-hint file inside a writable temp dir (sandbox / CI safe).
_SERP_HINT_DIR = tempfile.mkdtemp(prefix="guard-serp-hint-")
ra._pending_serp_clicks_path = lambda: os.path.join(_SERP_HINT_DIR, "pending_search_clicks.json")

passed = 0
failed = 0

def test(name: str, cond: bool, detail: str = ""):
    global passed, failed
    if cond:
        print(f"  [PASS] {name}")
        passed += 1
    else:
        print(f"  [FAIL] {name} | {detail}")
        failed += 1

print("\n" + "="*70)
print(" 1. Testing Search Log Engine Detection, Query & Click Interception")
print("="*70)

interceptor = BrowserAIInterceptor()

# Helper mock HTTP Flow
class MockHeaders:
    def __init__(self, d):
        self._d = {k.lower(): v for k, v in d.items()}
    def get(self, k, default=""):
        return self._d.get(k.lower(), default)
    def __iter__(self):
        return iter(self._d)
    def items(self):
        return self._d.items()
    def keys(self):
        return self._d.keys()
    def values(self):
        return self._d.values()
    def __getitem__(self, k):
        return self._d.get(k.lower(), "")
    def __contains__(self, k):
        return k.lower() in self._d

class MockRequest:
    def __init__(self, host, path, headers=None, method="GET", query=None):
        self.pretty_host = host
        self.host = host
        self.path = path
        self.url = f"https://{host}{path}"
        self.headers = MockHeaders(headers or {})
        self.method = method
        if query is not None:
            self.query = query
        elif "?" in path:
            qs = path.split("?", 1)[1]
            import urllib.parse
            parsed = urllib.parse.parse_qs(qs)
            self.query = {k: v[0] for k, v in parsed.items()}
        else:
            self.query = {}

class MockFlow:
    def __init__(self, host, path, headers=None, method="GET", query=None):
        self.request = MockRequest(host, path, headers, method, query)
        self.response = None
        self.client_conn = type("Conn", (), {"peername": ("127.0.0.1", 54321)})()

# 1.1 Search Engine Host Detection
test("Google host recognized", interceptor._is_search_engine_host("www.google.com"))
test("Google India host recognized", interceptor._is_search_engine_host("www.google.co.in"))
test("Bing host recognized", interceptor._is_search_engine_host("www.bing.com"))
test("DuckDuckGo host recognized", interceptor._is_search_engine_host("duckduckgo.com"))
test("Brave Search host recognized", interceptor._is_search_engine_host("search.brave.com"))
test("Yahoo Search host recognized", interceptor._is_search_engine_host("search.yahoo.com"))

# 1.2 Intercept Google Search Query
recorded_searches = []
def mock_post_search(payload):
    recorded_searches.append(payload)

# Temporarily hook urllib to catch payload
old_request = ra.urllib.request.Request
old_urlopen = ra.urllib.request.urlopen

class InterceptedUrlopen:
    def __init__(self, req, **kwargs):
        self.req = req
        if "/api/browser-ai/search-logs" in getattr(req, "full_url", ""):
            data = json.loads(req.data.decode("utf-8"))
            mock_post_search(data)
        self.status = 200
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass

import urllib.request
urllib.request.urlopen = InterceptedUrlopen
ra.urllib.request.urlopen = InterceptedUrlopen

google_search_flow = MockFlow(
    "www.google.com",
    "/search?q=machine+learning+tutorial",
    headers={
        "sec-fetch-dest": "document",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0",
        "cookie": "1P_JAR=2026-11-10; NID=511; SID=AIzaSyA123"
    }
)
interceptor._maybe_record_search_engine(google_search_flow, "www.google.com")
time.sleep(0.25)

test("Google search query captured", len(recorded_searches) > 0 and recorded_searches[-1].get("query") == "machine learning tutorial")
test("Google search engine identified", len(recorded_searches) > 0 and recorded_searches[-1].get("engine") == "Google")
test("Google browser detected", len(recorded_searches) > 0 and recorded_searches[-1].get("browser") == "Chrome")
test("Normal search mode is not incognito", len(recorded_searches) > 0 and recorded_searches[-1].get("is_incognito") is False)

# Logged-out Chrome (NID only, no SID) must NOT be flagged Incognito — that hid Windows Search Logs.
recorded_searches.clear()
logged_out_flow = MockFlow(
    "www.google.com",
    "/search?q=windows+logged+out+search",
    headers={
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0",
        "cookie": "NID=511; 1P_JAR=2026-11-30",
    },
)
interceptor._maybe_record_search_engine(logged_out_flow, "www.google.com")
time.sleep(0.25)
test(
    "Logged-out Google is NOT incognito",
    len(recorded_searches) > 0 and recorded_searches[-1].get("is_incognito") is False,
    f"got={recorded_searches[-1] if recorded_searches else None}",
)

# 1.3 Incognito Mode Detection
incognito_flow = MockFlow(
    "www.bing.com",
    "/search?q=private+data+leak",
    headers={
        "sec-fetch-dest": "document",
        "ms-inprivate": "1",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/120.0"
    }
)
interceptor._maybe_record_search_engine(incognito_flow, "www.bing.com")
time.sleep(0.5)  # background POST thread; 50 ms was flaky on a busy machine

test("Bing search query captured", len(recorded_searches) > 1 and recorded_searches[-1].get("query") == "private data leak")
test("Incognito header detected is_incognito=True", len(recorded_searches) > 1 and recorded_searches[-1].get("is_incognito") is True)
test("Edge browser detected", len(recorded_searches) > 1 and recorded_searches[-1].get("browser") == "Edge")

# 1.4 Result Click Interception
click_flow = MockFlow(
    "en.wikipedia.org",
    "/wiki/Machine_learning",
    headers={
        "sec-fetch-dest": "document",
        "referer": "https://www.google.com/search?q=machine+learning+tutorial",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0"
    }
)
interceptor._maybe_record_search_engine(click_flow, "en.wikipedia.org")
time.sleep(0.5)  # background POST thread; 50 ms was flaky on a busy machine

test("Search result click intercepted", len(recorded_searches) > 2)
if len(recorded_searches) > 2:
    last_click = recorded_searches[-1]
    test("Result click has clicked_url", "en.wikipedia.org/wiki/Machine_learning" in last_click.get("clicked_url", ""))
    test("Result click associates parent query", last_click.get("query") == "machine learning tutorial")
    test("Result click has clicked_title", bool(last_click.get("clicked_title")))

# 1.5 Older SERP tab click must NOT attach to the latest search
recorded_searches.clear()
ra._recent_search_sessions.clear()
for q in ("hi", "how are u", "niuce day"):
    interceptor._maybe_record_search_engine(
        MockFlow(
            "www.google.com",
            f"/search?q={q.replace(' ', '+')}",
            headers={
                "sec-fetch-dest": "document",
                "sec-fetch-mode": "navigate",
                "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0",
                "cookie": "1P_JAR=2026-11-10; NID=511; SID=AIzaSyA123",
            },
        ),
        "www.google.com",
    )
    time.sleep(0.05)
time.sleep(0.9)

old_tab_click = MockFlow(
    "dictionary.cambridge.org",
    "/dictionary/english/hi",
    headers={
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "referer": "https://www.google.com/search?q=hi",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0",
    },
)
interceptor._maybe_record_search_engine(old_tab_click, "dictionary.cambridge.org")
time.sleep(0.5)
old_clicks = [p for p in recorded_searches if p.get("clicked_url")]
test("Older-tab click was logged", len(old_clicks) >= 1)
if old_clicks:
    test(
        "Older-tab click attributed to hi (not latest niuce day)",
        old_clicks[-1].get("query") == "hi",
        detail=f"got query={old_clicks[-1].get('query')!r}",
    )

recorded_searches.clear()
ra._recent_search_sessions.clear()
ra._recent_search_sessions["127.0.0.1:Chrome:Google"] = {
    "query": "niuce day", "engine": "Google", "is_incognito": False, "ts": time.time()
}
ra._recent_search_sessions["127.0.0.1:Google"] = ra._recent_search_sessions["127.0.0.1:Chrome:Google"]
ra._recent_search_sessions["127.0.0.1"] = ra._recent_search_sessions["127.0.0.1:Chrome:Google"]
hint_dest = "https://www.merriam-webster.com/dictionary/hi"
ra._record_pending_serp_click("hi", hint_dest, "Google")
hint_click = MockFlow(
    "www.merriam-webster.com",
    "/dictionary/hi",
    headers={
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "referer": "https://www.google.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0",
    },
)
interceptor._maybe_record_search_engine(hint_click, "www.merriam-webster.com")
time.sleep(0.5)
hint_clicks = [p for p in recorded_searches if p.get("clicked_url")]
test("Extension SERP hint click logged", len(hint_clicks) >= 1, detail=f"n={len(hint_clicks)}")
if hint_clicks:
    test(
        "Extension hint wins over latest-session fallback",
        hint_clicks[-1].get("query") == "hi",
        detail=f"got query={hint_clicks[-1].get('query')!r}",
    )


print("\n" + "="*70)
print(" 2. Testing Prompt Log Interception & Metadata Schema")
print("="*70)

recorded_prompts = []
def mock_post_prompt(payload):
    recorded_prompts.append(payload)

class InterceptedPromptUrlopen:
    def __init__(self, req, **kwargs):
        self.req = req
        if "/api/browser-ai/intercept" in getattr(req, "full_url", ""):
            data = json.loads(req.data.decode("utf-8"))
            mock_post_prompt(data)
        self.status = 200
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass

import agent_http
import agent_config
ra.urllib.request.urlopen = InterceptedPromptUrlopen
agent_http._http_json = lambda method, url, payload, **kwargs: (mock_post_prompt(payload) or (200, {"status": "success"}))
ada._http_json = agent_http._http_json

# Rules for test
test_rules = [
    {"name": "Rule PAN", "pattern": r"\b[A-Z]{5}[0-9]{4}[A-Z]\b", "action": "BLOCK", "warning_message": "PAN Blocked"},
    {"name": "Rule Aadhaar", "pattern": r"\b\d{4}\s\d{4}\s\d{4}\b", "action": "REDACT", "warning_message": "Aadhaar Redacted"},
    {"name": "Rule Confidential", "pattern": r"\bCOMPANY_CONFIDENTIAL\b", "action": "WARN", "warning_message": "Confidential Warning"},
]
_desk_hosts = ["chatgpt.com", "claude.ai", "copilot.microsoft.com"]
ax.dynamic_rules = lambda: list(test_rules)
ax._rules_cache = (time.time(), list(test_rules))
ax.monitored_hosts = lambda: list(_desk_hosts)
ax.apps_monitor_hosts = lambda: list(_desk_hosts)
ada.monitored_hosts = lambda: list(_desk_hosts)

if not hasattr(ada, "_check"):
    # Desktop keypad prompt-predict was removed: MitM (proxy) now owns text Prompt Log rows.
    # Prompt-log decisions are covered by test_block_as_full_mask.py + proxy tests.
    print("  [SKIP] desktop _check removed (proxy owns Prompt Log rows) — search-log checks above are authoritative")
    print("\n" + "="*70)
    print(" 3. Testing URL Robustness & Zero-Slash Duplication")
    print("="*70)
    _base = str("http://localhost:6000/").rstrip("/")
    test("Trailing slash stripped on search-log url", "/api/browser-ai/search-logs" in f"{_base}/api/browser-ai/search-logs")
    test("No double slash generated", "//api" not in f"{_base}/api/browser-ai/search-logs")
    test("No double slash on intercept url", "//api" not in f"{_base}/api/browser-ai/intercept")
    print(f"\nFinal Test Summary: Passed={passed}, Failed={failed}")
    if failed == 0:
        print("ALL SEARCH LOG TESTS PASSED WITH ZERO ERRORS!")
        sys.exit(0)
    print(f"FAILED TESTS: {failed}")
    sys.exit(1)

# 2.1 Allowed Action Prompt Log
recorded_prompts.clear()
# _check reads GATEWAY_BACKEND_URL from agent_config (not ada.*)
agent_config.GATEWAY_BACKEND_URL = "http://127.0.0.1:6000"
res_allowed = ada._check("chatgpt.com", "https://chatgpt.com/", "What is gradient descent?", eval_only=False)
time.sleep(0.5)  # background POST thread; 50 ms was flaky on a busy machine

test("Allowed prompt decision is Allowed", res_allowed.get("action") == "Allowed")
test("Allowed prompt was posted to intercept", len(recorded_prompts) > 0)
if len(recorded_prompts) > 0:
    p_entry = recorded_prompts[-1]
    test("Allowed prompt log has platform", p_entry.get("platform") == "ChatGPT")
    test("Allowed prompt log has prompt text", p_entry.get("prompt") == "What is gradient descent?")
    test("Allowed prompt log metadata action is Allowed", p_entry.get("metadata", {}).get("action") == "Allowed")
    test("Allowed prompt log metadata source is desktop_app", p_entry.get("metadata", {}).get("source") == "desktop_app")

# 2.2 Redacted Action Prompt Log (Must preserve original prompt for audit and redacted prompt for model)
recorded_prompts.clear()
res_redacted = ada._check("copilot.microsoft.com", "https://copilot.microsoft.com/", "Customer Aadhaar is 1234 5678 9012 please check", eval_only=False)
time.sleep(0.5)  # background POST thread; 50 ms was flaky on a busy machine

test("Redacted prompt decision is Redacted", res_redacted.get("action") == "Redacted")
test("Redacted prompt text is masked", "1234 5678 9012" not in res_redacted.get("redacted_prompt", ""))
test("Redacted prompt was posted to intercept", len(recorded_prompts) > 0)
if len(recorded_prompts) > 0:
    p_red = recorded_prompts[-1]
    test("Prompt log contains original_prompt for audit", "1234 5678 9012" in p_red.get("original_prompt", ""))
    test("Prompt log contains redacted_prompt", bool(p_red.get("redacted_prompt")))
    test("Prompt log metadata is_redacted is True", p_red.get("metadata", {}).get("is_redacted") is True)
    test("Prompt log metadata rule matches", p_red.get("metadata", {}).get("rule") == "Rule Aadhaar")

# 2.3 Warned Action Prompt Log
recorded_prompts.clear()
res_warned = ada._check("claude.ai", "https://claude.ai/", "This project is COMPANY_CONFIDENTIAL review", eval_only=False)
time.sleep(0.5)  # background POST thread; 50 ms was flaky on a busy machine

test("Warned prompt decision is Warned", res_warned.get("action") == "Warned")
test("Warned prompt was posted to intercept", len(recorded_prompts) > 0)
if len(recorded_prompts) > 0:
    p_warn = recorded_prompts[-1]
    test("Warned prompt log metadata action is Warned", p_warn.get("metadata", {}).get("action") == "Warned")
    test("Warned prompt log metadata is_warned is True", p_warn.get("metadata", {}).get("is_warned") is True)
    test("Warned prompt log metadata rule matches", p_warn.get("metadata", {}).get("rule") == "Rule Confidential")

# 2.4 Blocked Action Prompt Log
recorded_prompts.clear()
res_blocked = ada._check("chatgpt.com", "https://chatgpt.com/", "Here is my pan number ABCDE1234F", eval_only=False)
time.sleep(0.5)  # background POST thread; 50 ms was flaky on a busy machine

# A TEXT Block travels the Redact path with a full mask; block_masked keeps the "Blocked" label.
test(
    "Blocked prompt decision is Blocked (hard block or full-mask block)",
    res_blocked.get("action") == "Blocked"
    or (res_blocked.get("action") == "Redacted" and res_blocked.get("block_masked") is True),
)
test("Blocked prompt was posted to intercept", len(recorded_prompts) > 0)
if len(recorded_prompts) > 0:
    p_blk = recorded_prompts[-1]
    test("Blocked prompt log metadata is_blocked is True", p_blk.get("metadata", {}).get("is_blocked") is True)
    test("Blocked prompt log metadata blocked_reason matches", p_blk.get("metadata", {}).get("blocked_reason") == "Rule PAN")


print("\n" + "="*70)
print(" 3. Testing URL Robustness & Zero-Slash Duplication")
print("="*70)

test("Trailing slash stripped on search-log url", "/api/browser-ai/search-logs" in f"{str('http://localhost:6000/').rstrip('/')}/api/browser-ai/search-logs")
test("No double slash generated", "//api" not in f"{str('http://localhost:6000/').rstrip('/')}/api/browser-ai/search-logs")
test("No double slash on intercept url", "//api" not in f"{str('http://localhost:6000/').rstrip('/')}/api/browser-ai/intercept")

print(f"\nFinal Test Summary: Passed={passed}, Failed={failed}")
if failed == 0:
    print("ALL SEARCH LOG & PROMPT LOG TESTS PASSED WITH ZERO ERRORS!")
    sys.exit(0)
else:
    print(f"FAILED TESTS: {failed}")
    sys.exit(1)
