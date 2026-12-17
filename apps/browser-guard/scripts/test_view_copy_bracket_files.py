#!/usr/bin/env python3
"""Text files that start with "[" or "{" keep their View copy; API metadata does not.

Run: python3 scripts/test_view_copy_bracket_files.py
"""
from __future__ import annotations

import http.server
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path

BG_DIR = Path(__file__).resolve().parent.parent
TMP = tempfile.mkdtemp(prefix="guard-view-copy-")
posted: dict = {}


class Stub(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        if self.path.endswith("/intercept-file"):
            boundary = self.headers["content-type"].split("boundary=")[1].encode()
            m = re.search(rb'name="file"; filename="[^"]*"\r\nContent-Type: [^\r]*\r\n\r\n', body)
            posted["file"] = body[m.end():body.rindex(b"\r\n--" + boundary + b"--")] if m else None
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_POST

    def log_message(self, *_args):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BACKEND = f"http://127.0.0.1:{srv.server_port}"

# SERVER_DOMAIN wins over GATEWAY_BACKEND_URL: set both, or rows go to the real server.
for _k in ("HOME", "APPDATA", "LOCALAPPDATA"):
    os.environ[_k] = TMP
os.environ["SERVER_DOMAIN"] = os.environ["GATEWAY_BACKEND_URL"] = BACKEND
shutil.copytree(
    BG_DIR / "proxy" / "gateway_proxy_parts",
    Path(TMP) / "src" / "gateway_proxy_parts",
    ignore=shutil.ignore_patterns("*.enc", "__pycache__"),
)
os.environ["GATEWAY_GUARD_CODE_DIR"] = os.path.join(TMP, "src")
sys.path.insert(0, str(BG_DIR / "proxy" / "gateway_proxy_parts"))
sys.path.insert(0, str(BG_DIR / "agent"))
_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(BG_DIR / "proxy" / "browser_ai_proxy.py"))
proxy = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = proxy
_spec.loader.exec_module(proxy)

post = proxy.post_upload_intercept
if post.__globals__.get("GATEWAY_BACKEND_URL") != BACKEND:
    sys.exit(f"refusing to run: backend is {post.__globals__.get('GATEWAY_BACKEND_URL')}, not the stub")

KEEP = {
    "app.log": b"[INFO] server started on port 80\nsecond line of the log\n",
    "config.ini": b"[section]\nkey=value\nother=thing here\n",
    "settings.toml": b"[tool.x]\nname='abc'\nversion='1.0.0'\n",
    "letter.rtf": rb"{\rtf1\ansi Hello this is a letter body text}",
    "todo.txt": b"[todo] buy milk and bread and eggs today\n",
    "page.html": b"{% extends 'a.html' %}<p>hello world page</p>",
    "note.md": b"[link](http://x.y) some markdown text here",
    "rows.csv": b"[a],b,c\n1,2,3\n4,5,6\n7,8,9\n10,11,12\n",
    "data.json": b'{"name":"hello","value":123,"z":"yyyyyyyyyyyyy"}',
    "small.json": b'{"a":1}',
    "tiny.txt": b"hi",
}
DROP = {
    "report.pdf": b'{"file_id":"abc","status":"created","use":"x"}',
    "photo.png": b'{"file_id":"abc","status":"created","use":"x"}',
    "sheet.xlsx": b'[{"file_id":"abc","status":"created"}]',
}

fails = 0


def check(label: str, ok: bool) -> None:
    global fails
    fails += not ok
    print(("PASS" if ok else "FAIL"), label)


def send(name: str, raw: bytes, ctype: str):
    posted.clear()
    post(platform="T", prompt=name, client_ip="127.0.0.1", domain="t.example", url="https://t.example/u",
         method="POST", file_name=name, raw_bytes=raw, content_type=ctype, is_blocked=True)
    return posted.get("file", "no request")


for name, raw in KEEP.items():
    for ctype in ("application/octet-stream", "text/plain"):
        check(f"kept {name} ({ctype})", send(name, raw, ctype) == raw)
for name, raw in DROP.items():
    check(f"metadata not stored as {name}", send(name, raw, "application/octet-stream") is None)

extract = sys.modules["uploads_detect"].extract_upload_file_payload
for name in ("app.log", "config.ini", "letter.rtf"):
    check(f"scanned {name}", extract(KEEP[name], "application/octet-stream", name)[0] == KEEP[name])
for raw in (b'{"file_id":"abc","status":"created","use":"xyz"}', b'{"event":"a","n":1}\n{"event":"b","n":2}\n'):
    check(f"API body is not a file: {raw[:18]!r}", extract(raw, "application/octet-stream", "app.log")[0] is None)

print("FAILED" if fails else "ALL PASS", fails)
sys.stdout.flush()
shutil.rmtree(TMP, ignore_errors=True)
os._exit(1 if fails else 0)
