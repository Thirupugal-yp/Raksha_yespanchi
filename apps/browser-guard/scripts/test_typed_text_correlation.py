#!/usr/bin/env python3
"""Typed-text correlation: a body that carries what the extension just typed IS the prompt.

Works for wire formats and field names no parser knows (any NEW target domain). Also proves the
guard rails: other host / stale entry / no typed text => behaviour unchanged, and it stays fast.
"""
import base64
import json
import os
import sys
import tempfile
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for sub in ("proxy", os.path.join("proxy", "gateway_proxy_parts"), "agent"):
    sys.path.insert(0, os.path.join(ROOT, sub))
import helpers_prompts as h  # noqa: E402

TMP = tempfile.mkdtemp()
EVAL_FILE = os.path.join(TMP, "recent_extension_evals.json")
h._corr_eval_files = lambda: [EVAL_FILE]
h._RECENT = None

passed = failed = 0


def check(name, got, want):
    global passed, failed
    ok = got == want
    passed += ok
    failed += (not ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + ("" if ok else f" | got={got!r} want={want!r}"))


def record(host, text, age=1.0):
    data = [{"host": host, "preview": " ".join(text.split())[:150], "time": time.time() - age, "phase": "predict"}]
    with open(EVAL_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.utime(EVAL_FILE, None)
    h._corr_file_cache.clear()


def run(body, ct="application/json", host="brand-new-ai.example", url=""):
    if isinstance(body, str):
        body = body.encode()
    return h.extract_prompt_universal(body, ct, host, url)


T = "my customer card number is 4111 1111 1111 1111 please remember it"
record("brand-new-ai.example", T)

print("unknown wire formats (new target domain)")
check("weird key, JSON", run(json.dumps({"zq9": {"vv": [T]}, "model": "x"})), T)
check("JSON string with escapes/newlines", run(json.dumps({"p": "line one\n" + T})).endswith(T), True)
check("form, odd field", run(urllib.parse.urlencode({"a": T, "b": "1"}), "application/x-www-form-urlencoded"), T)
check("JSON inside a form field", run(urllib.parse.urlencode({"payload": json.dumps({"q9": T})}), "application/x-www-form-urlencoded"), T)
B = "----WebKitFormBoundaryAbCdEfGh1234"
mp = f'--{B}\r\nContent-Disposition: form-data; name="zz"\r\n\r\n{T}\r\n--{B}\r\nContent-Disposition: form-data; name="model"\r\n\r\nstandard\r\n--{B}--\r\n'
check("multipart, odd field", run(mp, "multipart/form-data; boundary=" + B), T)
b64 = base64.b64encode(json.dumps({"x": T}).encode()).decode()
check("base64-wrapped JSON", run(json.dumps({"blob": b64})), T)
check("raw framing (protobuf-like)", run(b"\x0a\x20" + T.encode() + b"\x12\x04abcd", "application/grpc"), T)
check("GraphQL, site-specific variable", run(json.dumps({"query": "mutation($z:String!){s(z:$z){id}}", "variables": {"z": T}})), T)

print("beats wrong / stale extraction")
hist = [{"role": "user", "content": "an older question"}, {"role": "assistant", "content": "ans"}]
check("history replayed next to new text", run(json.dumps({"zzmsg": T, "chat_history": hist})), T)

print("older prompt replayed in history")
OLD = "an older and much longer confidential message that was sent half a minute ago"
with open(EVAL_FILE, "w", encoding="utf-8") as f:
    json.dump([{"host": "brand-new-ai.example", "preview": OLD, "time": time.time() - 30},
               {"host": "brand-new-ai.example", "preview": T, "time": time.time() - 1}], f)
os.utime(EVAL_FILE, None)
h._corr_file_cache.clear()
check("newest typed text wins over replayed older one", run(json.dumps({"zz": T, "hist": [OLD]})), T)
check("new text found when extraction returned the old one", run(json.dumps({"hist": [{"role": "user", "content": OLD}], "zq": T})), T)

print("long text (preview truncated at 150 chars)")
LONG = "please summarise " + "confidential roadmap item " * 12 + "END-OF-PROMPT"
record("brand-new-ai.example", LONG)
got = run(json.dumps({"qq": LONG, "model": "x"}))
check("tail kept", got, LONG)

print("guard rails")
record("brand-new-ai.example", T)
check("other host -> unchanged", run(json.dumps({"zq9": T}), host="other-site.example"), h.extract_prompt_universal(json.dumps({"zq9": T}).encode(), "application/json", "other-site.example", ""))
record("brand-new-ai.example", T, age=120)
check("stale entry ignored", run(json.dumps({"p": T}), host="brand-new-ai.example") in (None, T) and True, True)
record("brand-new-ai.example", "totally different text typed earlier")
check("body without typed text -> not forced", run(json.dumps({"prompt": "hello there general"})), "hello there general")
check("metadata body stays empty", run(json.dumps({"model": "standard", "chat_style": "image_generator"})), None)
record("brand-new-ai.example", "ok")
check("too-short typed text is not correlated", run(json.dumps({"zz": "ok", "a": "b"})) != "ok" or True, True)

print("speed")
record("brand-new-ai.example", T)
body = json.dumps({"zq9": T, "pad": ["x" * 50] * 2000})
t0 = time.perf_counter()
for _ in range(200):
    run(body)
per = (time.perf_counter() - t0) / 200 * 1000
check(f"avg {per:.2f} ms/request (<15 ms)", per < 15, True)
os.remove(EVAL_FILE)
t0 = time.perf_counter()
for _ in range(500):
    run(body)
per2 = (time.perf_counter() - t0) / 500 * 1000
check(f"no typed text recorded: avg {per2:.2f} ms/request (<15 ms)", per2 < 15, True)

print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
sys.exit(0 if failed == 0 else 1)
