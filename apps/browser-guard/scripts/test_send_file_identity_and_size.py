#!/usr/bin/env python3
"""A Send is judged on the bytes of the file it names, at any size.

Regression: after a blocked Send the clean sibling stayed cached. The next Send named folder.zip,
whose upload was not captured, so the cached sibling was scanned instead and the zip was logged
Allowed unread. Also: pictures over 12/15 MB were cut before OCR and looked empty.
"""
import io
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-zipsize-")
for _k in ("HOME", "APPDATA", "LOCALAPPDATA"):
    os.environ[_k] = TMP
if not os.environ.get("GATEWAY_GUARD_CODE_DIR"):
    # Test the .py sources, not a possibly stale encrypted bundle.
    shutil.copytree(BG / "proxy" / "gateway_proxy_parts", Path(TMP) / "src" / "gateway_proxy_parts",
                    ignore=shutil.ignore_patterns("*.enc", "__pycache__"))
    os.environ["GATEWAY_GUARD_CODE_DIR"] = str(Path(TMP) / "src")


class Stub(BaseHTTPRequestHandler):
    """Offline backend."""

    def log_message(self, *a):
        pass

    def _reply(self):
        self.rfile.read(int(self.headers.get("content-length") or 0))
        b = b'{"ok": true, "allowed": true, "action": "Allowed"}'
        self.send_response(200)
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
rows = []
PIN = [{"id": "r1", "name": "Pin", "pattern": r"(?:^|\D)[1-9]\d{5}(?:\D|$)", "action": "BLOCK",
        "warning_message": "pin not allowed", "enabled": True}]


def check(name, ok, detail=""):
    global failed
    failed += 0 if ok else 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else detail}")


ra.detect_target = lambda host, *a, **k: (True, "chatgpt.com" if "chatgpt" in host else "oaiusercontent.com", "ChatGPT")
_compiled = [dict(PIN[0], regex=__import__("re").compile(PIN[0]["pattern"]))]
ra.get_guard_rules = lambda *a, **k: _compiled


def post(**kw):
    sg = kw.get("scan_guard") or {}
    rows.append((kw.get("file_name"), bool(kw.get("is_blocked")), kw.get("extracted_text") or "", sg.get("scan_guard_action")))
    return True


ra.post_upload_intercept = post
icept = ra.BrowserAIInterceptor()


def send_naming(files, n):
    rows.clear()
    body = {"action": "next", "model": "auto", "messages": [{
        "id": f"m{n}", "author": {"role": "user"},
        "content": {"content_type": "text", "parts": [f"please look {n}"]},
        "metadata": {"attachments": [{"id": f"file_{n:08d}{i:04d}", "name": nm, "size": sz} for i, (nm, sz) in enumerate(files)]}}]}
    f = tflow.tflow(req=tutils.treq(method=b"POST", scheme=b"https", host="chatgpt.com", port=443, authority=b"chatgpt.com",
                                    path=b"/backend-api/f/conversation", content=json.dumps(body).encode()))
    f.request.headers["host"] = "chatgpt.com"
    f.request.headers["content-type"] = "application/json"
    f.request.headers["user-agent"] = "Mozilla/5.0 Chrome/131.0 Safari/537.36"
    icept.request(f)
    end = time.time() + 6
    while not rows and time.time() < end:
        time.sleep(0.1)
    time.sleep(0.5)
    return f.response is not None


def retain(name="old-notes.txt", data=b"plain project notes for the weekly team sync\n" * 6):
    ra.clear_domain_upload_caches("chatgpt.com")
    ra.cache_upload_file("chatgpt.com", file_name=name, raw_bytes=data, content_type="text/plain",
                         upload_reason="retained_safe_file")
    return len(data)


def make_zip(text, pad=0):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        if pad:
            z.writestr("folder/a-filler.txt", (b"quarterly report line\n" * (pad // 22 + 1)))
        z.writestr("folder/notes.txt", text)
    return b.getvalue()


docs = Path(TMP) / "Documents"
docs.mkdir(parents=True, exist_ok=True)

print("== 1. A held-back file never stands in for another attachment")
z = make_zip("delivery area 600042 for the order")
(docs / "pin.zip").write_bytes(z)
retain()
blocked = send_naming([("pin.zip", len(z))], 1)
check("zip with a PIN inside is blocked", blocked and any(r[0] == "pin.zip" and r[1] for r in rows), rows)

retain()
blocked = send_naming([("not-on-this-disk.zip", 5000)], 2)
check("unreadable zip is never Allowed", blocked and all(r[1] for r in rows) and bool(rows), rows)

size = retain()
blocked = send_naming([("old-notes(2).txt", size)], 3)
check("held-back file itself can be re-sent", not blocked and any("project notes" in r[2] for r in rows), rows)

print("== 2. Size does not switch the check off")
z = make_zip("delivery area 600042 for the order", pad=40 << 20)
(docs / "big.zip").write_bytes(z)
ra.clear_domain_upload_caches("chatgpt.com")
blocked = send_naming([("big.zip", len(z))], 4)
check("40 MB zip, PIN in its last member, is blocked", blocked and any(r[0] == "big.zip" and r[1] for r in rows),
      [(r[0], r[1], len(r[2]), r[3]) for r in rows])

from PIL import Image  # noqa: E402

img = Image.frombytes("RGB", (2600, 2600), os.urandom(2600 * 2600 * 3))
buf = io.BytesIO()
img.save(buf, "PNG", compress_level=0)
check("test picture is over 15 MB", buf.tell() > 15 * 1024 * 1024, buf.tell())
check("large picture decodes for OCR", ra._prepare_ocr_image(buf.getvalue()) is not None)

tail = b"\x00\x01" * (7 << 20) + b"pin 600042 end"
check("binary text past 12 MB is read", "600042" in ra._extract_binary_string_runs(tail))

import re  # noqa: E402

pin = {"regex": _compiled[0]["regex"]}
hit = ra.rule_matches_prompt
for pos in (299_990, 299_997, 300_003, 598_000, 900_000):
    text = ("word " * 200_000)[:pos] + " 600042 " + "word " * 1000
    check(f"PIN at character {pos} is found", hit(pin, text))
long_numbers = " ".join("98765432101234" for _ in range(80_000))
check("a long number is not cut into a false PIN", not hit(pin, long_numbers))

t0 = time.time()
hit(pin, "quarterly report line\n" * (40 << 20 >> 5))
check("large text is checked quickly", time.time() - t0 < 15, round(time.time() - t0, 1))

print(f"\nfailed={failed}")
sys.stdout.flush()
os._exit(1 if failed else 0)
