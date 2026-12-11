#!/usr/bin/env python3
"""A refused / not-yet-authorized remote uninstall must NOT kill the heartbeat thread (Guard would show Offline)."""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "agent"))
import agent_heartbeat as hb  # noqa: E402
import agent_lifecycle as al  # noqa: E402

beats = {"n": 0}


def fake_send(agent_id, status="active", reconnect=False, **kw):
    beats["n"] += 1
    return {"command": "uninstall", "agent": {"status": "uninstall_pending"}}


hb.send_heartbeat = fake_send
al.remote_uninstall_authorized = lambda agent_id: False   # server unreachable / not confirmed
hb.HEARTBEAT_SECONDS = 0.2
hb.check_and_update_if_needed = lambda *a, **k: None
hb.ensure_pac_still_on = lambda *a, **k: None
hb.set_browser_quic = lambda *a, **k: None
hb.confirm_bundle_healthy = lambda *a, **k: None
hb._http_json = lambda *a, **k: (500, None)

stop = threading.Event()
t = threading.Thread(target=hb.heartbeat_loop, args=("agent-x", stop), daemon=True)
t.start()
time.sleep(1.5)
alive, n = t.is_alive(), beats["n"]
stop.set()
t.join(timeout=3)
ok = alive and n >= 3
print(f"  [{'PASS' if ok else 'FAIL'}] heartbeat thread alive after refused uninstall (alive={alive}, beats={n})")
sys.exit(0 if ok else 1)
