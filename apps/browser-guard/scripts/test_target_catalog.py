#!/usr/bin/env python3
"""Validate docs/target_websites_ai_catalog.csv (bulk-import file for Target Websites).

Checks: importer columns, valid + unique domains, no risky broad parent domains, and that a PAC
built from the whole catalog (a) stays small and (b) routes every host and its subdomains strictly
through the proxy (Node evaluates the real PAC). Run: python3 scripts/test_target_catalog.py
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))

CSV_PATH = os.path.join(BG_DIR, "docs", "target_websites_ai_catalog.csv")
HEADERS = ["Domain", "Platform Name", "Host Role", "Monitored", "Block Entire Website"]
# Same character rule as the admin UI (relatedHosts.ts PAC_HOST_SAFE).
PAC_HOST_SAFE = re.compile(r"^[a-z0-9.-]+$")
# A whole-company parent here would MITM ordinary browsing for everyone: never target these.
BROAD_PARENTS = {
    "google.com", "microsoft.com", "github.com", "bing.com", "meta.com", "facebook.com",
    "amazon.com", "aws.amazon.com", "apple.com", "adobe.com", "x.com", "twitter.com",
    "youtube.com", "linkedin.com", "office.com", "live.com", "googleapis.com", "cloud.microsoft",
}
# Hosts the PAC keeps DIRECT on purpose (PAC_DIRECT_ALLOWLIST) must not appear in the
# Target CSV must not list PAC-DIRECT IDE control-plane hosts as normal MitM Targets.
# Cursor / Antigravity / VS Code use Apps Monitor identity separately (catalog), not this CSV.
ALLOWED_DESKTOP_IDENTITY: set[str] = set()

passed = failed = 0


def test(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


import agent_pac_content as pc  # noqa: E402

with open(CSV_PATH, newline="", encoding="utf-8") as f:
    reader = csv.reader(f)
    header = next(reader)
    rows = [r for r in reader if r]

test("importer header matches exactly", header == HEADERS, str(header))
domains = [r[0].strip().lower() for r in rows]
test("catalog has at least 100 sites", len(domains) >= 100, str(len(domains)))
test("every row has 5 columns", all(len(r) == 5 for r in rows))
test("no duplicate domains", len(set(domains)) == len(domains),
     str(sorted({d for d in domains if domains.count(d) > 1})))

for d in domains:
    test(f"valid host chars: {d}", bool(PAC_HOST_SAFE.match(d)) and ".." not in d and "." in d)
    test(f"already canonical (PAC normalizer): {d}", pc._normalize_domain(d) == d)
    test(f"not a risky broad parent: {d}", d not in BROAD_PARENTS)
for r in rows:
    test(f"Monitored TRUE: {r[0]}", r[3].strip().upper() == "TRUE")
    test(f"Block Entire Website FALSE (monitor only): {r[0]}", r[4].strip().upper() == "FALSE")
    # Auto (blank) = full inspection. Role "ui" makes the proxy skip body-less GETs, which drops
    # search-style AI prompts sent in the URL; role "file" skips chat DLP. Main domains stay Auto.
    test(f"Host Role is Auto (blank) on a main domain: {r[0]}", r[2].strip() == "")
    test(f"platform name has no comma: {r[0]}", "," not in r[1])

allow = set(pc.PAC_DIRECT_ALLOWLIST)
for d in domains:
    covered = any(d == a or d.endswith("." + a) for a in allow)
    if covered:
        test(f"allowlisted DIRECT host is an intended desktop identity: {d}", d in ALLOWED_DESKTOP_IDENTITY)

# No catalog entry should be a subdomain of another one (importer would nest it; redundant here).
for d in domains:
    parent = next((o for o in domains if o != d and d.endswith("." + o)), "")
    test(f"not nested under another entry: {d}", not parent, parent)

proxy = (os.environ.get("GATEWAY_PROXY_ADDR") or "").strip()
if not proxy:
    raise SystemExit("GATEWAY_PROXY_ADDR is not set in .env")
os.environ.pop("GATEWAY_PAC_TARGETS_FAIL_CLOSED", None)
pac_lines = pc._strict_target_pac_lines(domains, proxy)
pac_body = "\n".join(
    [
        "function FindProxyForURL(url, host) {",
        "    host = host.toLowerCase();",
        *pc._local_bypass_pac_lines(),
        *pac_lines,
        '    return "DIRECT";',
        "}",
    ]
)
test("PAC with the whole catalog stays under 20 KB", len(pac_body) < 20_000, str(len(pac_body)))

node = shutil.which("node")
if not node:
    print("  SKIP  Node not installed; PAC evaluation skipped")
else:
    stubs = (
        "function isPlainHostName(h){ return h.indexOf('.') === -1; }\n"
        "function shExpMatch(h, p){\n"
        "  var re = new RegExp('^' + p.replace(/[.+^${}()|[\\]\\\\]/g, '\\\\$&').replace(/\\*/g, '.*') + '$');\n"
        "  return re.test(h);\n"
        "}\n"
    )
    probes = []
    for d in domains:
        probes.append(d)
        probes.append("api." + d)  # a subdomain must route the same way
    probes += ["example.org", "intranet", "192.168.0.9"]
    runner = (
        stubs + pac_body + "\nvar cases = " + json.dumps(probes) + ";"
        "\nconsole.log(JSON.stringify(cases.map(function(h){"
        " return [h, FindProxyForURL('https://' + h + '/', h)]; })));"
    )
    proc = subprocess.run([node, "-e", runner], capture_output=True, text=True, timeout=30)
    test("node evaluates the catalog PAC", proc.returncode == 0, proc.stderr.strip()[:300])
    if proc.returncode == 0:
        res = dict(json.loads(proc.stdout.strip()))
        want = f"PROXY {proxy}"
        for d in domains:
            expect_direct = any(d == a or d.endswith("." + a) for a in allow)
            exp = "DIRECT" if expect_direct else want
            test(f"{d} routes {exp}", res[d] == exp, res[d])
            test(f"api.{d} routes {exp}", res["api." + d] == exp, res["api." + d])
        test("non-target stays DIRECT", res["example.org"] == "DIRECT")
        test("plain/private hosts stay DIRECT", res["intranet"] == "DIRECT" and res["192.168.0.9"] == "DIRECT")

print(f"Target catalog summary: sites={len(domains)}, Passed={passed}, Failed={failed}")
if failed:
    sys.exit(1)
print("ALL TARGET CATALOG TESTS PASSED")
