#!/usr/bin/env python3
"""macOS uninstall: cleanup script is valid bash; System-keychain CAs share ONE admin prompt
with root-owned app + data removal. Runs synchronously (not detached). Nothing real is executed."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "agent"))
import agent_lifecycle as al  # noqa: E402
import guard_platform as gp  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    passed += bool(ok)
    failed += (not ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + ("" if ok else f" | {detail}"))


CA_CMDS = [
    "f=$(mktemp /tmp/yp_ca.XXXXXX) && printf '%s' 'PEMDATA' > \"$f\" && security remove-trusted-cert -d \"$f\" >/dev/null 2>&1; rm -f \"$f\"",
    'security delete-certificate -Z AAAA "/Library/Keychains/System.keychain" >/dev/null 2>&1',
]
captured = {}


def fake_run(args, **kw):
    captured["args"] = args

    class R:
        returncode = 0

    return R()


orig_run = al.subprocess.run
orig_popen = al.subprocess.Popen
orig_is_mac, orig_is_win = al.IS_MAC, al.IS_WIN
orig_cmds = gp.mac_ca_admin_commands
try:
    al.subprocess.run = fake_run
    al.IS_MAC, al.IS_WIN = True, False
    gp.mac_ca_admin_commands = lambda: list(CA_CMDS)
    al.schedule_install_removal()
finally:
    al.subprocess.run = orig_run
    al.subprocess.Popen = orig_popen
    al.IS_MAC, al.IS_WIN = orig_is_mac, orig_is_win
    gp.mac_ca_admin_commands = orig_cmds

sh = (captured.get("args") or ["", ""])[-1]
check("cleanup script was run synchronously", isinstance(sh, str) and sh.endswith(".sh") and os.path.isfile(sh), str(captured))
body = open(sh).read() if os.path.isfile(sh) else ""
rc = subprocess.run(["bash", "-n", sh], capture_output=True, text=True) if body else None
check("script is valid bash", bool(rc) and rc.returncode == 0, getattr(rc, "stderr", ""))
check("CA removal is inside the admin helper (one prompt)", "remove-trusted-cert" in body and "delete-certificate -Z AAAA" in body)
check("only one osascript admin prompt in the script", body.count("with administrator privileges") == 1, str(body.count("with administrator privileges")))
check("CA commands are inside the quoted heredoc (not expanded early)", "<<'ADMIN_EOF'" in body and body.index("PEMDATA") > body.index("<<'ADMIN_EOF'") and body.index("PEMDATA") < body.rindex("ADMIN_EOF"))
check("admin wipe logs failures (not fully silent)", "yp_raksha_admin_rm.log" in body)
check(
    "osascript runs quoted helper only (no space-bearing argv)",
    'do shell script "/tmp/yp_raksha_admin_rm_' in body,
)
if sh and os.path.isfile(sh):
    os.remove(sh)
print(f"\nmac uninstall script: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
