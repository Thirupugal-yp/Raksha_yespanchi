"""Prompt-log noise filters: page URLs, address-bar text, Gemini errors, masked residue."""
from __future__ import annotations

import json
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
_usable = getattr(ada, "_usable_prompt", None)
if callable(_usable):
    for u in URLS:
        test(f"agent rejects URL {u[:40]}", not _usable(u))
    for r in REAL:
        test(f"agent keeps prompt {r[:40]!r}", _usable(r))
else:
    print("  [SKIP] agent _usable_prompt helper not on agent_desktop_apps")

print("\n== 2. Proxy looks_like_user_prompt")
for u in URLS[:3]:
    test(f"proxy rejects URL {u[:40]}", not hp.looks_like_user_prompt(u))
for r in REAL[:7]:
    test(f"proxy keeps prompt {r[:40]!r}", hp.looks_like_user_prompt(r))
test(
    "proxy rejects Gemini error text",
    not hp.looks_like_user_prompt("error code 1: {status: 500, message: Internal error encountered.}"),
)

CRUMBS = [
    "dm/227nyaAAAAE",
    "userPreferences/",
    "projects/*",
    "PAGE_VIEW",
    "MEDIA_GENERATION",
    "Dec 09 - 23:04",
]
print("\n== 2b. API route / event crumbs never predict (any Target domain)")
try:
    import config_caches_rules as ccr
except ModuleNotFoundError:
    ccr = None
for c in CRUMBS:
    test(f"proxy rejects crumb {c!r}", not hp.looks_like_user_prompt(c))
    if ccr is not None:
        test(f"wire/crumb gate {c!r}", ccr._is_api_route_or_event_crumb(c) or ccr._is_google_wire_blob(c))
if ccr is not None:
    chat_path = "/_/DynamiteWebUi/data/batchexecute?rpcids=uQwtvc"
    test(
        "Dynamite uQwtvc is not a chat submit",
        not ccr.is_batchexecute_chat_submit(chat_path, "f.req=" + json.dumps([[["uQwtvc", json.dumps(["dm/227nyaAAAAE"])]]])),
    )
    flow_path = "/_/AiSandboxAngularFrontend/data/batchexecute?rpcids=WuwhI"
    test(
        "Flow PAGE_VIEW batchexecute is not a chat submit",
        not ccr.is_batchexecute_chat_submit(flow_path, "f.req=" + json.dumps([[["WuwhI", json.dumps(["PAGE_VIEW"])]]])),
    )
for r in ("hiii", "how are u", "613002", "ok"):
    test(f"real send still kept {r!r}", hp.looks_like_user_prompt(r))
if ccr is not None:
    # Digits in SCREAMING_SNAKE = typed user text, not PAGE_VIEW-style analytics enums.
    test(
        "LIVECHK_1047_BRAVE is not an API crumb",
        not ccr._is_api_route_or_event_crumb("LIVECHK_1047_BRAVE"),
    )
    test(
        "PAGE_VIEW still an API crumb",
        ccr._is_api_route_or_event_crumb("PAGE_VIEW"),
    )
    chat_body = json.dumps({
        "action": "next",
        "messages": [{
            "id": "x",
            "author": {"role": "user"},
            "content": {"content_type": "text", "parts": ["LIVECHK_1047_BRAVE"]},
        }],
        "parent_message_id": "aaa",
        "model": "gpt-4o-mini",
    })
    test(
        "ChatGPT conversation keeps LIVECHK_1047_BRAVE",
        hp._should_intercept_extracted_prompt(
            "LIVECHK_1047_BRAVE",
            "/backend-api/f/conversation",
            chat_body,
            "chatgpt.com",
            host="chatgpt.com",
            raw_bytes=chat_body.encode(),
        ),
    )
    # Letter-only SCREAMING_SNAKE typed on a real chat Send must also stay (all browsers / AI sites).
    snake_body = json.dumps({
        "action": "next",
        "messages": [{
            "id": "x",
            "author": {"role": "user"},
            "content": {"content_type": "text", "parts": ["LIVECHK_ALL_BROWSERS"]},
        }],
        "parent_message_id": "aaa",
        "model": "gpt-4o-mini",
    })
    test(
        "Chat Send keeps letter-only LIVECHK_ALL_BROWSERS",
        hp._should_intercept_extracted_prompt(
            "LIVECHK_ALL_BROWSERS",
            "/backend-api/f/conversation",
            snake_body,
            "chatgpt.com",
            host="chatgpt.com",
            raw_bytes=snake_body.encode(),
        ),
    )
    test(
        "Claude chat path keeps SECRET_TOKEN_DEMO",
        hp._should_intercept_extracted_prompt(
            "SECRET_TOKEN_DEMO",
            "/api/organizations/x/chat_conversations/y/completion",
            json.dumps({"prompt": "SECRET_TOKEN_DEMO"}),
            "claude.ai",
            host="claude.ai",
            raw_bytes=json.dumps({"prompt": "SECRET_TOKEN_DEMO"}).encode(),
        ),
    )
    # Guest / Incognito ChatGPT — form POST /unauth-mweb/conversation/updates?lightweight_authenticated=0
    guest_form = (
        "conversationState=%7B%7D&messageMetadata=%7B%7D&prompt=INCOG_GUEST_MARKER"
        "&chatRequirementsToken=tok&oai-session-id=sess"
    )
    test(
        "unauth-mweb updates path is not ignore-listed",
        not ccr._path_has_ignore_pattern("/unauth-mweb/conversation/updates"),
    )
    test(
        "updates poll without prompt= is noise",
        hp.is_noise("/unauth-mweb/conversation/updates", "conversationState=%7B%7D&oai-session-id=sess"),
    )
    test(
        "updates Send with prompt= is not noise",
        not hp.is_noise("/unauth-mweb/conversation/updates", guest_form),
    )
    test(
        "guest unauth-mweb Send keeps INCOG_GUEST_MARKER",
        hp._should_intercept_extracted_prompt(
            "INCOG_GUEST_MARKER",
            "/unauth-mweb/conversation/updates?lightweight_authenticated=0",
            guest_form,
            "chatgpt.com",
            host="chatgpt.com",
            raw_bytes=guest_form.encode(),
        ),
    )
    extracted = hp.extract_prompt_universal(
        guest_form.encode(),
        "application/x-www-form-urlencoded",
        host="chatgpt.com",
        url="https://chatgpt.com/unauth-mweb/conversation/updates",
    )
    test(
        "form prompt= extracts INCOG_GUEST_MARKER",
        (extracted or "").strip() == "INCOG_GUEST_MARKER",
        repr(extracted),
    )

