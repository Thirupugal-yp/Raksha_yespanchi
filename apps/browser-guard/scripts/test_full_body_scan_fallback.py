#!/usr/bin/env python3
"""Full-body scan fallback: unknown-shape requests on a Target domain are scanned as a whole.

Loads the REAL proxy addon from SOURCE (a temp copy of proxy/ + agent/ without any
*.enc bundle, so the edited parts are what runs), serves Targets / Rules from a stub
backend, and pushes mitmproxy flows at BrowserAIInterceptor.request().

Checks:
  1. Mail-style / custom JSON / form bodies on a Target domain: BLOCK (masked-and-sent
     or not forwarded) and REDACT; other fields stay intact; clean body is untouched.
  2. Non-target host, telemetry path, static asset, binary and oversize bodies: untouched.
  3. A recognised chat body is still handled by the normal path.
  4. GATEWAY_FULL_BODY_SCAN=0 turns the fallback off.

Offline. Run:
  .venv-guard/bin/python scripts/test_full_body_scan_fallback.py
"""
from __future__ import annotations

import contextlib
import io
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
TMP_HOME = tempfile.mkdtemp(prefix="guard-fbs-")
os.environ["HOME"] = TMP_HOME
os.environ["APPDATA"] = TMP_HOME
os.environ["LOCALAPPDATA"] = TMP_HOME

# Source-only copy (no *.enc) so the encrypted bundle can never shadow the edited parts.
BG = Path(TMP_HOME) / "bg"
for _d in ("proxy", "agent", "config"):
    if (SRC_BG / _d).is_dir():
        shutil.copytree(
            SRC_BG / _d, BG / _d,
            ignore=shutil.ignore_patterns("*.enc", "__pycache__", "*.pyc"),
        )

