#!/usr/bin/env python3
"""Target Apps: hardcoded catalog + Block / Monitor behaviour through the REAL proxy addon.

Target Apps (ChatGPT, Claude, Gemini App/Ask, Copilot) are the only hardcoded catalog;
Websites are admin-driven. Control comes from the Target Apps switches:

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
TMP_HOME = tempfile.mkdtemp(prefix="guard-apps-")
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


print("\n1) Catalog: hardcoded Target Apps present; Perplexity/Cursor/VS Code/Antigravity gone")
for exe, host in (("chatgpt.exe", "chatgpt.com"), ("claude.exe", "claude.ai"), ("gemini.exe", "gemini.google.com"),
                  ("copilot.exe", "copilot.microsoft.com")):
    got = dac.DESKTOP_AI_WIN_EXES.get(exe)
    check(f"win {exe} -> {host}", bool(got) and got[0] == host, str(got))
for name, host in (("ChatGPT", "chatgpt.com"), ("Claude", "claude.ai"), ("Gemini", "gemini.google.com"),
                   ("Copilot", "copilot.microsoft.com")):
    got = dac.DESKTOP_AI_MAC_APPS.get(name)
    check(f"mac {name} -> {host}", bool(got) and got[0] == host, str(got))
for gone_exe in ("cursor.exe", "antigravity.exe", "code.exe", "perplexity.exe"):
    check(f"win {gone_exe} removed", gone_exe not in dac.DESKTOP_AI_WIN_EXES)
for gone_name in ("Cursor", "Antigravity", "Visual Studio Code", "Perplexity"):
    check(f"mac {gone_name} removed", gone_name not in dac.DESKTOP_AI_MAC_APPS)
blob = json.dumps([dac.DESKTOP_AI_WIN_EXES, dac.DESKTOP_AI_MAC_APPS, dac.DESKTOP_AI_MAC_BUNDLE_IDS,
                   [list(x) for x in dac.DESKTOP_AI_WIN_PATH_SEEDS], [list(x) for x in dac.DESKTOP_AI_WIN_WALK_ROOTS]]).lower()
check("Perplexity removed from Target Apps catalog", "perplexity" not in blob)
check("Cursor removed from Target Apps catalog", "cursor" not in blob)
check("Antigravity removed from Target Apps catalog", "antigravity" not in blob)
check("VS Code removed from Target Apps catalog", "vscode" not in blob and "visual studio code" not in blob)
check("Perplexity not in desktop host list", "perplexity.ai" not in ns["_AI_DESKTOP_HOSTS"])
check("Cursor not in desktop host list", "cursor.com" not in ns["_AI_DESKTOP_HOSTS"])
check("Antigravity not in desktop host list", "cloudcode-pa.googleapis.com" not in ns["_AI_DESKTOP_HOSTS"])

print("\n2) Block / Monitor matrix per app (desktop UA)")
rows = [("Block ON, Monitor ON", True, True), ("Block ON, Monitor OFF", True, False)]
for label, host, token, path, mk in APPS:
    ua = app_ua(token)
    for state, blk, mon in rows:
        STATE["targets"] = [{"domain": host, "platform_name": label, "monitored": False,
                             "apps_monitor_enabled": mon, "block_app": blk, "block_site": False}]
        refresh()
        body = mk("hello there")
        f = send(host, path, body, ua)
        check(f"{label:11s} {state}: blocked with notice", f.response is not None, f"resp={f.response}")

    STATE["targets"] = [{"domain": host, "platform_name": label, "monitored": False,
                         "apps_monitor_enabled": True, "block_app": False, "block_site": False}]
    refresh()
    # Prompt predict runs on the MitM only for chat-capable hosts (IDE hosts stay PAC DIRECT).
    if host in ("chatgpt.com", "claude.ai", "gemini.google.com", "copilot.microsoft.com"):
        body = mk("please summarise project falcon roadmap")
        f = send(host, path, body, ua)
        check(f"{label:11s} Monitor ON: BLOCK rule enforced", verdict(f, body) == "block", f"{verdict(f, body)} {f.request.content[:120]!r}")
        body = mk("employee EMP-12345 needs a letter")
        f = send(host, path, body, ua)
        check(f"{label:11s} Monitor ON: REDACT rule enforced", verdict(f, body) == "redact" and b"EMP-12345" not in (f.request.content or b""),
              f"{verdict(f, body)} {f.request.content[:120]!r}")
        body = mk("write a short poem about rain")
        f = send(host, path, body, ua)
        check(f"{label:11s} Monitor ON: clean prompt passes", verdict(f, body) == "allow", f"{verdict(f, body)} resp={f.response}")

    STATE["targets"] = [{"domain": host, "platform_name": label, "monitored": False,
                         "apps_monitor_enabled": False, "block_app": False, "block_site": False}]
    refresh()
    body = mk("please summarise project falcon roadmap")
    f = send(host, path, body, ua)
    check(f"{label:11s} Monitor OFF, Block OFF: untouched", verdict(f, body) == "allow", f"{verdict(f, body)} resp={f.response}")

print("\n3) App switches never touch the browser tab of the same host")
for label, host, token, path, mk in APPS:
    STATE["targets"] = [{"domain": host, "platform_name": label, "monitored": False,
                         "apps_monitor_enabled": True, "block_app": True, "block_site": False}]
    refresh()
    body = mk("please summarise project falcon roadmap")
    f = send(host, path, body, CHROME_UA)
    check(f"{label:11s} Chrome tab untouched by app Block/Monitor", verdict(f, body) == "allow", f"{verdict(f, body)} resp={f.response}")

shutil.rmtree(TMP_HOME, ignore_errors=True)
print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
srv.shutdown()
sys.exit(0 if failed == 0 else 1)
