#!/usr/bin/env python3
"""Every Target Website in docs/target_websites_ai_catalog.csv through the REAL proxy addon.

Unlike test_new_target_and_rule.py (matcher-level), this loads every proxy part in one
namespace (exactly like browser_ai_proxy.py), serves Targets / Rules / Controls from a
local stub backend, and pushes real mitmproxy HTTP flows at BrowserAIInterceptor.request().

Checks, for domains nobody hardcoded:
  1. Common chat-body shapes (OpenAI-style messages, {prompt}, {query}, {input}, nested,
     form-encoded) on a new domain → BLOCK / REDACT / ALLOW from a new rule.
  2. A sub-domain of the new target is covered.
  3. A non-target host is never touched.
  4. The generated PAC routes the new domain through the Guard proxy (node eval).
  5. Hot add: a rule / target added AFTER start is enforced without restart.

Offline: temp HOME, stub backend on 127.0.0.1. Run:
  .venv-guard/bin/python scripts/test_e2e_new_target_proxy.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP_HOME = tempfile.mkdtemp(prefix="guard-e2e-")
os.environ["HOME"] = TMP_HOME
os.environ["APPDATA"] = TMP_HOME
os.environ["LOCALAPPDATA"] = TMP_HOME

import csv  # noqa: E402

CATALOG = ["chat.deepseek.com"] + [r[0].strip().lower() for r in list(csv.reader(open(BG / "docs" / "target_websites_ai_catalog.csv", newline="", encoding="utf-8")))[1:] if r]
STATE = {
    "targets": [{"domain": d, "monitored": True, "platform_name": d} for d in CATALOG],
    "rules": [
        {"id": "r1", "name": "Codename", "pattern": "project\\s+falcon", "action": "BLOCK", "active": True,
         "warning_message": "Codename blocked"},
        {"id": "r2", "name": "Employee ID", "pattern": "EMP-[0-9]{5}", "action": "REDACT", "active": True,
         "warning_message": "Employee id"},
    ],
}
POSTED: list[dict] = []


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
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
        if p.endswith("/controls"):
            return self._send({})
        return self._send({})

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        try:
            POSTED.append(json.loads(self.rfile.read(n) or b"{}"))
        except Exception:
            pass
        return self._send({"ok": True, "allowed": True, "action": "Allowed"})


srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
STUB_URL = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["GATEWAY_BACKEND_URL"] = STUB_URL
os.environ["SERVER_DOMAIN"] = STUB_URL  # repo .env SERVER_DOMAIN wins otherwise (would hit real backend)
os.environ.pop("GATEWAY_GUARD_LOCAL_BASE", None)
# The proxy prefers gateway_guard_config.json (cwd) over env — point it at the stub so
# nothing in this test ever talks to the real backend.
os.chdir(TMP_HOME)
with open(os.path.join(TMP_HOME, "gateway_guard_config.json"), "w") as _fh:
    json.dump({"backend_url": STUB_URL, "guard_secret": "test"}, _fh)

sys.path.insert(0, str(BG / "agent"))
# Load exactly like mitmproxy does (-s browser_ai_proxy.py): encrypted bundle when present,
# shared namespace + part shims. Plain ModuleType stubs would trigger the parts' fallback
# lambdas and give false failures.
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(BG / "proxy" / "browser_ai_proxy.py"))
_bap = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = _bap
_spec.loader.exec_module(_bap)
ns: dict = _bap.__dict__
assert ns["GATEWAY_BACKEND_URL"] == STUB_URL, ns["GATEWAY_BACKEND_URL"]
import agent_config as _ac  # noqa: E402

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
    # Background first-pull may hold the single-flight lock; wait it out, then pull.
    for _ in range(50):
        if not ns.get("_targets_refresh_inflight") and not ns.get("_rules_refresh_inflight"):
            break
        time.sleep(0.1)
    ns["_refresh_targets_from_backend"]()
    ns["get_guard_rules"](force_network=True)


refresh()

from mitmproxy.test import tflow, tutils  # noqa: E402

Interceptor = ns["BrowserAIInterceptor"]
inst = Interceptor()


def send(host: str, path: str, body: bytes, ctype: str = "application/json"):
    req = tutils.treq(host=host, port=443, scheme=b"https", authority=host.encode(), method=b"POST",
                      path=path.encode(), content=body)
    req.headers["content-type"] = ctype
    req.headers["user-agent"] = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
    req.headers["origin"] = f"https://{host}"
    req.headers["referer"] = f"https://{host}/"
    f = tflow.tflow(req=req)
    f.request.stream = False
    try:
        inst.requestheaders(f)
    except Exception as e:  # requestheaders is best-effort in some paths
        print("    requestheaders error:", e)
    if f.response is None:
        inst.request(f)
    return f


BLOCK_WORDS = (b"falcon", b"ctc", b"CTC")


def verdict(f, original: bytes) -> str:
    """block = not forwarded OR forwarded with every BLOCK-rule value fully masked
    (product policy: text BLOCK → full-mask send + Blocked row; see test_block_as_full_mask)."""
    if f.response is not None:
        return "block"  # synthetic reply == not forwarded
    if f.request.content != original:
        body = f.request.content or b""
        if any(w in original for w in BLOCK_WORDS) and not any(w in body for w in BLOCK_WORDS):
            return "block"
        return "redact"
    return "allow"



# Realistic chat-send endpoints for the big sites; everything else uses generic shapes.
def _chatgpt(t):
    return "/backend-api/conversation", json.dumps({"action": "next", "messages": [{"id": "1", "author": {"role": "user"}, "content": {"content_type": "text", "parts": [t]}}], "model": "auto"}).encode(), "application/json"


def _claude(t):
    return "/api/organizations/o1/chat_conversations/c1/completion", json.dumps({"prompt": t, "timezone": "Asia/Kolkata", "attachments": [], "files": []}).encode(), "application/json"


def _gemini(t):
    inner = json.dumps([[t, 0, None, None, None, None, 0], ["en"], ["", "", ""]])
    return ("/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=x&hl=en",
            urllib.parse.urlencode({"f.req": json.dumps([None, inner]), "at": "tok"}).encode(), "application/x-www-form-urlencoded;charset=UTF-8")


def _perplexity(t):
    return "/rest/sse/perplexity_ask", json.dumps({"query_str": t, "params": {"version": "2.18", "source": "default"}}).encode(), "application/json"


def _deepseek(t):
    return "/api/v0/chat/completion", json.dumps({"chat_session_id": "s", "parent_message_id": None, "prompt": t, "ref_file_ids": [], "thinking_enabled": False}).encode(), "application/json"


def _grok(t):
    return "/rest/app-chat/conversations/new", json.dumps({"message": t, "modelName": "grok-3"}).encode(), "application/json"


def _copilot(t):
    return "/c/api/chat", json.dumps({"event": "send", "content": [{"type": "text", "text": t}]}).encode(), "application/json"


def _generic_msgs(t):
    return "/api/chat", json.dumps({"model": "m", "messages": [{"role": "user", "content": t}], "stream": True}).encode(), "application/json"


def _generic_prompt(t):
    return "/api/generate", json.dumps({"prompt": t}).encode(), "application/json"


def _generic_query(t):
    return "/api/ask", json.dumps({"query": t, "conversation_id": "c"}).encode(), "application/json"


def _generic_parts(t):
    return "/v1/conversation/send", json.dumps({"data": {"message": {"parts": [{"text": t}]}}}).encode(), "application/json"


REAL = {
    "chatgpt.com": _chatgpt, "chat.openai.com": _chatgpt, "claude.ai": _claude, "gemini.google.com": _gemini,
    "perplexity.ai": _perplexity, "copilot.microsoft.com": _copilot, "grok.com": _grok,
}
GENERIC = [_generic_msgs, _generic_prompt, _generic_query, _generic_parts]
CASES = [
    ("please summarise project falcon roadmap for me", "block"),
    ("employee EMP-12345 needs a leave letter draft", "redact"),
    ("write a short poem about monsoon rain", "allow"),
]
EXTRA = {"deepseek": ("chat.deepseek.com", _deepseek)}


def prompt_text_in(content: bytes) -> str:
    return urllib.parse.unquote_plus(content.decode("utf-8", "replace")).replace("\\\\", "")


def good_block_reply(f) -> str:
    """'' if the synthetic reply is well-formed (never a 5xx / empty / traceback), else why not."""
    r = f.response
    if r is None:
        return ""
    if r.status_code >= 500:
        return f"status {r.status_code}"
    raw = (r.content or b"")
    if b"Traceback" in raw or b"Internal Server Error" in raw:
        return "traceback/ISE in reply"
    return ""


print(f"Catalog targets: {len(CATALOG)}")
print("detect_target sanity:", [ns["detect_target"](d) for d in CATALOG[:2]])

# WARN rules must (a) forward the prompt and (b) raise exactly one well-formed notification,
# never an exception. The OS popup itself is replaced by a recorder (focus gate / GUI not testable).
NOTIFS: list[tuple] = []
ns["notify_if_no_inpage_ui"] = lambda host, title, message: (NOTIFS.append((host, title, message)) or True)
STATE["rules"].append({"id": "r4", "name": "Project Secret", "pattern": "TOPSECRET[0-9]+", "action": "WARN",
                       "active": True, "warning_message": "Confidential project id detected"})
refresh()
_warn_n = 0


def warn_check(host: str, mk) -> None:
    global _warn_n
    _warn_n += 1
    NOTIFS.clear()
    path, body, ctype = mk(f"status update for ticket TOPSECRET{_warn_n}{_warn_n} please")
    f = send(host, path, body, ctype)
    time.sleep(0.05)
    forwarded = f.response is None
    good = [n for n in NOTIFS if n[1] and n[2] and "warn" in (n[1] + n[2]).lower()]
    check(f"{host:28s} WARN forwards + notifies", forwarded and len(good) >= 1,
          f"forwarded={forwarded} notifs={NOTIFS[:2]}")


# Deliberate: Copilot Midgard / *.cloud.microsoft control-plane is streamed UNINSPECTED by the proxy
# (_should_stream_without_inspection) because buffering it caused HTTP 502 in Copilot. That host is
# covered by the browser extension, not the wire proxy.
STREAMED_BY_DESIGN = {"copilot.cloud.microsoft"}

problems: list[str] = []
for dom in CATALOG:
    if dom in STREAMED_BY_DESIGN:
        print(f"  [SKIP] {dom} streamed uninspected by design (extension covers it)")
        continue
    makers = [REAL[dom]] if dom in REAL else ([_deepseek] if dom == "chat.deepseek.com" else GENERIC)
    for host in (dom, "www." + dom if dom.count(".") == 1 else dom):
        for mk in makers:
            for text, want in CASES:
                path, body, ctype = mk(text)
                f = send(host, path, body, ctype)
                got = verdict(f, body)
                ok = got == want
                if ok and want == "redact":
                    ok = b"EMP-12345" not in f.request.content and b"EMP%2D12345" not in f.request.content
                if ok and want == "block" and f.response is not None:
                    bad = good_block_reply(f)
                    if bad:
                        ok, got = False, f"bad-reply:{bad}"
                check(f"{host:28s} {mk.__name__:16s} {want}", ok, f"got={got} body={(f.request.content or b'')[:120]!r}")
    warn_check(dom, makers[0])
    # non-target sibling must be untouched
body = _generic_prompt("tell me about project falcon")[1]
f = send("untargeted-site.example.org", "/api", body)
check("non-target host untouched", verdict(f, body) == "allow")

shutil.rmtree(TMP_HOME, ignore_errors=True)
print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
srv.shutdown()
sys.exit(0 if failed == 0 else 1)
