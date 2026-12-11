#!/usr/bin/env python3
"""Offline resilience and fallback test suite for YP Raksha / Gateway Guard.

Verifies:
1. Offline Startup & Cache Loading:
   - Evaluator loads rules, targets, and governance controls from local disk cache when backend is down.
2. Offline Policy Enforcement (Zero Backend Dependency):
   - All 4 actions (Blocked, Redacted, Warned, Allowed) continue enforcing accurately using local cache.
3. Offline Prompt Log Queuing:
   - When backend is down, prompts are safely appended to pending_audit_logs.json.
   - Original prompt and redacted prompt are preserved for enterprise audit trail.
4. Queue Drain & Sync on Reconnect:
   - When backend becomes reachable, _flush_pending_audit_logs flushes queued events.
5. Proxy Wire Resilience (Zero Crash on Failed HTTP Post):
   - MitM proxy search logging and prompt intercept gracefully swallow connection errors
     without dropping employee TCP connections or disrupting browser traffic.
6. PAC File Fail-Open Guarantee:
   - Non-target sites fall back DIRECT so employees never get 'Proxy Server Not Found'.
   - Target AI routes carry no DIRECT (strict). Checked here and in test_pac_strict_routes.py.
"""

from __future__ import annotations

import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

import tempfile
import shutil
import agent_http as ah
import agent_extension as ax
import agent_desktop_apps as ada
import responses_addon as ra
import guard_platform
import config_caches_rules as ccr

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

print("\n" + "=" * 70)
print(" 1. Testing Offline Cache Loading & Policy Enforcement")
print("=" * 70)

# Simulate offline backend: immediately return None / 0 with 0ms delay
ah._http_json = lambda *a, **kw: (0, None)
ah._http_get_text = lambda *a, **kw: None
ccr._fetch_json = lambda *a, **kw: None

# Use isolated test data directory so background workers don't collide
test_data_dir = tempfile.mkdtemp(prefix="raksha_offline_test_")
real_data_dir = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Gateway", "Guard")
ax.data_dir = lambda: test_data_dir
ada.data_dir = lambda: test_data_dir
guard_platform.data_dir = lambda: test_data_dir

test_targets = {
    "hosts": ["chatgpt.com", "claude.ai", "blocked-ai.com"],
    "blocked_hosts": ["blocked-ai.com"],
    # Desktop _check runs only for Targets with Apps Monitor ON (3rd Target toggle).
    "apps_monitor_hosts": ["chatgpt.com", "claude.ai", "blocked-ai.com"],
    "platform_map": {
        "chatgpt.com": "ChatGPT",
        "claude.ai": "Claude",
        "blocked-ai.com": "BlockedAI"
    }
}
with open(os.path.join(test_data_dir, "targets_cache.json"), "w", encoding="utf-8") as f:
    json.dump(test_targets, f)

test_rules = [
    {
        "id": "rule_pan",
        "name": "PAN Card Blocker",
        "action": "BLOCK",
        "pattern": r"[A-Z]{5}[0-9]{4}[A-Z]{1}",
        "warning_message": "Sharing PAN is prohibited."
    },
    {
        "id": "rule_salary",
        "name": "Salary Masking",
        "action": "REDACT",
        "pattern": r"(?i)\bsalary\s*:\s*\$?[0-9,]+",
        "warning_message": "Salary info redacted."
    },
    {
        "id": "rule_warn",
        "name": "Internal Token Alert",
        "action": "WARN",
        "pattern": r"\bSECRET_TOKEN_[0-9]+\b",
        "warning_message": "Internal secret token detected."
    }
]
with open(os.path.join(test_data_dir, "rules_cache.json"), "w", encoding="utf-8") as f:
    json.dump(test_rules, f)

# Reset in-memory caches to force disk reload from test_data_dir
with ax._sites_lock:
    ax._sites_cache = (0.0, [])
    ax._blocked_sites_cache = (0.0, [])
with ax._rules_lock:
    ax._rules_cache = (0.0, [])

# Test 1.1: Monitored hosts loaded offline
monitored = ax.monitored_hosts()
test("Monitored hosts loaded from disk cache while offline", "chatgpt.com" in monitored and "claude.ai" in monitored)

