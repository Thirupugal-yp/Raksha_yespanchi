#!/usr/bin/env python3
"""Prompt extraction across request shapes: the typed prompt is found, history/metadata never is.

Covers JSON key-name variants (queryText, humanInput, text_input ...), OpenAI/Gemini/Cohere shapes,
history replayed next to the new message, GraphQL variables with site-specific names, forms,
multipart, GET query strings, and bodies that carry only metadata (must yield nothing).
"""
import json
import os
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for sub in ("proxy", os.path.join("proxy", "gateway_proxy_parts"), "agent"):
    sys.path.insert(0, os.path.join(ROOT, sub))
import helpers_prompts as h  # noqa: E402

P = "explain quantum entanglement simply"
J = "application/json"
B = "----WebKitFormBoundaryAbCdEfGh1234"
MPCT = "multipart/form-data; boundary=" + B
UID = "2.0 user_6eea5403-18ff-43c8-8f12-aaaaaaaaaaaa"
HIST = [{"role": "user", "content": "old one"}, {"role": "assistant", "content": "ans"}]


def js(o):
    return json.dumps(o).encode()


def mp(fields):
    out = ""
    for k, v in fields:
        out += f'--{B}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
    return (out + f"--{B}--\r\n").encode()


cases = []  # (name, body, content_type, url, expected)


def add(n, body, ct=J, url="", want=P):
    cases.append((n, body, ct, url, want))


for k in ["prompt", "query", "q", "text", "message", "msg", "input", "inputs", "question", "user_input", "userInput",
          "utterance", "instruction", "task", "ask", "chat_message", "queryText", "human", "content", "user_message",
          "searchQuery", "humanInput", "promptText", "messageText", "text_input", "textInput", "sentence",
          "statement", "problem", "topic", "command", "cmd", "chatInput", "chat_input", "userPrompt", "user_prompt"]:
    add("json:" + k, js({k: P, "model": "standard", "session_id": "abc-123"}))
add("unknown key, natural sentence", js({"zzz": P, "model": "standard"}))
add("openai messages", js({"model": "gpt", "messages": [{"role": "system", "content": "be nice"}, {"role": "user", "content": P}]}))
add("openai parts", js({"messages": [{"role": "user", "content": [{"type": "text", "text": P}]}]}))
add("gemini contents", js({"contents": [{"role": "user", "parts": [{"text": P}]}]}))
add("history: messages array, last user wins", js({"messages": HIST + [{"role": "user", "content": P}]}))
add("cohere message + chat_history", js({"message": P, "chat_history": HIST}))
add("prompt + history", js({"prompt": P, "history": HIST}))
add("history before prompt", js({"history": HIST, "prompt": P}))
add("input + conversation", js({"input": P, "conversation": HIST}))
add("history only (site replays chat)", js({"chatHistory": HIST + [{"role": "user", "content": P}]}))
add("graphql unknown variable name", js({"query": "mutation($i:String!){send(input:$i){id}}", "variables": {"i": P}}))
add("graphql known variable", js({"query": "mutation($m:String!){send(m:$m){id}}", "variables": {"message": P}}))
add("form chatHistory", mp([("chat_style", "chat"), ("chatHistory", json.dumps([{"role": "user", "content": P}])), ("model", "standard")]), MPCT)
add("multipart unknown field", mp([("zzz", P), ("model", "standard")]), MPCT)
add("urlencoded prompt", urllib.parse.urlencode({"prompt": P, "lang": "en"}).encode(), "application/x-www-form-urlencoded")
add("urlencoded unknown", urllib.parse.urlencode({"zzz": P, "lang": "en"}).encode(), "application/x-www-form-urlencoded")
add("urlencoded json field", urllib.parse.urlencode({"payload": json.dumps({"message": P})}).encode(), "application/x-www-form-urlencoded")
add("plain text", P.encode(), "text/plain")
add("GET q", b"", "", "https://x.ai/search?q=" + urllib.parse.quote(P))
add("GET prompt", b"", "", "https://x.ai/api/chat?prompt=" + urllib.parse.quote(P))
add("ndjson", json.dumps({"role": "user", "content": P}).encode(), "application/x-ndjson")
add("jsonrpc mcp", js({"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "ask", "arguments": {"question": P}}}))
add("short ok", js({"prompt": "ok"}), want="ok")
add("short hi", js({"message": "hi"}), want="hi")
add("metadata only", js({"model": "standard", "chat_style": "image_generator", "session": UID}), want=None)
add("metadata only (camel)", js({"modelName": "standard", "chatStyle": "image_generator", "sessionId": UID, "locale": "en-US"}), want=None)
add("empty prompt", js({"prompt": ""}), want=None)

passed = failed = 0
for n, body, ct, url, want in cases:
    try:
        got = h.extract_prompt_universal(body, ct, "x.ai", url)
    except Exception as e:  # noqa: BLE001
        got = "EXC " + repr(e)
    ok = got == want or (want == P and bool(got) and P in got)
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"  [FAIL] {n} | got={got!r} want={want!r}")
print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
sys.exit(0 if failed == 0 else 1)
