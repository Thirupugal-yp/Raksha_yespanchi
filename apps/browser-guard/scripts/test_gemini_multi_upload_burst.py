#!/usr/bin/env python3
"""Gemini-style sequential multi-file upload cache must survive Send retain.

Run: python3 scripts/test_gemini_multi_upload_burst.py
"""
from __future__ import annotations

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

import uploads_detect as ud  # noqa: E402
import helpers_prompts as hp  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool) -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}")


def _entry(name: str, ts: float, reason: str = "Google Resumable Upload (upload)") -> dict:
    return {
        "ts": ts,
        "file_name": name,
        "raw_bytes": b"%PDF-" + b"x" * 128,
        "content_type": "application/pdf",
        "upload_reason": reason,
        "monitor": "app",
        "cache_uid": f"{ts}|{name}|140",
    }


print("1) Sequential Gemini uploads (120s apart) stay in one burst")
now = time.time()
items = [
    _entry("report_a.pdf", now - 120),
    _entry("report_b.pdf", now - 60),
    _entry("report_c.pdf", now),
]
burst = ud.newest_contiguous_upload_burst(items, gap_s=ud._UPLOAD_MULTI_BURST_WINDOW)
check("contiguous burst keeps all 3 siblings", len(burst) == 3)

print("2) _drop_stale does not trim sequential multi-file to last file only")
trimmed = ud._drop_stale_and_partial_uploads(list(items))
check("_drop_stale keeps 3 substantial google uploads", len(trimmed) == 3)

print("3) Google resumable START name parse")
nm = ud.upload_start_real_name_from_body("File name=Gateway%20Product%20(1)", b"")
check("extensionless Gemini display name", nm == "Gateway Product (1)")

print("4) Proxy must buffer google upload traffic (not stream)")
try:
    class _Hdr:
        def get(self, k, d=""):
            return {"x-goog-upload-command": "upload"}.get(k.lower(), d)

        def __getitem__(self, k):
            return self.get(k)

    class _Req:
        method = "POST"
        path = "/upload/v1beta/files"
        pretty_host = "generativelanguage.googleapis.com"
        headers = _Hdr()
        content = b"x" * 80

    class _Flow:
        request = _Req()

    check("request_must_buffer_google_file_upload", hp.request_must_buffer_google_file_upload(_Flow()))
except Exception as exc:
    check(f"request_must_buffer_google_file_upload ({exc})", False)

print("5) detect_file_upload treats tiny google resumable body as upload")
try:
    hp.get_target_domains = lambda: {}  # noqa: minimal import stub

    class _Hdr2:
        _m = {"x-goog-upload-command": "upload", "content-type": "application/octet-stream"}

        def get(self, k, d=""):
            return self._m.get(k.lower(), d)

    class _Req2:
        method = "POST"
        path = "/upload"
        pretty_host = "www.googleapis.com"
        headers = _Hdr2()
        content = b"tiny"

    class _Flow2:
        request = _Req2()

    up, reason = hp.detect_file_upload(_Flow2, "")
    check("tiny resumable byte transfer detected", up and "google resumable" in reason.lower())
except Exception as exc:
    check(f"detect_file_upload google ({exc})", False)

print(f"\nResult: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)