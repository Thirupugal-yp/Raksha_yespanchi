#!/usr/bin/env python3
"""AI desktop apps: telemetry hosts get a plain TLS tunnel (no CA handshake errors); prompts stay MitM'd."""
import os
import sys
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
BG = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG, "agent"))
sys.path.insert(0, os.path.join(BG, "proxy", "gateway_proxy_parts"))
import responses_addon as ra  # noqa: E402

passed = failed = 0


def check(name, got, want):
    global passed, failed
    ok = got == want
    passed += ok
    failed += (not ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + ("" if ok else f" | got={got} want={want}"))


def hello(sni, proc):
    ra._process_name_for_local_port = lambda port: proc
    d = SimpleNamespace(
        client_hello=SimpleNamespace(sni=sni),
        context=SimpleNamespace(client=SimpleNamespace(peername=("127.0.0.1", 50000))),
        ignore_connection=False,
    )
    ra._tls_clienthello(d)
    return d.ignore_connection


check("ChatGPT desktop -> ab.chatgpt.com tunnelled", hello("ab.chatgpt.com", "ChatGPT"), True)
check("ChatGPT desktop -> chatgpt.com still inspected", hello("chatgpt.com", "ChatGPT"), False)
check("ChatGPT desktop -> chatgpt.com/backend host still inspected", hello("chat.openai.com", "ChatGPT"), False)
check("Claude desktop -> statsig tunnelled", hello("statsig.anthropic.com", "Claude"), True)
check("Claude desktop -> claude.ai still inspected", hello("claude.ai", "Claude"), False)
check("Browser -> ab.chatgpt.com unchanged (inspected)", hello("ab.chatgpt.com", "Google Chrome"), False)
check("Desktop app -> unrelated host tunnelled", hello("slack.com", "Slack"), True)
check("No SNI -> untouched", hello("", "ChatGPT"), False)

print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
sys.exit(0 if failed == 0 else 1)
