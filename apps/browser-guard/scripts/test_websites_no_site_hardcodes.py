#!/usr/bin/env python3
"""Target Websites are admin-driven: no per-site hardcode (only Gemini + Copilot companions).

1. Source checks: the Website-path code has no ChatGPT / Claude / Perplexity / Mistral ... host
   lists (those names may live only in the Target Apps catalog and in protocol path markers).
2. Behaviour: brand-new admin domains (nothing about them is in the code) get the same prompt
   predict as any site - Prompt Log row for a clean prompt, BLOCK / REDACT from rules - for the
   common body shapes, and an "AI page URL" typed as text is recognised only because the site
   is an admin Target.
3. Parallel WebSocket detection is behaviour based (same prompt on another socket), not by name.

Loads the proxy from SOURCE (temp copy without *.enc). Offline, stub backend.
Run:  .venv-guard/bin/python scripts/test_websites_no_site_hardcodes.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SRC_BG = Path(__file__).resolve().parents[1]
TMP_HOME = tempfile.mkdtemp(prefix="guard-nohard-")
os.environ["HOME"] = TMP_HOME
os.environ["APPDATA"] = TMP_HOME
os.environ["LOCALAPPDATA"] = TMP_HOME

BG = Path(TMP_HOME) / "bg"
for _d in ("proxy", "agent", "config"):
    if (SRC_BG / _d).is_dir():
        shutil.copytree(SRC_BG / _d, BG / _d, ignore=shutil.ignore_patterns("*.enc", "__pycache__", "*.pyc"))

NEW_DOMAINS = ["chat.deepseek-like.test", "mistral-like.test", "foo-ai.example", "bar.ai"]
STATE = {
    "targets": [{"domain": d, "monitored": True, "platform_name": f"Site {i}"} for i, d in enumerate(NEW_DOMAINS)],
    "rules": [
        {"id": "r1", "name": "Codename", "pattern": "project\\s+falcon", "action": "BLOCK", "active": True,
         "warning_message": "Codename blocked"},
        {"id": "r2", "name": "Employee ID", "pattern": "EMP-[0-9]{5}", "action": "REDACT", "active": True,
         "warning_message": "Employee id"},
    ],
}
POSTED: list[dict] = []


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
        try:
            POSTED.append(json.loads(self.rfile.read(n) or b"{}"))
        except Exception:
            pass
        return self._send({"ok": True, "allowed": True, "action": "Allowed"})


srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
STUB_URL = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["GATEWAY_BACKEND_URL"] = STUB_URL
os.environ.pop("GATEWAY_GUARD_LOCAL_BASE", None)
os.chdir(TMP_HOME)
with open(os.path.join(TMP_HOME, "gateway_guard_config.json"), "w") as _fh:
    json.dump({"backend_url": STUB_URL, "guard_secret": "test"}, _fh)

passed = failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


# ── 1. Source checks (no proxy needed) ───────────────────────────────────────
print("\n1) Website-path source has no per-site host lists")
PARTS = BG / "proxy" / "gateway_proxy_parts"
SITE_NAMES = ("chatgpt.com", "chat.openai.com", "claude.ai", "perplexity.ai", "mistral.ai", "deepseek.com",
              "grok.com", "poe.com", "huggingface.co", "kimi.com", "qwen.ai", "you.com", "meta.ai")


def func_text(path: Path, name: str) -> str:
    txt = path.read_text(encoding="utf-8")
    m = re.search(rf"^def {re.escape(name)}\b.*?(?=^def |^class |\Z)", txt, re.S | re.M)
    return m.group(0) if m else ""


for fname in ("config_caches_rules.py", "helpers_prompts.py"):
    txt = (PARTS / fname).read_text(encoding="utf-8")
    m = re.search(r"_AI_CHAT_HOST_HINTS\s*=\s*\((.*?)\)", txt, re.S)
    hints = re.findall(r'"([^"]+)"', m.group(1)) if m else []
    allowed = {"gemini.google.com", "bard.google.com", "copilot.microsoft.com", "copilot.cloud.microsoft",
               "m365.cloud.microsoft", "cloud.microsoft", "bing.com"}
    check(f"{fname}: _AI_CHAT_HOST_HINTS only Gemini/Copilot", bool(hints) and set(hints) <= allowed, str(hints))

stream_fn = func_text(PARTS / "responses_addon.py", "_should_stream_without_inspection")
check("_should_stream_without_inspection found", len(stream_fn) > 200)
check("_should_stream_without_inspection: no site-name host list",
      not any(s in stream_fn for s in SITE_NAMES), [s for s in SITE_NAMES if s in stream_fn])
check("responses_addon: no perplexity host check", "perplexity.ai" not in (PARTS / "responses_addon.py").read_text(encoding="utf-8"))
ccr_txt = (PARTS / "config_caches_rules.py").read_text(encoding="utf-8")
m = re.search(r"for d, plat in new_blocked_apps.items\(\):.*?new_blocked_apps\.setdefault\(\"api\.anthropic\.com\"", ccr_txt, re.S)
check("app-block API siblings never written to the browser map",
      bool(m) and "new_map.setdefault" not in m.group(0), "new_map.setdefault found in app-block loops")

# ── 2. Behaviour through the real addon ──────────────────────────────────────
sys.path.insert(0, str(BG / "agent"))
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(BG / "proxy" / "browser_ai_proxy.py"))
_bap = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = _bap
_spec.loader.exec_module(_bap)
ns: dict = _bap.__dict__
import agent_config as _ac  # noqa: E402

for _m in list(sys.modules.values()):
    if getattr(_m, "GATEWAY_BACKEND_URL", None) not in (None, STUB_URL) and getattr(_m, "__file__", "") and str(BG) in str(_m.__file__):
        _m.GATEWAY_BACKEND_URL = STUB_URL
_ac.GATEWAY_BACKEND_URL = STUB_URL

for _ in range(50):
    if not ns.get("_targets_refresh_inflight") and not ns.get("_rules_refresh_inflight"):
        break
    time.sleep(0.1)
ns["_refresh_targets_from_backend"]()
ns["get_guard_rules"](force_network=True)

from mitmproxy.test import tflow, tutils  # noqa: E402

inst = ns["BrowserAIInterceptor"]()
CHROME_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def send(host: str, path: str, body: bytes, ctype: str = "application/json"):
    req = tutils.treq(host=host, port=443, scheme=b"https", authority=host.encode(), method=b"POST",
                      path=path.encode(), content=body)
    req.headers["content-type"] = ctype
    req.headers["content-length"] = str(len(body))
    req.headers["user-agent"] = CHROME_UA
    req.headers["origin"] = f"https://{host}"
    req.headers["referer"] = f"https://{host}/"
    f = tflow.tflow(req=req)
    f.request.stream = False
    try:
        inst.requestheaders(f)
    except Exception:
        pass
    if f.response is None:
        inst.request(f)
    return f


def verdict(f, original: bytes) -> str:
    if f.response is not None:
        return "block"
    body = f.request.content or b""
    if body != original:
        if b"falcon" in original.lower() and b"falcon" not in body.lower():
            return "block"
        return "redact"
    return "allow"


SHAPES = {
    "openai-messages": ("/api/chat/send", lambda t: json.dumps({"model": "x", "messages": [{"role": "user", "content": t}]}).encode(), "application/json"),
    "prompt": ("/v1/generate", lambda t: json.dumps({"prompt": t, "stream": True}).encode(), "application/json"),
    "query": ("/api/ask", lambda t: json.dumps({"query": t, "conversation_id": "c1"}).encode(), "application/json"),
    "nested": ("/api/conversation", lambda t: json.dumps({"data": {"message": {"parts": [{"text": t}]}}}).encode(), "application/json"),
    "form": ("/api/chat/send", lambda t: urllib.parse.urlencode({"q": t, "session": "abc"}).encode(), "application/x-www-form-urlencoded"),
}
CASES = [
    ("please summarise project falcon roadmap for me", "block"),
    ("employee EMP-12345 needs a leave letter draft", "redact"),
    ("write a short poem about monsoon rain", "allow"),
]

print("\n2) Brand-new admin domains behave like any Target (predict, block, redact, log row)")
for dom in NEW_DOMAINS:
    ok_all = True
    for shape, (path, mk, ct) in SHAPES.items():
        for text, want in CASES:
            body = mk(text)
            f = send(dom, path, body, ct)
            got = verdict(f, body)
            good = got == want and (want != "redact" or b"EMP-12345" not in (f.request.content or b""))
            ok_all &= good
            if not good:
                print(f"    {dom} {shape} {want}: got={got} body={f.request.content[:140]!r}")
    check(f"{dom}: {len(SHAPES)} shapes x block/redact/allow", ok_all)

print("\n3) Prompt Log row for a clean prompt on a new domain")
POSTED.clear()
marker = "tell me a fun fact about owls unique-marker-77"
f = send(NEW_DOMAINS[2], "/api/chat/send", SHAPES["openai-messages"][1](marker))
deadline = time.time() + 8
seen = False
while time.time() < deadline and not seen:
    seen = any(marker in json.dumps(p) for p in POSTED)
    time.sleep(0.2)
check("clean prompt reached the Prompt Log (backend /intercept)", seen, f"posted={len(POSTED)}")

print("\n4) AI page URL typed as text: dynamic (admin Target) not by name")
ccr_url = ns["_is_ai_chrome_url"]
check("URL of an admin Target is page-URL noise", ccr_url("https://bar.ai/c/abc123") and ccr_url("chat.deepseek-like.test/chat/x"))
check("URL of an unknown site is NOT dropped as noise", not ccr_url("https://not-a-target.example/c/abc123"))
check("Gemini/Copilot page URLs still noise", ccr_url("gemini.google.com/app/abc") and ccr_url("copilot.cloud.microsoft/chat?f=1"))
check("typed text with a URL kept", not ccr_url("see bar.ai/c/abc for details"))

print("\n5) Parallel WebSocket detection is behaviour-based")
ws_fn = ns["_ws_is_parallel_socket"]


class _F:
    def __init__(self, i):
        self.id = i


check("first socket: not parallel", ws_fn("any-site.test", "hello world", _F("a")) is False)
check("same socket again: not parallel", ws_fn("any-site.test", "hello world", _F("a")) is False)
check("other socket, same prompt: parallel", ws_fn("any-site.test", "hello world", _F("b")) is True)
check("other socket, other prompt: not parallel", ws_fn("any-site.test", "different", _F("c")) is False)

shutil.rmtree(TMP_HOME, ignore_errors=True)
print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
srv.shutdown()
sys.exit(0 if failed == 0 else 1)
