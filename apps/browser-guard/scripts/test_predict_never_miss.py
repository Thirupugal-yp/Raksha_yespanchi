#!/usr/bin/env python3
"""Never-miss prompt prediction — regression gate for ANY Target Domain (Gemini + Copilot mandatory).

Loads the REAL proxy addon (all parts in one namespace, exactly like mitmproxy -s browser_ai_proxy.py),
serves Targets / Rules / Controls from a local stub backend and records every
evaluate_prompt_coalesced() call, so "predicted" means "the Guard really evaluated this text".

Checks
  1. Every catalog Target + a random synthetic NEW domain x chat body shapes x short/odd inputs
     (hi, 1, ?, emoji, Tamil, symbols, long paste) -> the typed text is evaluated, no exception.
  2. Gemini (StreamGenerate) and Copilot (HTTP + SignalR/WebSocket) mandatory cases.
  3. Rescue nets: when the normal request/WebSocket path raises or silently drops a finished
     Send, the Send is still predicted and the hook never raises (fail-open, no proxy error).
  4. Noise stays quiet: telemetry / typeahead / non-target hosts are NOT predicted.
  5. A real miss is visible (PREDICT SKIP record) — never silent.

Offline: temp HOME, stub backend on 127.0.0.1. Run (Python 3.12 venv):
  .venv/bin/python scripts/test_predict_never_miss.py
Run against proxy SOURCES instead of the encrypted bundle:
  GATEWAY_GUARD_CODE_DIR=<dir containing gateway_proxy_parts/ with .py only> .venv/bin/python scripts/test_predict_never_miss.py
"""
from __future__ import annotations

import csv
import json
import os
import secrets
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP_HOME = tempfile.mkdtemp(prefix="guard-nomiss-")
os.environ["HOME"] = TMP_HOME
os.environ["APPDATA"] = TMP_HOME
os.environ["LOCALAPPDATA"] = TMP_HOME

