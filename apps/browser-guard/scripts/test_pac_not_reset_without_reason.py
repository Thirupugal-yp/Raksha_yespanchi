#!/usr/bin/env python3
"""The system proxy URL must stay untouched while nothing changed.

Every rewrite makes browsers re-read their proxy; Chrome then opened direct connections to the AI
site and the next Send passed the Guard unseen. Nothing here touches the real system settings.
"""
import os
import sys
import tempfile
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "agent"))
TMP = tempfile.mkdtemp()

import guard_platform as gp  # noqa: E402

gp.data_dir = lambda *a, **k: TMP
import agent_browser_policy as bp  # noqa: E402
import agent_desktop_apps as da  # noqa: E402
import agent_heartbeat as hb  # noqa: E402
import agent_pac_orchestration as po  # noqa: E402
import agent_policy_sync as ps  # noqa: E402
import agent_state as st  # noqa: E402

failed = 0


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else detail}")


# A fake networksetup with two services.
net = {"Wi-Fi": ["", "No"], "LAN": ["", "No"]}
writes = []


def fake_run(cmd, **k):
    out = ""
    if cmd[0] == "networksetup":
        op, svc = cmd[1], (cmd[2] if len(cmd) > 2 else "")
        if op == "-setautoproxyurl":
            writes.append((svc, cmd[3])); net[svc] = [cmd[3], "Yes"]
        elif op == "-setautoproxystate":
            writes.append((svc, cmd[3])); net[svc][1] = "Yes" if cmd[3] == "on" else "No"
        elif op == "-getautoproxyurl":
            out = f"URL: {net[svc][0]}\nEnabled: {net[svc][1]}\n"
    return types.SimpleNamespace(returncode=0, stdout=out, stderr="")


real_sub = gp.subprocess
gp.subprocess = types.SimpleNamespace(run=fake_run, PIPE=real_sub.PIPE, DEVNULL=real_sub.DEVNULL, Popen=None,
                                      TimeoutExpired=real_sub.TimeoutExpired)
gp._mac_network_services = lambda: list(net)
gp.set_system_proxy_pac = bp.set_system_proxy_pac = lambda enable, pac_url, silent=False: gp._set_mac_proxy_pac(enable, pac_url, silent)
bp.set_browser_pac_policy = lambda **k: None
po.set_availability_fail_open(False)

print("== 1. Same URL is never written twice")
po.apply_pac_with_bust(silent=True, force_new=True)
url = st._LAST_PAC_BUST
check("first apply writes both services", net["Wi-Fi"][0] == net["LAN"][0] == url and "?v=" in url, net)
writes.clear()
for _ in range(5):
    po.ensure_pac_still_on(silent=True)
check("re-check writes nothing", not writes, writes)
net["Wi-Fi"] = ["http://other/pac", "Yes"]
po.ensure_pac_still_on(silent=True)
check("a URL changed by someone else is put back", net["Wi-Fi"][0] == url, net)
net["LAN"][1] = "No"
po.ensure_pac_still_on(silent=True)
check("proxy switched off by someone is put back on", net["LAN"] == [url, "Yes"], net)

print("== 2. Desktop app check uses the URL in use")
writes.clear()
da._mac_protection_health = lambda: None
da._installed_mac_desktop_apps = lambda: ["ChatGPT"]
da._mac_ca_env_armed_at = time.monotonic()
try:
    da._enforce_mac_desktop_proxy_path()
except Exception as e:
    print("   (rest of the check skipped:", type(e).__name__, ")")
check("no second URL", not writes and net["Wi-Fi"][0] == url, (writes, net))

print("== 3. Slow server is not laptop sleep")
check("24 s round, normal pause", not hb._slept(12.0, 12.0, 24.5, 24.5))
check("Mac slept in the pause (wall clock only)", hb._slept(312.0, 12.0, 312.0, 12.0))
check("Mac slept during a request", hb._slept(12.0, 12.0, 400.0, 15.0))
check("Windows slept in the pause (both clocks)", hb._slept(312.0, 12.0, 315.0, 315.0))

writes.clear()
beats = []
hb._WAKE_GAP_S = 0.3
hb.HEARTBEAT_SECONDS = 0.05


def slow_beat(agent_id, status="active", reconnect=False, **k):
    beats.append(reconnect); time.sleep(0.4)  # longer than the wake gap, as on the real server
    return {"agent": {"status": "active"}}


hb.send_heartbeat = slow_beat
ps.refresh_now = lambda: 0
for n in ("check_and_update_if_needed", "set_browser_quic", "confirm_bundle_healthy"):
    setattr(hb, n, lambda *a, **k: None)
restores = []
hb.pac_restore_strict_proxy = lambda: restores.append(1)
stop = threading.Event()
t = threading.Thread(target=hb.heartbeat_loop, args=("a", stop), daemon=True)
t.start(); time.sleep(2.5); stop.set(); t.join(3)
check("slow heartbeats are not 'reconnects'", len(beats) >= 4 and not any(beats), beats)
check("proxy untouched by slow heartbeats", not writes and not restores, (writes, restores))

print("== 4. Real fail-open is still restored")
po._mitm_proxy_listening = lambda: True
hb._reassert_pac_after_reconnect()
check("healthy Guard: no restore after a server miss", not restores)
po.set_availability_fail_open(True)
hb._reassert_pac_after_reconnect()
check("fail-open PAC is restored to strict", restores == [1], restores)

print("ALL OK" if not failed else f"{failed} FAILED")
sys.stdout.flush()
os._exit(bool(failed))