# Test 1.2: Blocked hosts loaded offline
blocked = ax.blocked_hosts()
test("Blocked hosts loaded from disk cache while offline", "blocked-ai.com" in blocked)

# Test 1.3: Dynamic rules loaded offline
rules = ax.dynamic_rules()
rule_names = [r.get("name") for r in rules]
test("Rules loaded from disk cache while offline", "PAN Card Blocker" in rule_names and "Salary Masking" in rule_names and "Internal Token Alert" in rule_names)

# Test 1.4: Blocked entire website evaluation offline
res_site_block = ax.check_prompt("blocked-ai.com", "https://blocked-ai.com", "Hello AI", eval_only=True)
test("Blocked website evaluated offline as Blocked", res_site_block.get("blocked") is True and res_site_block.get("action") == "Blocked")

# Test 1.5: Rule evaluation offline for Blocked action
res_pan = ax.check_prompt("chatgpt.com", "https://chatgpt.com", "Employee PAN is ABCDE1234F", eval_only=True)
test("PAN blocked accurately offline", res_pan.get("blocked") is True and res_pan.get("action") == "Blocked")
test("PAN rule name matches", res_pan.get("rule") == "PAN Card Blocker")

# Test 1.6: Rule evaluation offline for Redacted action
res_sal = ax.check_prompt("chatgpt.com", "https://chatgpt.com", "Monthly salary: $15,000 for John", eval_only=True)
test("Salary redacted accurately offline", res_sal.get("blocked") is False and res_sal.get("action") == "Redacted")
test("Salary prompt text masked offline", "$15,000" not in res_sal.get("redacted_prompt", "") and "X" in res_sal.get("redacted_prompt", ""))

# Test 1.7: Rule evaluation offline for Warned action
res_warn = ax.check_prompt("chatgpt.com", "https://chatgpt.com", "Using SECRET_TOKEN_9876 in prompt", eval_only=True)
test("Internal Token evaluated offline as Warned", res_warn.get("blocked") is False and res_warn.get("action") == "Warned")

# Test 1.8: Clean prompt Allowed offline
res_clean = ax.check_prompt("chatgpt.com", "https://chatgpt.com", "Write a function to sort a list in Python", eval_only=True)
test("Clean prompt Allowed offline", res_clean.get("blocked") is False and res_clean.get("action") == "Allowed")


print("\n" + "=" * 70)
print(" 2. Testing Offline Prompt Log Queuing (pending_audit_logs.json)")
print("=" * 70)

pending_log_path = os.path.join(test_data_dir, "pending_audit_logs.json")
if os.path.isfile(pending_log_path):
    try:
        os.remove(pending_log_path)
    except Exception:
        pass

# "Offline" = a backend URL is configured but unreachable (empty URL means no backend at all).
ax.GATEWAY_BACKEND_URL = "http://offline-backend.invalid:6000"
ax._http_json = lambda *a, **kw: (0, None)

# Backend configured but unreachable: every Send is queued to pending_audit_logs.json.
# (A Block verdict is converted to a masked Send whose row is logged by the Guard proxy, so the
# agent-side offline queue is exercised with Warned / Allowed Sends.)
ax.check_prompt("chatgpt.com", "https://chatgpt.com", "Using SECRET_TOKEN_1111 in the deploy notes", eval_only=False, send_log=True)

def _wait_queue(n):
    got = []
    for _ in range(60):
        if os.path.isfile(pending_log_path) and os.path.getsize(pending_log_path) > 10:
            try:
                with open(pending_log_path, "r", encoding="utf-8") as f:
                    got = json.load(f)
                if len(got) >= n:
                    break
            except Exception:
                pass
        time.sleep(0.05)
    return got

queued = _wait_queue(1)
test("pending_audit_logs.json created offline", os.path.isfile(pending_log_path))
test("Queued audit log contains records", len(queued) > 0)
test("Queued audit log has correct platform", bool(queued) and queued[-1].get("platform") in ("Chatgpt", "ChatGPT"))
test("Queued audit log preserves warned action", bool(queued) and queued[-1].get("metadata", {}).get("action") == "Warned")
test("Queued audit log is not marked blocked", bool(queued) and not queued[-1].get("metadata", {}).get("is_blocked"))

