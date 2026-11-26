#!/usr/bin/env python3
"""
Exhaustive verification of ALL Target Domains and ALL Browser Features/Settings in YP-Raksha:
1. Target Domains: chatgpt.com, claude.ai, gemini.google.com, copilot.microsoft.com, chat.deepseek.com, perplexity.ai
2. Features & Settings:
   - Target Domain & Blocked Website Enforcement
   - DLP Rules (BLOCK, WARN, REDACT)
   - Clipboard Blocking
   - Drag & Drop Blocking
   - Screenshot Blocking
   - File Upload & Extension Restrictions
   - File Download Blocking
   - Corporate Account Domain Enforcement
   - Multi-File Batch Analysis
   - Voice Transcript Interception
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
AGENT_DIR = os.path.join(BG_DIR, "agent")
if AGENT_DIR not in sys.path:
    sys.path.insert(0, AGENT_DIR)

import agent_extension as ax

# Test Target Domains
TARGET_DOMAINS = [
    ("chatgpt.com", "https://chatgpt.com/"),
    ("claude.ai", "https://claude.ai/"),
    ("gemini.google.com", "https://gemini.google.com/"),
    ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    ("chat.deepseek.com", "https://chat.deepseek.com/"),
    ("perplexity.ai", "https://www.perplexity.ai/"),
]

# Standard DLP Test Rules
TEST_RULES = [
    {
        "id": "rule_pan",
        "name": "PAN Card Number",
        "pattern": r"\b[A-Z]{5}[0-9]{4}[A-Z]\b",
        "action": "BLOCK",
        "warning_message": "PAN Card Number is strictly confidential.",
    },
    {
        "id": "rule_mobile",
        "name": "Mobile Number",
        "pattern": r"(?:\+91|91)?[ -]?[7-9]\d{9}",
        "action": "BLOCK",
        "warning_message": "Mobile phone number detected.",
    },
    {
        "id": "rule_secret_proj",
        "name": "Project Secret",
        "pattern": r"\bTOPSECRET\d+\b",
        "action": "WARN",
        "warning_message": "Warning: Confidential project identifier detected.",
    },
    {
        "id": "rule_salary",
        "name": "Salary Token",
        "pattern": r"\bSALARY_CONFIDENTIAL_\w+\b",
        "action": "REDACT",
        "warning_message": "Salary details redacted.",
    },
]

total_tests = 0
passed_tests = 0
failed_tests = 0
failures: list[str] = []


def check(name: str, passed: bool, detail: str = ""):
    global total_tests, passed_tests, failed_tests
    total_tests += 1
    if passed:
        passed_tests += 1
        print(f"  [PASS] {name}" + (f" -> {detail}" if detail else ""))
    else:
        failed_tests += 1
        failures.append(f"{name}: {detail}")
        print(f"  [FAIL] {name}" + (f" -> {detail}" if detail else ""))


def setup_suite():
    # Inject test rules
    ax.dynamic_rules = lambda: list(TEST_RULES)
    ax._rules_cache = (time.time(), list(TEST_RULES))
    # Ensure domain platform mapping
    with ax._sites_lock:
        for domain, _ in TARGET_DOMAINS:
            ax._domain_platform_map.setdefault(domain, domain.split(".")[0].title())


def run_all_tests():
    global total_tests, passed_tests, failed_tests
    setup_suite()

    print("=" * 80)
    print(" YP-RAKSHA FULL MATRIX VERIFICATION: ALL TARGETS & ALL FEATURES")
    print("=" * 80)

    # =========================================================================
    # PART 1: TARGET DOMAIN & BLOCKED WEBSITES TEST
    # =========================================================================
    print("\n[PART 1] Testing Site Blocking & Target Monitored Domain Enforcement")
    
    # Test blocked host list
    original_blocked_hosts = ax.blocked_hosts
    ax.blocked_hosts = lambda: ["blocked-ai.com", "malicious-ai.net", "unauthorized-llm.org"]

    for b_host in ["blocked-ai.com", "malicious-ai.net", "unauthorized-llm.org"]:
        res = ax.check_prompt(b_host, f"https://{b_host}/", "hello", eval_only=True)
        check(f"Blocked Site: {b_host}", res.get("blocked") is True and res.get("action") == "Blocked", res.get("message", ""))

    # Non-blocked domain should proceed to inspection
    for domain, url in TARGET_DOMAINS:
        res = ax.check_prompt(domain, url, "Hello assistant, how is the weather?", eval_only=True)
        check(f"Allowed Baseline: {domain}", res.get("blocked") is False and res.get("action") in ("Allowed", ""), res.get("action", ""))

    # =========================================================================
    # PART 2: DLP CONTENT POLICIES (BLOCK, WARN, REDACT) ACROSS ALL SITES
    # =========================================================================
    print("\n[PART 2] Testing DLP Content Policies (BLOCK, WARN, REDACT) Across All Sites")

    for domain, url in TARGET_DOMAINS:
        print(f"\n  --- Testing Domain: {domain} ---")

        # 1. BLOCK: PAN card
        res_block = ax.check_prompt(domain, url, "Customer PAN number is ABCDE1234F for verification", eval_only=True)
        check(f"{domain} [BLOCK Policy]", res_block.get("blocked") is True and res_block.get("action") == "Blocked", f"Rule: {res_block.get('rule')}")

        # 2. BLOCK: Mobile number
        res_mobile = ax.check_prompt(domain, url, "Reach me at +91 9876543210 urgently", eval_only=True)
        check(f"{domain} [BLOCK Mobile]", res_mobile.get("blocked") is True and res_mobile.get("action") == "Blocked", f"Rule: {res_mobile.get('rule')}")

        # 3. WARN: Project Secret
        res_warn = ax.check_prompt(domain, url, "Document mentions TOPSECRET99 tag", eval_only=True)
        check(f"{domain} [WARN Policy]", res_warn.get("blocked") is False and res_warn.get("action") == "Warned", f"Rule: {res_warn.get('rule')}")

        # 4. REDACT: Salary
        res_redact = ax.check_prompt(domain, url, "Executive pay is SALARY_CONFIDENTIAL_VP9", eval_only=True)
        is_redacted = (
            res_redact.get("blocked") is False
            and res_redact.get("action") == "Redacted"
            and "SALARY_CONFIDENTIAL_VP9" not in (res_redact.get("redacted_prompt") or "")
        )
        check(f"{domain} [REDACT Policy]", is_redacted, f"Masked: {res_redact.get('redacted_prompt')}")

    # =========================================================================
    # PART 3: BROWSER GOVERNANCE CONTROLS & SECURITY SETTINGS
    # =========================================================================
    print("\n[PART 3] Testing Browser Security Settings (Clipboard, Drag&Drop, Screenshot, etc.)")

    # Set up mock governance cache with all features active
    all_targets_csv = ", ".join(d for d, _ in TARGET_DOMAINS)
    ax._governance_cache.update({
        "block_clipboard": True,
        "clipboard_target_websites": all_targets_csv,
        "clipboard_block_message": "Copy/paste of data into AI tools is restricted.",

        "block_drag_drop": True,
        "drag_drop_target_websites": all_targets_csv,
        "drag_drop_block_message": "Drag & drop file upload into AI tools is disabled.",

        "block_screenshot": True,
        "screenshot_target_websites": all_targets_csv,
        "screenshot_block_message": "Screen capture / screenshot upload is blocked.",

        "block_download": True,
        "download_target_websites": all_targets_csv,
        "download_block_message": "Downloading AI responses is restricted.",

        "enforce_corporate_domains": True,
        "corporate_email_domains": "yespanchi.com, corp.com",
        "corporate_target_websites": all_targets_csv,
        "corporate_block_message": "Only corporate accounts (@yespanchi.com) are allowed.",

        "block_upload": True,
        "upload_target_websites": "chatgpt.com, claude.ai",
        "upload_warning": "File uploads to this AI platform are disabled.",
    })

    for domain, url in TARGET_DOMAINS:
        print(f"\n  --- Governance Checks: {domain} ---")

        # 1. Clipboard Copy-Paste Check
        clip_prompt = "--copy paste action: pasting confidential report summary"
        res_clip = ax.check_prompt(domain, url, clip_prompt, eval_only=True)
        check(f"{domain} [Clipboard Control]", res_clip.get("blocked") is True, res_clip.get("message", ""))

        # 2. Drag & Drop Check
        drag_prompt = "--drag drop file: dragging dataset into window"
        res_drag = ax.check_prompt(domain, url, drag_prompt, eval_only=True)
        check(f"{domain} [Drag & Drop Control]", res_drag.get("blocked") is True, res_drag.get("message", ""))

        # 3. Screenshot Capture Check
        screen_prompt = "--screenshot captured full screen snippet"
        res_screen = ax.check_prompt(domain, url, screen_prompt, eval_only=True)
        check(f"{domain} [Screenshot Control]", res_screen.get("blocked") is True, res_screen.get("message", ""))

        # 4. Download Check
        down_prompt = "--downloading file attachment from assistant"
        res_down = ax.check_prompt(domain, url, down_prompt, eval_only=True)
        check(f"{domain} [Download Control]", res_down.get("blocked") is True, res_down.get("message", ""))

        # 5. Corporate Domain Enforcement (Personal Login Blocked)
        corp_prompt = "--corporate account login: user=john@gmail.com"
        res_corp = ax.check_prompt(domain, url, corp_prompt, eval_only=True)
        check(f"{domain} [Corporate Account Enforce]", res_corp.get("blocked") is True, res_corp.get("message", ""))

    # =========================================================================
    # PART 4: FILE UPLOADS, EXTENSION WHITELIST/BLACKLIST, & MULTI-FILES
    # =========================================================================
    print("\n[PART 4] Testing File Uploads, Extensions, and Multi-File Attachments")

    for domain, url in TARGET_DOMAINS[:3]:
        # A. Clean text file upload
        clean_file = {
            "name": "annual_agenda.txt",
            "type": "text/plain",
            "text": "Quarterly general meeting schedule and planning notes.",
            "base64": base64.b64encode(b"Quarterly general meeting schedule and planning notes.").decode("ascii"),
        }
        res_clean_f = ax.check_prompt(domain, url, "Here is the agenda", files=[clean_file], eval_only=True)
        # Note: if block_upload is true for chatgpt/claude, it will block upload
        if domain in ("chatgpt.com", "claude.ai"):
            check(f"{domain} [Upload Blocked by Policy]", res_clean_f.get("blocked") is True, "Upload policy enforced")
        else:
            check(f"{domain} [Clean File Allowed]", res_clean_f.get("blocked") is False, "Clean file passes")

        # B. Sensitive file upload (contains PAN)
        sens_file = {
            "name": "employee_data.csv",
            "type": "text/csv",
            "text": "Name,ID,PAN\nRaj,101,ABCDE1234F\n",
            "base64": base64.b64encode(b"Name,ID,PAN\nRaj,101,ABCDE1234F\n").decode("ascii"),
        }
        res_sens_f = ax.check_prompt(domain, url, "Please process employee file", files=[sens_file], eval_only=True)
        check(f"{domain} [Sensitive File Blocked]", res_sens_f.get("blocked") is True, res_sens_f.get("message", ""))

        # C. Multi-File Batch (1 clean, 1 sensitive)
        res_multi = ax.check_prompt(domain, url, "Review these two files", files=[clean_file, sens_file], eval_only=True)
        check(
            f"{domain} [Multi-File Batch Isolation]",
            res_multi.get("blocked") is True and "employee_data.csv" in (res_multi.get("violating_files") or []),
            f"Violators: {res_multi.get('violating_files')}",
        )

    # =========================================================================
    # PART 5: VOICE TRANSCRIPT INTERCEPTION
    # =========================================================================
    print("\n[PART 5] Testing Voice Transcript Interception")
    for domain, url in TARGET_DOMAINS:
        voice_clean = "voice transcript: can you explain how neural networks work?"
        res_vc = ax.check_prompt(domain, url, voice_clean, eval_only=True)
        check(f"{domain} [Voice Clean Allowed]", res_vc.get("blocked") is False, res_vc.get("action", ""))

        voice_secret = "voice transcript: please note down customer PAN is ABCDE1234F"
        res_vs = ax.check_prompt(domain, url, voice_secret, eval_only=True)
        check(f"{domain} [Voice Sensitive Blocked]", res_vs.get("blocked") is True and res_vs.get("action") == "Blocked", res_vs.get("rule", ""))

    # =========================================================================
    # SUMMARY
    # =========================================================================
    print("\n" + "=" * 80)
    print(f" TOTAL TESTS: {total_tests} | PASSED: {passed_tests} | FAILED: {failed_tests}")
    print("=" * 80)
    if failures:
        print("FAILURES:")
        for f in failures:
            print("  -", f)
        return 1
    print("ALL TESTS ACROSS ALL TARGET DOMAINS & BROWSER FEATURES PASSED 100%!")
    return 0


if __name__ == "__main__":
    sys.exit(run_all_tests())