print("\n== 3. write_prompt_log skips PREDICT noise")
if not callable(getattr(ada, "write_prompt_log", None)):
    print("  [SKIP] write_prompt_log not on agent_desktop_apps")
else:
    logged: list[str] = []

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
if not callable(getattr(ada, "_strip_masked_residue", None)):
    print("  [SKIP] _strip_masked_residue not on agent_desktop_apps")
else:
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

print("\n== 6. Claude protobuf role crumbs never beat real Sends")
for role in ("user", "assistant", "system", "human", "model", "tool"):
    test(f"role token {role!r} is Claude wire noise", hp._is_claude_wire_noise(role))
    test(f"role token {role!r} not a user prompt", not hp.looks_like_user_prompt(role))
# Short / first Claude Sends must win over the role field "user" in the same frame.
picked_hi = hp._filter_and_pick_claude_prompt(
    ["user", "text/plain", "claude-sonnet-4-5", "Asia/Kolkata", "hi", "6aff0a01-1234-4abc-8def-0123456789ab"]
)
test("short hi wins over role user", picked_hi == "hi", repr(picked_hi))
picked_ok = hp._filter_and_pick_claude_prompt(["assistant", "user", "ok", "claude-3-5-sonnet"])
test("short ok wins over roles", picked_ok == "ok", repr(picked_ok))
# Newest string in the frame is the Send (first msg + follow-ups) — not older history.
picked_new = hp._filter_and_pick_claude_prompt(
    ["please summarize this long older history line for me", "user", "how are y"]
)
test("newest short Send wins over older history", picked_new == "how are y", repr(picked_new))
# Role-only frames must not invent a Prompt Log row.
picked_role_only = hp._filter_and_pick_claude_prompt(["user", "assistant", "text/plain"])
test("role-only frame yields no prompt", picked_role_only is None, repr(picked_role_only))
# Connect-RPC extract path with role + short prompt embedded.
V = getattr(hp, "_pb_put_varint", None)
if not callable(V):
    # helpers_prompts may not export encoder; build length-delimited UTF-8 runs instead.
    def _runs_body(parts: list[str]) -> bytes:
        return b"\x00".join(p.encode() for p in parts)

    body = _runs_body(["6aff0a01-1234-4abc-8def-0123456789ab", "user", "claude-sonnet-4-5", "hi there"])
else:
    def f_str(n, s):
        b = s.encode()
        return V((n << 3) | 2) + V(len(b)) + b

    def f_msg(n, m):
        return V((n << 3) | 2) + V(len(m)) + m

    inner = f_str(1, "hi there") + f_str(2, "claude-sonnet-4-5") + f_str(3, "user") + f_str(4, "Asia/Kolkata")
    body = f_str(1, "6aff0a01-1234-4abc-8def-0123456789ab") + f_msg(2, f_msg(1, inner))
got_rpc = hp.extract_connect_rpc_prompt(
    body,
    "application/proto",
    host="claude.ai",
    url="https://claude.ai/claudeai-rpc/anthropic.bard.api.v1alpha.ConversationService/PerformAction",
)
test("connect-rpc extract keeps typed prompt not role", (got_rpc or "").strip() == "hi there", repr(got_rpc))

print("\n== 7. Never skip real Sends: 1 letter through huge passages")
for one in ("a", "I", "1", "?", "!", "#", "ok", "hi"):
    test(f"keeps 1-char/short Send {one!r}", hp.looks_like_user_prompt(one))
    test(
        f"Claude pick keeps {one!r}",
        hp._filter_and_pick_claude_prompt(["user", "text/plain", one]) == one,
    )
_huge = ("please explain this passage in detail. " * 500).strip()
test(f"keeps huge passage ({len(_huge)} chars)", hp.looks_like_user_prompt(_huge))
test(
    "Claude pick keeps huge passage",
    hp._filter_and_pick_claude_prompt(["user", _huge]) == _huge,
)
# Still drop JSON crumbs — those are not typed prompts.
for crumb in ("]}", "},", "[]", "{}"):
    test(f"still rejects JSON crumb {crumb!r}", not hp.looks_like_user_prompt(crumb))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
