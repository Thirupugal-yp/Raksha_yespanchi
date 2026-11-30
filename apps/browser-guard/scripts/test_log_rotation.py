#!/usr/bin/env python3
"""Guard log must stay bounded and free of benign noise (macOS disk-write diagnostic).

Run: python3 scripts/test_log_rotation.py
"""

from __future__ import annotations

import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "agent"))

import agent_logging as al  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool) -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}")


with tempfile.TemporaryDirectory() as d:
    p = os.path.join(d, "gateway_guard.log")

    # 1. rotate_in_place: below limit -> untouched
    with open(p, "wb") as f:
        f.write(b"x" * 100)
    check("small log is not rotated", al.rotate_in_place(p, max_bytes=1000) is False)
    check("small log content kept", os.path.getsize(p) == 100)

    # 2. over limit -> copy to .1, original truncated
    with open(p, "wb") as f:
        f.write(b"y" * 5000)
    check("big log rotated", al.rotate_in_place(p, max_bytes=1000) is True)
    check("original truncated", os.path.getsize(p) == 0)
    check("backup .1 holds old data", os.path.getsize(p + ".1") == 5000)

    # 3. backups are capped
    for _ in range(5):
        with open(p, "wb") as f:
            f.write(b"z" * 5000)
        al.rotate_in_place(p, max_bytes=1000, backups=2)
    check("only .1 and .2 kept", os.path.exists(p + ".2") and not os.path.exists(p + ".3"))

    # 4. truncation keeps O_APPEND writers valid
    w = open(p, "a", encoding="utf-8", buffering=1)
    w.write("a" * 3000 + "\n")
    al.rotate_in_place(p, max_bytes=1000)
    w.write("after\n")
    w.close()
    check("append writer still lands after rotation", open(p, encoding="utf-8").read() == "after\n")

    # 5. noise filter drops benign lines (single write and text + newline)
    log = open(os.path.join(d, "t.log"), "a", encoding="utf-8")
    out = io.StringIO()
    tee = al._Tee(out, log, None)
    print("[Gateway Guard] keep me", file=tee)
    print("127.0.0.1:1: HTTP/2 protocol error: Invalid input ConnectionInputs.RECV_PING in state ConnectionState.CLOSED", file=tee)
    print("Error in WebSocket connection to ws.chatgpt.com:443: WebSocket Error: ABNORMAL_CLOSURE", file=tee)
    print("[Gateway Guard ERROR] real error must stay", file=tee)
    log.close()
    got = out.getvalue()
    check("normal line kept", "keep me" in got)
    check("real ERROR kept", "real error must stay" in got)
    check("RECV_PING noise dropped", "RECV_PING" not in got)
    check("ABNORMAL_CLOSURE noise dropped", "ABNORMAL_CLOSURE" not in got)
    check("no blank lines left behind", "\n\n" not in got)

print(f"\nLog rotation summary: Passed={passed}, Failed={failed}")
if failed:
    sys.exit(1)
print("ALL LOG ROTATION TESTS PASSED")
