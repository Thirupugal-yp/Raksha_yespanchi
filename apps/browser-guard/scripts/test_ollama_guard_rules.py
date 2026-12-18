#!/usr/bin/env python3
"""Ollama ON: the backend's verdict uses the admin's rule; no answer = the regex decision, never a made-up block."""
import os
import sys
import tempfile
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
os.environ["HOME"] = os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="guard-ollama-")
os.environ["GATEWAY_GUARD_CODE_DIR"] = os.environ.get("GATEWAY_GUARD_CODE_DIR") or str(BG / "proxy")
os.environ["GATEWAY_BACKEND_URL"] = os.environ["SERVER_DOMAIN"] = "http://127.0.0.1:9"
sys.path[:0] = [str(BG / "agent"), str(BG / "proxy")]
import browser_ai_proxy as ra  # noqa: E402

live = ra.decide_prompt_locally.__globals__
import re  # noqa: E402

RULES = [
    {"name": "Pin", "pattern": r"\b[1-9]\d{5}\b", "regex": re.compile(r"\b[1-9]\d{5}\b"), "action": "BLOCK", "warning_message": "pin not allowed", "rule_type": "regex"},
    {"name": "Mobile", "pattern": r"\b[6-9]\d{9}\b", "regex": re.compile(r"\b[6-9]\d{9}\b"), "action": "REDACT", "warning_message": "no mobile", "rule_type": "regex"},
    {"name": "Salary", "pattern": "", "regex": None, "action": "WARN", "warning_message": "salary talk", "rule_type": "regex"},
]
answer = {"v": None}
for m in {id(x): x for x in (live, ra.__dict__)}.values():
    m["get_guard_rules"] = lambda *a, **k: [r for r in RULES if r["regex"]]
    m["_cached_rule_catalog"] = {r["name"]: r for r in RULES}
    m["is_ollama_inspection_enabled"] = lambda d="": True
    m["is_monitored_ai_site"] = lambda d, *a, **k: (True, d, d)
    m["send_to_backend"] = lambda *a, **k: answer["v"]
    m["log_prompt_async"] = lambda *a, **k: None
    m["_warning_for_rule_name"] = lambda n: next((r["warning_message"] for r in RULES if r["name"] == n), "")
failed = n = 0


def check(name, text, backend, want):
    global failed, n
    n += 1
    answer["v"] = backend
    got = ra.evaluate_prompt_coalesced("ChatGPT", f"site{n}.test", text, "127.0.0.1", "https://x/", "POST")
    ok = want(got)
    failed += not ok
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else got}")


DOWN = (True, "", "Allowed", "", "", "backend unreachable")
check("PIN in words: masked and sent under the admin's rule", "to six zero zero now",
      (False, "Pin", "Blocked", "to XXX XXXX XXXX now", "pin not allowed", ""), lambda d: d[:4] == (True, "Pin", "Redacted", "to XXX XXXX XXXX now"))
check("Redact found by Ollama", "call nine eight", (True, "Mobile", "Redacted", "call XXXX XXXXX", "", ""),
      lambda d: d[:4] == (True, "Mobile", "Redacted", "call XXXX XXXXX"))
check("Warn shows the rule's own message", "my salary is high", (True, "Salary", "Warned", "x", "", ""), lambda d: d[1:3] == ("Salary", "Warned") and d[4] == "salary talk")
check("nothing found", "hello", (True, "", "Allowed", "hello", "", ""), lambda d: d[:3] == (True, "", "Allowed"))
check("server down, clean text: allowed", "hello again", DOWN, lambda d: d[:3] == (True, "", "Allowed"))
check("server down, PIN in digits: regex rule still acts", "area 600042", DOWN, lambda d: d[1:3] == ("Pin", "Redacted") and "600042" not in d[3])
check("Ollama clears a pattern match: its verdict is final", "area 600043", (True, "", "Allowed", "area 600043", "", ""), lambda d: d[:4] == (True, "", "Allowed", "area 600043"))
LONG = "please could you kindly help me write a summary of the meeting " * 8
for m in {id(x): x for x in (live, ra.__dict__)}.values():
    m["is_ollama_inspection_enabled"] = lambda d="": False
    m["is_prompt_optimization_enabled"] = lambda d="": True
check("optimize ON, inspection OFF: the site gets the short text", LONG, (True, "", "Allowed", "write a meeting summary", "", ""),
      lambda d: d[:4] == (True, "", "Allowed", "write a meeting summary"))
check("optimize ON, server down: the prompt goes as written", LONG + " x", DOWN, lambda d: d[:4] == (True, "", "Allowed", LONG + " x"))
print("ALL OK" if not failed else f"{failed} FAILED")
sys.stdout.flush()
os._exit(bool(failed))
