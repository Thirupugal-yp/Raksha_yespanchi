#!/usr/bin/env python3
"""New Target Domain + new Guard Rule → predict / block must behave the same everywhere.

Offline: HOME is a temp dir and every backend call is stubbed, so nothing is written
to the real Guard data folder or the server's Prompt Logs.

Checks
  1. Every new-rule regex (Go RE2 syntax the server accepts) compiles and matches the
     same in the agent (Python), the MitM proxy (Python) and the extension (JS/node).
  2. A brand-new Target Domain typed in any form (URL, www., *., UPPER, :port) is
     monitored by agent + extension matchers, including subdomains.
  3. A newly blocked site blocks only itself + its subdomains — never a related target
     (blocking gemini.google.com must not block google.com / mail.google.com).
  4. Agent check_prompt on the new domain: BLOCK / WARN / REDACT / allow verdicts.

Run:  .venv-guard/bin/python scripts/test_new_target_and_rule.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG = os.path.dirname(HERE)
TMP_HOME = tempfile.mkdtemp(prefix="guard-newtarget-")
os.environ["HOME"] = TMP_HOME
os.environ.setdefault("GATEWAY_BACKEND_URL", "http://127.0.0.1:9")  # unreachable on purpose
sys.path.insert(0, os.path.join(BG, "agent"))
sys.path.insert(0, os.path.join(BG, "proxy", "gateway_proxy_parts"))

passed = failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


# (pattern as saved on the server, prompt, should_match)
RULE_CASES = [
    (r"(?i)project\s+falcon", "details about Project   Falcon launch", True),
    (r"secret(?i)KEY", "my SECRETkey here", True),
    (r"(?s)begin.*end", "begin\nmiddle\nend", True),
    (r"(?P<emp>EMP-[0-9]{5})", "id EMP-12345 ok", True),
    (r"(?<emp>EMP-[0-9]{5})", "id EMP-54321 ok", True),
    (r"^\+91[0-9]{10}$", "call +919876543210 now", True),
    (r"^\+91[0-9]{10}$", "x+919876543210", False),
    (r"^[1-9][0-9]{5}$", "pin 613002 this is new", True),
    (r"^[1-9][0-9]{5}$", "order 16130021 shipped", False),
    (r"\Qa.b*c\E", "has a.b*c inside", True),
    (r"\Qa.b*c\E", "has aXbbc inside", False),
    (r"abc\z", "xx abc", True),
    (r"salary|ctc|compensation", "my CTC is high", True),
    (r"(?i:confidential) report", "CONFIDENTIAL report attached", True),
    (r"\bAKIA[0-9A-Z]{16}\b", "key AKIAABCDEFGHIJKLMNOP x", True),
    (r"[^]a]+zz", "bbzz", True),
    (r"^admin$|^root$", "admin", True),
    (r"password", "no secrets here", False),
    (r"[$][0-9]+", "cost $500", True),
]


def js_results() -> list:
    page_hook = os.path.join(BG, "extension", "page_hook.js")
    src = open(page_hook, encoding="utf-8").read()
    a = src.index("function compileRegex(rawPattern) {")
    b = src.index("function setDynamicRules(rules) {")
    fn_src = src[a:b]
    script = (
        fn_src
        + "\nvar cases = JSON.parse(process.argv[1]); var out = [];"
        + "\ncases.forEach(function (c) { var rx = compileRegex(c[0]);"
        + " out.push(rx ? rx.test(c[1]) : 'COMPILE_FAIL'); });"
        + "\nconsole.log(JSON.stringify(out));"
    )
    res = subprocess.run(
        ["node", "-e", script, json.dumps([[p, t] for p, t, _ in RULE_CASES])],
        capture_output=True, text=True, timeout=30,
    )
    if res.returncode != 0:
        print(res.stderr)
        return ["NODE_ERROR"] * len(RULE_CASES)
    return json.loads(res.stdout.strip().splitlines()[-1])


def main() -> int:
    import agent_extension as ax
    import config_caches_rules as ccr

    # ---- stub every network path -------------------------------------------------
    ax._fetch_targets_from_backend = lambda: False
    ax._fetch_rules_from_backend = lambda: False
    ax._schedule_targets_refresh = lambda: None
    ax._schedule_rules_refresh = lambda: None
    ax._http_json = lambda *a, **k: (0, None)
    ax._TARGETS_FRESH_SEC = 1e9
    ax._RULES_FRESH_SEC = 1e9

    print("\n1) New rule regex — agent / proxy / extension agree")
    js = js_results()
    for (pat, text, want), js_res in zip(RULE_CASES, js):
        try:
            a_res = bool(ax._compile_rule_pattern(pat).search(text))
        except Exception as e:
            a_res = f"ERR {e}"
        try:
            p_res = bool(ccr._compile_guard_regex(pat).search(text))
        except Exception as e:
            p_res = f"ERR {e}"
        ok = a_res is want and p_res is want and js_res is want
        check(f"{pat!r} on {text!r} → {want}", ok, f"agent={a_res} proxy={p_res} ext={js_res}")

    print("\n2) Brand-new Target Domain typed in any form")
    entries = ["https://www.Brand-New-AI.io/chat?x=1", "*.newai-chat.example", "NEWER.AI:443", ".dot-lead.ai"]
    payload = {"targets": [
        {"id": "t1", "domain": entries[0], "platform_name": "BrandNew", "monitored": True, "block_site": False},
        {"id": "t2", "domain": entries[1], "platform_name": "NewAIChat", "monitored": True, "block_site": False},
        {"id": "t3", "domain": entries[2], "platform_name": "Newer", "monitored": True, "block_site": False},
        {"id": "t4", "domain": entries[3], "platform_name": "DotLead", "monitored": True, "block_site": False},
        {"id": "t5", "domain": "google.com", "platform_name": "google", "monitored": True, "block_site": False},
        {"id": "t6", "domain": "gemini.google.com", "platform_name": "gemini", "monitored": True, "block_site": True},
        {"id": "t7", "domain": "copilot.com", "platform_name": "copilot", "monitored": True, "block_site": True},
        {"id": "t8", "domain": "copilot.microsoft.com", "platform_name": "copilot", "monitored": True, "block_site": False},
        {"id": "t9", "domain": "awww.example.net", "platform_name": "awww", "monitored": True, "block_site": False},
    ]}
    ax._apply_targets_payload(payload, time.time())
    hosts = ax.monitored_hosts()
    blocked = ax.blocked_hosts()
    for h in ("brand-new-ai.io", "chat.brand-new-ai.io", "newai-chat.example", "app.newai-chat.example",
              "newer.ai", "dot-lead.ai", "awww.example.net"):
        check(f"agent monitors {h}", ax.host_monitored(h, hosts), str(hosts))
    check("agent does NOT monitor unrelated news.example.org", not ax.host_monitored("news.example.org", hosts))

    print("\n3) Blocked sites — only the blocked domain + subdomains")
    ccr._apply_targets_from_data(payload)
    ccr._domains_fetched_at = time.time() + 1e9  # keep the injected maps (no backend refresh)
    for h, want in (("gemini.google.com", True), ("x.gemini.google.com", True), ("copilot.com", True),
                    ("google.com", False), ("mail.google.com", False), ("copilot.microsoft.com", False),
                    ("brand-new-ai.io", False)):
        got = ccr.detect_site_block(h)[0]
        check(f"proxy block {h} → {want}", got is want, f"got {got}")
        check(f"agent block {h} → {want}", ax.host_monitored(h, blocked) is want, str(blocked))

    print("\n4) Agent predict on the new domain (BLOCK / WARN / REDACT / allow)")
    rules = [
        {"id": "r1", "name": "Falcon codename", "pattern": r"(?i)project\s+falcon", "action": "BLOCK",
         "warning_message": "Codename blocked"},
        {"id": "r2", "name": "Salary", "pattern": r"salary|ctc", "action": "WARN", "warning_message": "Salary info"},
        {"id": "r3", "name": "Employee ID", "pattern": r"(?P<emp>EMP-[0-9]{5})", "action": "REDACT",
         "warning_message": "Employee ID masked"},
    ]
    with ax._rules_lock:
        ax._rules_cache = (time.time(), rules)
    host, url = "chat.brand-new-ai.io", "https://chat.brand-new-ai.io/c/1"
    cases = [
        ("tell me about project falcon", "block"),
        ("what is my ctc this year", "warn"),
        ("employee EMP-12345 asked", "redact"),
        ("write a poem about rain", "allow"),
    ]
    for prompt, want in cases:
        try:
            res = ax.check_prompt(host, url, prompt, eval_only=True)
        except Exception as e:
            check(f"check_prompt {want}: {prompt!r}", False, f"EXC {e!r}")
            continue
        action = str(res.get("action") or "").lower()
        blocked_flag = bool(res.get("blocked"))
        if want == "block":
            # Guard policy: a text Block is sent fully masked (block_masked) instead of dropped.
            masked_out = str(res.get("redacted_prompt") or "")
            ok = (
                blocked_flag
                or action.startswith("block")
                or (bool(res.get("block_masked")) and "falcon" not in masked_out.lower() and "XXXX" in masked_out)
            )
        elif want == "warn":
            ok = action.startswith("warn") and not blocked_flag
        elif want == "redact":
            ok = action.startswith("redact") and "EMP-12345" not in json.dumps(res.get("redacted_prompt") or res.get("prompt") or "")
        else:
            ok = not blocked_flag and action in ("", "allowed", "allow")
        check(f"check_prompt {want}: {prompt!r}", ok, json.dumps({k: res.get(k) for k in ("action", "blocked", "rule", "message")}))

    print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(TMP_HOME, ignore_errors=True)
    sys.exit(code)
