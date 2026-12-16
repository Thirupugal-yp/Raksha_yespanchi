#!/usr/bin/env python3
"""Uploads of any size are read by Guard, and a missed one never borrows an older file.

1. Through a REAL mitmproxy with the worker's options (stream_large_bodies=1m): a body over
   1 MB used to be streamed past Guard unread, so the Send failed as "content not captured".
2. A large binary upload is cached at once (no prompt search inside file bytes).
3. A missed upload is not judged with the previous file's name / disk copy.
4. A tiny extensionless file is kept.

Run: .venv-guard/bin/python scripts/test_large_upload_captured.py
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
TMP = tempfile.mkdtemp(prefix="guard-bigupload-")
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



import asyncio
import contextlib
import http.client
import io
import uuid

RULE = [{"id": "r1", "name": "Pin", "pattern": "p", "action": "BLOCK", "warning_message": "no pin",
         "regex": re.compile(r"(?:^|\D)[1-9]\d{5}(?:\D|$)")}]
ra.get_guard_rules = lambda *a, **k: RULE
SITE = "claude.ai"
ra.detect_target = lambda host, *a, **k: (("claude.ai" in (host or "") or host == "localhost"), SITE, "Claude")
icept = ra.BrowserAIInterceptor()
ORG = "/api/organizations/566fc6dd-5f00-45a9-a30a-4e82cfa70176"
UP = ORG + "/conversations/43fd7c28-d3f6-4365-a874-ff2ac5ead7df/wiggle/upload-file"
CHAT = ORG + "/chat_conversations/43fd7c28-d3f6-4365-a874-ff2ac5ead7df/completion"


def multipart(name, raw, mime):
    b = "----WebKitFormBoundaryX"
    return (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f"Content-Type: {mime}\r\n\r\n").encode() + raw + f"\r\n--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def req(path, raw, ct):
    f = tflow.tflow(req=tutils.treq(method=b"POST", scheme=b"https", host=SITE, port=443, authority=SITE.encode(),
                                    path=path.encode(), content=raw))
    for k, v in {"host": SITE, "content-type": ct, "content-length": str(len(raw)), "origin": "https://claude.ai",
                 "referer": "https://claude.ai/new", "user-agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36"}.items():
        f.request.headers[k] = v
    icept.requestheaders(f)
    if not f.request.stream:
        icept.request(f)
    return f


def chat(prompt="please look at this"):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        f = req(CHAT, json.dumps({"prompt": prompt + " " + uuid.uuid4().hex[:5], "attachments": [],
                                  "files": [str(uuid.uuid4())], "model": "m"}).encode(), "application/json")
    return f, buf.getvalue()


def queued():
    return {e.get("file_name"): len(e.get("raw_bytes") or b"") for q in ra._UPLOAD_FILE_QUEUES.values() for e in q}


print("== 1. real mitmproxy, worker options")


class Up(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        if self.headers.get("transfer-encoding", "").lower() == "chunked":
            while (n := int(self.rfile.readline().strip() or b"0", 16)):
                self.rfile.read(n + 2)
            self.rfile.readline()
        left = int(self.headers.get("content-length") or 0)
        while left > 0:
            left -= len(self.rfile.read(min(left, 1 << 20)))
        self.send_response(200)
        self.send_header("content-length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
import socket  # noqa: E402

with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    PORT = _s.getsockname()[1]
seen: list = []


class Probe:
    def requestheaders(self, flow):
        flow.metadata["streamed"] = bool(flow.request.stream)

    def request(self, flow):
        seen.append((flow.request.path, bool(flow.request.stream), len(flow.request.raw_content or b"")))


def proxy():
    from mitmproxy.options import Options
    from mitmproxy.tools.dump import DumpMaster

    async def go():
        m = DumpMaster(Options(listen_host="127.0.0.1", listen_port=PORT, confdir=TMP), with_termlog=False, with_dumper=False)
        m.options.update(stream_large_bodies="1m", connection_strategy="lazy")
        m.addons.add(ra.addons[0], Probe())
        await m.run()

    asyncio.run(go())


threading.Thread(target=proxy, daemon=True).start()
for _ in range(100):
    with contextlib.suppress(OSError):
        socket.create_connection(("127.0.0.1", PORT), 0.2).close()
        break
    time.sleep(0.1)


def via_proxy(path, body, ct, chunked=False):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    url = f"http://localhost:{up.server_address[1]}{path}"
    if chunked:
        c.request("POST", url, body=(body[i:i + 65536] for i in range(0, len(body), 65536)),
                  headers={"content-type": ct}, encode_chunked=True)
    else:
        c.request("POST", url, body=body, headers={"content-type": ct})
    return c.getresponse().status


big = os.urandom(5 * 1024 * 1024)
for label, chunked, path in (("content-length", False, UP), ("chunked", True, UP), ("unknown URL name", False, ORG + "/objects")):
    seen.clear()
    ra.clear_domain_upload_caches(SITE)
    body, ct = multipart("folder.zip", big, "application/zip")
    st = via_proxy(path, body, ct, chunked)
    check(f"5 MB upload read in full ({label})", st == 200 and seen and not seen[0][1] and seen[0][2] == len(body),
          f"status={st} seen={seen}")
    check(f"5 MB upload cached for the Send ({label})", queued().get("folder.zip") == len(big), queued())

print("== 1b. Send waits for uploads that are still running")


def slow_upload(name, raw, secs, abort=False):
    body, ct = multipart(name, raw, "application/zip")
    s = socket.create_connection(("127.0.0.1", PORT))
    s.sendall((f"POST http://localhost:{up.server_address[1]}{UP} HTTP/1.1\r\nhost: localhost\r\ncontent-type: {ct}\r\n"
               f"content-length: {len(body)}\r\n\r\n").encode())
    step = len(body) // 10 + 1
    for i in range(0, len(body), step):
        if abort and i > step:
            s.close()
            return
        s.sendall(body[i:i + step])
        time.sleep(secs / 10)
    s.recv(100)
    s.close()


ra.clear_domain_upload_caches(SITE)
ts = [threading.Thread(target=slow_upload, args=(f"part{i}.zip", os.urandom(3 << 20), 9)) for i in range(3)]
[t.start() for t in ts]
time.sleep(1)
buf = io.StringIO()
t0 = time.time()
with contextlib.redirect_stdout(buf):
    f = req(CHAT, json.dumps({"prompt": "three slow files", "attachments": [], "files": [str(uuid.uuid4()) for _ in range(3)],
                              "model": "m"}).encode(), "application/json")
took = time.time() - t0
[t.join() for t in ts]
check("Send waited past 5 s and all 3 slow files were checked", f.response is None and took > 6
      and all(f"part{i}.zip" in buf.getvalue() for i in range(3)), f"{took:.1f}s {buf.getvalue()[-500:]}")
ra.clear_domain_upload_caches(SITE)
slow_upload("gone.zip", os.urandom(3 << 20), 1, abort=True)
time.sleep(1)
t0 = time.time()
f, out = chat("cancelled")
check("a cancelled upload does not hold the Send", f.response is not None and time.time() - t0 < 9, f"{time.time() - t0:.1f}s")

print("== 2. speed")
ra.clear_domain_upload_caches(SITE)
body, ct = multipart("folder.zip", os.urandom(20 * 1024 * 1024), "application/zip")
t0 = time.time()
req(UP, body, ct)
took = time.time() - t0
check("20 MB zip is cached within 3 s", "folder.zip" in queued() and took < 3, f"{took:.1f}s {queued()}")

print("== 3. missed upload never borrows the previous file")
ra.clear_domain_upload_caches(SITE)
desk = Path(TMP, "Desktop")
desk.mkdir(exist_ok=True)
(desk / "old shot.txt").write_text("my pin 613002 here, an older file\n" * 3)
body, ct = multipart("old shot.txt", (desk / "old shot.txt").read_bytes(), "text/plain")
req(UP, body, ct)
f, out = chat("first")
check("first file is blocked by its own content", f.response is not None and "old shot.txt" in out, out[-400:])
f, out = chat("second")
out = "\n".join(ln for ln in out.splitlines() if "UPLOAD VERDICT" not in ln)  # first file's background verdict
check("second Send (bytes missed) does not name or load the old file",
      f.response is not None and "old shot.txt" not in out and "hydrated" not in out, out[-600:])
check("user is told what to do", "attach it again" in ra.FILE_NOT_READ_MESSAGE)

print("== 4. tiny extensionless file")
ra.clear_domain_upload_caches(SITE)
body, ct = multipart("noext", b"hello world text, a clean note", "application/octet-stream")
req(UP, body, ct)
f, out = chat("tiny")
check("clean tiny file is sent", f.response is None, out[-400:])
body, ct = multipart("noext", b"the pin is 613002 ok", "application/octet-stream")
req(UP, body, ct)
f, out = chat("tiny pin")
check("tiny file with a Pin is blocked", f.response is not None and "Pin" in out, out[-400:])

print("== 5. typed text next to a file is still found")
b = "----WebKitFormBoundaryX"
body, ct = multipart("a.zip", os.urandom(3000), "application/zip")
body = f'--{b}\r\nContent-Disposition: form-data; name="prompt"\r\n\r\nplease summarise this archive\r\n'.encode() + body
check("prompt field survives", ra.extract_prompt_universal(body, ct, host=SITE) == "please summarise this archive",
      ra.extract_prompt_universal(body, ct, host=SITE))

print("== 6. files sent with no typed text are still checked")
for label, payload in (
    ("Claude", {"prompt": "", "attachments": [], "files": [str(uuid.uuid4())], "model": "m"}),
    ("ChatGPT shape", {"action": "next", "model": "auto", "messages": [{"id": "m", "author": {"role": "user"},
     "content": {"content_type": "text", "parts": [""]},
     "metadata": {"attachments": [{"id": "file_" + uuid.uuid4().hex, "name": "notes.yml", "size": 60}]}}]}),
):
    for secret in (False, True):
        ra.clear_domain_upload_caches(SITE)
        raw = (b"the pin is 613002 ok " if secret else b"services: web, port open ") * 3
        body, ct = multipart("notes.yml", raw, "application/x-yaml")
        req(UP, body, ct)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            f = req(CHAT if label == "Claude" else "/backend-api/f/conversation", json.dumps(payload).encode(), "application/json")
        check(f"{label}, no text, {'Pin' if secret else 'clean'}", (f.response is not None) == secret
              and "notes.yml" in buf.getvalue() and "FILE SEND LOG" in buf.getvalue(), buf.getvalue()[-400:])

print("FAILED" if failed else "ALL PASS", failed, flush=True)
sys.stderr.flush()
os._exit(1 if failed else 0)
