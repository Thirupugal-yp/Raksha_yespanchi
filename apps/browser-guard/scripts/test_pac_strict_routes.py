#!/usr/bin/env python3
"""PAC route tests: targets stay strict; all mode proxies result destinations; local bypasses stay DIRECT.

Builds the PAC from the same helpers agent_pac_content uses, then evaluates it with Node
(real JS semantics) when Node is installed. Without Node the evaluation part is skipped.

Run: python3 scripts/test_pac_strict_routes.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))

passed = 0
failed = 0


def test(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


PROXY = (os.environ.get("GATEWAY_PROXY_ADDR") or "").strip()
if not PROXY:
    raise SystemExit("GATEWAY_PROXY_ADDR is not set in .env")
TARGETS = ["chatgpt.com", "claude.ai", "perplexity.ai"]
ALLOWLISTED_TARGET = "teams.microsoft.com"  # excluded from Guard; must stay DIRECT even if listed

os.environ.pop("GATEWAY_PAC_TARGETS_FAIL_CLOSED", None)

import agent_pac_content as pc  # noqa: E402

print("\n" + "=" * 70)
print(" PAC 1. Default route mode is targets-only (unrelated sites stay DIRECT)")
print("=" * 70)

os.environ.pop("GATEWAY_PAC_ROUTE_MODE", None)
os.environ.pop("PAC_ROUTE_MODE", None)
test("targets routing is the default (no MitM of unrelated sites)", pc._pac_route_mode() == "targets", pc._pac_route_mode())
test("targets fail-closed is ON by default (all OS)", pc._targets_fail_closed() is True)

_old_get_text = pc._http_get_text
_old_backend = pc.GATEWAY_BACKEND_URL
pc._http_get_text = lambda *args, **kwargs: '{"targets": []}'
pc.GATEWAY_BACKEND_URL = "https://guard.test"
os.environ["GATEWAY_PAC_ROUTE_MODE"] = "all"
all_pac = pc.build_pac_from_targets(PROXY)
test("all mode PAC routes arbitrary destination sites through Guard", f'return "PROXY {PROXY}; DIRECT";' in (all_pac or ""))
test("all mode PAC keeps local loopback direct", 'host === "localhost"' in (all_pac or ""))
pc._http_get_text = _old_get_text
pc.GATEWAY_BACKEND_URL = _old_backend
os.environ.pop("GATEWAY_PAC_ROUTE_MODE", None)

strict_lines = pc._strict_target_pac_lines(TARGETS, PROXY)
route_line = next((l for l in strict_lines if "guardTargetRoute =" in l), "")
test("target route variable has no DIRECT", route_line and "DIRECT" not in route_line, route_line)
test("target route is PROXY-only", f'"PROXY {PROXY}"' in route_line, route_line)

os.environ["GATEWAY_PAC_TARGETS_FAIL_CLOSED"] = "0"
test("opt-out env turns fail-closed off", pc._targets_fail_closed() is False)
relaxed = pc._strict_target_pac_lines(TARGETS, PROXY)
relaxed_route = next((l for l in relaxed if "guardTargetRoute =" in l), "")
test("opt-out route does include DIRECT (explicit)", "; DIRECT" in relaxed_route, relaxed_route)
os.environ.pop("GATEWAY_PAC_TARGETS_FAIL_CLOSED", None)

print("\n" + "=" * 70)
print(" PAC 2. Allowlist is explicit and emitted in the bypass block")
print("=" * 70)

bypass_text = "\n".join(pc._local_bypass_pac_lines())
test("allowlist is non-empty", len(pc.PAC_DIRECT_ALLOWLIST) >= 5)
for host, reason in pc.PAC_DIRECT_ALLOWLIST.items():
    test(f"allowlist host has a reason: {host}", bool(reason.strip()))
    # Only the parent domain is checked: subdomains are matched by shExpMatch in the PAC.
    test(f"allowlist host emitted as DIRECT: {host}", host in bypass_text, host)

print("\n" + "=" * 70)
print(" PAC 3. Evaluate the PAC with Node (real JS semantics)")
print("=" * 70)

node = shutil.which("node")
if not node:
    print("  SKIP  Node not installed; PAC evaluation skipped")
else:
    pac_body = "\n".join(
        [
            "function FindProxyForURL(url, host) {",
            "    host = host.toLowerCase();",
            *pc._local_bypass_pac_lines(),
            *pc._strict_target_pac_lines(TARGETS + [ALLOWLISTED_TARGET], PROXY),
            '    return "DIRECT";',
            "}",
        ]
    )
    stubs = (
        "function isPlainHostName(h){ return h.indexOf('.') === -1; }\n"
        "function shExpMatch(h, p){\n"
        "  var re = new RegExp('^' + p.replace(/[.+^${}()|[\\]\\\\]/g, '\\\\$&').replace(/\\*/g, '.*') + '$');\n"
        "  return re.test(h);\n"
        "}\n"
    )
    cases = [
        "chatgpt.com",
        "www.chatgpt.com",
        "claude.ai",
        "api.perplexity.ai",
        "teams.microsoft.com",
        "sub.teams.microsoft.com",
        "anthropic.com",
        "api.anthropic.com",
        "example.org",
        "intranet",
        "192.168.1.10",
    ]
    runner = (
        stubs
        + pac_body
        + "\nvar cases = " + json.dumps(cases) + ";"
        + "\nconsole.log(JSON.stringify(cases.map(function(h){"
        + " return [h, FindProxyForURL('https://' + h + '/', h)]; })));"
    )
    proc = subprocess.run([node, "-e", runner], capture_output=True, text=True, timeout=20)
    if proc.returncode != 0:
        test("node evaluates generated PAC", False, proc.stderr.strip()[:300])
    else:
        results = dict(json.loads(proc.stdout.strip()))
        test(
            "chatgpt.com routes PROXY with no DIRECT",
            results["chatgpt.com"] == f"PROXY {PROXY}",
            results["chatgpt.com"],
        )
        test(
            "subdomain of target routes PROXY with no DIRECT",
            results["www.chatgpt.com"] == f"PROXY {PROXY}",
            results["www.chatgpt.com"],
        )
        test("claude.ai routes PROXY", results["claude.ai"] == f"PROXY {PROXY}", results["claude.ai"])
        test(
            "api.perplexity.ai (subdomain) routes PROXY",
            results["api.perplexity.ai"] == f"PROXY {PROXY}",
            results["api.perplexity.ai"],
        )
        test("allowlisted teams.microsoft.com stays DIRECT even if targeted", results["teams.microsoft.com"] == "DIRECT")
        test("allowlisted teams subdomain stays DIRECT", results["sub.teams.microsoft.com"] == "DIRECT")
        test("anthropic.com stays DIRECT (allowlist)", results["anthropic.com"] == "DIRECT")
        test("api.anthropic.com (not targeted) falls through DIRECT", results["api.anthropic.com"] == "DIRECT")
        test("non-target site DIRECT", results["example.org"] == "DIRECT")
        test("plain intranet name DIRECT", results["intranet"] == "DIRECT")
        test("private IP DIRECT", results["192.168.1.10"] == "DIRECT")

print("\n" + "=" * 70)
print(f"PAC route summary: Passed={passed}, Failed={failed}")
print("=" * 70)
if failed:
    sys.exit(1)
print("ALL PAC STRICT ROUTE TESTS PASSED")
