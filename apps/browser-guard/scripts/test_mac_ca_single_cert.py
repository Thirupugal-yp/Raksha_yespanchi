#!/usr/bin/env python3
"""macOS: exactly ONE Guard CA stays installed; cleanup needs ONE admin prompt, never one per certificate.

Stubs `security` / `osascript` (no real keychain is touched).
"""
import base64
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BG = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG, "agent"))
import guard_platform as gp  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    passed += bool(ok)
    failed += (not ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + ("" if ok else f" | {detail}"))


KEEP = "AEACCD35AF1836ED22182BE40044D43CE0BBEC78"
DER = b"fake-der-bytes-for-test"
PEM_HASH = hashlib.sha1(DER).hexdigest().upper()
PEM = "-----BEGIN CERTIFICATE-----\n" + base64.b64encode(DER).decode() + "\n-----END CERTIFICATE-----\n"
STALE_SYSTEM = [PEM_HASH, "7022A862F9BC446A99F79EC484C08993578C433E", "9488333D07DBAED5021095723C02AD626E9F4EA3"]


class Done:
    def __init__(self, out="", rc=0):
        self.stdout, self.stderr, self.returncode = out, "", rc


def make_runner(system, login, calls):
    login_kc = gp._mac_login_keychain_path()

    def run(cmd, *a, **kw):
        calls.append(list(cmd))
        if cmd[:2] == ["security", "find-certificate"]:
            kc = cmd[-1]
            hashes = system if kc == gp._MAC_SYSTEM_KEYCHAIN else login if kc == login_kc else []
            if "-p" in cmd:
                return Done(PEM if kc == gp._MAC_SYSTEM_KEYCHAIN and cmd[cmd.index("-c") + 1] == "mitmproxy" else "")
            if cmd[cmd.index("-c") + 1] == "mitmproxy":
                return Done("".join(f"SHA-1 hash: {h}\n" for h in hashes))
            return Done("")
        return Done()

    return run


def scenario(system, login, keep, allow_admin, root=False):
    calls = []
    gp.subprocess.run = make_runner(system, login, calls)
    gp.os.geteuid = (lambda: 0) if root else (lambda: 501)
    gp._mac_purge_stale_mitmproxy_cas(keep_thumb=keep, allow_admin=allow_admin)
    return calls


def osa(calls):
    return [c for c in calls if c and c[0] == "osascript"]


orig_run, orig_euid = gp.subprocess.run, gp.os.geteuid
orig_trusts = gp._mac_admin_trusts
gp._mac_admin_trusts = lambda h: True  # System copy is machine-wide trusted in these scenarios

print("health retry (no admin allowed)")
c = scenario(STALE_SYSTEM + [KEEP], [KEEP], KEEP, allow_admin=False)
check("no admin prompt", not osa(c))
check("keep copy in login keychain dropped (already in System)", any(x[:3] == ["security", "delete-certificate", "-Z"] and x[3] == KEEP for x in c))

gp._mac_admin_trusts = lambda h: False
c = scenario(STALE_SYSTEM + [KEEP], [KEEP], KEEP, allow_admin=False)
check("login copy KEPT while System copy has no admin trust (never leave the Mac untrusted)",
      not any(x[:3] == ["security", "delete-certificate", "-Z"] and x[3] == KEEP for x in c))
gp._mac_admin_trusts = lambda h: True

print("install / uninstall (admin allowed)")
c = scenario(STALE_SYSTEM + [KEEP], [], KEEP, allow_admin=True)
o = osa(c)
check("exactly ONE admin prompt for all stale certs", len(o) == 1, f"{len(o)} prompts")
script = o[0][2] if o else ""
check("every stale hash is in that one prompt", all(h in script for h in STALE_SYSTEM))
check("current CA is NOT deleted", KEEP not in script)
check("plain delete only (no -t / remove-trusted — avoids Certificate Trust dialogs)",
      "remove-trusted-cert" not in script and " -t " not in script and "delete-certificate -Z" in script)

print("uninstall (keep nothing)")
c = scenario(STALE_SYSTEM + [KEEP], [KEEP], "", allow_admin=True)
o = osa(c)
check("one prompt, all certs including current", len(o) == 1 and all(h in o[0][2] for h in STALE_SYSTEM + [KEEP]))

print("pkg postinstall as root")
c = scenario(STALE_SYSTEM + [KEEP], [], KEEP, allow_admin=False, root=True)
check("no osascript when root", not osa(c))
check("stale certs deleted directly", sum(1 for x in c if x[:2] == ["/bin/bash", "-c"] and "delete-certificate" in x[2]) == len(STALE_SYSTEM))

print("already clean")
c = scenario([KEEP], [], KEEP, allow_admin=True)
check("nothing to do -> no prompt", not osa(c))

print("script escaping")
cmds = gp._mac_system_cleanup_commands(STALE_SYSTEM)
joined = "; ".join(cmds)
check("every stale hash deleted plain", all(h in joined for h in STALE_SYSTEM))
check("no trust-settings mutation in cleanup", "remove-trusted-cert" not in joined and " -t " not in joined)

gp.subprocess.run, gp.os.geteuid = orig_run, orig_euid
print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
sys.exit(0 if failed == 0 else 1)
