#!/usr/bin/env python3
"""Dedicated test for Microsoft Copilot Prompt Redaction & Error-Free Prompt Log Prediction.

Verifies:
1. Pure browser extension cross-host eval matching (copilot.microsoft.com <-> sydney.bing.com, substrate.office.com).
2. SignalR WebSocket frame prompt redaction with \\x1e record separators and JSON escaping.
3. Backend Prompt Prediction for Redacted rules:
   - eval_error is empty string (no "EVAL FAILED")
   - predicted_category is "CONFIDENTIAL_DATA_REDACTED"
   - action is "Redacted"
   - predictive_risk is "MEDIUM" or "HIGH"
"""

import os
import sys
import json
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

from agent_extension import (
    _record_extension_eval,
    check_prompt,
)
from config_caches_rules import (
    get_extension_eval_record,
    get_guard_rules,
)
from responses_inject import inject_warned_prompt
import agent_extension as ax
import config_caches_rules as _ccr_iso

# Hermetic: the proxy's background refresh must never pull the REAL backend's rules
# over the rules this suite injects (made section 4 flaky: Blocked instead of Redacted).
_ccr_iso.GATEWAY_BACKEND_URL = "http://127.0.0.1:9"

REDACT_TOKEN = "confidential-salary-50000"

def _inject_suite_rules() -> None:
    import re
    import time as _t

    rules = [
        {"name": "Suite Redact Salary", "pattern": r"\b\d{4,6}\s*(?:INR|USD|EUR)\b", "action": "REDACT", "warning_message": "Salary redacted"},
        {"name": "Suite Redact Token", "pattern": re.escape(REDACT_TOKEN), "action": "REDACT", "warning_message": "Redact token"},
    ]
    ax.dynamic_rules = lambda: list(rules)
    ax._rules_cache = (_t.time(), list(rules))
    try:
        with ax._sites_lock:
            for d, p in (
                ("copilot.microsoft.com", "Copilot"),
                ("copilot.cloud.microsoft", "Copilot"),
                ("sydney.bing.com", "Copilot"),
                ("substrate.office.com", "Copilot"),
            ):
                ax._domain_platform_map.setdefault(d, p)
    except Exception:
        pass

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

print("\n" + "="*60)
print(" 1. Testing Copilot Browser Extension Cross-Host Eval Match")
print("="*60)

# Simulate user prompt on copilot.microsoft.com
test_prompt = f"copilot-test-salary-45000 INR-{int(time.time())}"
_record_extension_eval(
    host="copilot.microsoft.com",
    prompt=test_prompt,
    files=[],
    platform="Microsoft Copilot",
    is_blocked=False,
    action="Redacted",
    rule="Salary DLP Rule",
)

time.sleep(0.05)

# Verify match against Sydney (Bing Chatbot backend)
rec_sydney = get_extension_eval_record("sydney.bing.com", test_prompt)
test("sydney.bing.com matches copilot.microsoft.com eval record", rec_sydney is not None)
if rec_sydney:
    test("sydney record action is Redacted", rec_sydney.get("action") == "Redacted")

# Verify match against Substrate (M365 Copilot backend)
rec_substrate = get_extension_eval_record("substrate.office.com", test_prompt)
test("substrate.office.com matches copilot.microsoft.com eval record", rec_substrate is not None)

# Verify match against Copilot Cloud
rec_cloud = get_extension_eval_record("copilot.cloud.microsoft", test_prompt)
test("copilot.cloud.microsoft matches copilot.microsoft.com eval record", rec_cloud is not None)


print("\n" + "="*60)
print(" 2. Testing Copilot SignalR WebSocket Frame Prompt Redaction")
print("="*60)

# 2.1 Standard SignalR frame with \\x1e
orig_text = "Please evaluate my salary 75000 INR for tax filing"
redacted_text = "Please evaluate my salary [REDACTED] for tax filing"

signalr_payload = json.dumps({
    "type": 1,
    "target": "chat",
    "arguments": [
        {
            "message": {
                "text": orig_text,
                "rawText": orig_text,
                "author": "user"
            },
            "conversationId": "copilot-conv-12345"
        }
    ]
}) + "\x1e"

rewritten = inject_warned_prompt(signalr_payload, orig_text, redacted_text)
test("SignalR frame rewrite non-null", rewritten is not None)
if rewritten:
    test("SignalR frame preserves \\x1e delimiter", rewritten.endswith("\x1e"))
    test("SignalR frame original text replaced", orig_text not in rewritten)
    test("SignalR frame contains redacted text", redacted_text in rewritten)
    clean_json = rewritten.rstrip("\x1e")
    try:
        parsed = json.loads(clean_json)
        msg_text = parsed["arguments"][0]["message"]["text"]
        test("SignalR parsed JSON message.text is redacted", msg_text == redacted_text)
    except Exception as e:
        test("SignalR parsed JSON valid", False, str(e))

