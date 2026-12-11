#!/usr/bin/env python3
"""End-to-end: brand-new Target Domain + brand-new Guard Rule through the REAL proxy addon.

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

NEW_DOM = "brand-new-ai-e2e.io"
NEW_DOM2 = "zeta-chat.example"
STATE = {
    "targets": [
        {"domain": NEW_DOM, "monitored": True, "platform_name": "Brand New AI"},
        {"domain": "chatgpt.com", "monitored": True, "platform_name": "ChatGPT"},
    ],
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


SHAPES = {
    "openai-messages": lambda t: json.dumps({"model": "x", "messages": [{"role": "user", "content": t}]}).encode(),
    "prompt": lambda t: json.dumps({"prompt": t, "stream": True}).encode(),
    "query": lambda t: json.dumps({"query": t, "conversation_id": "c1"}).encode(),
    "input": lambda t: json.dumps({"input": t}).encode(),
    "nested": lambda t: json.dumps({"data": {"message": {"parts": [{"text": t}]}}}).encode(),
    "form": lambda t: urllib.parse.urlencode({"q": t, "session": "abc"}).encode(),
}
CASES = [
    ("please summarise project falcon roadmap for me", "block"),
    ("employee EMP-12345 needs a leave letter draft", "redact"),
    ("write a short poem about monsoon rain", "allow"),
]

print("\n1) New Target Domain + new rules — real proxy addon, every body shape")
print("   detect_target:", ns["detect_target"](NEW_DOM))
for shape, mk in SHAPES.items():
    ctype = "application/x-www-form-urlencoded" if shape == "form" else "application/json"
    for text, want in CASES:
        body = mk(text)
        f = send(NEW_DOM, "/api/chat/send", body, ctype)
        got = verdict(f, body)
        ok = got == want or (want == "redact" and got == "redact" and b"12345" not in f.request.content)
        if want == "redact" and got == "redact":
            ok = b"EMP-12345" not in f.request.content
        check(f"{shape:16s} {want:6s} on {NEW_DOM}", ok, f"got={got} body={f.request.content[:160]!r}")

print("\n2) Sub-domain of the new target")
body = SHAPES["prompt"]("tell me about project falcon")
f = send("chat." + NEW_DOM, "/v1/generate", body)
check(f"chat.{NEW_DOM} block", verdict(f, body) == "block", verdict(f, body))

print("\n3) Non-target host untouched")
for host in ("news.example.org", "brand-new-ai-e2e.io.evil.net", "notbrand-new-ai-e2e.io"):
    body = SHAPES["prompt"]("tell me about project falcon")
    f = send(host, "/api", body)
    check(f"{host} not touched", verdict(f, body) == "allow", verdict(f, body))

print("\n4) Hot add — new rule + new target without restart")
STATE["rules"].append({"id": "r3", "name": "Salary", "pattern": "(?i)\\bctc\\b", "action": "BLOCK", "active": True})
STATE["targets"].append({"domain": "https://www." + NEW_DOM2 + "/chat", "monitored": True, "platform_name": "Zeta"})
refresh()
body = SHAPES["openai-messages"]("what is my CTC this year")
f = send(NEW_DOM2, "/api/conversation", body)
check(f"new rule on hot-added target {NEW_DOM2} → block", verdict(f, body) == "block", verdict(f, body))
f = send(NEW_DOM, "/api/conversation", body)
check(f"new rule on existing {NEW_DOM} → block", verdict(f, body) == "block", verdict(f, body))

print("\n5) PAC routes the new domains through the Guard proxy")
PAC_SHIM = r"""
function shExpMatch(s,p){var r=new RegExp('^'+p.replace(/[.+^${}()|[\]\\]/g,'\\$&').replace(/\*/g,'.*').replace(/\?/g,'.')+'$');return r.test(s);}
function dnsDomainIs(h,d){return h.length>=d.length&&h.substring(h.length-d.length)===d;}
function isPlainHostName(h){return h.indexOf('.')<0;}
function isInNet(){return false;} function dnsResolve(){return null;} function myIpAddress(){return '127.0.0.1';}
function isResolvable(){return true;} function localHostOrDomainIs(h,d){return h===d||d.indexOf(h+'.')===0;}
function convert_addr(ip){var b=ip.split('.');return ((b[0]<<24)|(b[1]<<16)|(b[2]<<8)|b[3])>>>0;}
function timeRange(){return true;} function weekdayRange(){return true;} function dateRange(){return true;}
var alert=function(){};
"""
try:
    import agent_pac_content as apc  # noqa: E402

    pac = apc.build_pac_from_targets("127.0.0.1:18103")
    check("PAC built from backend targets", bool(pac))
    if pac and shutil.which("node"):
        js = PAC_SHIM + pac + r"""
var hosts = JSON.parse(process.argv[2]); var out = {};
hosts.forEach(function(h){ out[h] = FindProxyForURL('https://'+h+'/', h); });
console.log(JSON.stringify(out));
"""
        jsf = os.path.join(TMP_HOME, "pac_eval.js")
        with open(jsf, "w") as fh:
            fh.write(js)
        probe = [NEW_DOM, "chat." + NEW_DOM, NEW_DOM2, "www." + NEW_DOM2, "news.example.org"]
        r = subprocess.run(["node", jsf, json.dumps(probe)], capture_output=True, text=True, timeout=20)
        res = json.loads(r.stdout or "{}") if r.returncode == 0 else {}
        if r.returncode != 0:
            print("   node error:", r.stderr[:400])
        for h in probe[:-1]:
            check(f"PAC {h} → Guard proxy", "127.0.0.1:18103" in str(res.get(h, "")), str(res.get(h)))
        check("PAC news.example.org stays DIRECT", "18103" not in str(res.get("news.example.org", "")),
              str(res.get("news.example.org")))

    # Website hardcodes: Gemini/Copilot only — ChatGPT/Claude companions not auto-added.
    web_exp = apc._expand_ai_companion_hosts(
        ["chatgpt.com", "claude.ai", NEW_DOM], desktop_apps=False
    )
    check(
        "website expand skips ChatGPT API companions",
        "api.openai.com" not in web_exp and "oaiusercontent.com" not in web_exp,
        str(web_exp),
    )
    check(
        "website expand skips Claude API companions",
        "api.anthropic.com" not in web_exp,
        str(web_exp),
    )
    apps_exp = apc._expand_ai_companion_hosts(["chatgpt.com", "claude.ai"], desktop_apps=True)
    check("apps expand adds ChatGPT API companions", "api.openai.com" in apps_exp, str(apps_exp))
    check("apps expand adds Claude API companions", "api.anthropic.com" in apps_exp, str(apps_exp))
    gem_exp = apc._expand_ai_companion_hosts(["gemini.google.com"], desktop_apps=False)
    check(
        "website expand still adds Gemini companions",
        "generativelanguage.googleapis.com" in gem_exp,
        str(gem_exp),
    )
    cop_exp = apc._expand_ai_companion_hosts(["copilot.microsoft.com"], desktop_apps=False)
    check("website expand still adds Copilot companions", "sydney.bing.com" in cop_exp, str(cop_exp))
except Exception as e:
    import traceback

    traceback.print_exc()
    check("PAC build/eval", False, str(e))

shutil.rmtree(TMP_HOME, ignore_errors=True)
print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
srv.shutdown()
sys.exit(0 if failed == 0 else 1)
