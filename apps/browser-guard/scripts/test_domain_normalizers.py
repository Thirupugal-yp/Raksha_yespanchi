#!/usr/bin/env python3
"""The PAC builder, the proxy and the desktop agent must agree on what a target domain is.

If they disagree, a host can be routed by the PAC but not recognised by the proxy or the
desktop hook (silent miss). Run: python3 scripts/test_domain_normalizers.py
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

import agent_desktop_apps as ada  # noqa: E402
import agent_pac_content as pc  # noqa: E402
import config_caches_rules as ccr  # noqa: E402

passed = failed = 0

# (input, expected canonical host). '@domain' is excluded: the proxy keeps it on purpose
# (email-domain syntax), only the PAC builder strips it.
CASES = [
    ("chatgpt.com", "chatgpt.com"),
    ("ChatGPT.com", "chatgpt.com"),
    ("www.chatgpt.com", "chatgpt.com"),
    ("https://www.ChatGPT.com:443/c/1?x=1", "chatgpt.com"),
    ("http://chatgpt.com", "chatgpt.com"),
    ("*.chatgpt.com", "chatgpt.com"),
    (".chatgpt.com", "chatgpt.com"),
    ("chatgpt.com.", "chatgpt.com"),
    ("chatgpt.com:8443", "chatgpt.com"),
    ("  chatgpt.com  ", "chatgpt.com"),
    ("CHATGPT.COM/", "chatgpt.com"),
    ("chatgpt.com/path/a b", "chatgpt.com"),
    ("[::1]", "::1"),
    ("localhost", "localhost"),
    ("192.168.1.5", "192.168.1.5"),
    ("", ""),
]

FUNCS = (
    ("pac", pc._normalize_domain),
    ("proxy", ccr._normalize_domain),
    ("desktop", ada._normalize_dom),
)

for raw, want in CASES:
    for name, fn in FUNCS:
        got = fn(raw)
        if got == want:
            passed += 1
        else:
            failed += 1
            print(f"  FAIL  {name:8} {raw!r}: got {got!r}, want {want!r}")

print(f"Domain normalizer summary: Passed={passed}, Failed={failed}")
if failed:
    sys.exit(1)
print("ALL DOMAIN NORMALIZER TESTS PASSED")