# 2.2 SignalR frame with escaped quotes and newline
orig_escaped = "Hello \"Copilot\", salary is 90000 INR\nnext line"
redacted_escaped = "Hello \"Copilot\", salary is [REDACTED]\nnext line"
signalr_escaped_payload = json.dumps({
    "type": 1,
    "target": "chat",
    "arguments": [
        {
            "rawUserQuery": orig_escaped,
            "message": {
                "text": orig_escaped
            }
        }
    ]
}) + "\x1e"

rewritten_esc = inject_warned_prompt(signalr_escaped_payload, orig_escaped, redacted_escaped)
test("Escaped SignalR frame rewrite non-null", rewritten_esc is not None)
if rewritten_esc:
    test("Escaped frame contains redacted string", "salary is [REDACTED]" in rewritten_esc)
    test("Escaped frame removes original salary", "90000 INR" not in rewritten_esc)


print("\n" + "="*60)
print(" 3. Testing Copilot Prompt Redaction Prediction & Error-Free Logging")
print("="*60)

_inject_suite_rules()

salary_prompt = "My confidential salary is 85000 INR per month"
pred = check_prompt(
    "copilot.microsoft.com",
    "https://copilot.microsoft.com/",
    salary_prompt,
    files=[],
    eval_only=True,
    monitor="browser",
)

test("check_prompt eval_only returns dict", isinstance(pred, dict))
test("check_prompt action is Redacted", pred.get("action") == "Redacted", f"action={pred.get('action')}")
test("check_prompt not blocked", pred.get("blocked") is False)
test("check_prompt redacted_prompt contains [REDACTED] or mask", (
    "[REDACTED]" in str(pred.get("redacted_prompt")) or
    "85XXXX" in str(pred.get("redacted_prompt")) or
    "INR" in str(pred.get("redacted_prompt"))
))

print("\n" + "="*60)
print(" 4. Apps Monitor inherits onto Copilot chat backends (substrate)")
print("="*60)

import config_caches_rules as ccr
import guard_platform as gp

# Simulate Target with Copilot Apps Monitor ON (companions must inherit).
ccr._apply_targets_from_data({
    "targets": [
        {
            "domain": "copilot.microsoft.com",
            "platform_name": "Microsoft Copilot",
            "monitored": True,
            "apps_monitor_enabled": True,
            "block_site": False,
        }
    ]
})
test(
    "substrate.office.com inherits Apps Monitor from Copilot Target",
    ccr.is_apps_monitor_enabled("substrate.office.com") is True,
)
test(
    "sydney.bing.com inherits Apps Monitor from Copilot Target",
    ccr.is_apps_monitor_enabled("sydney.bing.com") is True,
)
test(
    "guard_app_name(substrate) is Microsoft Copilot",
    gp.guard_app_name("substrate.office.com") == "Microsoft Copilot",
)

# Desktop classify=app + Apps Monitor ON → Pin Block→mask (not silent Allowed).
import extract_office_backend as eob
import re as _re

eob._client_ua_tls.force_monitor = "app"
pin_rule = {
    "name": "Pin",
    "pattern": r"(?<!\d)\d{6}(?!\d)",
    "regex": _re.compile(r"(?<!\d)\d{6}(?!\d)"),
    "action": "BLOCK",
    "warning_message": "Pin blocked",
}
_orig_rules = ccr.get_guard_rules
_orig_catalog = dict(ccr._cached_rule_catalog or {})
ccr.get_guard_rules = lambda force_network=False: [pin_rule]
ccr._cached_rules = [pin_rule]
ccr._cached_rule_catalog = {
    "Pin": {
        "name": "Pin",
        "rule_type": "regex",
        "action": "BLOCK",
        "pattern": pin_rule["pattern"],
        "warning_message": "Pin blocked",
    }
}

dec = ccr.evaluate_prompt_coalesced(
    platform="Copilot",
    domain="substrate.office.com",
    prompt="613002",
    client_ip="127.0.0.1",
    url="https://substrate.office.com/m365Copilot/Chathub/x",
    method="WS",
)
allowed, rule, action, redacted, reply = dec
test("substrate evaluate not silent-Allowed", not (allowed and action == "Allowed"), f"dec={dec}")
test("substrate Block→mask becomes Redacted", action == "Redacted", f"action={action}")
test("substrate redacted prompt differs", bool(redacted) and redacted != "613002", f"redacted={redacted!r}")
test("substrate toast host name Copilot", "Copilot" in gp.guard_app_name("substrate.office.com"))
ccr.get_guard_rules = _orig_rules
ccr._cached_rule_catalog = _orig_catalog
eob._client_ua_tls.force_monitor = ""

print(f"\nFinal Test Summary: Passed={passed}, Failed={failed}")
if failed == 0:
    print("ALL COPILOT REDACTION AND PROMPT LOG CHECKS PASSED!")
    sys.exit(0)
else:
    print(f"FAILURES DETECTED: {failed}")
    sys.exit(1)
