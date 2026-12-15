#!/usr/bin/env python3
"""A JSON chat Send must be evaluated as a prompt (not cached as a file); a typed search must log."""
import gzip
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-chatjson-")
for _k in ("HOME", "APPDATA", "LOCALAPPDATA"):
    os.environ[_k] = TMP
if not os.environ.get("GATEWAY_GUARD_CODE_DIR"):
    # Test the .py sources, not a possibly stale encrypted bundle.
    shutil.copytree(BG / "proxy" / "gateway_proxy_parts", Path(TMP) / "src" / "gateway_proxy_parts",
                    ignore=shutil.ignore_patterns("*.enc", "__pycache__"))
    os.environ["GATEWAY_GUARD_CODE_DIR"] = str(Path(TMP) / "src")


class Stub(BaseHTTPRequestHandler):
    """Offline backend: no rules, no targets."""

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

prompts, files = [], []
failed = 0


def check(name, ok, detail=""):
    global failed
    failed += 0 if ok else 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else detail}")


def fake_eval(**kw):
    prompts.append(kw.get("prompt"))
    return True, "", "Allowed", "", ""


# No network: record what would be evaluated / cached.
ra.evaluate_prompt_coalesced = fake_eval
ra.cache_upload_file = lambda dom, **kw: files.append((dom, kw.get("file_name")))
ra.detect_target = lambda host, *a, **k: (True, host, host)
ra.is_duplicate_event = lambda *a, **k: False


def send(host, path, body, ct="application/json", gz=False):
    prompts.clear()
    files.clear()
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    f = tflow.tflow(req=tutils.treq(method=b"POST", scheme=b"https", host=host, port=443,
                                    authority=host.encode(), path=path.encode(), content=b""))
    f.request.headers.clear()
    f.request.headers["host"] = host
    f.request.headers["content-type"] = ct
    f.request.headers["user-agent"] = "Mozilla/5.0 Chrome/131.0 Safari/537.36"
    f.request.headers["origin"] = f"https://{host}"
    if gz:
        f.request.headers["content-encoding"] = "gzip"
        f.request.raw_content = gzip.compress(raw)
    else:
        f.request.raw_content = raw
    icept.request(f)


icept = ra.BrowserAIInterceptor()


def gpt(text):
    return {"action": "next", "model": "auto", "parent_message_id": "p1", "timezone": "Asia/Calcutta",
            "messages": [{"id": "m1", "author": {"role": "user"},
                          "content": {"content_type": "text", "parts": [text]}}]}


LONG = "please summarise the project alpha delivery plan for the team. " * 8
print("== 1. JSON chat Sends are prompts, not files")
for label, text in (("short", "hello team"), ("long", LONG.strip())):
    for name, args, kw in (
        ("chatgpt", ("chatgpt.com", "/backend-api/f/conversation", gpt(text)), {}),
        ("claude gzip", ("claude.ai", "/api/organizations/o1/chat_conversations/c1/completion",
                         {"prompt": text, "timezone": "Asia/Calcutta", "locale": "en-US", "model": "m"}), {"gz": True}),
        ("unknown AI", ("ai.example.com", "/api/chat",
                        {"model": "m", "messages": [{"role": "user", "content": text}]}), {}),
    ):
        send(*args, **kw)
        check(f"{name} {label}: evaluated", text in prompts, (len(prompts), files))
        check(f"{name} {label}: not cached as file", not files, files)

print("== 2. A raw .json / text file body is still treated as a file")
send("ai.example.com", "/api/blobs/8f1c", [{"emp": i, "note": "row " * 60} for i in range(5)])
check("json file cached", bool(files), prompts)
send("ai.example.com", "/api/blobs/8f1d", b"quarterly numbers, region, total\n" * 20, ct="text/plain")
check("text file cached", bool(files), prompts)

print("== 3. Sec-Fetch-User: ?1 is a user search; auto navigation is not")


def nav(user):
    f = tflow.tflow()
    f.request.method = "GET"
    f.request.headers.clear()
    f.request.headers["sec-fetch-dest"] = "document"
    f.request.headers["sec-fetch-mode"] = "navigate"
    if user:
        f.request.headers["sec-fetch-user"] = user
    return icept._is_eligible_search_query_request(f)


check("typed search eligible", nav("?1"))
check("auto feed navigation skipped", not nav(""))

print(f"\nfailed={failed}")
sys.stdout.flush()
os._exit(1 if failed else 0)