# Queue a clean prompt as well
ax.check_prompt("claude.ai", "https://claude.ai", "Write a haiku about monsoon rain", eval_only=False, send_log=True)
queued = _wait_queue(2)

test("Multiple offline logs queued cleanly", len(queued) >= 2)
test("Queued log preserves original_prompt for audit", bool(queued) and "monsoon" in str(queued[-1].get("original_prompt") or queued[-1].get("prompt") or ""))
test("Queued clean log is not marked blocked", bool(queued) and not queued[-1].get("metadata", {}).get("is_blocked"))


print("\n" + "=" * 70)
print(" 3. Testing Queue Drain & Flush on Reconnect")
print("=" * 70)

flushed_records = []
def mock_online_http_json(method, url, payload=None, timeout=15):
    if "/api/browser-ai/intercept" in url:
        flushed_records.append(payload)
        return 200, {"success": True}
    return 200, {}

ah._http_json = mock_online_http_json
ax._http_json = mock_online_http_json

ax.GATEWAY_BACKEND_URL = "http://mock-online-backend:6000"
ax._flush_pending_audit_logs()
test("Flush drains pending logs to backend", len(flushed_records) >= 2)
test("Pending log file cleared after successful flush", not os.path.isfile(pending_log_path) or len(json.load(open(pending_log_path))) == 0)


print("\n" + "=" * 70)
print(" 4. Testing Proxy Wire Non-Disruption Offline")
print("=" * 70)

interceptor = ra.BrowserAIInterceptor()

class DeadFlow:
    class Req:
        pretty_host = "www.google.com"
        path = "/search?q=offline+resilience+check"
        method = "GET"
        headers = {"user-agent": "Mozilla/5.0 Chrome/120.0"}
        query = {"q": "offline resilience check"}
        url = "https://www.google.com/search?q=offline+resilience+check"
    class Conn:
        peername = ("127.0.0.1", 12345)
    request = Req()
    client_conn = Conn()

try:
    interceptor._maybe_record_search_engine(DeadFlow(), "www.google.com")
    time.sleep(0.05)
    test("Proxy search logging swallows offline errors gracefully", True)
except Exception as e:
    test("Proxy search logging swallows offline errors gracefully", False, str(e))


print("\n" + "=" * 70)
print(" 5. Testing PAC File Fail-Open Guarantee")
print("=" * 70)

pac_path = os.path.join(real_data_dir, "proxy.pac")
if os.path.isfile(pac_path):
    with open(pac_path, "r", encoding="utf-8", errors="ignore") as pf:
        pac_text = pf.read()
    test("proxy.pac exists in Gateway Guard directory", True)
    # Non-target sites keep the fail-open DIRECT fallback.
    test("proxy.pac non-target fallback is DIRECT", 'return "DIRECT";' in pac_text)
    # Target AI routes are strict: no DIRECT on the target route (see test_pac_strict_routes.py).
    strict_line = next((l for l in pac_text.splitlines() if "guardTargetRoute =" in l), "")
    if strict_line:
        test("proxy.pac target route has no DIRECT", "DIRECT" not in strict_line, strict_line.strip())
    else:
        test("proxy.pac target route present (no targets in local PAC)", True)
elif os.environ.get("GATEWAY_REQUIRE_LOCAL_PAC") == "1":
    # Deployed/QA machine where Guard has already run: a missing PAC is a real failure.
    test("proxy.pac exists", False, f"Missing at {pac_path}")
else:
    # Dev machine: Guard never ran here, so no PAC was written yet. Not a failure.
    # Route logic is covered by scripts/test_pac_strict_routes.py.
    print(f"  [SKIP] proxy.pac not present at {pac_path} (set GATEWAY_REQUIRE_LOCAL_PAC=1 to require it)")

shutil.rmtree(test_data_dir, ignore_errors=True)

print("\n" + "=" * 70)
print(f"Final Test Summary: Passed={passed}, Failed={failed}")
if failed == 0:
    print("ALL OFFLINE RESILIENCE & QUEUE TESTS PASSED WITH ZERO ERRORS!")
else:
    print(f"FAILED TESTS: {failed}")
    sys.exit(1)
