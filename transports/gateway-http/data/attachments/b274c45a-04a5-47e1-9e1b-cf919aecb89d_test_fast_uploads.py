#!/usr/bin/env python3
"""Uploads stay fast: file bodies are not read as prompts, and one file is extracted once.

Run: python3 scripts/test_fast_uploads.py
"""
import os
import threading
import time
from pathlib import Path

os.environ["GATEWAY_GUARD_NO_POPUP"] = "1"  # a test must never show a warning on the desktop
HERE = Path(__file__).resolve().parent
_base = HERE / "test_many_files_none_missed.py"
_src = _base.read_text()
env = {"__name__": "fast_uploads", "__file__": str(_base)}
exec(compile(_src[:_src.index("N = 1000\n")], str(_base), "exec"), env)  # stub server + isolated Guard
ra, send, check = env["ra"], env["send"], env["check"]
ud = ra.cache_upload_file.__globals__  # the live namespace the Guard runs in

calls: dict = {}
lock = threading.Lock()
real = ud["extract_upload_text_for_rules"]


def counted(raw, content_type="", raw_text="", file_name=""):
    with lock:
        calls[file_name] = calls.get(file_name, 0) + 1
    time.sleep(0.05)
    return real(raw, content_type, raw_text, file_name)


ud["extract_upload_text_for_rules"] = counted

send([("warm.txt", b"warm up line\n" * 5, "text/plain")], 1)
big = [(f"big-{i}.log", f"entry {i} service started ok\n".encode() * 70_000, "text/plain") for i in range(5)]
t0 = time.time()
blocked, _ = send(big, 2)
took = time.time() - t0
check("five 2 MB logs upload and send in under 10s", not blocked and took < 10, round(took, 1))
check("each file is extracted once", all(calls.get(n) == 1 for n, _, _ in big), calls)

big[-1] = ("big-pin.log", big[-1][1] + b"delivery area 600042\n", "text/plain")
blocked, _ = send(big, 3)
check("PIN on the last line of a 2 MB log blocks the Send", blocked)

results: list = []
ts = [threading.Thread(target=lambda: results.append(ud["extract_upload_text_shared"](b"same bytes here\n" * 9, "text/plain", "same.txt")))
      for _ in range(8)]
[t.start() for t in ts]
[t.join(20) for t in ts]
check("parallel copies share one extract", calls.get("same.txt") == 1 and len(set(results)) == 1 and len(results) == 8, calls.get("same.txt"))

tries = []


def failing(*_a, **_k):
    tries.append(1)
    return "[UNSCANNED:x] no extractable text"


ud["extract_upload_text_for_rules"] = failing
ud["extract_upload_text_shared"](b"broken", "", "x")
ud["extract_upload_text_shared"](b"broken", "", "x")
check("a failed extract is tried again, not remembered", len(tries) == 2, len(tries))

print(f"\nfailed={env['failed']}", flush=True)
os._exit(1 if env["failed"] else 0)
