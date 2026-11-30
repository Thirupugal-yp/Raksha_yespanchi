#!/usr/bin/env python3
"""Any NEW Guard rule an admin adds must never crash, stall, or block everything by accident.

Offline (temp HOME, unreachable backend). Runs the real proxy rule functions
(`_compile_guard_regex`, `rule_matches_prompt`) against adversarial patterns.

Run:  .venv-guard/bin/python scripts/test_rule_robustness.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG = os.path.dirname(HERE)

CHILD = r'''
import os, sys, time, tempfile
os.environ["HOME"] = tempfile.mkdtemp(prefix="guard-rule-")
os.environ.setdefault("GATEWAY_BACKEND_URL", "http://127.0.0.1:9")
sys.path.insert(0, os.path.join(%(bg)r, "agent"))
sys.path.insert(0, os.path.join(%(bg)r, "proxy", "gateway_proxy_parts"))
if os.environ.get("NO_RE2") == "1":
    sys.modules["re2"] = None  # force the Python `re` fallback (lookaround / old installs)
import config_caches_rules as ccr
pat, text = sys.argv[1], sys.argv[2]
text = text.replace("\\n", "\n")
try:
    rx = ccr._compile_guard_regex(pat)
except Exception as e:
    print("COMPILE_ERR"); sys.exit(0)
t0 = time.perf_counter()
hit = ccr.rule_matches_prompt({"regex": rx}, text)
print("HIT" if hit else "MISS", "%%.0f" %% ((time.perf_counter() - t0) * 1000))
'''

passed = failed = 0


def run(pat: str, text: str, timeout: float = 8.0, no_re2: bool = False):
    code = CHILD % {"bg": BG}
    env = dict(os.environ, NO_RE2="1" if no_re2 else "0")
    try:
        p = subprocess.run([sys.executable, "-c", code, pat, text], capture_output=True,
                           text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return "TIMEOUT", 0
    out = [l for l in p.stdout.splitlines() if l.startswith(("HIT", "MISS", "COMPILE_ERR"))]
    if not out:
        return "CRASH:" + (p.stderr or p.stdout)[-120:], 0
    parts = out[-1].split()
    return parts[0], int(parts[1]) if len(parts) > 1 else 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


# (name, pattern, prompt, expected)  expected: HIT / MISS
CASES = [
    # an "empty-capable" rule must not block unrelated prompts
    ("optional group (foo)?", r"(foo)?", "bar", "MISS"),
    ("optional group matches real text", r"foo(bar)?", "a foobar b", "HIT"),
    ("zero-width ^", r"^", "hello world", "MISS"),
    ("zero-width $", r"$", "hello world", "MISS"),
    ("zero-width \\b", r"\b", "hello world", "MISS"),
    ("zero-width lookahead", r"(?=x)", "xyz", "MISS"),
    # real use still works
    ("tamil literal", "ரகசியம்", "இது ரகசியம் ஆகும்", "HIT"),
    ("hindi literal", "गोपनीय", "यह गोपनीय है", "HIT"),
    ("case-insensitive", r"password", "My PASSWORD is x", "HIT"),
    ("miss", r"password", "nothing here", "MISS"),
    ("trailing space pattern", "  secret  ", "my secret here", "HIT"),
    ("newline text", r"(?s)begin.*end", "begin\\nmid\\nend", "HIT"),
    # broken patterns: no crash (compile error handled by caller) or sane result
    ("unbalanced (", r"price(", "price( here", None),
    ("unbalanced [", r"list[", "list[ here", None),
    ("bad repeat a{2,1}", r"a{2,1}", "aaa", None),
    ("leading star", r"*abc", "xabc", None),
    ("unbalanced )", r"abc)", "abc)", None),
    ("very long literal", "x" * 5000, "x" * 5000, "HIT"),
]

for no_re2 in (False, True):
    eng = "python-re fallback" if no_re2 else "RE2 (if installed)"
    print(f"== adversarial rules [{eng}] ==")
    for name, pat, text, want in CASES:
        got, ms = run(pat, text, no_re2=no_re2)
        if want is None:
            check(name, got in ("HIT", "MISS", "COMPILE_ERR"), f"-> {got}")
        else:
            check(name, got == want, f"-> {got} (want {want})")

print("== catastrophic backtracking must stay fast ==")
for no_re2 in (False, True):
    for pat, text in [(r"(a+)+$", "a" * 40 + "!"), (r"(x+x+)+y", "x" * 40),
                      (r"(a|aa)+$", "a" * 40 + "!"), (r"(.*a){12}", "a" * 40 + "!"),
                      (r"^(\w+\s?)*$", "word " * 12 + "!"), (r"(\w+\s?)*$", "word " * 14 + "!")]:
        got, ms = run(pat, text, timeout=6.0, no_re2=no_re2)
        check(f"ReDoS {pat} ({'py-re' if no_re2 else 're2'})",
              got in ("HIT", "MISS", "COMPILE_ERR") and ms < 2000, f"-> {got} {ms}ms")

print("== 500 rules x long prompt ==")
t0 = time.perf_counter()
sys.path.insert(0, os.path.join(BG, "agent"))
sys.path.insert(0, os.path.join(BG, "proxy", "gateway_proxy_parts"))
os.environ["HOME"] = tempfile.mkdtemp(prefix="guard-rule-")
os.environ.setdefault("GATEWAY_BACKEND_URL", "http://127.0.0.1:9")
import config_caches_rules as ccr  # noqa: E402

rules = [{"regex": ccr._compile_guard_regex(rf"token{i}[0-9]{{4}}|secret{i}")} for i in range(500)]
prompt = ("lorem ipsum dolor sit amet " * 4000)[:100000]
hits = sum(1 for r in rules if ccr.rule_matches_prompt(r, prompt))
el = time.perf_counter() - t0
check("500 rules / 100 KB prompt under 3s, no false hit", hits == 0 and el < 3.0, f"hits={hits} {el:.2f}s")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
