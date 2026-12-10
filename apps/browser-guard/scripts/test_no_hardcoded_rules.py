#!/usr/bin/env python3
"""No hardcoded Guard rules: only admin-added rules decide BLOCK / REDACT / WARN.

Offline (temp HOME, stubbed backend). Checks
  1. With ZERO admin rules, sensitive-looking text (Aadhaar, PAN, card, phone, email,
     password, CV paste) is Allowed — no built-in DLP pattern exists.
  2. An admin rule BLOCKs the same text when it is present (incl. CV/document-shaped paste).
  3. An admin REDACT rule masks only its own match.
  4. Masking formats are identical in the agent, the MitM proxy (Python copies) — so one
     REDACT rule masks the same way everywhere.

Run:  .venv-guard/bin/python scripts/test_no_hardcoded_rules.py
"""
from __future__ import annotations

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BG = os.path.dirname(HERE)
os.environ["HOME"] = tempfile.mkdtemp(prefix="guard-nohard-")
os.environ.setdefault("GATEWAY_BACKEND_URL", "http://127.0.0.1:9")
sys.path.insert(0, os.path.join(BG, "agent"))
sys.path.insert(0, os.path.join(BG, "proxy", "gateway_proxy_parts"))

import config_caches_rules as ccr  # noqa: E402
import agent_extension as ax  # noqa: E402
import responses_addon as ra  # noqa: E402

passed = failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


def use_rules(rules: list[dict]) -> None:
    ccr.get_guard_rules = lambda force_network=False: rules  # type: ignore[assignment]


def rule(name: str, pattern: str, action: str) -> dict:
    return {"name": name, "pattern": pattern, "regex": ccr._compile_guard_regex(pattern),
            "action": action, "warning_message": ""}


SAMPLES = {
    "aadhaar": "my aadhaar 4573 4747 4637 please check",
    "pan": "PAN ABCDE1234F is mine",
    "card": "card 4111 1111 1111 1111 exp 12/29",
    "phone": "call me 9876543210 tomorrow",
    "email": "write to someone@example.com",
    "password": "password: hunter2 for the portal",
    "cv": ("Curriculum vitae of Ravi. Objective: seeking a role. Work experience 5 years. "
           "Education: B.E. Skills: Python, SQL. Certification: AWS. Contact a@x.com b@y.com c@z.com. "
           "Account number 1234567890. " * 3),
}

print("== 1. zero admin rules -> everything allowed (no built-in DLP) ==")
use_rules([])
for name, text in SAMPLES.items():
    allowed, rname, action, out, _ = ccr.decide_prompt_locally(text)
    check(f"no built-in rule: {name}", allowed and action == "Allowed" and out == text,
          f"-> {action}")

print("== 2. admin BLOCK rule catches CV-shaped paste too ==")
use_rules([rule("Account number", r"account\s+number\s*\d+", "BLOCK")])
allowed, rname, action, _, _ = ccr.decide_prompt_locally(SAMPLES["cv"])
check("CV paste with admin BLOCK -> Blocked", (not allowed) and action == "Blocked", f"-> {action}")
allowed, _, action, _, _ = ccr.decide_prompt_locally(SAMPLES["aadhaar"])
check("unrelated text not blocked by that rule", allowed and action == "Allowed", f"-> {action}")

print("== 3. admin REDACT rule masks only its own match ==")
use_rules([rule("Mobile", r"\b[6-9]\d{9}\b", "REDACT")])
allowed, _, action, out, _ = ccr.decide_prompt_locally("call 9876543210 or pin 613002 ok")
check("REDACT masks phone", allowed and action == "Redacted" and "9876543210" not in out, f"-> {out!r}")
check("REDACT leaves other text", "613002" in out and "ok" in out, f"-> {out!r}")

print("== 4. masking formats identical across agent and proxy ==")
samples = ["4573 4747 4637", "ABCDE1234F", "4111 1111 1111 1111", "9876543210",
           "123456789", "someone@example.com", "EMP-12345", "hunter2"]
for s in samples:
    a = ax.mask_sensitive_value(s)
    p = ccr.mask_sensitive_value(s)
    r = ra.mask_sensitive_value(s)
    check(f"same mask for {s!r}", a == p == r, f"agent={a!r} proxy={p!r} responses={r!r}")

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
