#!/usr/bin/env python3
"""Offline checks: a previous file's state must not leak into the next file.

1. A Blocked file reported by the extension gets a sha256 of its bytes, so the proxy can tell a
   NEW file with the same name from the dropped one (name-only memory made it inherit the verdict).
2. Masked-copy storage is private to one request thread (parallel uploads must not mix).

Run: python3 scripts/test_file_stale_cache.py   (no network, no browser)
"""
import base64
import hashlib
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _slice(path: str, start: str, end: str) -> str:
    src = open(os.path.join(ROOT, path), encoding="utf-8").read()
    return src[src.index(start):src.index(end)]


def main() -> int:
    ns: dict = {}
    exec(_slice("agent/agent_pac_server.py", "def _excluded_entries_with_sha", "def _silent_employee_page"), ns)
    entries = ns["_excluded_entries_with_sha"]

    old, new = b"A" * 100, b"B" * 100
    files = [{"name": "Screenshot PM.png", "base64": base64.b64encode(old).decode()}]
    out = entries(["Screenshot PM.png", "Screenshot PM(2).png", "notes.txt"], files)
    old_sha = hashlib.sha256(old).hexdigest()
    assert out[0] == {"name": "Screenshot PM.png", "sha256": old_sha}, out
    assert out[1]["sha256"] == old_sha, out  # site rename of the same file
    assert out[2] == "notes.txt", out  # no bytes -> unchanged
    assert hashlib.sha256(new).hexdigest() != old_sha  # same name, new bytes = different fingerprint
    assert entries(["x"], None) == ["x"]

    ns2: dict = {"threading": threading}
    exec(
        _slice("agent/agent_extension.py", "class _PerRequestDict", "_LAST_REDACTED_B64 = _PerRequestDict()")
        + "\nstore = _PerRequestDict()",
        ns2,
    )
    store = ns2["store"]
    store["a.docx"] = "masked-A"
    seen: dict = {}

    def other_request() -> None:
        store.clear()
        store["b.docx"] = "masked-B"
        seen["other"] = (dict(store), "a.docx" in store)

    t = threading.Thread(target=other_request)
    t.start()
    t.join()
    assert seen["other"] == ({"b.docx": "masked-B"}, False), seen
    assert dict(store) == {"a.docx": "masked-A"}, "another request must not touch this request's copies"
    print("PASS test_file_stale_cache")
    return 0


if __name__ == "__main__":
    sys.exit(main())
