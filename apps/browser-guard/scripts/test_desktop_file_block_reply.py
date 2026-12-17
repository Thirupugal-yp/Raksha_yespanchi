#!/usr/bin/env python3
"""A blocked file shows "Blocked: <name>" inside the chat of the desktop apps, as on websites.

Wire shapes were captured from the live ChatGPT (Codex) and Microsoft 365 Copilot Mac apps.
Run: .venv-guard/bin/python scripts/test_desktop_file_block_reply.py
"""
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-desktopblk-")
for _k in ("HOME", "APPDATA", "LOCALAPPDATA"):
    os.environ[_k] = TMP
if not os.environ.get("GATEWAY_GUARD_CODE_DIR"):
    shutil.copytree(BG / "proxy" / "gateway_proxy_parts", Path(TMP) / "src" / "gateway_proxy_parts",
                    ignore=shutil.ignore_patterns("*.enc", "__pycache__"))
    os.environ["GATEWAY_GUARD_CODE_DIR"] = str(Path(TMP) / "src")

copies: dict = {}
busy = {"left": 0, "delay": 0.0}
lock = threading.Lock()


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        status = 200
        if self.path.endswith("/intercept-file"):
            time.sleep(busy["delay"])
            with lock:
                if busy["left"] > 0:
                    busy["left"] -= 1
                    status = 503
                else:
                    m = re.search(rb'name="file"; filename="([^"]+)"\r\n[^\r]*\r\n\r\n', body)
                    if m:
                        copies[m.group(1).decode()] = len(body)
        b = b'{"ok": true, "allowed": true, "action": "Allowed"}'
        self.send_response(status)
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    do_GET = do_POST = _reply


srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["GATEWAY_BACKEND_URL"] = os.environ["SERVER_DOMAIN"] = URL
os.chdir(TMP)
Path(TMP, "gateway_guard_config.json").write_text(json.dumps({"backend_url": URL, "guard_secret": "test"}))
sys.path.insert(0, str(BG / "agent"))
_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(BG / "proxy" / "browser_ai_proxy.py"))
ra = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = ra
_spec.loader.exec_module(ra)
for _m in list(sys.modules.values()):
    if getattr(_m, "GATEWAY_BACKEND_URL", None) not in (None, URL) and str(BG) in str(getattr(_m, "__file__", "") or ""):
        _m.GATEWAY_BACKEND_URL = URL
assert ra.GATEWAY_BACKEND_URL == URL, ra.GATEWAY_BACKEND_URL
from mitmproxy.test import tflow, tutils  # noqa: E402

failed = 0


def check(name, ok, detail=""):
    global failed
    failed += 0 if ok else 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else detail}")


RULE = [{"id": "r1", "name": "Pin", "pattern": "p", "action": "BLOCK", "warning_message": "no pin",
         "regex": re.compile(r"(?:^|\D)[1-9]\d{5}(?:\D|$)")}]
ra.get_guard_rules = lambda *a, **k: RULE
ra.detect_target = lambda host, *a, **k: (True, "chatgpt.com" if "chatgpt" in host else "oaiusercontent.com", "ChatGPT")
icept = ra.BrowserAIInterceptor()


def req(method, host, path, raw, ct):
    f = tflow.tflow(req=tutils.treq(method=method.encode(), scheme=b"https", host=host, port=443, authority=host.encode(),
                                    path=path.encode(), content=raw))
    for k, v in {"host": host, "content-type": ct, "content-length": str(len(raw)), "origin": "https://chatgpt.com",
                 "referer": "https://chatgpt.com/", "user-agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36"}.items():
        f.request.headers[k] = v
    icept.request(f)
    return f


def send(files, n):
    """files: [(name, bytes, mime)] -> (blocked, seconds the Send itself took)"""
    ra.clear_domain_upload_caches("chatgpt.com")
    with lock:
        copies.clear()
    atts = []
    for i, (name, raw, mime) in enumerate(files):
        fid = f"{n:08d}-{i:04d}-8211-905e-f3150b442c40"
        req("POST", "chatgpt.com", "/backend-api/files",
            json.dumps({"file_name": name, "file_size": len(raw), "use_case": "my_files"}).encode(), "application/json")
        req("PUT", "sdmntpr.oaiusercontent.com", f"/files/{fid}/raw?sig=x", raw, mime)
        atts.append({"id": "file_" + fid.replace("-", ""), "name": name, "size": len(raw), "mime_type": mime})
    body = {"action": "next", "messages": [{"id": f"m{n}", "author": {"role": "user"},
            "content": {"content_type": "text", "parts": [f"please read batch {n}"]}, "metadata": {"attachments": atts}}]}
    t0 = time.time()
    f = req("POST", "chatgpt.com", "/backend-api/f/conversation", json.dumps(body).encode(), "application/json")
    return f.response is not None, time.time() - t0


