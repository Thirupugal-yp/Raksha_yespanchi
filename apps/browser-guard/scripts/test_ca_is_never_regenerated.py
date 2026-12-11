#!/usr/bin/env python3
"""Deleting ~/.mitmproxy must NOT produce a new CA: the same CA is restored from the Guard data-dir backup."""
import hashlib
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "agent"))

home = tempfile.mkdtemp(prefix="yp_home_")
os.environ["HOME"] = home
os.environ["USERPROFILE"] = home
import guard_platform as gp  # noqa: E402

data = os.path.join(home, "guard_data")
os.makedirs(data, exist_ok=True)
gp.data_dir = lambda: data
import agent_certs as ac  # noqa: E402

ac.data_dir = lambda: data
passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    passed += bool(ok)
    failed += (not ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + ("" if ok else f" | {detail}"))


def sha(p):
    return hashlib.sha1(open(p, "rb").read()).hexdigest()


cert = os.path.join(home, ".mitmproxy", "mitmproxy-ca-cert.pem")
ac.ensure_mitm_certs()
check("CA created on first run", os.path.isfile(cert))
first = sha(cert)
check("CA mirrored into the Guard data dir", os.path.isfile(os.path.join(data, "ca_backup", "mitmproxy-ca.pem")))
shutil.rmtree(os.path.join(home, ".mitmproxy"))
ac.ensure_mitm_certs()
check("same CA after ~/.mitmproxy was deleted", os.path.isfile(cert) and sha(cert) == first)
for n in ("mitmproxy-ca.pem", "mitmproxy-ca-cert.pem"):
    os.remove(os.path.join(home, ".mitmproxy", n))
ac.ensure_mitm_certs()
check("same CA after the CA files were removed", os.path.isfile(cert) and sha(cert) == first)
if os.name == "posix":
    mode = os.stat(os.path.join(data, "ca_backup", "mitmproxy-ca.pem")).st_mode & 0o777
    check("backup key is private (600)", mode == 0o600, oct(mode))
shutil.rmtree(home, ignore_errors=True)
print(f"\nCA persistence: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
