#!/usr/bin/env python3
"""Static guards: the extension must never print errors on a website.

Two regressions that used to put red console errors on every Target page:

1. Page-origin requests to the local Guard EXE. content.js runs with the page's origin, and Chrome
   (Local Network Access) / Brave (Shields) refuse page-origin requests to 127.0.0.1 ("Permission was
   denied for this request to access the `loopback` address space"). Every EXE call must be relayed by
   background.js (`guard_fetch` / `guard_resolve_base`).
2. HTML-string sinks / Trusted Types policies in page_hook.js. Google pages enforce Trusted Types: an
   innerHTML string or `trustedTypes.createPolicy("...")` there is a CSP violation + console error.

The real-browser proof is scripts/live_check_browser_settings.py (zero-error assertions).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

EXT = Path(__file__).resolve().parents[1] / "extension"
passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} | {detail}")


content = (EXT / "content.js").read_text(encoding="utf-8")
background = (EXT / "background.js").read_text(encoding="utf-8")
hook = (EXT / "page_hook.js").read_text(encoding="utf-8")
base_js = (EXT / "guard_base.js").read_text(encoding="utf-8")

print("1) Guard EXE calls come from the extension origin")
direct = [m.group(0) for m in re.finditer(r"fetch\(\s*base\s*\+\s*[\"']/extension/[^\"']+", content)]
# search-click keeps one documented last-resort direct fallback inside sendDirect().
direct = [d for d in direct if "search-click" not in d]
check("content.js has no fetch(base + '/extension/...') except the search-click last resort", not direct, str(direct))
check("content.js defines guardFetch() relay", "function guardFetch(" in content)
for ep in ("check", "file-progress", "authorize_session"):
    check(f"content.js sends /extension/{ep} through guardFetch", f'guardFetch("/extension/{ep}"' in content)
check("background.js relays guard_fetch", 'msg.type === "guard_fetch"' in background)
check("background.js relays guard_resolve_base", 'msg.type === "guard_resolve_base"' in background)
check("guard_fetch only allows the Guard /extension/ endpoints",
      "(check|file-progress|authorize_session|search-click)" in background)
check("guard_fetch / guard_resolve_base accept only this extension's own senders",
      background.count("sender.id !== chrome.runtime.id") >= 2)
check("guard_base.js: page contexts never probe 127.0.0.1 themselves",
      "guardIsPageContext()" in base_js and "resolveGuardBaseViaBackground" in base_js)

print("\n2) No Trusted Types violations in page_hook.js")
check("no trustedTypes.createPolicy", "createPolicy(" not in hook)
sinks = [m.group(0) for m in re.finditer(r"\.(?:innerHTML|outerHTML)\s*=[^=]|insertAdjacentHTML\(|createContextualFragment\(|document\.write\(|DOMParser\(", hook)]
check("no HTML-string sink (innerHTML/outerHTML/insertAdjacentHTML/DOMParser/document.write)", not sinks, str(sinks[:5]))
check("overlays are built with DOM nodes (_ypBuildOwnMarkup)", "function _ypBuildOwnMarkup(" in hook)

print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
sys.exit(0 if failed == 0 else 1)