NEW_DOM = "fbs-mail-e2e.io"
STATE = {
    "targets": [{"domain": NEW_DOM, "monitored": True, "platform_name": "FBS Mail"}],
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


for _ in range(50):
    if not ns.get("_targets_refresh_inflight") and not ns.get("_rules_refresh_inflight"):
        break
    time.sleep(0.1)
ns["_refresh_targets_from_backend"]()
ns["get_guard_rules"](force_network=True)

from mitmproxy.test import tflow, tutils  # noqa: E402

inst = ns["BrowserAIInterceptor"]()
assert "_full_body_scan_fallback" in ns["BrowserAIInterceptor"].__dict__, "fallback not loaded from source"


def send(host: str, path: str, body: bytes, ctype: str = "application/json"):
    req = tutils.treq(host=host, port=443, scheme=b"https", authority=host.encode(), method=b"POST",
                      path=path.encode(), content=body)
    req.headers["content-type"] = ctype
    req.headers["content-length"] = str(len(body))  # treq's default header is stale (7)
    req.headers["user-agent"] = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
    req.headers["origin"] = f"https://{host}"
    req.headers["referer"] = f"https://{host}/"
    f = tflow.tflow(req=req)
    f.request.stream = False
    try:
        inst.requestheaders(f)
    except Exception:
        pass
    out = io.StringIO()
    if f.response is None:
        with contextlib.redirect_stdout(out):
            inst.request(f)
    return f, out.getvalue()


def untouched(f, original: bytes) -> bool:
    return f.response is None and f.request.content == original


def blocked_or_masked(f, original: bytes) -> bool:
    if f.response is not None:
        return True
    body = f.request.content or b""
    return body != original and b"falcon" not in body.lower()


def jmail(text: str) -> bytes:
    # Deliberately NOT chat-shaped (no messages/prompt/query/input) - only the fallback can see it.
    return json.dumps({"rcpt_addr": "bob@example.com", "subj": "weekly", "payload_txt": text, "ts": 1700000000}).encode()


print("\n1) Unknown-shape bodies on a Target domain")
body = jmail("please see project falcon roadmap")
f, log = send(NEW_DOM, "/mail/dispatch", body)
check("json mail BLOCK", blocked_or_masked(f, body), f"body={f.request.content[:160]!r}")
check("fallback path produced the decision", "FULL-BODY SCAN" in log, log[:200])

body = jmail("employee EMP-12345 needs a letter")
f, log = send(NEW_DOM, "/mail/dispatch", body)
got = f.request.content or b""
check("json mail REDACT: id masked", f.response is None and b"EMP-12345" not in got, f"body={got[:200]!r}")
try:
    obj = json.loads(got)
    check("json mail REDACT: other fields intact",
          obj.get("rcpt_addr") == "bob@example.com" and obj.get("subj") == "weekly" and obj.get("ts") == 1700000000,
          str(obj))
except Exception as e:
    check("json mail REDACT: still valid JSON", False, str(e))

body = jmail("lunch at noon tomorrow?")
f, log = send(NEW_DOM, "/mail/dispatch", body)
check("clean mail untouched", untouched(f, body), f"resp={f.response} body={f.request.content[:120]!r}")

body = urllib.parse.urlencode({"to": "bob@example.com", "txt": "about project falcon", "sid": "abc", "ref": "x" * 40}).encode()
f, log = send(NEW_DOM, "/compose/go", body, "application/x-www-form-urlencoded")
check("form-encoded mail BLOCK", blocked_or_masked(f, body), f"body={f.request.content[:160]!r}")

body = urllib.parse.urlencode({"to": "bob@example.com", "txt": "id EMP-54321 here", "ref": "x" * 40}).encode()
f, log = send(NEW_DOM, "/compose/go", body, "application/x-www-form-urlencoded")
got = f.request.content or b""
check("form-encoded REDACT keeps other field", f.response is None and b"EMP-54321" not in got and b"bob%40example.com" in got, f"body={got[:160]!r}")

print("\n2) Must stay untouched")
body = jmail("project falcon")
f, _ = send("news.example.org", "/mail/dispatch", body)
check("non-target host", untouched(f, body))
f, _ = send(NEW_DOM, "/telemetry/log", body)
check("telemetry path", untouched(f, body))
f, _ = send(NEW_DOM, "/static/app.js", body)
check("static asset path", untouched(f, body))
blob = b"\x89PNG\r\n\x1a\n\x00\x00project falcon\x00"
f, _ = send(NEW_DOM, "/mail/dispatch", blob, "application/octet-stream")
check("binary body", untouched(f, blob))
big = jmail("project falcon " + "x" * (300 * 1024))
f, _ = send(NEW_DOM, "/mail/dispatch", big)
check("oversize body (>256KB)", untouched(f, big))

# Page-open session / tracking IDs must never Pin-block or Prompt-Log via FBS.
STATE["rules"].append({
    "id": "r-pin", "name": "Pin", "pattern": r"(?:^|\\D)[1-9]\\d{5}(?:\\D|$)",
    "action": "BLOCK", "active": True, "warning_message": "Pin blocked",
})
ns["get_guard_rules"](force_network=True)

webid = json.dumps({"web_id": 497858, "user_id": 613992, "ts": 1700000000}).encode()
f, log = send(NEW_DOM, "/webid", webid)
check("webid path untouched (no FBS)", untouched(f, webid) and "FULL-BODY SCAN" not in log, log[:200])
ttwid = json.dumps({"ttwid": "497858", "check": 1}).encode()
f, log = send(NEW_DOM, "/ttwid/check/", ttwid)
check("ttwid path untouched (no FBS)", untouched(f, ttwid) and "FULL-BODY SCAN" not in log, log[:200])
tobid = json.dumps({"tobid": 882211, "sid": "aabbccddeeff00112233445566778899"}).encode()
f, log = send(NEW_DOM, "/api/tobid", tobid)
check("tobid path untouched (no FBS)", untouched(f, tobid) and "FULL-BODY SCAN" not in log, log[:200])
place = json.dumps({"placement_id": 613992, "campaign": 497858}).encode()
f, log = send(NEW_DOM, "/thrad-placement-proxy", place)
check("placement-proxy untouched (no FBS)", untouched(f, place) and "FULL-BODY SCAN" not in log, log[:200])
# Same ID-only body on a generic path: ID noise filter must skip (no Pin false-block).
ids_only = json.dumps({"a": 497858, "b": 613992, "c": "deadbeefcafebabe"}).encode()
f, log = send(NEW_DOM, "/api/session/sync", ids_only)
check("id-only body untouched (no FBS)", untouched(f, ids_only) and "FULL-BODY SCAN" not in log, log[:200])
# Real secret text on unknown path still blocks via FBS.
body = jmail("please see project falcon roadmap")
f, log = send(NEW_DOM, "/mail/dispatch2", body)
check("unknown-shape secret still FBS BLOCK", blocked_or_masked(f, body) and "FULL-BODY SCAN" in log, log[:200])

print("\n3) Recognised chat body still handled by the normal path")
chat = json.dumps({"model": "x", "messages": [{"role": "user", "content": "tell me about project falcon"}]}).encode()
f, log = send(NEW_DOM, "/api/chat/send", chat)
check("chat send BLOCK", blocked_or_masked(f, chat), f"body={f.request.content[:160]!r}")
check("chat send not taken by fallback", "FULL-BODY SCAN" not in log, log[:200])

print("\n4) Kill switch")
os.environ["GATEWAY_FULL_BODY_SCAN"] = "0"
body = jmail("fresh text about project falcon plans")
f, log = send(NEW_DOM, "/mail/dispatch", body)
check("GATEWAY_FULL_BODY_SCAN=0 -> untouched", untouched(f, body) and "FULL-BODY SCAN" not in log)
os.environ.pop("GATEWAY_FULL_BODY_SCAN", None)

shutil.rmtree(TMP_HOME, ignore_errors=True)
print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
srv.shutdown()
sys.exit(0 if failed == 0 else 1)
