#!/usr/bin/env python3
"""Gemini/Copilot: Apps Monitor vs Browser Monitor must stay independent.

Run:
  apps/browser-guard/.venv/bin/python scripts/test_gemini_copilot_surface_isolation.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-gemini-copilot-iso-")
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


import agent_extension as ax  # noqa: E402
import agent_pac_content as apc  # noqa: E402
import agent_desktop_apps as ada  # noqa: E402
import config_caches_rules as ccr  # noqa: E402
import uploads_detect as ud  # noqa: E402
import extract_office_backend as eob  # noqa: E402


def _pac_hosts_from_targets(targets: list[dict]) -> tuple[list[str], list[str]]:
    """Mirror build_pac_from_targets primary vs apps-only split (no HTTP)."""
    hosts: list[str] = []
    apps_only: list[str] = []
    seen: set[str] = set()
    apps_seen: set[str] = set()
    for t in targets:
        if not isinstance(t, dict):
            continue
        monitored = bool(t.get("monitored")) or str(t.get("status") or "").upper() in ("MONITORED", "BLOCKED")
        block_site = bool(t.get("block_site")) or str(t.get("status") or "").upper() == "BLOCKED"
        apps_on = bool(t.get("apps_monitor_enabled")) if "apps_monitor_enabled" in t else False
        apps_on = apps_on or bool(t.get("block_app"))
        d = apc._normalize_domain(str(t.get("domain") or ""))
        if not d:
            continue
        ask_on = bool(t.get("ask_monitor_enabled")) or bool(t.get("block_ask"))
        if monitored or block_site or ask_on:
            if d not in seen:
                seen.add(d)
                hosts.append(d)
        elif apps_on:
            if d not in apps_seen:
                apps_seen.add(d)
                apps_only.append(d)
    ui_block = {
        "gemini.google.com",
        "bard.google.com",
        "copilot.microsoft.com",
        "copilot.com",
        "chatgpt.com",
        "claude.ai",
    }
    primary_set = {h.lower() for h in hosts}
    companion: list[str] = []
    if apps_only:
        for h in apc._expand_ai_companion_hosts(list(apps_only), desktop_apps=True):
            hl = h.lower().strip(".")
            if hl and hl not in primary_set and hl not in ui_block:
                companion.append(hl)
    return hosts, companion


APPS_ONLY_PAYLOAD = {
    "targets": [
        {
            "domain": "gemini.google.com",
            "platform_name": "Gemini",
            "monitored": False,
            "block_site": False,
            "apps_monitor_enabled": True,
        },
        {
            "domain": "copilot.microsoft.com",
            "platform_name": "Copilot",
            "monitored": False,
            "block_site": False,
            "apps_monitor_enabled": True,
        },
    ]
}

print("\n1) Proxy map — Apps Monitor ON alone (Gemini + Copilot)")
ccr._apply_targets_from_data(APPS_ONLY_PAYLOAD)
ccr._domains_fetched_at = time.time() + 1e9
browser_map = {d.lower() for d in ccr.get_target_domains()}
check("gemini.google.com not in browser MitM map", "gemini.google.com" not in browser_map, str(sorted(browser_map)))
check("copilot.microsoft.com not in browser MitM map", "copilot.microsoft.com" not in browser_map, str(sorted(browser_map)))
check("sydney/substrate not browser-monitored from apps-only Copilot", "sydney.bing.com" not in browser_map, str(sorted(browser_map)))
check("generativelanguage not in browser map (apps API only)", "generativelanguage.googleapis.com" not in browser_map, str(sorted(browser_map)))
check("apps: generativelanguage apps-monitor", ccr.is_apps_monitor_enabled("generativelanguage.googleapis.com"), "")
check("apps: sydney apps-monitor", ccr.is_apps_monitor_enabled("sydney.bing.com"), "")
ok_g, _, _ = ccr.is_monitored_ai_site("gemini.google.com")
ok_c, _, _ = ccr.is_monitored_ai_site("copilot.microsoft.com")
check("is_monitored_ai_site gemini UI false", not ok_g, str(ok_g))
check("is_web_monitored gemini UI false", not ccr.is_web_monitored("gemini.google.com"), "")
check("get_apps_target substrate maps", ccr.get_apps_target("substrate.office.com")[0] != "", "")

print("\n2) Browser Monitor ON alone — desktop apps gate stays OFF")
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
check("browser gemini monitored", ccr.is_web_monitored("gemini.google.com"), "")
check("apps gate gemini OFF", not ccr.is_apps_monitor_enabled("gemini.google.com"), "")
check("UI in browser map when website ON", "gemini.google.com" in {d.lower() for d in ccr.get_target_domains()}, "")
check("companions in browser map", "sydney.bing.com" in {d.lower() for d in ccr.get_target_domains()}, "")

print("\n3) PAC — apps-only soft companions exclude UI hosts")
prim, soft = _pac_hosts_from_targets(APPS_ONLY_PAYLOAD["targets"])
check("apps-only: UI not fail-closed primary", "gemini.google.com" not in {h.lower() for h in prim}, str(prim))
check("apps-only: Copilot UI not primary", "copilot.microsoft.com" not in {h.lower() for h in prim}, str(prim))
check("apps-only: API soft companion present", "generativelanguage.googleapis.com" in soft or "sydney.bing.com" in soft, str(soft))
check("apps-only: gemini UI not soft companion", "gemini.google.com" not in soft, str(soft))

print("\n4) agent_desktop_apps — Apps Monitor gate")
now = time.time()
pair = ("gemini.google.com", "https://gemini.google.com/")
ax._apps_monitor_sites_cache = (now, [])
ax._sites_cache = (now, [])
check("_require_apps_monitor OFF -> None", ada._require_apps_monitor(pair) is None, "")
check(
    "_file_dlp_active false when browser monitor off",
    not ada._file_dlp_active("gemini.google.com"),
    "",
)

ax._apps_monitor_sites_cache = (now, ["gemini.google.com"])
check("_require_apps_monitor ON -> host", ada._require_apps_monitor(pair) is not None, "")
ax._sites_cache = (now, ["gemini.google.com"])
check("_file_dlp_active true when browser monitor ON", ada._file_dlp_active("gemini.google.com"), "")

print("\n5) Upload cache — surface app vs browser")
eob._client_ua_tls.force_monitor = "app"
ccr._UPLOAD_FILE_CACHE.clear()
ccr._UPLOAD_FILE_QUEUES.clear()
dom = "copilot.microsoft.com"
app_entry = {
    "file_name": "iso-test.pdf",
    "raw_bytes": b"%PDF-1.4 iso test bytes for surface isolation",
    "content_type": "application/pdf",
    "ts": time.time(),
    "monitor": "app",
    "cache_uid": "iso-app-1",
}
alias = dom
surf_app = "app"
key_app = ud._upload_cache_key(alias, "name", "iso-test.pdf", surface=surf_app)
ccr._UPLOAD_FILE_CACHE[key_app] = app_entry
eob._client_ua_tls.force_monitor = "browser"
surf_br = ud._current_monitor_surface(dom)
check("browser surface tag", surf_br == "browser", surf_br)
key_br_lookup = ud._upload_cache_key(alias, "name", "iso-test.pdf", surface=surf_br)
check("scoped keys differ app|browser", key_app != key_br_lookup, f"{key_app} vs {key_br_lookup}")
br_hit = ccr._UPLOAD_FILE_CACHE.get(key_br_lookup)
check("browser Send does not pop app cache row", br_hit is None, str(br_hit))
check("_entry_matches_surface rejects cross-surface", not ud._entry_matches_surface(app_entry, "browser"), "")

print("\n6) Website companion expand — Gemini/Copilot browser path unchanged")
gem_web = apc._expand_ai_companion_hosts(["gemini.google.com"], desktop_apps=False)
cop_web = apc._expand_ai_companion_hosts(["copilot.microsoft.com"], desktop_apps=False)
check("website Gemini keeps UI in expand set", "gemini.google.com" in gem_web, str(gem_web))
check("website Copilot sydney", "sydney.bing.com" in cop_web, str(cop_web))

print(f"\nTOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
sys.exit(0 if failed == 0 else 1)