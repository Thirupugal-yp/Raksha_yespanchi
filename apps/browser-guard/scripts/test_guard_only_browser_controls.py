#!/usr/bin/env python3
"""Clipboard / drag-drop / screenshot controls with the Guard alone (no extension).

Runs the real proxy hooks on page loads; the server is a local stub.  --serve PORT keeps a page
with the injected helper open for a manual check in a browser.
"""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-controls-")
os.environ["HOME"] = os.environ["LOCALAPPDATA"] = TMP
os.environ["GATEWAY_GUARD_CODE_DIR"] = os.environ.get("GATEWAY_GUARD_CODE_DIR") or str(BG / "proxy")
rows = []


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        if self.path.endswith("/intercept"):
            rows.append(json.loads(body))
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

    do_GET = do_POST


srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["GATEWAY_BACKEND_URL"] = os.environ["SERVER_DOMAIN"] = URL
sys.path[:0] = [str(BG / "agent"), str(BG / "proxy")]
import guard_platform  # noqa: E402

guard_platform.data_dir = lambda *a, **k: TMP
import browser_ai_proxy as ra  # noqa: E402
from mitmproxy.test import tflow, tutils  # noqa: E402

ra.GATEWAY_BACKEND_URL = URL
ra.detect_target = lambda h, *a, **k: (("claude.ai", "gemini.google.com").count(h) > 0, h, h.split(".")[0])
failed = 0


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else detail}")


def controls(**kw):
    c = {"enabled": True}
    for k in ("clipboard", "drag_drop", "screenshot"):
        c[f"block_{k}"] = kw.get(k, True)
        c[f"{k}_target_websites"] = kw.get("sites", "ALL")
        c[f"{k}_block_message"] = f"no {k}"
    ra._cached_controls = ra._controls_dict_from_payload(c)
    ra._controls_from_backend, ra._controls_fetched_at = True, 9e18


CHROME = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
PAGE = "<!doctype html><html><head><title>t</title></head><body>hi</body></html>"
icept = ra.BrowserAIInterceptor()


def load(host, path="/", method="GET", body=b"", ua=CHROME, dest="document"):
    f = tflow.tflow(req=tutils.treq(method=method.encode(), scheme=b"https", host=host, port=443, authority=host.encode(),
                                    path=path.encode(), content=body))
    f.request.headers.update({"host": host, "user-agent": ua, "sec-fetch-dest": dest, "if-none-match": '"x"'})
    icept.request(f)
    if f.response is None:
        f.response = tutils.tresp(status_code=200, content=PAGE.encode())
        f.response.headers["content-type"] = "text/html; charset=utf-8"
        f.response.headers["content-security-policy"] = "script-src 'self' 'nonce-a'; require-trusted-types-for 'script'"
        icept.responseheaders(f)
        icept.response(f)
    return f


def instances(**kw):
    Path(TMP, "extension_last_seen.txt").write_text(str(int(time.time())))
    Path(TMP, "extension_instances.json").write_text(json.dumps(
        {b: {"id": b, "browser": b, "status": st, "last_seen": time.time()} for b, st in kw.items()}))
    ra._last_ext_status_checked_at = 0


if "--serve" in sys.argv:
    controls()
    html = load("claude.ai").response.text.replace("hi</body>", '<textarea id="t">secret text</textarea></body>')

    class Page(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body, ct = html.encode(), "text/html"
            if self.path.startswith("/__yp_guard/"):
                n = int(self.headers.get("content-length") or 0)
                r = load("claude.ai", self.path, self.command, self.rfile.read(n)).response
                body, ct = r.content, "application/json"
            elif self.path == "/rows":
                body = json.dumps([r["prompt"] for r in rows]).encode()
            elif self.path in ("/off", "/on"):
                controls(clipboard=self.path == "/on", drag_drop=self.path == "/on", screenshot=self.path == "/on"); body = b"ok"
            self.send_response(200)
            self.send_header("content-type", ct)
            if ct == "text/html":
                self.send_header("content-security-policy", "require-trusted-types-for 'script'")
            self.end_headers(); self.wfile.write(body)

        do_POST = do_GET

    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--serve") + 1])), Page).serve_forever()

controls()
f = load("claude.ai")
check("helper is in the page, allowed by its CSP", "__ypRakshaBrowserControls" in f.response.text and f.response.headers["content-security-policy"].count("'nonce-") >= 2)
check("page is never answered from an old cached copy", "if-none-match" not in f.request.headers)
check("site outside Target Websites is untouched", "__ypRaksha" not in load("example.com").response.text)
f = load("claude.ai", "/__yp_guard/controls", dest="empty")
check("page reads the current settings", json.loads(f.response.content) == {"clip": True, "clipMsg": "no clipboard", "drag": True,
      "dragMsg": "no drag_drop", "shot": True, "shotMsg": "no screenshot"}, f.response.content)
for kind in ("copy", "paste", "drag", "screenshot", "bogus"):
    load("claude.ai", "/__yp_guard/event", "POST", kind.encode(), dest="empty")
time.sleep(0.7)
check("every block gives one Blocked log row", sorted(r["prompt"].split(" [")[0] for r in rows) == ["--copy paste", "--copy paste", "--drag drop", "--screenshot"]
      and all(r["metadata"]["is_blocked"] for r in rows), [r["prompt"] for r in rows])
controls(clipboard=False)
rows.clear()
load("claude.ai", "/__yp_guard/event", "POST", b"cut", dest="empty")
check("control switched off: page sees it, nothing logged",
      not json.loads(load("claude.ai", "/__yp_guard/controls").response.content)["clip"] and not rows)
controls()
instances(chrome="connected")
check("extension in this browser: Guard leaves the page to it", "__ypRaksha" not in load("claude.ai").response.text)
instances(edge="connected")
check("extension only in Edge: Chrome page is still covered", "__ypRakshaBrowserControls" in load("claude.ai").response.text)
print("ALL OK" if not failed else f"{failed} FAILED")
sys.stdout.flush()
os._exit(bool(failed))
