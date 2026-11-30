#!/usr/bin/env python3
"""EXE-only Browser Settings enforcement for web browsers (no extension needed).

Covers:
  Proxy  : file download block (attachment / file navigation, CDN via Referer),
           target-list matching, non-target allowed, "Extension Required" gate default off.
  Agent  : browser tab policy (target sites only, no "any rule → every site"),
           clipboard / Ctrl+S / screenshot hotkeys swallowed on target tabs,
           extension live → EXE stays out, non-browser / non-target untouched,
           omnibox URL parsing.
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

# ── Agent: browser hotkeys / policy ──────────────────────────────────────────
print("\n[2] Agent browser governance (EXE fallback)")
import agent_desktop_apps as d  # noqa: E402
import agent_extension as ax  # noqa: E402

GOV = {}
d._desktop_gov = lambda: GOV
ax.monitored_hosts = lambda: ["chatgpt.com", "claude.ai", "gemini.google.com", "newsite.example"]
logged = []
d._log_desktop_governance = lambda *a, **k: logged.append((a[2], k.get("monitor")))
d._empty_clipboard = lambda: None
keys = set()
d._key_down = lambda vk: vk in keys


def press(host, vk, mods=()):
    keys.clear()
    keys.update(mods)
    logged.clear()
    return d._try_block_desktop_governance(host, f"https://{host}/", vk, policy=d._browser_policy, where="website")


GOV.update(block_clipboard=True, block_screenshot=True, block_download=True, block_drag_drop=True)
check("toggle ON + no target list (UI 'None') → nothing blocked", not any([
    press("chatgpt.com", d._VK_C, [d._VK_CONTROL]), press("chatgpt.com", d._VK_SNAPSHOT),
    press("chatgpt.com", d._VK_S, [d._VK_CONTROL])]))
GOV.update(clipboard_target_websites="ALL", screenshot_target_websites="ALL",
           download_target_websites="ALL", drag_drop_target_websites="ALL")
check("Ctrl+C on target tab swallowed", press("chatgpt.com", d._VK_C, [d._VK_CONTROL]) is True)
check("…logged as Browser monitor", bool(logged) and logged[0][1] == "browser", str(logged))
check("Ctrl+V on target tab swallowed", press("claude.ai", d._VK_V, [d._VK_CONTROL]) is True)
check("Shift+Insert paste swallowed", press("claude.ai", d._VK_INSERT, [d._VK_SHIFT]) is True)
check("PrintScreen on target tab swallowed", press("chatgpt.com", d._VK_SNAPSHOT) is True)
check("Win+Shift+S snip swallowed", press("chatgpt.com", d._VK_S, [d._VK_LWIN, d._VK_SHIFT]) is True)
check("Ctrl+S save on target tab swallowed", press("chatgpt.com", d._VK_S, [d._VK_CONTROL]) is True)
check("plain typing 'c' NOT swallowed", press("chatgpt.com", d._VK_C) is False)
check("Ctrl+C on non-target site (google.com) allowed", press("google.com", d._VK_C, [d._VK_CONTROL]) is False)
check("new admin domain subdomain covered", press("app.newsite.example", d._VK_C, [d._VK_CONTROL]) is True)

GOV.clear(); GOV.update(block_clipboard=True, clipboard_target_websites="claude.ai")
check("clipboard list claude.ai → chatgpt.com allowed", press("chatgpt.com", d._VK_C, [d._VK_CONTROL]) is False)
check("clipboard list claude.ai → claude.ai blocked", press("claude.ai", d._VK_C, [d._VK_CONTROL]) is True)

GOV.clear(); GOV.update(block_clipboard=False, block_screenshot=False, block_download=False)
check("all toggles OFF → nothing blocked", not any([
    press("chatgpt.com", d._VK_C, [d._VK_CONTROL]), press("chatgpt.com", d._VK_SNAPSHOT),
    press("chatgpt.com", d._VK_S, [d._VK_CONTROL])]))

# extension live → EXE does nothing in browsers
GOV.update(block_clipboard=True)
d._browser_tab[111] = ("chatgpt.com", 0.0)
d._root_hwnd = lambda h: h
d._ext_live_cache = (9e18, True)
check("extension live → EXE browser fallback off", d._browser_target_for("chrome.exe", 111) is None)
check("owner=extension when live", d.browser_enforcement_owner() == "extension")
d._ext_live_cache = (9e18, False)
check("extension missing → EXE uses tab host", d._browser_target_for("chrome.exe", 111) == ("chatgpt.com", "https://chatgpt.com/"))
check("owner=guard when extension off", d.browser_enforcement_owner() == "guard")
check("non-browser exe ignored", d._browser_target_for("notepad.exe", 111) is None)

# Mac Mode B parity (no osascript): live → None; off → uses cached host
d._mac_browser_tab_cache = (9e18, "chrome|com.google.Chrome", "chatgpt.com")
d._ext_live_cache = (9e18, True)
check("mac extension live → Mode B off", d._mac_browser_target_for("Google Chrome", "com.google.Chrome", allow_osascript=False) is None)
d._ext_live_cache = (9e18, False)
check(
    "mac extension off → Guard uses tab host",
    d._mac_browser_target_for("Google Chrome", "com.google.Chrome", allow_osascript=False)
    == ("chatgpt.com", "https://chatgpt.com/"),
)

for t, want in [("chatgpt.com/c/x", "chatgpt.com"), ("https://www.claude.ai/new", "claude.ai"),
                ("Search Google or type a URL", ""), ("gemini.google.com", "gemini.google.com")]:
    check(f"omnibox {t!r} → {want!r}", d._host_from_omnibox(t) == want)

print(f"\nFinal Test Summary: Passed={PASS}, Failed={FAIL}")
sys.exit(1 if FAIL else 0)
