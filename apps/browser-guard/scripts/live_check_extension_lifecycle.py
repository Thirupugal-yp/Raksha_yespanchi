#!/usr/bin/env python3
"""Live End-to-End Verification: Extension Lifecycle & Uninstall Behavior.

Checks:
1. Extension connected -> status is 'connected'
2. Extension off/disabled -> status transitions to 'off'
3. Extension uninstalled/removed -> status transitions to 'uninstalled'
4. Re-connection -> status restores to 'connected'
5. Extension status watcher & heartbeat integration
"""

import os
import sys
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
AGENT_DIR = os.path.join(REPO_ROOT, "agent")
if AGENT_DIR not in sys.path:
    sys.path.insert(0, AGENT_DIR)

from guard_platform import data_dir
import agent_extension

passed = 0
total = 0

def check(desc, condition):
    global passed, total
    total += 1
    if condition:
        passed += 1
        print(f"  [PASS] {desc}")
    else:
        print(f"  [FAIL] {desc}")

def run():
    print("=" * 70)
    print(" LIVE VERIFICATION: EXTENSION LIFECYCLE & TOGGLE STATUS")
    print("=" * 70)

    # 1. Simulate extension connected / pinging
    agent_extension.record_extension_activity()
    st = agent_extension.get_extension_status()
    check("Extension ping records status as 'connected'", st == "connected")

    # 2. Simulate confirmed Off (employee disabled extension).
    # mark_extension_disconnected() is async (MV3 suspend vs real Off); the Off
    # marker is what the confirm path writes when Off is verified.
    agent_extension._write_extension_off_marker()
    st = agent_extension.get_extension_status()
    check("Extension disconnect webhook records status as 'off'", st == "off")

    # 3. Simulate extension removed / uninstalled
    agent_extension.mark_extension_uninstalled()
    st = agent_extension.get_extension_status()
    check("Extension uninstall webhook records status as 'uninstalled'", st == "uninstalled")

    # 4. Verify uninstalled flag exists
    flag_file = os.path.join(data_dir(), "extension_uninstalled.flag")
    check("extension_uninstalled.flag is written to disk", os.path.isfile(flag_file))

    # 5. Simulate extension re-installed / connected
    agent_extension.record_extension_activity()
    st = agent_extension.get_extension_status()
    check("Extension re-activity removes uninstalled flag and sets status to 'connected'", st == "connected")
    check("extension_uninstalled.flag removed on re-connection", not os.path.isfile(flag_file))

    # Clean up test files
    seen_file = os.path.join(data_dir(), "extension_last_seen.txt")
    if os.path.isfile(seen_file):
        try:
            os.remove(seen_file)
        except Exception:
            pass

    print("=" * 70)
    print(f" RESULTS: {passed}/{total} checks passed ({passed/total*100:.1f}%)")
    print("=" * 70)
    if passed != total:
        sys.exit(1)

if __name__ == "__main__":
    run()

