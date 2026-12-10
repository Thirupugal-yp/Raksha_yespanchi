#!/usr/bin/env python3
"""Probe: brand-new Target Domain (Gmail-like) — typed text must predict, background noise must not.

Offline, extractor level only (no network, no backend writes). Run:
  .venv-guard/bin/python scripts/probe_new_domain_predict.py
"""
from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = ROOT / "proxy" / "gateway_proxy_parts"
sys.path.insert(0, str(PARTS))
sys.path.insert(0, str(ROOT / "agent"))

import importlib.util  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402

# Load exactly like mitmproxy (-s browser_ai_proxy.py) so every helper lives in one namespace.
_tmp = tempfile.mkdtemp(prefix="guard-probe-")
os.environ["HOME"] = _tmp
os.environ["APPDATA"] = _tmp
os.environ["LOCALAPPDATA"] = _tmp
# Test the plain .py sources (the shipped .enc bundle only changes after encrypt_proxy_bundle.py).
import shutil  # noqa: E402

_src = Path(_tmp) / "proxy"
_USE_ENC = "--enc" in sys.argv  # test the shipped encrypted bundle instead of the .py sources
(_src / "gateway_proxy_parts").mkdir(parents=True)
shutil.copy2(ROOT / "proxy" / "browser_ai_proxy.py", _src / "browser_ai_proxy.py")
for _f in (ROOT / "proxy" / "gateway_proxy_parts").glob("*.py"):
    shutil.copy2(_f, _src / "gateway_proxy_parts" / _f.name)
shutil.copy2(ROOT / "proxy" / "gateway_proxy_parts" / "MANIFEST.txt", _src / "gateway_proxy_parts" / "MANIFEST.txt")
_spec = importlib.util.spec_from_file_location(
    "browser_ai_proxy", str((ROOT / "proxy" if _USE_ENC else _src) / "browser_ai_proxy.py")
)
_bap = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = _bap
_spec.loader.exec_module(_bap)
ns = _bap.__dict__


class hp:  # noqa: N801 - thin facade over the loaded bundle namespace
    extract_prompt_universal = staticmethod(ns["extract_prompt_universal"])
    _should_intercept_extracted_prompt = staticmethod(ns["_should_intercept_extracted_prompt"])


# Pretend the new domain was added + monitored in Target Websites.
_orig_mon = ns["is_monitored_ai_site"]
ns["is_monitored_ai_site"] = lambda h, *a, **k: (True, "mail.google.com") if "mail.google.com" in (h or "") else _orig_mon(h, *a, **k)

HOST = "mail.google.com"
TYPED = "please share the salary sheet for employee EMP-12345 tomorrow"

J = "application/json"
F = "application/x-www-form-urlencoded;charset=UTF-8"
PB = "application/json+protobuf"
TXT = "text/plain;charset=UTF-8"


def enc(o):
    return json.dumps(o, separators=(",", ":")).encode()


# (name, path, content-type, body bytes, must_predict)
CASES = [
    # ---- real user text ----
    ("compose JSON chat-like", "/mail/u/0/send", J, enc({"to": "a@b.com", "subject": "hi", "body": TYPED}), True),
    ("compose message field", "/api/compose", J, enc({"message": TYPED}), True),
    ("compose form-urlencoded", "/mail/u/0/?ui=2&act=sm", F,
     urllib.parse.urlencode({"to": "a@b.com", "subject": "hello", "body": TYPED}).encode(), True),
    ("batchexecute f.req", "/_/Mail/data/batchexecute?rpcids=abc", F,
     ("f.req=" + urllib.parse.quote(json.dumps([[["abc", json.dumps([TYPED]), None, "generic"]]]))).encode(), True),
    ("json+protobuf draft send", "/sync/u/0/i/s?hl=en", PB, enc([[None, None, ["Subject line", TYPED]]]), True),
    ("plain text send", "/send", TXT, TYPED.encode(), True),
    ("openai-style messages", "/v1/chat", J, enc({"messages": [{"role": "user", "content": TYPED}]}), True),
    ("short ok", "/api/chat", J, enc({"prompt": "ok"}), True),
    ("numbers only", "/api/chat", J, enc({"prompt": "613002"}), True),
    ("tamil text", "/api/chat", J, enc({"prompt": "என் சம்பளம் என்ன"}), True),
    # ---- background noise: must NOT predict ----
    ("telemetry log", "/_/jserror", J, enc({"error": "TypeError x is undefined", "ua": "Mozilla/5.0", "v": "1.2.3"}), False),
    ("analytics events", "/log?format=json", J, enc({"events": [{"name": "PAGE_VIEW", "ts": 1}], "client": "gmail"}), False),
    ("ping", "/ping", TXT, b"ping", False),
    ("heartbeat json", "/api/heartbeat", J, enc({"status": "ok", "ts": 1700000000, "session": "abc123"}), False),
    ("settings sync", "/sync/u/0/i/fd", PB, enc([[1, 2, 3], ["INBOX", "SENT"], 0]), False),
    ("autocomplete", "/complete/search?q=sal", TXT, b"", False),
    ("static asset", "/_/scs/mail-static/_/js/k=main.js", TXT, b"", False),
    ("request envelope only", "/api/v1/x", J, enc({"model": "x", "temperature": 0.7, "foo": "bar"}), False),
    ("login", "/accounts/login", F, urllib.parse.urlencode({"email": "a@b.com", "pass": "x1y2z3"}).encode(), False),
    ("empty body POST", "/mail/u/0/", J, b"", False),
]

bad = 0
for name, path, ct, body, want in CASES:
    url = f"https://{HOST}{path}"
    try:
        got = hp.extract_prompt_universal(body, ct, host=HOST, url=url)
        ok_send = bool(got) and hp._should_intercept_extracted_prompt(
            got, path, body.decode("utf-8", "ignore"), HOST, host=HOST, raw_bytes=body
        )
    except Exception as e:  # noqa: BLE001
        got, ok_send = f"EXC {type(e).__name__}: {e}", False
    if want and ok_send:
        # the typed text itself (not a subject/label fragment) must be what is predicted
        need = {"short ok": "ok", "numbers only": "613002", "tamil text": "சம்பளம்"}.get(name, "salary sheet")
        ok_send = need in str(got)
    status = "PASS" if ok_send == want else "FAIL"
    if status == "FAIL":
        bad += 1
    print(f"{status}  want={'predict' if want else 'skip   '} got={'predict' if ok_send else 'skip   '}  {name:28s} -> {str(got)[:70]!r}")

print(f"\n{len(CASES) - bad}/{len(CASES)} ok")
sys.exit(1 if bad else 0)
