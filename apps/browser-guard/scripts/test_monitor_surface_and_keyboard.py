#!/usr/bin/env python3
"""Browser-vs-App tagging must be exact, and Guard must never type into the page.

Covers the intermittent "browser prompt logged as App" causes and the stray Cmd+A:
  1. OS reuses an ephemeral client port: an old ChatGPT-app socket must not tag a new Chrome tab.
  2. One failed process lookup must not pin a Chrome tab to the UA/sticky fallback for 45 s.
  3. Opening a Gemini tab (document GET) must beat a stale "Ask Gemini panel" state.
  4. Cmd+A / Cmd+V / Delete injection is skipped when focus is clearly not a text field.

Run: python3 scripts/test_monitor_surface_and_keyboard.py
"""

from __future__ import annotations

import os
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

import extract_office_backend as eob  # noqa: E402
import guard_platform as gp  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool) -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}")


CHROME_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36"
)

# Sticky says "a desktop app was just active" for every domain: the worst case.
gp.is_desktop_monitor_active = lambda d="": True
eob.is_desktop_monitor_active = lambda d="": True


def set_client(ua: str, port: int, conn_id: str) -> None:
    t = eob._client_ua_tls
    t.ua, t.peer_ip, t.port, t.conn_id, t.force_monitor = ua, "127.0.0.1", port, conn_id, ""


print("1. ephemeral port reuse")
eob._proc_cache.clear()
owner = {"name": "ChatGPT"}
eob._process_name_for_local_port_mac = lambda port: owner["name"]
set_client(CHROME_UA, 50123, "conn-A")
check("desktop ChatGPT socket -> app", eob.classify_client_monitor("chatgpt.com") == "app")
owner["name"] = "Google Chrome Helper"  # same port, new connection, now Chrome
set_client(CHROME_UA, 50123, "conn-B")
check("same port, new Chrome connection -> browser (not stale app)",
      eob.classify_client_monitor("chatgpt.com") == "browser")
set_client(CHROME_UA, 50123, "conn-A")
check("old connection id still cached as app", eob.classify_client_monitor("chatgpt.com") == "app")

print("2. failed lookup is not pinned")
eob._proc_cache.clear()
calls = {"n": 0}


def flaky(port):
    calls["n"] += 1
    return "" if calls["n"] == 1 else "Google Chrome Helper"


eob._process_name_for_local_port_mac = flaky
set_client(CHROME_UA, 50200, "conn-C")
first = eob.classify_client_monitor("chatgpt.com")  # lsof miss -> Chrome UA -> browser
check("lookup miss with Chrome UA -> browser (sticky never wins)", first == "browser")
key = (50200, "conn-C")
name, ts = eob._proc_cache[key]
eob._proc_cache[key] = (name, ts - 3.0)  # 3 s later
second = eob.classify_client_monitor("chatgpt.com")
check("miss retried after 2 s (second lookup ran)", calls["n"] == 2)
check("retry result -> browser", second == "browser")

print("3. Gemini tab opened after Ask-Gemini panel")
try:
    import responses_addon as ra  # noqa: E402

    class _Req:
        def __init__(self, method, path, headers=None):
            self.method = method
            self.path = path
            self.pretty_host = "gemini.google.com"
            self.url = "https://gemini.google.com" + path
            self.headers = headers or {}

    class _Flow:
        def __init__(self, *a, **k):
            self.request = _Req(*a, **k)

    now = time.time()
    ra._gm_surface["glic"] = now - 5      # Ask-Gemini panel used 5 s ago
    ra._gm_surface["app"] = now - 120     # Gemini tab last seen 2 min ago
    stale_panel = ra._gm_surface["glic"] > ra._gm_surface["app"]
    check("precondition: stale state says Ask panel (would tag App)", stale_panel)
    ra._note_gemini_surface(_Flow("GET", "/app", {"Sec-Fetch-Dest": "document"}))
    check("opening gemini.google.com/app marks the tab surface",
          ra._gm_surface["app"] >= ra._gm_surface["glic"])
    ra._note_gemini_surface(_Flow("GET", "/glic", {"Sec-Fetch-Dest": "document"}))
    check("opening /glic panel marks the panel surface",
          ra._gm_surface["glic"] >= ra._gm_surface["app"])
    before = dict(ra._gm_surface)
    ra._note_gemini_surface(_Flow("GET", "/app/xyz.js", {"Sec-Fetch-Dest": "script"}))
    check("sub-resource GET does not change surface", ra._gm_surface == before)
except Exception as exc:  # pragma: no cover
    check(f"responses_addon import/run ({exc})", False)

print("4. keyboard injection guard (AX focus role)")
import agent_desktop_apps as ada  # noqa: E402


def fake_ax(role, has_range=False, focused=True):
    m = types.ModuleType("ApplicationServices")

    def copy_attr(el, attr, _):
        if attr == "AXFocusedUIElement":
            return (0, object()) if focused else (-25212, None)
        if attr == "AXRole":
            return (0, role)
        if attr == "AXSelectedTextRange":
            return (0, (0, 0)) if has_range else (-25205, None)
        return (-25205, None)

    m.AXUIElementCopyAttributeValue = copy_attr
    m.AXUIElementCreateApplication = lambda pid: object()
    m.AXUIElementCreateSystemWide = lambda: object()
    m.kAXFocusedUIElementAttribute = "AXFocusedUIElement"
    m.kAXRoleAttribute = "AXRole"
    return m


saved = sys.modules.get("ApplicationServices")
try:
    for role, rng, focused, want, label in [
        ("AXWebArea", False, True, True, "page body focused -> skip injection"),
        ("AXButton", False, True, True, "button focused -> skip injection"),
        ("AXLink", False, True, True, "link focused -> skip injection"),
        ("AXTextArea", False, True, False, "text area focused -> inject allowed"),
        ("AXTextField", False, True, False, "text field focused -> inject allowed"),
        ("AXGroup", False, True, False, "generic group (Electron composer) -> inject allowed"),
        ("AXWebArea", True, True, False, "editable web area with caret -> inject allowed"),
        ("AXWebArea", False, False, False, "focus unknown -> legacy behaviour (allowed)"),
    ]:
        sys.modules["ApplicationServices"] = fake_ax(role, rng, focused)
        check(label, ada._mac_focus_is_non_text(1234) is want)
finally:
    if saved is not None:
        sys.modules["ApplicationServices"] = saved
    else:
        sys.modules.pop("ApplicationServices", None)

print(f"\nMonitor/keyboard summary: Passed={passed}, Failed={failed}")
if failed:
    sys.exit(1)
print("ALL MONITOR SURFACE + KEYBOARD GUARD TESTS PASSED")
