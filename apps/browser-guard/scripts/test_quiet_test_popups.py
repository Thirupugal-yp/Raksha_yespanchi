#!/usr/bin/env python3
"""Offline Guard tests must not show desktop Block/Warn toasts.

The Codename sample rule is a test fixture. A test Send must not paint
'Blocked: Codename' on the Mac while the admin is using the dashboard.
Real Guard (agent / MitM) still shows a toast for a real rule hit.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
BG = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG, "agent"))

import guard_platform as gp  # noqa: E402

passed = failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        print(f"  [PASS] {name}")
        passed += 1
    else:
        print(f"  [FAIL] {name} {detail}")
        failed += 1


print("== test process stays quiet")
check("test argv disables desktop popups", gp.guard_popups_enabled() is False)

before = set()
try:
    out = subprocess.check_output(["pgrep", "-fl", "osascript"], text=True, stderr=subprocess.DEVNULL)
    before = {ln.strip() for ln in out.splitlines() if ln.strip()}
except Exception:
    before = set()

shown = gp.show_guard_popup("YP-Raksha - Blocked: Codename", "Codename blocked", "block")
check("show_guard_popup reports handled without a desktop toast", shown is True)

after = set()
try:
    out = subprocess.check_output(["pgrep", "-fl", "osascript"], text=True, stderr=subprocess.DEVNULL)
    after = {ln.strip() for ln in out.splitlines() if ln.strip()}
except Exception:
    after = set()
new = sorted(after - before)
check("no new osascript HUD from the test toast", not new, str(new)[:200])

print("== live Guard process still allows popups")
probe = textwrap.dedent(
    """
    import os, sys
    sys.path.insert(0, os.environ["BG_AGENT"])
    import guard_platform as gp
    print("enabled" if gp.guard_popups_enabled() else "disabled")
    """
)
env = os.environ.copy()
env["BG_AGENT"] = os.path.join(BG, "agent")
env.pop("GATEWAY_GUARD_NO_POPUP", None)
env.pop("PYTEST_CURRENT_TEST", None)
# argv[0] is the probe file, not a test_*.py name.
probe_path = os.path.join(HERE, "_guard_popup_probe.py")
try:
    with open(probe_path, "w", encoding="utf-8") as fh:
        fh.write(probe)
    got = subprocess.check_output(
        [sys.executable, probe_path],
        env=env,
        text=True,
        timeout=20,
    ).strip()
finally:
    try:
        os.remove(probe_path)
    except Exception:
        pass
check("agent/MitM style process keeps popups enabled", got == "enabled", got)

print(f"\nfailed={failed}")
sys.exit(0 if failed == 0 else 1)
