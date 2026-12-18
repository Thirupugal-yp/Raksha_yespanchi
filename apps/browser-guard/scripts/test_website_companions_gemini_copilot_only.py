#!/usr/bin/env python3
"""Website companions = Gemini/Copilot only; ChatGPT/Claude gated to Apps Monitor.

Run:
  .venv-guard/bin/python scripts/test_website_companions_gemini_copilot_only.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-companions-")
os.environ["HOME"] = TMP
os.environ["APPDATA"] = TMP
os.environ["LOCALAPPDATA"] = TMP
sys.path.insert(0, str(BG / "agent"))
sys.path.insert(0, str(BG / "proxy" / "gateway_proxy_parts"))

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


import agent_pac_content as apc  # noqa: E402
import config_caches_rules as ccr  # noqa: E402
import desktop_ai_catalog as dac  # noqa: E402

print("\n1) PAC expand — website vs apps")
web = apc._expand_ai_companion_hosts(["chatgpt.com", "claude.ai"], desktop_apps=False)
check("website: no api.openai.com", "api.openai.com" not in web, str(web))
check("website: no oaiusercontent.com", "oaiusercontent.com" not in web, str(web))
check("website: no api.anthropic.com", "api.anthropic.com" not in web, str(web))

apps = apc._expand_ai_companion_hosts(["chatgpt.com", "claude.ai"], desktop_apps=True)
check("apps: api.openai.com present", "api.openai.com" in apps, str(apps))
check("apps: api.anthropic.com present", "api.anthropic.com" in apps, str(apps))

gem = apc._expand_ai_companion_hosts(["gemini.google.com"], desktop_apps=False)
check("website Gemini: generativelanguage", "generativelanguage.googleapis.com" in gem, str(gem))
cop = apc._expand_ai_companion_hosts(["copilot.microsoft.com"], desktop_apps=False)
check("website Copilot: sydney.bing.com", "sydney.bing.com" in cop, str(cop))

print("\n2) Proxy target map — ChatGPT browser alone does not invent API hosts")
ccr._apply_targets_from_data(
    {
        "targets": [
            {
                "domain": "chatgpt.com",
                "platform_name": "ChatGPT",
                "monitored": True,
                "block_site": False,
                "apps_monitor_enabled": False,
            },
            {
                "domain": "claude.ai",
                "platform_name": "Claude",
                "monitored": True,
                "block_site": True,
                "apps_monitor_enabled": False,
            },
            {
                "domain": "brand-new-ai-e2e.io",
                "platform_name": "Brand New",
                "monitored": True,
                "block_site": False,
            },
        ]
    }
)
ccr._domains_fetched_at = time.time() + 1e9
doms = ccr.get_target_domains()
check("chatgpt.com in map", "chatgpt.com" in {d.lower() for d in doms}, str(sorted(doms)[:20]))
check(
    "no auto api.openai.com from ChatGPT website",
    "api.openai.com" not in {d.lower() for d in doms},
    str(sorted(doms)),
)
check(
    "no auto api.anthropic.com from Claude site block",
    "api.anthropic.com" not in {d.lower() for d in doms},
    str(sorted(doms)),
)
ok_new, dom_new, _ = ccr.is_monitored_ai_site("chat.brand-new-ai-e2e.io")
check("brand-new domain monitored", ok_new, f"{ok_new=} {dom_new=}")

print("\n2b) Block-app ChatGPT/Claude: API siblings are app-locked, never in the browser map")
ccr._apply_targets_from_data(
    {
        "targets": [
            {"domain": "chatgpt.com", "platform_name": "ChatGPT", "monitored": False, "apps_monitor_enabled": True,
             "block_app": True, "block_site": False},
            {"domain": "claude.ai", "platform_name": "Claude", "monitored": False, "apps_monitor_enabled": True,
             "block_app": True, "block_site": False},
        ]
    }
)
ccr._domains_fetched_at = time.time() + 1e9
doms = {d.lower() for d in ccr.get_target_domains()}
check("api.openai.com not in browser map", "api.openai.com" not in doms, str(sorted(doms)))
check("api.anthropic.com not in browser map", "api.anthropic.com" not in doms, str(sorted(doms)))
with ccr._cache_lock:
    _ba = {d.lower() for d in ccr._cached_blocked_apps}
check("api.openai.com app-locked", "api.openai.com" in _ba, str(sorted(_ba)))
check("api.anthropic.com app-locked", "api.anthropic.com" in _ba, str(sorted(_ba)))
dom_a, plat_a = ccr.get_apps_target("api.openai.com")
check("get_apps_target maps API sibling to the ChatGPT app", dom_a == "api.openai.com" and plat_a == "ChatGPT", f"{dom_a} {plat_a}")

print("\n3) Gemini/Copilot website companions still inject")
ccr._apply_targets_from_data(
    {
        "targets": [
            {
                "domain": "gemini.google.com",
                "platform_name": "Gemini",
                "monitored": True,
                "apps_monitor_enabled": False,
            },
            {
                "domain": "copilot.microsoft.com",
                "platform_name": "Copilot",
                "monitored": True,
                "apps_monitor_enabled": False,
            },
        ]
    }
)
ccr._domains_fetched_at = time.time() + 1e9
doms = {d.lower() for d in ccr.get_target_domains()}
check("Gemini companion generativelanguage", "generativelanguage.googleapis.com" in doms, str(sorted(doms)))
check("Copilot companion sydney.bing.com", "sydney.bing.com" in doms, str(sorted(doms)))

print("\n4) Apps Monitor ON — ChatGPT/Claude API siblings tagged for apps")
ccr._apply_targets_from_data(
    {
        "targets": [
            {
                "domain": "chatgpt.com",
                "platform_name": "ChatGPT",
                "monitored": False,
                "apps_monitor_enabled": True,
            },
            {
                "domain": "claude.ai",
                "platform_name": "Claude",
                "monitored": False,
                "apps_monitor_enabled": True,
            },
        ]
    }
)
ccr._domains_fetched_at = time.time() + 1e9
check("apps: api.openai.com apps-monitor", ccr.is_apps_monitor_enabled("api.openai.com"), "")
check("apps: api.anthropic.com apps-monitor", ccr.is_apps_monitor_enabled("api.anthropic.com"), "")
# Browser tabs on UI host must stay unmonitored when only Apps Monitor is ON.
ok_web, _, _ = ccr.is_monitored_ai_site("chatgpt.com")
check("apps-only: chatgpt.com browser not web-monitored", not ok_web, str(ok_web))

print("\n5) Companion auto-learn never promotes ChatGPT/Claude desktop CDNs to browser")
import companion_hosts as ch  # noqa: E402

check(
    "candidate rejects files.oaiusercontent.com",
    ch.is_candidate_host("files.oaiusercontent.com", "chatgpt.com") is False,
)
check(
    "candidate rejects api.anthropic.com",
    ch.is_candidate_host("api.anthropic.com", "claude.ai") is False,
)
check(
    "candidate still allows cross-host upload CDN of a custom Target",
    ch.is_candidate_host("uploads.brand-new-cdn.net", "brand-new-ai-e2e.io") is True,
)
# Even a stale companion_of row must not enter the browser map.
ccr._apply_targets_from_data(
    {
        "targets": [
            {
                "domain": "chatgpt.com",
                "platform_name": "ChatGPT",
                "monitored": True,
                "apps_monitor_enabled": False,
            },
            {
                "domain": "files.oaiusercontent.com",
                "platform_name": "ChatGPT",
                "monitored": True,
                "companion_of": "chatgpt.com",
                "apps_monitor_enabled": False,
            },
        ]
    }
)
ccr._domains_fetched_at = time.time() + 1e9
doms = {d.lower() for d in ccr.get_target_domains()}
check(
    "stale companion_of oaiusercontent skipped from browser map",
    "files.oaiusercontent.com" not in doms and "oaiusercontent.com" not in doms,
    str(sorted(doms)),
)
check(
    "graph.microsoft.com not injected as Copilot browser companion",
    "graph.microsoft.com" not in doms,
    str(sorted(doms)),
)
ccr._apply_targets_from_data(
    {
        "targets": [
            {
                "domain": "copilot.microsoft.com",
                "platform_name": "Copilot",
                "monitored": True,
            },
        ]
    }
)
ccr._domains_fetched_at = time.time() + 1e9
doms = {d.lower() for d in ccr.get_target_domains()}
check(
    "Copilot website still gets sydney companion",
    "sydney.bing.com" in doms,
    str(sorted(doms)),
)
check(
    "Copilot website does not MitM graph.microsoft.com",
    "graph.microsoft.com" not in doms,
    str(sorted(doms)),
)

print("\n6) Target Apps catalog still hardcoded (smoke)")
check("Perplexity not in Target Apps catalog", "perplexity" not in str(dac.DESKTOP_AI_WIN_EXES).lower() + str(dac.DESKTOP_AI_MAC_APPS).lower())
for exe, host in (
    ("chatgpt.exe", "chatgpt.com"),
    ("claude.exe", "claude.ai"),
    ("gemini.exe", "gemini.google.com"),
    ("copilot.exe", "copilot.microsoft.com"),
):
    got = dac.DESKTOP_AI_WIN_EXES.get(exe)
    check(f"catalog {exe} → {host}", bool(got) and got[0] == host, str(got))
for name, host in (
    ("ChatGPT", "chatgpt.com"),
    ("Claude", "claude.ai"),
    ("Gemini", "gemini.google.com"),
    ("Copilot", "copilot.microsoft.com"),
):
    got = dac.DESKTOP_AI_MAC_APPS.get(name)
    check(f"catalog mac {name} → {host}", bool(got) and got[0] == host, str(got))

print(f"\nTOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
sys.exit(0 if failed == 0 else 1)
