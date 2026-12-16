#!/usr/bin/env python3
"""Hundreds of files in one Send: every file is read, rule-checked, logged and copied for View.

Also: the copies never hold the user's Send, and a busy server (HTTP 503/429) is retried.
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
TMP = tempfile.mkdtemp(prefix="guard-manyfiles-")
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


N = 1000
print(f"== 1. {N} files in one Send")
files = [(f"report-{i:03d}.txt", f"team notes part {i} of the weekly project sync\n".encode() * 4, "text/plain") for i in range(N)]
blocked, took = send(files, 1)
got = wait_copies(N, 180)
check("clean batch is sent", not blocked)
check("every file is logged with its View copy", got == N, f"{got}/{N} missing={[f[0] for f in files if f[0] not in copies][:5]}")

files[N - 1] = (files[N - 1][0], b"delivery area 600042 for the last order in this batch\n" * 2, "text/plain")
blocked, _ = send(files, 2)
check("PIN in the last of 1000 files blocks the Send", blocked)

print("== 2. Copies do not hold the Send; a busy server loses nothing")
files = [(f"slow-{i}.txt", f"slow copy number {i} of the notes\n".encode() * 5, "text/plain") for i in range(8)]
busy.update(left=3, delay=0.6)
blocked, took = send(files, 3)
check("Send is released before the copies finish", not blocked and took < 2.0 and wait_copies(8, 0, "slow-") < 8, (blocked, round(took, 1), len(copies)))
# Prior 1000-file Send copies can still be draining when this busy-server batch starts.
got = wait_copies(8, 180, "slow-")
check("every copy arrives after HTTP 503 retries", got == 8, got)
busy.update(left=0, delay=0.0)

print("== 3. Nothing inside a file is skipped by count")
rows = [{"row": i, "note": "ok"} for i in range(9000)]
rows[8000]["note"] = "pin 600042"
check("JSON row 8000 is read", "600042" in ra._extract_json_structured_text(json.dumps(rows).encode(), "rows.json"))
deep = "pin 600042"
for _ in range(60):
    deep = {"k": [deep]}
check("deeply nested JSON is read", "600042" in ra._extract_json_structured_text(json.dumps(deep).encode(), "deep.json"))

import sqlite3  # noqa: E402

db = Path(TMP) / "t.sqlite"
con = sqlite3.connect(db)
con.execute("create table t(a text)")
con.executemany("insert into t values(?)", [(f"row {i}",) for i in range(500)] + [("pin 600042",)])
con.commit()
con.close()
check("database row 500 is read", "600042" in ra._extract_sqlite_text(db.read_bytes(), "t.sqlite"))

print(f"\nfailed={failed}")
sys.stdout.flush()
os._exit(1 if failed else 0)
