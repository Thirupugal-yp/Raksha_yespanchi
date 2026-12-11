#!/usr/bin/env python3
"""Site metadata in form bodies (model / chat_style / session ids) must never become a "prompt".

Regression: on deepai.org the Prompt Logs showed rows such as `image_generator`, `standard` and
`2.0 user_6eea5403-...` (and blocked the id as if the user had typed it). Only what the user actually
types and sends may be extracted; short typed Sends on unknown fields ("ok", "hi") must still work.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for sub in ("proxy", os.path.join("proxy", "gateway_proxy_parts"), "agent"):
    sys.path.insert(0, os.path.join(ROOT, sub))

import helpers_prompts as h  # noqa: E402

passed = failed = 0


def check(name, got, want):
    global passed, failed
    if got == want:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} | got={got!r} want={want!r}")


B = "----WebKitFormBoundaryAbCdEfGh1234"
UID = "2.0 user_6eea5403-18ff-43c8-8f12-aaaaaaaaaaaa"


def mp(fields):
    out = ""
    for k, v in fields:
        out += f'--{B}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
    return out + f"--{B}--\r\n"


print("multipart")
chat = [("chat_style", "chat"), ("chatHistory", '[{"role":"user","content":"hello"},{"role":"assistant","content":"hi"},{"role":"user","content":"how are you today"}]'), ("model", "standard"), ("session_uuid", UID)]
check("chat: latest typed turn only", h._extract_from_multipart(mp(chat)), "how are you today")
check("image request without text -> nothing", h._extract_from_multipart(mp([("chat_style", "image_generator"), ("model", "standard"), ("session_uuid", UID)])), None)
check("chat_style alone -> nothing", h._extract_from_multipart(mp([("chat_style", "image_generator")])), None)
check("session id alone -> nothing", h._extract_from_multipart(mp([("anything", UID)])), None)
check("short typed Send on text field", h._extract_from_multipart(mp([("text", "ok")])), "ok")
check("short typed Send on unknown field", h._extract_from_multipart(mp([("foo", "hi")])), "hi")
check("sentence beats metadata", h._extract_from_multipart(mp([("mode", "standard"), ("foo", "write a poem")])), "write a poem")

print("urlencoded")
check("metadata only -> nothing", h._extract_from_urlencoded("chat_style=image_generator&model=standard"), None)
check("sentence beats metadata", h._extract_from_urlencoded("chat_style=image_generator&sid=2.0+user_6eea&foo=hello+there"), "hello there")

print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
sys.exit(0 if failed == 0 else 1)