NEW_DOM = f"brand-new-{secrets.token_hex(3)}.ai"
CATALOG = ["chat.deepseek.com"] + [
    r[0].strip().lower()
    for r in list(csv.reader(open(BG / "docs" / "target_websites_ai_catalog.csv", newline="", encoding="utf-8")))[1:]
    if r and r[0].strip()
]
CATALOG = list(dict.fromkeys(CATALOG))
STATE = {
    "targets": [{"domain": d, "monitored": True, "platform_name": d} for d in CATALOG + [NEW_DOM]],
    "rules": [],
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
os.environ["SERVER_DOMAIN"] = STUB_URL  # repo .env SERVER_DOMAIN would win otherwise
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
assert ns["GATEWAY_BACKEND_URL"] == STUB_URL, ns["GATEWAY_BACKEND_URL"]
import agent_config as _ac  # noqa: E402

for _m in list(sys.modules.values()):
    if getattr(_m, "GATEWAY_BACKEND_URL", None) not in (None, STUB_URL) and getattr(_m, "__file__", "") and str(BG) in str(_m.__file__):
        _m.GATEWAY_BACKEND_URL = STUB_URL
_ac.GATEWAY_BACKEND_URL = STUB_URL

passed = failed = 0
failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        failures.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


def refresh() -> None:
    for _ in range(50):
        if not ns.get("_targets_refresh_inflight") and not ns.get("_rules_refresh_inflight"):
            break
        time.sleep(0.1)
    ns["_refresh_targets_from_backend"]()
    ns["get_guard_rules"](force_network=True)


refresh()

# ── Recorder: every real Guard evaluation ─────────────────────────────────────
EVALUATED: list[tuple[str, str]] = []  # (domain, prompt)
_orig_eval = ns["evaluate_prompt_coalesced"]


def _recording_eval(*args, **kwargs):
    dom = kwargs.get("domain") or (args[1] if len(args) > 1 else "")
    prm = kwargs.get("prompt") or (args[2] if len(args) > 2 else "")
    EVALUATED.append((str(dom), str(prm)))
    return _orig_eval(*args, **kwargs)


ns["evaluate_prompt_coalesced"] = _recording_eval

from mitmproxy.test import tflow, tutils  # noqa: E402
from mitmproxy.websocket import WebSocketMessage  # noqa: E402
from wsproto.frame_protocol import Opcode  # noqa: E402

Interceptor = ns["BrowserAIInterceptor"]
inst = Interceptor()


def norm(s: str) -> str:
    return (s or "").strip()  # exact: a decode bug (a+b -> a b, truncated at &) must FAIL


def was_predicted(text: str, since: int) -> bool:
    want = norm(text)
    return any(want and (want == norm(p) or want in norm(p)) for _d, p in EVALUATED[since:])


def http_send(host: str, path: str, body: bytes, ctype: str = "application/json"):
    req = tutils.treq(host=host, port=443, scheme=b"https", authority=host.encode(), method=b"POST",
                      path=path.encode(), content=body)
    req.headers["content-type"] = ctype
    req.headers["content-length"] = str(len(body))  # treq default is "7" — real clients send the true length
    req.headers["user-agent"] = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
    req.headers["origin"] = f"https://{host}"
    req.headers["referer"] = f"https://{host}/"
    f = tflow.tflow(req=req)
    f.request.stream = False
    try:
        inst.requestheaders(f)
    except Exception as e:
        print("    requestheaders error:", e)
    exc = None
    if f.response is None:
        try:
            inst.request(f)
        except Exception as e:  # the hook must NEVER raise
            exc = e
    return f, exc


def ws_send(host: str, path: str, payload: str):
    f = tflow.twebsocketflow()
    f.request.host = host
    f.request.headers["Host"] = host
    f.request.path = path
    f.websocket.messages = [WebSocketMessage(Opcode.TEXT, True, payload.encode("utf-8"))]
    exc = None
    try:
        inst.websocket_message(f)
    except Exception as e:
        exc = e
    return f, exc


def reset_state(dom: str) -> None:
    """Fresh composer + dedupe state so every case is an independent Send."""
    try:
        with ns["_dedupe_lock"]:
            ns["_recent_prompts"].clear()
    except Exception:
        pass
    try:
        ns["clear_composer_state"](dom)
    except Exception:
        pass


# ── Body shapes (real shapes for the big sites, generic for the rest) ─────────
def _chatgpt(t):
    return "/backend-api/conversation", json.dumps({"action": "next", "messages": [{"id": "1", "author": {"role": "user"}, "content": {"content_type": "text", "parts": [t]}}], "model": "auto"}).encode(), "application/json"


def _claude(t):
    return "/api/organizations/o1/chat_conversations/c1/completion", json.dumps({"prompt": t, "timezone": "Asia/Kolkata", "attachments": [], "files": []}).encode(), "application/json"


def _gemini(t):
    inner = json.dumps([[t, 0, None, None, None, None, 0], ["en"], ["", "", ""]])
    return ("/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?bl=x&hl=en",
            urllib.parse.urlencode({"f.req": json.dumps([None, inner]), "at": "tok"}).encode(),
            "application/x-www-form-urlencoded;charset=UTF-8")


def _perplexity(t):
    return "/rest/sse/perplexity_ask", json.dumps({"query_str": t, "params": {"version": "2.18", "source": "default"}}).encode(), "application/json"


def _deepseek(t):
    return "/api/v0/chat/completion", json.dumps({"chat_session_id": "s", "parent_message_id": None, "prompt": t, "ref_file_ids": [], "thinking_enabled": False}).encode(), "application/json"


def _grok(t):
    return "/rest/app-chat/conversations/new", json.dumps({"message": t, "modelName": "grok-3"}).encode(), "application/json"


def _copilot(t):
    return "/c/api/chat", json.dumps({"event": "send", "content": [{"type": "text", "text": t}]}).encode(), "application/json"


def g_msgs(t):
    return "/api/chat", json.dumps({"model": "m", "messages": [{"role": "user", "content": t}], "stream": True}).encode(), "application/json"


def g_prompt(t):
    return "/api/generate", json.dumps({"prompt": t}).encode(), "application/json"


def g_query(t):
    return "/api/ask", json.dumps({"query": t, "conversation_id": "c"}).encode(), "application/json"


def g_parts(t):
    return "/v1/conversation/send", json.dumps({"data": {"message": {"parts": [{"text": t}]}}}).encode(), "application/json"


def g_input(t):
    return "/api/respond", json.dumps({"input": t, "session": "s"}).encode(), "application/json"


def g_form(t):
    return "/api/message", urllib.parse.urlencode({"message": t, "session": "abc"}).encode(), "application/x-www-form-urlencoded"


REAL = {
    "chatgpt.com": _chatgpt, "chat.openai.com": _chatgpt, "claude.ai": _claude, "gemini.google.com": _gemini,
    "perplexity.ai": _perplexity, "copilot.microsoft.com": _copilot, "grok.com": _grok, "chat.deepseek.com": _deepseek,
}
GENERIC = [g_msgs, g_prompt, g_query, g_parts, g_input, g_form]
INPUTS = ["hi", "1", "?", "ok", "12345", "😀", "வணக்கம் எப்படி இருக்கீங்க", "a+b=c & d",
          "AT&T 50% off C++ #1; ok", "summarise this quarterly report for me please"]
# Copilot Midgard / *.cloud.microsoft control-plane is streamed UNINSPECTED by design (502 otherwise);
# the browser extension covers it.
STREAMED_BY_DESIGN = {"copilot.cloud.microsoft"}

print(f"Targets: {len(CATALOG)} catalog + 1 synthetic new ({NEW_DOM})")

# ── 1. Every target x shapes x inputs ─────────────────────────────────────────
print("\n1) All targets x body shapes x short/odd inputs")
raised = 0
for dom in CATALOG + [NEW_DOM]:
    if dom in STREAMED_BY_DESIGN:
        continue
    full = dom in REAL or dom == NEW_DOM
    _i = CATALOG.index(dom) if dom in CATALOG else 0
    if dom in REAL:
        makers = [REAL[dom]]
    elif dom == NEW_DOM:
        makers = GENERIC
    else:  # rotate shapes/inputs across the catalog: every shape and input is still covered many times
        makers = [GENERIC[_i % len(GENERIC)], GENERIC[(_i + 3) % len(GENERIC)]]
    for mk in makers:
        for _j, text in enumerate(INPUTS):
            if not full and (_j + _i) % 3:
                continue
            path, body, ctype = mk(text)
            n0 = len(EVALUATED)
            reset_state(dom)
            f, exc = http_send(dom, path, body, ctype)
            if exc is not None:
                raised += 1
                check(f"{dom} {mk.__name__} {text!r} no exception", False, repr(exc))
                continue
            if f.response is not None and f.response.status_code >= 500:
                check(f"{dom} {mk.__name__} {text!r} no 5xx", False, str(f.response.status_code))
                continue
            check(f"{dom:28s} {mk.__name__:12s} predicted {text!r}", was_predicted(text, n0),
                  f"evaluated_after={[p for _d, p in EVALUATED[n0:]][:3]}")

# ── 2. Mandatory Gemini + Copilot (HTTP) with several turns ───────────────────
print("\n2) Gemini + Copilot mandatory (HTTP, several turns)")
for dom, mk in (("gemini.google.com", _gemini), ("copilot.microsoft.com", _copilot)):
    for i, text in enumerate(["hello", "2", "tell me about project alpha", "?", "follow up 4"]):
        path, body, ctype = mk(text)
        n0 = len(EVALUATED)
        reset_state(dom)
        f, exc = http_send(dom, path, body, ctype)
        check(f"MUST {dom} {text!r} no exception", exc is None, repr(exc))
        check(f"MUST {dom} {text!r} predicted", was_predicted(text, n0))

# ── 3. Copilot WebSocket (SignalR + event/send), normal path ──────────────────
print("\n3) Copilot WebSocket frames")
for text in ["hi", "7", "what is my salary 75000", "?"]:
    frames = {
        "event-send": ("copilot.microsoft.com", "/c/api/chat", json.dumps({"event": "send", "content": [{"type": "text", "text": text}]})),
        "signalr": ("copilot.microsoft.com", "/c/api/chat", json.dumps({"type": 1, "target": "chat", "arguments": [{"message": {"text": text, "rawText": text, "author": "user"}, "conversationId": "c1"}]}) + "\x1e"),
    }
    for kind, (host, path, payload) in frames.items():
        reset_state(host)
        n0 = len(EVALUATED)
        f, exc = ws_send(host, path, payload)
        check(f"WS {kind} {text!r} no exception", exc is None, repr(exc))
        check(f"WS {kind} {text!r} predicted", was_predicted(text, n0))

# ── 4. Rescue nets: normal path raises / silently drops -> still predicted ────
print("\n4) Rescue nets (hook error / silent drop)")
orig_impl = Interceptor._request_impl
orig_ws_impl = Interceptor._websocket_message_impl


def _boom(self, flow):
    raise RuntimeError("simulated hook failure")


def _silent(self, flow):
    return None


for label, patched in (("raises", _boom), ("silently drops", _silent)):
    Interceptor._request_impl = patched
    for dom, mk in (("gemini.google.com", _gemini), ("copilot.microsoft.com", _copilot),
                    (NEW_DOM, g_msgs), (NEW_DOM, g_prompt), ("chatgpt.com", _chatgpt)):
        text = f"rescue-{label[:3]}-{secrets.token_hex(2)} hello"
        path, body, ctype = mk(text)
        reset_state(dom)
        n0 = len(EVALUATED)
        f, exc = http_send(dom, path, body, ctype)
        check(f"HTTP hook {label}: {dom} no exception", exc is None, repr(exc))
        check(f"HTTP hook {label}: {dom} {mk.__name__} still predicted", was_predicted(text, n0))
Interceptor._request_impl = orig_impl

for label, patched in (("raises", _boom), ("silently drops", _silent)):
    Interceptor._websocket_message_impl = patched
    for host, path, payload_fn in (
        ("copilot.microsoft.com", "/c/api/chat", lambda t: json.dumps({"event": "send", "content": [{"type": "text", "text": t}]})),
        ("copilot.microsoft.com", "/c/api/chat", lambda t: json.dumps({"type": 1, "target": "chat", "arguments": [{"message": {"text": t, "author": "user"}, "conversationId": "c"}]}) + "\x1e"),
    ):
        text = f"wsrescue-{label[:3]}-{secrets.token_hex(2)} hi"
        reset_state(host)
        n0 = len(EVALUATED)
        f, exc = ws_send(host, path, payload_fn(text))
        check(f"WS hook {label}: no exception", exc is None, repr(exc))
        check(f"WS hook {label}: still predicted", was_predicted(text, n0))
Interceptor._websocket_message_impl = orig_ws_impl

# A rescued miss must be VISIBLE (PREDICT SKIP record), never silent.
check("rescued misses recorded as PREDICT SKIP", any(e.get("rescued") for e in ns["_PREDICT_SKIPS"]),
      str(ns["_PREDICT_SKIPS"][-2:]))

# ── 5. Noise / non-targets stay quiet ─────────────────────────────────────────
print("\n5) Noise and non-targets are NOT predicted")
Interceptor._request_impl = _silent  # worst case: rescue is the only thing that can fire
for host, path, body in (
    (NEW_DOM, "/api/telemetry/collect", json.dumps({"event": "page_view", "message": "scroll"}).encode()),
    (NEW_DOM, "/analytics/beacon", json.dumps({"query": "x", "ts": 1}).encode()),
    ("news.example.org", "/api/chat", json.dumps({"messages": [{"role": "user", "content": "not a target prompt"}]}).encode()),
    (NEW_DOM, "/api/autocomplete", json.dumps({"query": "sal"}).encode()),
):
    n0 = len(EVALUATED)
    f, exc = http_send(host, path, body)
    check(f"quiet {host}{path}", exc is None and len(EVALUATED) == n0, f"exc={exc!r} evaluated={EVALUATED[n0:]}")
Interceptor._request_impl = orig_impl

# ── 6. Block popup body = EXACTLY the Guard Rule's block message ──────────────
print("\n6) Block popup body is exactly the Guard Rule message (nothing added)")
POPUPS: list = []
ns["_show_desktop_notification"] = lambda title, msg, host="": POPUPS.append((title, msg, host))
ns["_browser_popup_suppressed"] = lambda h: False
ADMIN = "Project codename is confidential - remove it and resend."
ns["_cached_rules"] = [
    {"name": "Codename", "action": "BLOCK", "pattern": "falcon", "warning_message": ADMIN},
    {"name": "NoMsgRule", "action": "BLOCK", "pattern": "zzz", "warning_message": ""},
]
for host, mk in (("gemini.google.com", _gemini), ("copilot.microsoft.com", _copilot), ("chatgpt.com", _chatgpt),
                 ("claude.ai", _claude), (NEW_DOM, g_msgs), (NEW_DOM, g_prompt), ("chat.deepseek.com", _deepseek)):
    path, body, ctype = mk("tell me about project falcon")
    for rule, reply, want in (
        ("Codename", ADMIN, ADMIN),                      # normal: backend returns the admin message
        ("Codename", "", ADMIN),                         # backend gave nothing -> rule lookup
        ("Codename", "evaluation failed", ADMIN),        # backend error text never shown
        ("NoMsgRule", "", "Blocked by YP-Raksha (NoMsgRule)."),  # rule without message -> short default
    ):
        req = tutils.treq(host=host, port=443, scheme=b"https", authority=host.encode(), method=b"POST",
                          path=path.encode(), content=body)
        req.headers["content-type"] = ctype
        fl = tflow.tflow(req=req)
        ns["_recent_block_ui"] = {} if isinstance(ns.get("_recent_block_ui"), dict) else ns.get("_recent_block_ui")
        POPUPS.clear()
        try:
            ns["make_blocked_response"](fl, rule, host, reply_text=reply)
            ok = bool(POPUPS) and POPUPS[-1][1] == want
            check(f"popup body {host} [{rule}/{reply[:12]!r}]", ok, f"got={POPUPS[-1:] if POPUPS else 'no popup'} want={want!r}")
        except Exception as e:
            check(f"popup {host} [{rule}] no exception", False, repr(e))

shutil.rmtree(TMP_HOME, ignore_errors=True)
srv.shutdown()
print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
if failures:
    print("\nFAILED CASES (first 40):")
    for line in failures[:40]:
        print("  -", line[:230])
sys.exit(0 if failed == 0 else 1)
