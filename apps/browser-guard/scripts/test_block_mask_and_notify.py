#!/usr/bin/env python3
"""BLOCK rule action: prompt is FULLY masked (XXXX) and sent, a Guard notification fires, no error.

Target Apps (ChatGPT, Claude, Gemini Ask/app, Antigravity, Copilot, VS Code, Cursor) are the
only hardcoded catalog; Websites are admin-driven. Control comes from the Target Apps switches:

    Block app ON  (Monitor ON or OFF) -> the app is blocked (never forwarded)
    Monitor ON, Block OFF             -> prompts are predicted: Block / Redact rules run, no error
    Monitor OFF, Block OFF            -> untouched
    Browser tab (same host)           -> never affected by the app switches

Loads the proxy from SOURCE (temp copy without *.enc). Offline, stub backend.
Run:  .venv-guard/bin/python scripts/test_target_apps_block_and_monitor.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SRC_BG = Path(__file__).resolve().parents[1]
TMP_HOME = tempfile.mkdtemp(prefix="guard-blockmask-")
os.environ["HOME"] = TMP_HOME
os.environ["APPDATA"] = TMP_HOME
os.environ["LOCALAPPDATA"] = TMP_HOME

BG = Path(TMP_HOME) / "bg"
for _d in ("proxy", "agent", "config"):
    if (SRC_BG / _d).is_dir():
        shutil.copytree(SRC_BG / _d, BG / _d, ignore=shutil.ignore_patterns("*.enc", "__pycache__", "*.pyc"))

# (label, host, desktop UA token, chat path, body builder)
def _openai(t):  # ChatGPT / Copilot style
    return json.dumps({"model": "x", "messages": [{"role": "user", "content": t}]}).encode()


APPS = [
    ("ChatGPT", "chatgpt.com", "ChatGPT", "/backend-api/conversation", _openai),
    ("Claude", "claude.ai", "Claude", "/api/organizations/o1/chat_conversations/c1/completion",
     lambda t: json.dumps({"prompt": t, "timezone": "UTC"}).encode()),
    ("Gemini", "gemini.google.com", "Gemini", "/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate",
     lambda t: urllib.parse.urlencode({"f.req": json.dumps([[t, 0, None, []], None, ["", "", ""]])}).encode()),
    ("Copilot", "copilot.microsoft.com", "Copilot", "/c/api/chat", _openai),
    ("Cursor", "cursor.com", "Cursor", "/api/chat", _openai),
    ("VS Code", "vscode.dev", "vscode", "/api/chat", _openai),
    ("Antigravity", "cloudcode-pa.googleapis.com", "Antigravity", "/v1internal:generateContent", _openai),
]

STATE = {
    "targets": [],
    "rules": [
        {"id": "r1", "name": "Codename", "pattern": "project\\s+falcon", "action": "BLOCK", "active": True,
         "warning_message": "Codename blocked"},
        {"id": "r2", "name": "Employee ID", "pattern": "EMP-[0-9]{5}", "action": "REDACT", "active": True,
         "warning_message": "Employee id"},
    ],
}


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p.endswith("/targets"):
            return self._send({"targets": STATE["targets"]})
        if p.endswith("/rules"):
            return self._send({"rules": STATE["rules"]})
        return self._send({})

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        self.rfile.read(n)
        return self._send({"ok": True, "allowed": True, "action": "Allowed"})


srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
STUB_URL = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["GATEWAY_BACKEND_URL"] = STUB_URL
os.environ["SERVER_DOMAIN"] = STUB_URL  # repo .env SERVER_DOMAIN wins otherwise (would hit real backend)
os.environ.pop("GATEWAY_GUARD_LOCAL_BASE", None)
os.chdir(TMP_HOME)
with open(os.path.join(TMP_HOME, "gateway_guard_config.json"), "w") as _fh:
    json.dump({"backend_url": STUB_URL, "guard_secret": "test"}, _fh)

sys.path.insert(0, str(BG / "agent"))
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(BG / "proxy" / "browser_ai_proxy.py"))
_bap = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = _bap
_spec.loader.exec_module(_bap)
ns: dict = _bap.__dict__
import agent_config as _ac  # noqa: E402
import desktop_ai_catalog as dac  # noqa: E402

for _m in list(sys.modules.values()):
    if getattr(_m, "GATEWAY_BACKEND_URL", None) not in (None, STUB_URL) and getattr(_m, "__file__", "") and str(BG) in str(_m.__file__):
        _m.GATEWAY_BACKEND_URL = STUB_URL
_ac.GATEWAY_BACKEND_URL = STUB_URL

passed = failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


def refresh() -> None:
    for _ in range(50):
        if not ns.get("_targets_refresh_inflight") and not ns.get("_rules_refresh_inflight"):
            break
        time.sleep(0.1)
    ns["_refresh_targets_from_backend"]()
    ns["get_guard_rules"](force_network=True)


from mitmproxy.test import tflow, tutils  # noqa: E402

inst = ns["BrowserAIInterceptor"]()
CHROME_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gemini) Chrome/131.0 Safari/537.36"
CHROME_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def app_ua(token: str) -> str:
    return f"Mozilla/5.0 (Macintosh) AppleWebKit/537.36 (KHTML, like Gecko) {token}/1.2 Electron/30.0 Chrome/124.0 Safari/537.36"


def send(host: str, path: str, body: bytes, ua: str, ctype: str = "application/json"):
    if "f.req=" in body.decode("utf-8", "ignore")[:10]:
        ctype = "application/x-www-form-urlencoded"
    req = tutils.treq(host=host, port=443, scheme=b"https", authority=host.encode(), method=b"POST",
                      path=path.encode(), content=body)
    req.headers["content-type"] = ctype
    req.headers["content-length"] = str(len(body))
    req.headers["user-agent"] = ua
    req.headers["origin"] = f"https://{host}"
    req.headers["referer"] = f"https://{host}/"
    f = tflow.tflow(req=req)
    f.request.stream = False
    try:
        inst.requestheaders(f)
    except Exception:
        pass
    if f.response is None and not f.request.stream:
        inst.request(f)
    return f


def verdict(f, original: bytes) -> str:
    if f.response is not None:
        return "block"
    body = f.request.content or b""
    if body != original:
        if b"falcon" in original.lower() and b"falcon" not in body.lower():
            return "block"  # BLOCK rule -> full-mask send (product policy)
        return "redact"
    return "allow"



NOTIFS: list[tuple] = []
_orig_notify = ns["notify_if_no_inpage_ui"]


def _cap(host, title, message):
    NOTIFS.append((host, title, message))
    return True


ns["notify_if_no_inpage_ui"] = _cap
for _n in ("notify_user_toast", "show_desktop_notification"):
    if _n in ns:
        ns[_n] = lambda *a, **k: NOTIFS.append(("?", _n, str(a)))

WEB = ["chat.deepseek-like.test", "mistral-like.test", "bar.ai"]
WEB_SHAPES = {
    "messages": ("/api/chat/send", _openai),
    "prompt": ("/v1/generate", lambda t: json.dumps({"prompt": t, "stream": True}).encode()),
    "query": ("/api/ask", lambda t: json.dumps({"query": t, "conversation_id": "c1"}).encode()),
    "nested": ("/api/conversation", lambda t: json.dumps({"data": {"message": {"parts": [{"text": t}]}}}).encode()),
}
TEXT = "please summarise project falcon roadmap for me"


def judge(label, f, body_in, expect_notify_hosts):
    ok_resp = f.response is None
    out = f.request.content or b""
    txt = out.decode("utf-8", "ignore")
    masked = "falcon" not in txt.lower() and "project" not in txt.lower().replace("please summarise", "") and "XXXXXXX XXXXXX" in txt
    kept = "please summarise" in txt and "roadmap for me" in txt
    try:
        json.loads(txt)
        valid = True
    except Exception:
        valid = False
    clen = f.request.headers.get("content-length") in (None, str(len(out)))
    notif = any(h for (h, t, m) in NOTIFS)
    check(f"{label}: sent (no 403/error)", ok_resp, f"resp={f.response and f.response.status_code}")
    check(f"{label}: matched text fully masked, rest intact", masked and kept, repr(txt[:150]))
    check(f"{label}: body valid JSON + content-length ok", valid and clen, f"valid={valid} clen={clen}")
    check(f"{label}: Guard notification fired", notif, f"notifs={NOTIFS[-2:]}")


print("\n1) BLOCK rule on brand-new Target Websites")
STATE["targets"] = [{"domain": d, "monitored": True, "platform_name": d} for d in WEB]
refresh()
for dom in WEB:
    for shape, (path, mk) in WEB_SHAPES.items():
        NOTIFS.clear()
        b = mk(TEXT)
        f = send(dom, path, b, CHROME_UA)
        judge(f"{dom[:18]:18s} {shape:8s}", f, b, None)

print("\n2) BLOCK rule on desktop Target Apps (Monitor ON, Block OFF)")
for label, host, token, path, mk in APPS:
    if host not in ("chatgpt.com", "claude.ai", "copilot.microsoft.com"):
        continue
    STATE["targets"] = [{"domain": host, "platform_name": label, "monitored": False,
                         "apps_monitor_enabled": True, "block_app": False, "block_site": False}]
    refresh()
    NOTIFS.clear()
    b = mk(TEXT)
    f = send(host, path, b, app_ua(token))
    judge(f"{label:8s} app", f, b, None)

print("\n3) Gemini website (form f.req) BLOCK -> full mask + notification")
STATE["targets"] = [{"domain": "gemini.google.com", "monitored": True, "platform_name": "Gemini"}]
refresh()
NOTIFS.clear()
gp = "/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate"
b = urllib.parse.urlencode({"f.req": json.dumps([[TEXT, 0, None, []], None, ["", "", ""]])}).encode()
f = send("gemini.google.com", gp, b, CHROME_UA)
txt = urllib.parse.unquote_plus((f.request.content or b"").decode("utf-8", "ignore"))
check("Gemini: sent (no 403/error)", f.response is None, f"resp={f.response}")
check("Gemini: matched text fully masked", "falcon" not in txt.lower() and "XXXXXXX XXXXXX" in txt, repr(txt[:160]))
check("Gemini: Guard notification fired", bool(NOTIFS), f"{NOTIFS}")

shutil.rmtree(TMP_HOME, ignore_errors=True)
print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
srv.shutdown()
sys.exit(0 if failed == 0 else 1)
