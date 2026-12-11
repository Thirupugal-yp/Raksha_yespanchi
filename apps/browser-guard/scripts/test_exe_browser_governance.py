#!/usr/bin/env python3
"""EXE-only Browser Settings enforcement for web browsers (no extension needed).

Covers:
  Proxy  : file download block (attachment / file navigation, CDN via Referer),
           target-list matching, non-target allowed, "Extension Required" gate default off.
No network, no config changes (all backend calls stubbed).
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BG = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG, "proxy"))
sys.path.insert(0, os.path.join(BG, "agent"))

PASS = FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


# ── Proxy: download block ─────────────────────────────────────────────────────
print("\n[1] Proxy download block (EXE)")
import browser_ai_proxy as bap  # noqa: E402
from mitmproxy.test import tflow  # noqa: E402

ns = vars(bap)
posted = []
ns["urllib"].request.urlopen = lambda *a, **k: posted.append(a)  # no network
TARGETS = {"chatgpt.com", "claude.ai"}
ns["detect_target"] = lambda h: (any((h or "").endswith(t) for t in TARGETS), h, h)


def set_controls(**kw):
    c = {"enabled": True, "block_upload": False, "block_download": False,
         "download_target_websites": "", "governance_target_websites": "",
         "download_block_message": "", "governance_block_message": ""}
    c.update(kw)
    ns["_cached_controls"] = c
    ns["_controls_from_backend"] = True
    ns["_controls_fetched_at"] = 9e18


Addon = next(v for v in ns.values() if isinstance(v, type) and v.__name__ == "BrowserAIInterceptor")
addon = Addon.__new__(Addon)


def dl_flow(host, path, resp_headers, req_headers=None):
    f = tflow.tflow(resp=True)
    f.request.host, f.request.port, f.request.scheme, f.request.path = host, 443, "https", path
    f.request.headers["host"] = host
    for k, v in (req_headers or {}).items():
        f.request.headers[k] = v
    from mitmproxy import http as _mh
    f.response = _mh.Response.make(200, b"%PDF-1.4 data", resp_headers)
    f.response.stream = False
    return f


def run(f):
    addon.responseheaders(f)
    return f.response


# Per-control list semantics (config_caches_rules._control_site_applies): empty/none = off,
# ALL/* = admin Target Websites. The old test relied on an empty list meaning "targets".
set_controls(block_download=True, download_target_websites="ALL")
r = run(dl_flow("chatgpt.com", "/backend-api/files/x/download",
                {"content-type": "application/pdf", "content-disposition": 'attachment; filename="report.pdf"'}))
check("attachment on target site blocked (403)", r.status_code == 403 and r.headers.get("X-YP-Raksha") == "download-blocked")
check("block page names the file", b"report.pdf" in (r.content or b""))

r = run(dl_flow("files.oaiusercontent.com", "/file-abc",
                {"content-type": "application/octet-stream", "content-disposition": "attachment; filename=data.csv"},
                {"referer": "https://chatgpt.com/c/123"}))
check("CDN download started from target page (Referer) blocked", r.status_code == 403)

r = run(dl_flow("claude.ai", "/api/export.zip", {"content-type": "application/zip"}, {"sec-fetch-dest": "document"}))
check("file navigation (no Content-Disposition) blocked", r.status_code == 403)

r = run(dl_flow("example.com", "/x.pdf", {"content-type": "application/pdf", "content-disposition": "attachment"}))
check("non-target site download allowed", r.status_code == 200)

r = run(dl_flow("chatgpt.com", "/backend-api/conversation", {"content-type": "application/json"}))
check("normal JSON API response untouched", r.status_code == 200)

set_controls(block_download=False)
r = run(dl_flow("chatgpt.com", "/f.pdf", {"content-type": "application/pdf", "content-disposition": "attachment"}))
check("block_download OFF → download allowed", r.status_code == 200)

set_controls(block_download=True, download_target_websites="claude.ai")
r = run(dl_flow("chatgpt.com", "/f.pdf", {"content-type": "application/pdf", "content-disposition": "attachment"}))
check("download list = claude.ai → chatgpt.com allowed", r.status_code == 200)
r = run(dl_flow("claude.ai", "/f.pdf", {"content-type": "application/pdf", "content-disposition": "attachment"}))
check("download list = claude.ai → claude.ai blocked", r.status_code == 403)

set_controls(block_download=True, download_target_websites="newsite.example")
r = run(dl_flow("app.newsite.example", "/f.docx", {"content-disposition": "attachment; filename=a.docx"}))
check("any admin-added new domain (subdomain) blocked — no hardcode", r.status_code == 403)

os.environ.pop("GATEWAY_REQUIRE_BROWSER_EXTENSION", None)
check("'Extension Required' page gate default OFF (EXE fallback)", ns["extension_gate_enforced"]() is False)

# The agent-side hotkey / clipboard / screenshot fallback ("[2] Agent browser governance") was removed
# together with the desktop keyboard hooks; the extension now owns those controls and
# scripts/live_check_browser_settings.py drives them in a real browser.

print(f"\nFinal Test Summary: Passed={PASS}, Failed={FAIL}")
sys.exit(1 if FAIL else 0)