def wait_copies(n, limit, prefix=""):
    """Copies of THIS batch (an earlier batch may still be posting in the background)."""
    def have():
        with lock:
            return sum(1 for k in copies if k.startswith(prefix))

    end = time.time() + limit
    while have() < n and time.time() < end:
        time.sleep(0.2)
    return have()



import contextlib
import io
import uuid

PIN, CLEAN = Path(TMP, "pin.txt"), Path(TMP, "clean.txt")
PIN.write_text("customer pin is 613002 please check\n")
CLEAN.write_text("team notes for the weekly sync\n")
CONFIG = {"type": "configuration_update", "reasoning": {"effort": "xhigh"}}
STEP = [{"type": "function_call", "name": "x", "arguments": "{}", "call_id": "1"},
        {"type": "function_call_output", "call_id": "1", "output": "done"}]


def turn(path, tail=()):
    text = f"\n# Files mentioned by the user:\n\n## {path.name}: {path}\n\n## My request:\nsay ok {uuid.uuid4().hex[:5]}\n"
    items = [{"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "rules " * 200}]},
             {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}, *tail]
    return {"model": "m", "stream": True, "input": items}


def http(body):
    ra.clear_domain_upload_caches("chatgpt.com")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        f = req("POST", "chatgpt.com", "/backend-api/codex/responses", json.dumps(body).encode(), "application/json")
    return f, buf.getvalue()


print("== 1. ChatGPT app over HTTP")
for label, tail in (("plain", ()), ("control item after the message", (CONFIG,)),
                    ("developer note after the message", ({"type": "message", "role": "developer", "content": []}, CONFIG))):
    f, out = http(turn(PIN, tail))
    body = f.response.content.decode() if f.response else ""
    check(f"PIN file is blocked and named in the chat ({label})", "response.completed" in body and "pin.txt" in body, out[-400:])
f, out = http(turn(CLEAN, (CONFIG,)))
check("clean file is sent and logged", f.response is None and "clean.txt" in out, out[-400:])
f, out = http(turn(PIN, (*STEP, CONFIG)))
check("agent step is not a new Send", f.response is None and "FILE SEND LOG" not in out, out[-400:])

print("== 2. ChatGPT app over WebSocket")
frame = json.dumps({"type": "response.create", **turn(PIN, (CONFIG,))})
check("recognised", ra._is_responses_api_ws("/backend-api/codex/responses", frame))
check("other sockets are not", not ra._is_responses_api_ws("/c/api/chat", '{"event":"send"}'))
ev = [json.loads(x) for x in ra._ws_frames_responses("Blocked:\n- pin.txt", frame)]
check("one finished turn with the text", ev[0]["type"] == "response.created" and ev[-1]["type"] == "response.completed"
      and ev[-1]["response"]["output"][0]["content"][0]["text"].endswith("pin.txt"))
check("no invented response id", ev[-1]["response"]["id"] == "")
check("prompt block finishes without text", ra._ws_frames_responses("x", frame, with_message=False)[-1].find(b'"output": []') > 0)

print("== 3. Copilot app hub")
rid = uuid.uuid4().hex
ask = json.dumps({"type": 4, "target": "chat", "invocationId": "0", "arguments": [
    {"source": "officedesktop", "sessionId": "s1", "requestId": rid, "message": {"author": "user", "text": "say ok", "requestId": rid}}]}) + "\x1e"
recs = [json.loads(x.rstrip(b"\x1e")) for x in ra._ws_frames_copilot_turn("Blocked:\n- pin.txt", ask, "/m365Copilot/Chathub/x?ConversationId=c1")]
bot = recs[1]["item"]["messages"][1]
check("update, item, completion", [r["type"] for r in recs] == [1, 2, 3])
check("answers this request", recs[0]["arguments"][0]["requestId"] == rid == bot["requestId"] and recs[2]["invocationId"] == "0")
check("turn is complete with the text", bot["turnState"] == "Completed" and bot["text"].endswith("pin.txt") and bot["messageId"])
check("other SignalR sites keep their own frames", ra._ws_frames_copilot_turn("x", '{"type":1,"target":"send","arguments":[{}]}\x1e') == [])

print("== 4. Gemini app: Send is not visible, so the upload is checked")
proc = {"name": "gemini"}
ra._process_name_for_local_port = lambda port: proc["name"]
ra.detect_target = lambda host, *a, **k: (True, "clients6.google.com", "Gemini")


def goog(uid, raw, cmd="upload, finalize", offset=0, headers=()):
    f = tflow.tflow(req=tutils.treq(method=b"POST", scheme=b"https", host="push.clients6.google.com", port=443,
                                    authority=b"push.clients6.google.com",
                                    path=f"/upload/?upload_id={uid}&upload_protocol=resumable".encode(), content=raw))
    for k, v in {"host": "push.clients6.google.com", "content-type": "application/octet-stream", "x-goog-upload-command": cmd,
                 "x-goog-upload-offset": str(offset), "content-length": str(len(raw)), **dict(headers)}.items():
        f.request.headers[k] = v
    f.client_conn.peername = ("127.0.0.1", 50000)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        icept.request(f)
    return f, out.getvalue()


goog("a0", b"", "start", 0, {"x-goog-upload-file-name": "salary.txt"}.items())
f, out = goog("a1", PIN.read_bytes())
check("PIN file is refused and named", f.response is not None and f.response.status_code == 403 and "salary.txt" in out, out[-400:])
check("client is told not to retry", f.response is not None and f.response.headers.get("x-goog-upload-status") == "final")
f, out = goog("a2", CLEAN.read_bytes())
check("clean file is uploaded", f.response is None, out[-400:])
big = (b"team notes for the weekly sync\n" * 9000) + b"pin is 613"
f1, _ = goog("a3", big, "upload", 0)
f2, out = goog("a3", b"002 ok\n", "upload, finalize", len(big))
check("PIN split across two pieces is found", f1.response is None and f2.response is not None, out[-400:])
f, out = goog("a4", b"later piece", "upload, finalize", 5000)
check("a missing first piece is not called clean", f.response is not None, out[-400:])
proc["name"] = "google chrome"
f, out = goog("a5", PIN.read_bytes())
check("Gemini in a browser refuses the upload like the app", f.response is not None and f.response.status_code == 403, out[-400:])

print("== 5. an app that rejected the certificate is checked again after a restart")
from types import SimpleNamespace as NS  # noqa: E402

owner = {"pid": 11}
proc["name"] = "claude helper"
ra.process_id_for_local_port = lambda port: owner["pid"]


def hello(port):
    c = NS(sni="claude.ai", peername=("127.0.0.1", port), error="client does not trust the proxy's certificate")
    return NS(conn=c, context=NS(client=c), client_hello=NS(sni="claude.ai"))


with contextlib.redirect_stdout(io.StringIO()):
    for p in (1, 2, 3):
        ra._untrusted_passthrough(hello(p))
        ra._tls_failed_client(hello(p))
check("the running app keeps working", ra._untrusted_passthrough(hello(4)))
owner["pid"] = 22
check("the restarted app is checked", not ra._untrusted_passthrough(hello(5)))

print("== 6. Claude app uses the claude.ai wire")
ra.detect_target = lambda host, *a, **k: (True, "claude.ai", "Claude")
ra.clear_domain_upload_caches("claude.ai")
b = "----X"
org = "/api/organizations/566fc6dd-5f00-45a9-a30a-4e82cfa70176"
ua = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Claude/1.2 Chrome/140.0 Electron/38.0 Safari/537.36"


def claude(path, raw, ct):
    f = tflow.tflow(req=tutils.treq(method=b"POST", scheme=b"https", host="claude.ai", port=443, authority=b"claude.ai",
                                    path=(org + path).encode(), content=raw))
    for k, v in {"host": "claude.ai", "content-type": ct, "content-length": str(len(raw)), "user-agent": ua,
                 "accept": "text/event-stream"}.items():
        f.request.headers[k] = v
    f.client_conn.peername = ("127.0.0.1", 50001)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        icept.request(f)
    return f, out.getvalue()


claude("/conversations/43fd7c28-d3f6-4365-a874-ff2ac5ead7df/wiggle/upload-file",
       f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="pin.txt"\r\nContent-Type: text/plain\r\n\r\n'.encode()
       + PIN.read_bytes() + f"\r\n--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}")
f, out = claude("/chat_conversations/43fd7c28-d3f6-4365-a874-ff2ac5ead7df/completion",
                json.dumps({"prompt": "just say ok", "attachments": [], "files": [str(uuid.uuid4())], "model": "m"}).encode(), "application/json")
body = f.response.content.decode() if f.response else ""
check("PIN file is blocked and named in the chat", "pin.txt" in body and "message_stop" in body and "| desktop |" in out, out[-500:])

print("FAILED" if failed else "ALL PASS", failed, flush=True)
os._exit(1 if failed else 0)
