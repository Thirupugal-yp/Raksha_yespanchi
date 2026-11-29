"""Prompt-log noise filters: page URLs, address-bar text, Gemini errors, masked residue."""
from __future__ import annotations

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

import agent_desktop_apps as ada
import helpers_prompts as hp

passed = failed = 0


def test(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        print(f"  [PASS] {name}")
        passed += 1
    else:
        print(f"  [FAIL] {name} | {detail}")
        failed += 1


URLS = [
    "chatgpt.com/c/6b0c27b8-9678-83ee-ae75-a25adc26f71d",
    "raksha.yespanchi.com/workspace/browser-ai?tab=targets",
    "www.example.org/path#frag",
    "gemini.google.com",
    "claude.ai",
]
REAL = [
    "hiii",
    "what is your name",
    "how are u",
    "613002",
    "my pin is 613002",
    "see docs at example.com/path for details",
    "ok",
    "example.com",  # bare non-AI domain typed as a prompt stays allowed
]

print("\n== 1. Agent _usable_prompt: scheme-less URLs are noise, chat stays")
for u in URLS:
    test(f"agent rejects URL {u[:40]}", not ada._usable_prompt(u))
for r in REAL:
    test(f"agent keeps prompt {r[:40]!r}", ada._usable_prompt(r))

print("\n== 2. Proxy looks_like_user_prompt")
for u in URLS[:3]:
    test(f"proxy rejects URL {u[:40]}", not hp.looks_like_user_prompt(u))
for r in REAL[:7]:
    test(f"proxy keeps prompt {r[:40]!r}", hp.looks_like_user_prompt(r))
test(
    "proxy rejects Gemini error text",
    not hp.looks_like_user_prompt("error code 1: {status: 500, message: Internal error encountered.}"),
)

print("\n== 3. write_prompt_log skips PREDICT noise")
logged: list[str] = []
_orig_print = ada.print if hasattr(ada, "print") else None
import builtins

_real_print = builtins.print


def _cap(*a, **k):
    logged.append(" ".join(str(x) for x in a))


ada.print = _cap  # type: ignore[attr-defined]
ada._guard_log_path = lambda: os.devnull  # do not touch the real log
try:
    ada.write_prompt_log("PROMPT PREDICT", "https://chatgpt.com/", "chatgpt.com/c/abc-123")
    ada.write_prompt_log("PROMPT PREDICT", "https://chatgpt.com/", "hello there")
finally:
    del ada.print
test("URL predict row not written", not any("chatgpt.com/c/abc-123" in l for l in logged), str(logged))
test("real predict row written", any("hello there" in l for l in logged), str(logged))

print("\n== 4. Masked residue (XXXXXX613002 -> 613002)")
host = "gemini.google.com"
ada._last_sent_prompt[host] = ("XXXXXX", time.monotonic())
test("residue stripped", ada._strip_masked_residue(host, "XXXXXX613002") == "613002")
test("exact mask left alone", ada._strip_masked_residue(host, "XXXXXX") == "XXXXXX")
test("unrelated text untouched", ada._strip_masked_residue(host, "hello") == "hello")
ada._last_sent_prompt[host] = ("XXXXXX", time.monotonic() - 1000)
test("stale residue window ignored", ada._strip_masked_residue(host, "XXXXXX613002") == "XXXXXX613002")
ada._last_sent_prompt[host] = ("pin is XXXXXX", time.monotonic())
test("masked sentence prefix stripped", ada._strip_masked_residue(host, "pin is XXXXXX and more") == "and more")
ada._last_sent_prompt.pop(host, None)

print("\n== 5. Ask Gemini jserror reports (tab switch noise)")
GM_ERR = [
    "Error: getContextFromFocusedTab failed: permission denied\n    at GlicBrowserHostImpl.getContextFromFocusedTab (<anonymous>:5:448702)",
    "Error: getContextFromFocusedTab failed: tab not found\n    at GlicBrowserHostImpl.getContextFromFocusedTab (<anonymous>:5:448702)",
    "boq_gemini-web-uiserver_20261125.05_p0",
]
for t in GM_ERR:
    test(f"jserror text not a prompt: {t[:40]!r}", not hp.looks_like_user_prompt(t))
test("Error: in plain prose still a prompt", hp.looks_like_user_prompt("Error: my code fails, why?"))
try:
    import config_caches_rules as ccr
except ModuleNotFoundError:
    ccr = None  # needs mitmproxy (proxy runtime)
if ccr is not None:
    test("jserror path ignored", ccr._path_has_ignore_pattern("/_/BardChatUi/jserror"))
    test("chat path not ignored", not ccr._path_has_ignore_pattern("/_/BardChatUi/data/batchexecute"))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
