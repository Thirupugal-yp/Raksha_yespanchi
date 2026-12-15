#!/usr/bin/env python3
"""Copilot-style sequential multi-file upload cache must survive Send retain.

Run: python3 scripts/test_copilot_multi_upload_burst.py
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


def _entry(name: str, ts: float, reason: str = "Cloud Blob Storage Upload (my.microsoftpersonalcontent.com)") -> dict:
    return {
        "ts": ts,
        "file_name": name,
        "raw_bytes": b"%PDF-" + b"x" * 128,
        "content_type": "application/pdf",
        "upload_reason": reason,
        "monitor": "app",
        "cache_uid": f"{ts}|{name}|140",
    }


print("1) Sequential Copilot OneDrive uploads (90s apart) stay in one burst")
now = time.time()
items = [
    _entry("deck_a.pdf", now - 90),
    _entry("deck_b.pdf", now - 45),
    _entry("deck_c.pdf", now),
]
burst = ud.newest_contiguous_upload_burst(items, gap_s=ud._UPLOAD_MULTI_BURST_WINDOW)
check("contiguous burst keeps all 3 siblings", len(burst) == 3)

print("2) _drop_stale does not trim sequential multi-file to last file only")
trimmed = ud._drop_stale_and_partial_uploads(list(items))
check("_drop_stale keeps 3 substantial blob uploads", len(trimmed) == 3)

print("3) expected_n<=1 expands to full burst (Copilot Send under-count)")
kept = ud.retain_cached_uploads_for_send(list(items), expected_n=1, raw_text="{}")
check("retain keeps 3 files when Send claims 1", len(kept) == 3)

print("4) OneDrive / SharePoint hosts recognized as Copilot file APIs")
check(
    "personal OneDrive host",
    hp._host_is_microsoft_file_upload_api("abcd-my.microsoftpersonalcontent.com"),
)
check(
    "tenant personal SharePoint library",
    hp._host_is_microsoft_file_upload_api("contoso-my.sharepoint.com"),
)

print("5) Proxy must buffer Microsoft OneDrive upload traffic (not stream)")
try:

    class _Hdr:
        def get(self, k, d=""):
            return {"content-type": "application/octet-stream", "x-ms-blob-type": "BlockBlob"}.get(k.lower(), d)

    class _Req2:
        method = "PUT"
        path = "/personal/user/Documents/a.pdf"
        pretty_host = "foo-my.microsoftpersonalcontent.com"
        headers = _Hdr()
        content = b"x" * 80

    class _Flow2:
        request = _Req2()

    check("request_must_buffer_microsoft_file_upload", hp.request_must_buffer_microsoft_file_upload(_Flow2()))
except Exception as exc:
    check(f"request_must_buffer_microsoft_file_upload ({exc})", False)

print("6) detect_file_upload treats tiny OneDrive PUT as upload")
try:
    hp.get_target_domains = lambda: {}  # noqa: minimal import stub
    up, reason = hp.detect_file_upload(_Flow2, "")
    check("tiny OneDrive PUT detected", up and "blob" in reason.lower())
except Exception as exc:
    check(f"detect_file_upload onedrive ({exc})", False)

print(f"\nResult: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)