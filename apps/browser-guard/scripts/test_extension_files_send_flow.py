#!/usr/bin/env python3
"""Extension file flow regression: predict + Send decisions, many files / images, mixed verdicts.

Covers (agent side of the extension flow, no network, no real backend):
  * N distinct files -> one extract meta each at attach/predict (no Prompt Log row yet: rows are
    written ONLY on a real Send, send_log=True, one row per file)
  * images only in upload_images (no file entry) are scanned + logged on Send (not skipped)
  * mixed batch verdicts: Blocked / Redacted / Warned / Allowed (per file, predict)
  * Send decision lists ONLY violating files (prompt-only violation lists none)
  * Warn-only Send is not described as "blocked / remove"
  * several sites incl. brand-new unknown hosts behave identically
"""
from __future__ import annotations

import base64
import contextlib
import io
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "agent"))

import test_guard_extract_matrix as m  # noqa: E402
import agent_extension as ae  # noqa: E402
import agent_http  # noqa: E402

POSTED: list[dict] = []
_LOCK = threading.Lock()


def _fake_http(method, url, payload=None, timeout=10):
    if payload and "/api/browser-ai/intercept" in str(url):
        with _LOCK:
            POSTED.append(payload)
    return 200, {}


ae._http_json = _fake_http
agent_http._http_json = _fake_http
ae.GATEWAY_BACKEND_URL = "https://backend.test"

RULES = [
    {"name": "BlockRule", "pattern": "BLOCKME|" + m.MARKER, "action": "BLOCK"},
    {"name": "RedactRule", "pattern": "REDACTME", "action": "REDACT"},
    {"name": "WarnRule", "pattern": "WARNME", "action": "WARN"},
    {"name": "PromptRule", "pattern": "TOPSECRETWORD", "action": "BLOCK"},
]
ae.dynamic_rules = lambda: RULES

B = lambda x: base64.b64encode(x).decode()  # noqa: E731
RESULTS: list[tuple[bool, str, str]] = []


def rec(ok: bool, name: str, detail: str = "") -> None:
    RESULTS.append((ok, name, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def F(name: str, body: bytes, ct: str = "text/plain") -> dict:
    return {"name": name, "type": ct, "base64": B(body), "size": len(body)}


def call(host, prompt, files, images=(), eval_only=True, send_log=False):
    ae._RECENT_FILE_POSTS.clear()
    ae._ext_predict_log_at.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        return ae.check_prompt(host, f"https://{host}/", prompt, list(files), list(images),
                               eval_only=eval_only, send_log=send_log)


def wait_rows(n: int, timeout: float = 15.0) -> int:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        with _LOCK:
            if len(POSTED) >= n:
                break
        time.sleep(0.02)
    with _LOCK:
        return len(POSTED)


SITES = ["chatgpt.com", "claude.ai", "gemini.google.com", "brand-new-ai-site.io"]
clean = lambda i: F(f"clean_{i}.txt", f"harmless note {i}".encode())  # noqa: E731

# 1) many files: every file -> meta + row (all sites)
for host in SITES:
    for n in (1, 10, 60):
        with _LOCK:
            POSTED.clear()
        files = [clean(i) for i in range(n)]
        r = call(host, "", files)
        meta = r.get("file_extract_meta") or {}
        time.sleep(0.15)
        with _LOCK:
            predict_rows = len(POSTED)
        rec(len(meta) == n and predict_rows == 0 and all(v.get("ok") for v in meta.values()),
            f"{host} {n} files (attach/predict: meta, no orphan row)", f"meta={len(meta)}/{n} rows={predict_rows}")
        with _LOCK:
            POSTED.clear()
        call(host, "please review", files, send_log=True)  # caption: a caption-less file row is held 15s for the real Send
        rows = wait_rows(n)
        rec(rows == n, f"{host} {n} files (Send: one row per file)", f"rows={rows}/{n}")

# 2) images only in upload_images are scanned + logged; identical images each count
imgs = [f"data:image/png;base64,{B(m._png_text_image('PNG'))}" for _ in range(8)]
with _LOCK:
    POSTED.clear()
r = call("chatgpt.com", "", [], imgs)
meta = r.get("file_extract_meta") or {}
rec(len(meta) == 8, "8 staged-only images scanned at attach (identical bytes)", f"meta={len(meta)}")
call("chatgpt.com", "please review", [], imgs, send_log=True)
rows = wait_rows(8)
rec(rows == 8, "8 staged-only images: one Send row each", f"rows={rows}")
with _LOCK:
    POSTED.clear()
doc = F("a.docx", m._docx(), "application/octet-stream")
r = call("chatgpt.com", "", [doc], imgs[:3])
meta = r.get("file_extract_meta") or {}
rec(len(meta) == 4, "1 doc + 3 staged images", f"meta={sorted(meta)}")
# the same image present as file entry AND staged copy must not double count
pngb = m._png_text_image("PNG")
r = call("chatgpt.com", "", [F("p.png", pngb, "image/png")], [f"data:image/png;base64,{B(pngb)}"])
rec(len(r.get("file_extract_meta") or {}) == 1, "image as file + staged copy (no dup)", f"meta={sorted(r.get('file_extract_meta') or {})}")

# 3) mixed verdicts per file at attach time (predict), every site
mixed = {
    "blocked1.txt": (b"secret BLOCKME here", "Blocked"),
    "redacted1.txt": (b"data REDACTME here", "Redacted"),
    "warned1.txt": (b"data WARNME here", "Warned"),
    "allowed1.txt": (b"totally fine", "Allowed"),
}
for host in SITES:
    got = {}
    for name, (body, _) in mixed.items():
        got[name] = call(host, "", [F(name, body)]).get("action")
    ok = all(got[n] == mixed[n][1] for n in mixed)
    rec(ok, f"{host} predict verdicts", str(got))

# 4) Send decision: only violating files listed; prompt-only lists none; warn is not "remove"
four = [F("b1.txt", b"BLOCKME"), F("b2.txt", b"also BLOCKME"), F("c.txt", b"fine"), F("d.txt", b"WARNME x")]
r = call("chatgpt.com", "go", four, eval_only=False)
rec(r.get("action") == "Blocked" and sorted(r.get("violating_files") or []) == ["b1.txt", "b2.txt"],
    "send: 2 blocked + clean + warned", f"action={r.get('action')} viol={r.get('violating_files')}")
r = call("chatgpt.com", "this has TOPSECRETWORD", [clean(1), clean(2)], eval_only=False)
rec(r.get("action") == "Blocked" and (r.get("violating_files") or []) == [],
    "send: prompt-only violation lists no files", f"viol={r.get('violating_files')}")
r = call("chatgpt.com", "hi", [F("w.txt", b"WARNME"), clean(3)], eval_only=False)
msg = str(r.get("message") or "")
rec(r.get("action") == "Warned" and not r.get("blocked") and "remove" not in msg.lower(),
    "send: warn-only is Allowed with a warning", f"action={r.get('action')} msg={msg[:80]!r}")
r = call("chatgpt.com", "hi", [clean(4), clean(5)], eval_only=False)
rec(r.get("action") == "Allowed" and not r.get("blocked"), "send: clean files Allowed", f"action={r.get('action')}")

fails = [x for x in RESULTS if not x[0]]
print(f"\nSummary: {len(RESULTS) - len(fails)} pass, {len(fails)} fail")
sys.exit(1 if fails else 0)
