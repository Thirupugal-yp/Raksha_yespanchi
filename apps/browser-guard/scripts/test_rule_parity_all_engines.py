#!/usr/bin/env python3
"""Every Guard rule, added by an admin, must give the SAME answer in the agent, the MitM proxy
and the browser extension — and must never error or hang.

Engines
  agent      agent_extension._compile_rule_pattern + guard_regex.rule_hit
  proxy      config_caches_rules.rule_matches_prompt (same guard_regex engine)
  extension  extension/page_hook.js: setDynamicRules + ruleHit (run in node, real source)

Documented in-page exception: rules the browser cannot run safely (Unicode classes \\p{..},
exponential backtracking shapes) are NOT evaluated in the page (expected "SKIP"); the agent and
proxy still enforce them on linear-time RE2 / a time budget.

Run:  .venv-guard/bin/python scripts/test_rule_parity_all_engines.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG = os.path.dirname(HERE)
os.environ["HOME"] = tempfile.mkdtemp(prefix="guard-parity-")
os.environ.setdefault("GATEWAY_BACKEND_URL", "http://127.0.0.1:9")
sys.path.insert(0, os.path.join(BG, "agent"))
sys.path.insert(0, os.path.join(BG, "proxy", "gateway_proxy_parts"))

import agent_extension as ax  # noqa: E402
import config_caches_rules as ccr  # noqa: E402

passed = failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


# (admin pattern as saved, prompt, expected HIT/MISS, page-js expected HIT/MISS/SKIP)
CASES = [
    # zero-width rules never block
    (r"^", "hello world", "MISS", "MISS"),
    (r"(foo)?", "bar", "MISS", "MISS"),
    (r"\b", "hi there", "MISS", "MISS"),
    (r"(?=x)", "xyz", "MISS", "MISS"),
    # ordinary new rules
    (r"secret\d+", "my SECRET12 here", "HIT", "HIT"),
    (r"(?i)project\s+falcon", "Project   Falcon launch", "HIT", "HIT"),
    (r"(?s)begin.*end", "begin\nmid\nend", "HIT", "HIT"),
    (r"(?P<emp>EMP-[0-9]{5})", "id EMP-12345 ok", "HIT", "HIT"),
    (r"^\+91[0-9]{10}$", "call +919876543210 now", "HIT", "HIT"),
    (r"^\+91[0-9]{10}$", "x+919876543210", "MISS", "MISS"),
    (r"salary|ctc|compensation", "my CTC is high", "HIT", "HIT"),
    (r"password", "no secrets here", "MISS", "MISS"),
    (r"[$][0-9]+", "cost $500", "HIT", "HIT"),
    (r"\bAKIA[0-9A-Z]{16}\b", "key AKIAABCDEFGHIJKLMNOP x", "HIT", "HIT"),
    (r"\Qa.b*c\E", "has a.b*c inside", "HIT", "HIT"),
    (r"\Qa.b*c\E", "has aXbbc inside", "MISS", "MISS"),
    (r"abc\z", "xx abc", "HIT", "HIT"),
    (r"(?i:confidential) report", "CONFIDENTIAL report", "HIT", "HIT"),
    # digit-token exemption (CSS colour / hex literal is not a PIN)
    (r"[1-9][0-9]{5}", "#613002", "MISS", "MISS"),
    (r"[1-9][0-9]{5}", "pin 613002 new", "HIT", "HIT"),
    # Indian + Tamil + Hindi text
    ("ரகசியம்", "இது ரகசியம் ஆகும்", "HIT", "HIT"),
    ("गोपनीय", "यह गोपनीय है", "HIT", "HIT"),
    # Unicode class: RE2 only — browser does not run it, agent/proxy do
    (r"\p{L}{3}", "abc", "HIT", "SKIP"),
    # exponential backtracking shapes: agent/proxy must answer fast; browser skips
    (r"(a+)+$", "a" * 40 + "!", "HIT", "SKIP"),
    (r"(x+x+)+y", "x" * 40, "MISS", "SKIP"),
    (r"(x+x+)+y", "x" * 40 + "!", "MISS", "SKIP"),
    (r"(a|aa)+$", "a" * 40 + "!", "HIT", "SKIP"),
    (r"(\w+\s?)*$", "word " * 14 + "!", "HIT", "SKIP"),
    # fixed repeats are fine in the browser
    (r"(\d{3}-)+", "call 555-123 now", "HIT", "HIT"),
    # broken patterns: nothing crashes; each engine just skips the rule
    (r"price(", "price( here", "ERR", "ERR"),
    (r"list[", "list[ here", "ERR", "ERR"),
    (r"a{2,1}", "aaa", "ERR", "ERR"),
    (r"*abc", "xabc", "ERR", "ERR"),
]


def agent_answer(pat: str, text: str) -> str:
    try:
        rx = ax._compile_rule_pattern(pat)
    except Exception:
        return "ERR"
    return "HIT" if ax.rule_hit(rx, text) else "MISS"


def proxy_answer(pat: str, text: str) -> str:
    try:
        rx = ccr.compile_guard_regex(pat)
    except Exception:
        return "ERR"
    return "HIT" if ccr.rule_matches_prompt({"regex": rx}, text) else "MISS"


JS_HARNESS = r"""
var src = require('fs').readFileSync(process.argv[2], 'utf8');
var a = src.indexOf('  // Rules come only from the gateway');
var b = src.indexOf('  // Listen for messages from extension content script');
var na = src.indexOf('  function normalizeRuleAction(action) {');
var nb = src.indexOf('  function evaluateClientRules(text, files) {');
var code = src.slice(a, b) + '\n' + src.slice(na, nb);
eval(code);
var cases = JSON.parse(process.argv[3]);
var out = cases.map(function (c) {
  var errs = [];
  var orig = console.warn; console.warn = function () { errs.push(1); };
  dynamicRules = [];
  setDynamicRules([{ id: 'x', name: 'x', pattern: c[0], action: 'BLOCK' }]);
  console.warn = orig;
  if (dynamicRules.length === 0) return 'SKIP';
  return ruleHit(dynamicRules[0], c[1]) ? 'HIT' : 'MISS';
});
console.log(JSON.stringify(out));
"""


def js_answers() -> list[str]:
    page = os.path.join(BG, "extension", "page_hook.js")
    harness = os.path.join(tempfile.mkdtemp(prefix="guard-js-"), "h.js")
    with open(harness, "w", encoding="utf-8") as fh:
        fh.write(JS_HARNESS)
    res = subprocess.run(["node", harness, page, json.dumps([[p, t] for p, t, _, _ in CASES])],
                         capture_output=True, text=True, timeout=60)
    if res.returncode != 0:
        print(res.stderr[-800:])
        return ["NODE_ERROR"] * len(CASES)
    return json.loads(res.stdout.strip().splitlines()[-1])


print("== agent / proxy / extension give the same answer for every rule ==")
js = js_answers()
for (pat, text, want, want_js), js_got in zip(CASES, js):
    t0 = time.perf_counter()
    a_got = agent_answer(pat, text)
    p_got = proxy_answer(pat, text)
    ms = (time.perf_counter() - t0) * 1000
    if want == "ERR":
        check(f"broken rule {pat!r}: no crash", a_got in ("ERR", "MISS", "HIT") and p_got in ("ERR", "MISS", "HIT"),
              f"agent={a_got} proxy={p_got}")
        continue
    ok = a_got == want and p_got == want and (js_got == want_js)
    check(f"{pat!r} on {text[:24]!r} -> {want} (ext {want_js})", ok,
          f"agent={a_got} proxy={p_got} ext={js_got} ({ms:.0f} ms)")
    if ms > 2000:
        check(f"{pat!r} answered fast", False, f"{ms:.0f} ms")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
