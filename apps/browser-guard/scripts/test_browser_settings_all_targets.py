#!/usr/bin/env python3
"""Exhaustive test suite for Browser Settings (Governance Controls)
Across ALL Target Domains in YP Raksha / Gateway Guard.

Verifies:
1. File Upload Policy (Block All vs Scoped Target Websites)
2. File Extension / Type Filtering (Blocklist vs Allowlist modes)
3. File Download & Export Restrictions
4. Clipboard Restriction (Copy & Paste)
5. Drag & Drop Ingestion Blocking
6. Screenshot & Screen Capture Protection
7. Corporate Account & Domain Authorization (Company vs Personal Email)
8. Native Desktop App Governance Backstop
9. Local Cache & Persistence (governance_cache.json)

Targets tested:
- chatgpt.com
- claude.ai
- gemini.google.com
- copilot.microsoft.com
- chat.deepseek.com
- perplexity.ai
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

import agent_http as ah
import agent_extension as ax
import agent_desktop_apps as ada
import guard_platform

# Mock network calls to run 100% offline and instant
ah._http_json = lambda *a, **kw: (0, None)
ah._http_get_text = lambda *a, **kw: None
ax._http_json = lambda *a, **kw: (0, None)
ax._http_get_text = lambda *a, **kw: None
ax.GATEWAY_BACKEND_URL = ""

TARGET_DOMAINS = [
    "chatgpt.com",
    "claude.ai",
    "gemini.google.com",
    "copilot.microsoft.com",
    "chat.deepseek.com",
    "perplexity.ai",
]

ax.monitored_hosts = lambda: list(TARGET_DOMAINS)
ax.apps_monitor_hosts = lambda: list(TARGET_DOMAINS)
ax.dynamic_rules = lambda: []

passed = 0
failed = 0

def test(name: str, cond: bool, detail: str = ""):
    global passed, failed
    if cond:
        print(f"  [PASS] {name}")
        passed += 1
    else:
        print(f"  [FAIL] {name} | {detail}")
        failed += 1

print("\n" + "=" * 80)
print(" 1. Testing File Upload Policy Across ALL Target Domains")
print("=" * 80)

# 1.1 Upload Blocked across ALL targets
ax._governance_cache = {
    "block_upload": True,
    "upload_warning": "File uploads to AI platforms are disabled by corporate policy.",
    "upload_target_websites": "all",
    "block_file_extension": False,
}

sample_file = [{"name": "project_notes.txt", "text": "clean notes", "type": "text/plain"}]

for dom in TARGET_DOMAINS:
    res = ax.check_prompt(dom, f"https://{dom}/", "Summarize attached notes", files=sample_file, eval_only=True)
    test(f"Upload blocked on {dom} (target=all)", res.get("blocked") is True and res.get("action") == "Blocked")
    test(f"Upload warning custom message on {dom}", "File uploads to AI platforms are disabled" in res.get("message", ""))

# 1.2 Upload Allowed when policy is OFF
ax._governance_cache["block_upload"] = False
for dom in TARGET_DOMAINS:
    res = ax.check_prompt(dom, f"https://{dom}/", "Summarize attached notes", files=sample_file, eval_only=True)
    test(f"Upload allowed on {dom} when policy is disabled", res.get("blocked") is False and res.get("action") == "Allowed")

# 1.3 Upload Scoped to Specific Domain
ax._governance_cache["block_upload"] = True
ax._governance_cache["upload_target_websites"] = "chatgpt.com,claude.ai"

res_cg = ax.check_prompt("chatgpt.com", "https://chatgpt.com/", "Here is file", files=sample_file, eval_only=True)
test("Upload blocked on scoped chatgpt.com", res_cg.get("blocked") is True)

res_cl = ax.check_prompt("claude.ai", "https://claude.ai/", "Here is file", files=sample_file, eval_only=True)
test("Upload blocked on scoped claude.ai", res_cl.get("blocked") is True)

res_gem = ax.check_prompt("gemini.google.com", "https://gemini.google.com/", "Here is file", files=sample_file, eval_only=True)
test("Upload allowed on non-scoped gemini.google.com", res_gem.get("blocked") is False)


print("\n" + "=" * 80)
print(" 2. Testing File Extension Filtering (Blocklist vs Allowlist Modes)")
print("=" * 80)

# 2.1 Mode: Blocklist
ax._governance_cache = {
    "block_upload": False,
    "block_file_extension": True,
    "file_extension_mode": "block_listed",
    "restricted_file_extensions": ".pdf,.exe,.zip,.xlsx",
    "allowed_file_extensions": "",
    "file_extension_block_message": "Uploading restricted file formats is not permitted.",
    "file_extension_target_websites": "all",
}

pdf_file = [{"name": "quarterly_budget.pdf", "text": "financials", "type": "application/pdf"}]
txt_file = [{"name": "readme.txt", "text": "instructions", "type": "text/plain"}]

for dom in TARGET_DOMAINS:
    res_pdf = ax.check_prompt(dom, f"https://{dom}/", "Analyze PDF", files=pdf_file, eval_only=True)
    test(f"Blocklist mode blocks .pdf on {dom}", res_pdf.get("blocked") is True and res_pdf.get("action") == "Blocked")
    test(f"Blocklist rule identifies extension on {dom}", "PDF" in res_pdf.get("rule", ""))

    res_txt = ax.check_prompt(dom, f"https://{dom}/", "Read TXT", files=txt_file, eval_only=True)
    test(f"Blocklist mode allows .txt on {dom}", res_txt.get("blocked") is False and res_txt.get("action") == "Allowed")

# 2.2 Mode: Allowlist
ax._governance_cache["file_extension_mode"] = "allow_listed"
ax._governance_cache["allowed_file_extensions"] = ".txt,.csv,.json"

for dom in TARGET_DOMAINS:
    res_txt = ax.check_prompt(dom, f"https://{dom}/", "Read TXT", files=txt_file, eval_only=True)
    test(f"Allowlist mode allows approved .txt on {dom}", res_txt.get("blocked") is False)

    res_pdf = ax.check_prompt(dom, f"https://{dom}/", "Analyze PDF", files=pdf_file, eval_only=True)
    test(f"Allowlist mode blocks unapproved .pdf on {dom}", res_pdf.get("blocked") is True)


print("\n" + "=" * 80)
print(" 3. Testing File Download & Export Restrictions Across ALL Target Domains")
print("=" * 80)

ax._governance_cache = {
    "block_download": True,
    "download_block_message": "Downloading content or exporting files from AI tools is restricted by corporate policy.",
    "download_target_websites": "all",
}

for dom in TARGET_DOMAINS:
    res = ax.check_prompt(dom, f"https://{dom}/", "--download export report.csv", eval_only=True)
    test(f"Download restriction enforced on {dom}", res.get("blocked") is True and res.get("action") == "Blocked")
    test(f"Download restriction rule matches on {dom}", res.get("rule") == "Download Policy")
    test(f"Download custom message on {dom}", "Downloading content or exporting files" in res.get("message", ""))

# Download allowed when disabled
ax._governance_cache["block_download"] = False
for dom in TARGET_DOMAINS:
    res = ax.check_prompt(dom, f"https://{dom}/", "--download export report.csv", eval_only=True)
    test(f"Download allowed on {dom} when policy is disabled", res.get("blocked") is False)


print("\n" + "=" * 80)
print(" 4. Testing Clipboard Restrictions (Copy & Paste) Across ALL Target Domains")
print("=" * 80)

ax._governance_cache = {
    "block_clipboard": True,
    "clipboard_block_message": "Clipboard copy and paste operations are restricted on AI tools.",
    "clipboard_target_websites": "all",
}

for dom in TARGET_DOMAINS:
    # Test Copy
    res_copy = ax.check_prompt(dom, f"https://{dom}/", "--copy paste copy response text", eval_only=True)
    test(f"Clipboard Copy blocked on {dom}", res_copy.get("blocked") is True and res_copy.get("action") == "Blocked")
    test(f"Clipboard custom message on {dom}", "Clipboard copy and paste operations are restricted" in res_copy.get("message", ""))

    # Test Paste
    res_paste = ax.check_prompt(dom, f"https://{dom}/", "[clipboard paste: confidential draft]", eval_only=True)
    test(f"Clipboard Paste blocked on {dom}", res_paste.get("blocked") is True and res_paste.get("action") == "Blocked")

# Clipboard allowed when disabled
ax._governance_cache["block_clipboard"] = False
for dom in TARGET_DOMAINS:
    res = ax.check_prompt(dom, f"https://{dom}/", "[clipboard paste: hello world]", eval_only=True)
    test(f"Clipboard allowed on {dom} when policy is disabled", res.get("blocked") is False)


print("\n" + "=" * 80)
print(" 5. Testing Drag & Drop Ingestion Blocking Across ALL Target Domains")
print("=" * 80)

ax._governance_cache = {
    "block_drag_drop": True,
    "drag_drop_block_message": "Drag & drop file ingestion into AI tools is disabled by corporate security policy.",
    "drag_drop_target_websites": "all",
}

for dom in TARGET_DOMAINS:
    res = ax.check_prompt(dom, f"https://{dom}/", "--drag drop file ingestion", eval_only=True)
    test(f"Drag & Drop blocked on {dom}", res.get("blocked") is True and res.get("action") == "Blocked")
    test(f"Drag & Drop custom message on {dom}", "Drag & drop file ingestion" in res.get("message", ""))

# Drag & Drop allowed when disabled
ax._governance_cache["block_drag_drop"] = False
for dom in TARGET_DOMAINS:
    res = ax.check_prompt(dom, f"https://{dom}/", "--drag drop file ingestion", eval_only=True)
    test(f"Drag & Drop allowed on {dom} when policy is disabled", res.get("blocked") is False)


print("\n" + "=" * 80)
print(" 6. Testing Screenshot & Screen Capture Protection Across ALL Target Domains")
print("=" * 80)

ax._governance_cache = {
    "block_screenshot": True,
    "screenshot_block_message": "Screen capture and PrintScreen shortcuts are disabled by corporate policy.",
    "screenshot_target_websites": "all",
}

for dom in TARGET_DOMAINS:
    res = ax.check_prompt(dom, f"https://{dom}/", "--screenshot capture attempt", eval_only=True)
    test(f"Screenshot blocked on {dom}", res.get("blocked") is True and res.get("action") == "Blocked")
    test(f"Screenshot custom message on {dom}", "Screen capture and PrintScreen shortcuts" in res.get("message", ""))

# Screenshot allowed when disabled
ax._governance_cache["block_screenshot"] = False
for dom in TARGET_DOMAINS:
    res = ax.check_prompt(dom, f"https://{dom}/", "--screenshot capture attempt", eval_only=True)
    test(f"Screenshot allowed on {dom} when policy is disabled", res.get("blocked") is False)


print("\n" + "=" * 80)
print(" 7. Testing Corporate Domain & Account Authorization Across ALL Target Domains")
print("=" * 80)

ax._governance_cache = {
    "enforce_corporate_domains": True,
    "corporate_email_domains": "company.com,enterprise.org",
    "corporate_block_message": "Personal accounts are strictly prohibited. Please log in with your official @company.com account.",
    "corporate_target_websites": "all",
}

for dom in TARGET_DOMAINS:
    # 7.1 Authorized Company Email -> ALLOW
    auth_corp = ax.authorize_ai_session({
        "action": "login",
        "provider": dom.split(".")[0],
        "user_email": "employee@company.com",
        "page_url": f"https://{dom}/",
    })
    test(f"Corporate authorized email allowed on {dom}", auth_corp.get("decision") == "allow" and auth_corp.get("reason_code") == "APPROVED_WORKSPACE")

    # 7.2 Personal Gmail -> BLOCK
    auth_gmail = ax.authorize_ai_session({
        "action": "login",
        "provider": dom.split(".")[0],
        "user_email": "personal.employee@gmail.com",
        "page_url": f"https://{dom}/",
    })
    test(f"Personal Gmail blocked on {dom}", auth_gmail.get("decision") == "block" and auth_gmail.get("reason_code") == "UNAUTHORIZED_DOMAIN")
    test(f"Personal Gmail custom message on {dom}", "Personal accounts are strictly prohibited" in auth_gmail.get("message", ""))

    # 7.3 Personal Yahoo -> BLOCK
    auth_yahoo = ax.authorize_ai_session({
        "action": "login",
        "provider": dom.split(".")[0],
        "user_email": "personal.employee@yahoo.com",
        "page_url": f"https://{dom}/",
    })
    test(f"Personal Yahoo blocked on {dom}", auth_yahoo.get("decision") == "block" and auth_yahoo.get("reason_code") == "UNAUTHORIZED_DOMAIN")

# 7.4 Corporate Enforcement Disabled -> ALLOW ALL
ax._governance_cache["enforce_corporate_domains"] = False
for dom in TARGET_DOMAINS:
    auth_free = ax.authorize_ai_session({
        "action": "login",
        "provider": dom.split(".")[0],
        "user_email": "employee@gmail.com",
        "page_url": f"https://{dom}/",
    })
    test(f"Personal email allowed on {dom} when corporate enforcement is disabled", auth_free.get("decision") == "allow")


print("\n" + "=" * 80)
print(" 8. Testing Native Desktop App Governance Backstop")
print("=" * 80)

# Apps Monitor must be on for desktop backstop (3rd Target toggle).
ax.apps_monitor_hosts = lambda: list(TARGET_DOMAINS)
ada._desktop_gov = lambda: {
    "block_upload": True,
    "upload_target_websites": "all",
    "block_clipboard": True,
    "clipboard_target_websites": "all",
    "block_screenshot": True,
    "screenshot_target_websites": "all",
    "block_drag_drop": True,
    "drag_drop_target_websites": "all",
    "block_download": True,
    "download_target_websites": "all",
    "block_file_extension": True,
    "file_extension_mode": "block_listed",
    "restricted_file_extensions": ".pdf,.exe",
    "file_extension_target_websites": "all",
    "enforce_corporate_domains": True,
    "corporate_target_websites": "all",
}

for dom in TARGET_DOMAINS:
    test(f"Desktop app detects upload policy on {dom}", ada._upload_policy_applies(dom) is True)
    test(f"Desktop app detects clipboard policy on {dom}", ada._clipboard_policy_applies(dom) is True)
    test(f"Desktop app detects screenshot policy on {dom}", ada._screenshot_policy_applies(dom) is True)
    test(f"Desktop app detects drag & drop policy on {dom}", ada._drag_drop_policy_applies(dom) is True)
    test(f"Desktop app detects download policy on {dom}", ada._download_policy_applies(dom) is True)
    test(f"Desktop app detects corporate policy on {dom}", ada._corporate_policy_applies(dom) is True)
    
    blk_pdf, msg_pdf = ada._file_extension_blocked(dom, "C:\\work\\confidential.pdf")
    test(f"Desktop app blocks restricted .pdf on {dom}", blk_pdf is True and "restricted" in msg_pdf.lower())
    
    blk_txt, _ = ada._file_extension_blocked(dom, "C:\\work\\notes.txt")
    test(f"Desktop app allows permitted .txt on {dom}", blk_txt is False)


print("\n" + "=" * 80)
print(" 9. Testing Local Governance Cache Serialization & Persistence")
print("=" * 80)

test_dir = tempfile.mkdtemp(prefix="raksha_gov_test_")
ax.data_dir = lambda: test_dir

gov_data = {
    "block_upload": True,
    "upload_warning": "Custom upload warning",
    "block_clipboard": True,
    "clipboard_block_message": "Custom clipboard msg",
    "block_drag_drop": True,
    "block_download": True,
    "block_screenshot": True,
    "enforce_corporate_domains": True,
    "corporate_email_domains": "test.com",
}

gov_cache_file = os.path.join(test_dir, "governance_cache.json")
with open(gov_cache_file, "w", encoding="utf-8") as f:
    json.dump(gov_data, f)

# Reset memory cache and test reload
ax._governance_cache = {}
loaded_gov = ax.get_governance_controls()
test("governance_cache.json loaded cleanly from disk", loaded_gov.get("block_upload") is True)
test("Loaded upload warning matches", loaded_gov.get("upload_warning") == "Custom upload warning")
test("Loaded clipboard message matches", loaded_gov.get("clipboard_block_message") == "Custom clipboard msg")
test("Loaded corporate domain matches", loaded_gov.get("corporate_email_domains") == "test.com")

import shutil
shutil.rmtree(test_dir, ignore_errors=True)

print("\n" + "=" * 80)
print(f"Final Test Summary: Passed={passed}, Failed={failed}")
if failed == 0:
    print("ALL BROWSER SETTINGS & GOVERNANCE TESTS PASSED ACROSS ALL TARGET DOMAINS 100%!")
else:
    print(f"FAILED TESTS: {failed}")
    sys.exit(1)
