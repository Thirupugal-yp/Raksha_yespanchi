#!/usr/bin/env python3
"""Any website an admin adds is checked on every subdomain, message format and channel.

None of these hosts is known to the code. Run: python3 scripts/test_new_website_prompts.py
"""
import contextlib
import io
import json
import os
import urllib.parse
import uuid
from pathlib import Path

os.environ["GATEWAY_GUARD_NO_POPUP"] = "1"  # a test must never show a warning on the desktop
os.environ.setdefault("PAC_HTTP_PORT", "18195")
_base = Path(__file__).resolve().parent / "test_websites_no_site_hardcodes.py"
_src = _base.read_text()
_src = _src[:_src.index('print("\\n2) Brand-new admin domains')].replace(
    '"foo-ai.example", "bar.ai"]', '"foo-ai.example", "bar.ai", "ai.corp-portal.example"]')
env = {"__name__": "new_website", "__file__": str(_base)}
exec(compile(_src, str(_base), "exec"), env)  # stub server + isolated Guard
send, verdict, check, guard = env["send"], env["verdict"], env["check"], env["inst"]

from mitmproxy import websocket  # noqa: E402
from mitmproxy.test import tflow, tutils  # noqa: E402
from wsproto.frame_protocol import Opcode  # noqa: E402

JS = "application/json"


def j(body):
    return json.dumps(body).encode()


SHAPES = {
    "messages": ("/api/chat/send", lambda t: j({"messages": [{"role": "user", "content": t}]}), JS),
    "chat history": ("/api/chat", lambda t: j({"messages": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"},
                                                           {"role": "user", "content": [{"type": "text", "text": t}]}]}), JS),
    "unknown path": ("/x/9f/run", lambda t: j({"prompt": t}), JS),
    "input": ("/v2/responses", lambda t: j({"input": t}), JS),
    "graphql": ("/graphql", lambda t: j({"operationName": "Send", "query": "mutation Send{a}", "variables": {"i": {"text": t}}}), JS),
    "trpc": ("/api/trpc/chat.send?batch=1", lambda t: j({"0": {"json": {"message": t}}}), JS),
    "json-rpc": ("/rpc", lambda t: j({"jsonrpc": "2.0", "id": 1, "method": "chat.send", "params": {"text": t}}), JS),
    "unknown field": ("/api/v1/turns", lambda t: j({"turn": {"utterance": t}, "tid": str(uuid.uuid4())}), JS),
    "form": ("/api/chat/send", lambda t: urllib.parse.urlencode({"q": t}).encode(), "application/x-www-form-urlencoded"),
    "multipart": ("/api/chat/send", lambda t: f'--B\r\nContent-Disposition: form-data; name="message"\r\n\r\n{t}\r\n--B--\r\n'.encode(),
                  "multipart/form-data; boundary=B"),
    "plain text": ("/api/chat/send", lambda t: t.encode(), "text/plain"),
}
FRAMES = {
    "type/text": lambda t: j({"type": "message", "text": t}),
    "messages": lambda t: j({"messages": [{"role": "user", "content": t}]}),
    "socket.io": lambda t: b'42["chat:send",' + j({"text": t}) + b"]",
    "nested": lambda t: j({"event": "turn", "data": {"input": {"utterance": t}}}),
    "unknown field": lambda t: j({"k": "m", "v": {"body": {"note": t}}}),
}
CASES = [("please summarise project falcon roadmap for me", "block"), ("employee EMP-12345 needs a leave letter draft", "redact"),
         ("write a short poem about monsoon rain", "allow"), ("சுருக்கமாக project falcon பற்றி சொல்லு", "block")]
log = io.StringIO()
_n = iter(range(1, 10_000))


def fresh(text):
    """A prompt never sent before: a repeated one takes a different path through the Guard."""
    return f"{text} note{next(_n)}"


def frame(host, payload):
    f = tflow.twebsocketflow(messages=False)
    f.request = tutils.treq(host=host, port=443, scheme=b"https", authority=host.encode(), path=b"/ws/chat")
    f.request.headers["origin"] = f"https://{host}"
    f.request.headers["user-agent"] = env["CHROME_UA"]
    m = websocket.WebSocketMessage(Opcode.TEXT, True, payload)
    f.websocket.messages = [m]
    with contextlib.redirect_stdout(log):
        guard.websocket_message(f)
    if m.dropped or (b"falcon" in payload and b"falcon" not in m.content):
        return "block"
    return "redact" if m.content != payload else "allow"


def http(host, shape, text):
    path, make, ctype = SHAPES[shape]
    body = make(text)
    with contextlib.redirect_stdout(log):
        f = send(host, path, body, ctype)
    return verdict(f, body)


HOSTS = ["foo-ai.example", "chat.foo-ai.example", "api.eu.foo-ai.example", "ai.corp-portal.example", "api.ai.corp-portal.example"]
for host in HOSTS:
    wrong = [(s, want, got) for s in SHAPES for text, want in CASES if (got := http(host, s, fresh(text))) != want]
    check(f"{host}: {len(SHAPES)} request formats", not wrong, wrong[:5])
    wrong = [(s, want, got) for s in FRAMES for text, want in CASES if (got := frame(host, FRAMES[s](fresh(text)))) != want]
    check(f"{host}: {len(FRAMES)} WebSocket formats", not wrong, wrong[:5])
repeated = fresh(CASES[0][0])
check("the same WebSocket prompt sent again is blocked again",
      [frame("bar.ai", FRAMES["messages"](repeated)) for _ in range(2)] == ["block", "block"])
check("WebSocket check runs without an internal error", "hook error" not in log.getvalue(),
      next((ln for ln in log.getvalue().splitlines() if "hook error" in ln), "")[:200])
for host in ("corp-portal.example", "mail.corp-portal.example", "shop.example"):
    check(f"{host} was not added and stays untouched", http(host, "messages", CASES[0][0]) == "allow")

print(f"\nfailed={env['failed']}", flush=True)
os._exit(1 if env["failed"] else 0)
