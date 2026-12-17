#!/usr/bin/env python3
"""Capture every sibling, extract by type in parallel, keep under-counted Sends.

Run: python3 scripts/test_fast_parallel_file_extract.py
"""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
TMP = tempfile.mkdtemp(prefix="guard-parallel-extract-")
for _k in ("HOME", "APPDATA", "LOCALAPPDATA"):
    os.environ[_k] = TMP
os.environ.setdefault("GATEWAY_BACKEND_URL", "http://127.0.0.1:9")
os.environ.setdefault("SERVER_DOMAIN", "http://127.0.0.1:9")
if not os.environ.get("GATEWAY_GUARD_CODE_DIR"):
    shutil.copytree(
        os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"),
        os.path.join(TMP, "src", "gateway_proxy_parts"),
        ignore=shutil.ignore_patterns("*.enc", "__pycache__"),
    )
    os.environ["GATEWAY_GUARD_CODE_DIR"] = os.path.join(TMP, "src")
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))
sys.path.insert(0, os.path.join(BG_DIR, "agent"))

import uploads_detect as ud  # noqa: E402
import extract_office_backend as eob  # noqa: E402

_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(Path(BG_DIR) / "proxy" / "browser_ai_proxy.py"))
ra = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = ra
_spec.loader.exec_module(ra)

passed = failed = 0


def check(name: str, ok: bool, detail="") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name} {detail}")


def _tiny_png() -> bytes:
    # 1x1 PNG
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )


print("1) JSON body with 20 inlined files caches every sibling")
inlines = []
for i in range(20):
    raw = f"inline sibling {i} notes for the weekly sync\n".encode() * 3
    inlines.append({
        "file_name": f"note-{i:02d}.txt",
        "media_type": "text/plain",
        "data": base64.b64encode(raw).decode("ascii"),
    })
body = json.dumps({"files": inlines}).encode()
got = ud.extract_all_inline_attachment_bytes(body.decode())
check("all 20 JSON inlines decoded", len(got) >= 20, len(got))
ra.cache_upload_file(
    "chatgpt.com",
    file_name="batch.json",
    raw_bytes=body,
    content_type="application/json",
    upload_reason="upload_endpoint",
)
queued = []
for q in (getattr(ra, "_UPLOAD_FILE_QUEUES", None) or {}).values():
    queued.extend(q)
json_names = {(e.get("file_name") or "") for e in queued}
check("JSON upload cached all 20 sibling files", sum(1 for n in json_names if n.startswith("note-")) == 20, sorted(json_names)[:8])

print("2) Multipart with nameless file parts keeps both siblings")
boundary = "----GuardBound"
part = (
    f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.txt\"\r\n"
    f"Content-Type: text/plain\r\n\r\nfirst sibling body for extract\r\n"
    f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"\r\n"
    f"Content-Type: application/octet-stream\r\n\r\nsecond sibling body for extract\r\n"
    f"--{boundary}--\r\n"
).encode()
parts = ud.iter_multipart_file_parts(part, f"multipart/form-data; boundary={boundary}")
check("nameless file part is kept with the named sibling", len(parts) == 2, len(parts))

print("2b) One multipart request with 50 files caches every part")
boundary50 = "----GuardFifty"
chunks = []
for i in range(50):
    chunks.append(
        f"--{boundary50}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"part-{i:02d}.txt\"\r\n"
        f"Content-Type: text/plain\r\n\r\nmultipart sibling {i} weekly notes body\r\n"
    )
chunks.append(f"--{boundary50}--\r\n")
raw50 = "".join(chunks).encode()
parts50 = ud.iter_multipart_file_parts(raw50, f"multipart/form-data; boundary={boundary50}")
check("50 multipart file parts split", len(parts50) == 50, len(parts50))
ra.cache_upload_file(
    "claude.ai",
    file_name="batch",
    raw_bytes=raw50,
    content_type=f"multipart/form-data; boundary={boundary50}",
    upload_reason="upload_endpoint",
)
queued50 = []
for q in (getattr(ra, "_UPLOAD_FILE_QUEUES", None) or {}).values():
    queued50.extend(q)
mp_names = {(e.get("file_name") or "") for e in queued50}
check("multipart upload cached all 50 siblings", sum(1 for n in mp_names if n.startswith("part-")) == 50, len([n for n in mp_names if n.startswith("part-")]))

print("3) 1000 file ids in one Send array are all parsed")
ids = [f"{i:08d}-aaaa-bbbb-cccc-ddddeeeeffff" for i in range(1000)]
send = json.dumps({"files": ids, "action": "next"})
parsed = ud._extract_file_ids_from_chat(send)
check("1000 string file ids extracted", len(parsed) == 1000, len(parsed))

print("4) Under-counted Send still keeps extra burst siblings")
now = time.time()
items = [
    {
        "ts": now - 2 + i * 0.01,
        "file_name": f"burst-{i}.txt",
        "raw_bytes": f"burst file {i} weekly notes\n".encode() * 4,
        "content_type": "text/plain",
        "cache_uid": f"{now}|burst-{i}|32",
        "monitor": "browser",
    }
    for i in range(8)
]
kept = ud.retain_cached_uploads_for_send(list(items), expected_n=2, raw_text='{"files":["a.txt","b.txt"]}')
check("retain keeps 8 siblings when Send declares 2", len(kept) == 8, len(kept))

print("4b) Mixed 1000-file burst keeps first/middle/last when Send under-counts")
now = time.time()
mixed = []
for i in range(1000):
    kind_i = i % 5
    if kind_i == 0:
        raw, ct, name = (f"mixed txt {i} marker\n".encode() * 3, "text/plain", f"m-{i:04d}.txt")
    elif kind_i == 1:
        raw, ct, name = (f'{{"i":{i},"note":"mixed json marker"}}'.encode(), "application/json", f"m-{i:04d}.json")
    elif kind_i == 2:
        raw, ct, name = (f"a,b\n{i},mixed csv marker\n".encode(), "text/csv", f"m-{i:04d}.csv")
    elif kind_i == 3:
        raw, ct, name = (_tiny_png(), "image/png", f"m-{i:04d}.png")
    else:
        raw, ct, name = (b"%PDF-1.4\n% mixed pdf marker\n" + b"x" * 64, "application/pdf", f"m-{i:04d}.pdf")
    mixed.append({
        "ts": now + i * 0.001,
        "file_name": name,
        "raw_bytes": raw,
        "content_type": ct,
        "cache_uid": f"{now}|{name}|{len(raw)}",
        "monitor": "browser",
    })
kept_mixed = ud.retain_cached_uploads_for_send(list(mixed), expected_n=1, raw_text='{"files":["m-0000.txt"]}')
kept_names = {(e.get("file_name") or "") for e in kept_mixed}
check("mixed burst keeps 1000 files when Send declares 1", len(kept_mixed) == 1000, len(kept_mixed))
check("first/middle/last mixed names kept", all(n in kept_names for n in ("m-0000.txt", "m-0500.txt", "m-0999.pdf")), "")

declared_one = [("m-0000.txt", len(mixed[0]["raw_bytes"]))]
burst_uids = ra._current_send_burst_uids(list(mixed), declared_one, [], now)
pdf_row = next(e for e in mixed if str(e.get("file_name") or "").endswith(".pdf"))
txt_row = mixed[0]
check(
    "under-counted txt Send still keeps mixed PDF sibling",
    ra._keep_send_queue_entry(pdf_row, declared_one, [], burst_uids),
    pdf_row.get("file_name"),
)
check(
    "under-counted txt Send still keeps named txt",
    ra._keep_send_queue_entry(txt_row, declared_one, [], burst_uids),
    txt_row.get("file_name"),
)
zip_row = {
    "ts": now + 1.001,
    "file_name": "m-zip-pack.zip",
    "raw_bytes": b"PK\x03\x04" + b"zip-bytes-marker" * 8,
    "content_type": "application/zip",
    "cache_uid": f"{now}|m-zip-pack.zip",
    "monitor": "browser",
}
burst_zip = ra._current_send_burst_uids(list(mixed) + [zip_row], declared_one, [], now)
check(
    "under-counted txt Send still keeps ZIP sibling",
    ra._keep_send_queue_entry(zip_row, declared_one, [], burst_zip),
    zip_row.get("file_name"),
)
retained_old = dict(pdf_row)
retained_old["upload_reason"] = "retained_safe_file"
retained_old["file_name"] = "old-hold.pdf"
retained_old["cache_uid"] = f"{now}|old-hold.pdf"
retained_old["raw_bytes"] = b"%PDF-1.4\n% leftover pdf\n" + b"y" * 64
retained_old["ts"] = now - 0.0001
burst_with_old = ra._current_send_burst_uids(list(mixed) + [retained_old], declared_one, [], now)
check(
    "retained leftover PDF without name/size match stays out",
    not ra._keep_send_queue_entry(retained_old, declared_one, [], burst_with_old),
    retained_old.get("file_name"),
)
prev_shot = {
    "ts": now - 1,
    "file_name": "Screenshot 2026-12-15 at 3.17.03 PM.png",
    "raw_bytes": _tiny_png() + b"prev-shot",
    "content_type": "image/png",
    "cache_uid": f"{now}|prev-shot",
    "upload_reason": "retained_safe_file",
    "file_id": "prev-shot-id",
    "monitor": "browser",
}
new_zip = {
    "ts": now + 2,
    "file_name": "folder.zip",
    "raw_bytes": b"PK\x03\x04" + b"folder-zip-bytes" * 4,
    "content_type": "application/zip",
    "cache_uid": f"{now}|folder.zip",
    "monitor": "browser",
}
new_txt = {
    "ts": now + 2.1,
    "file_name": "document.txt",
    "raw_bytes": b"notes for this send\n",
    "content_type": "text/plain",
    "cache_uid": f"{now}|document.txt",
    "monitor": "browser",
}
declared_new = [("folder.zip", len(new_zip["raw_bytes"])), ("document.txt", len(new_txt["raw_bytes"]))]
burst_new = ra._current_send_burst_uids([prev_shot, new_zip, new_txt], declared_new, [], now + 3)
check(
    "previous held screenshot stays out of the next zip and txt Send",
    not ra._keep_send_queue_entry(prev_shot, declared_new, [], burst_new),
    prev_shot.get("file_name"),
)
check(
    "this Send zip stays in",
    ra._keep_send_queue_entry(new_zip, declared_new, [], burst_new),
    new_zip.get("file_name"),
)
check(
    "this Send txt stays in",
    ra._keep_send_queue_entry(new_txt, declared_new, [], burst_new),
    new_txt.get("file_name"),
)
same_size_hold = dict(prev_shot)
same_size_hold["raw_bytes"] = new_txt["raw_bytes"]
check(
    "previous held file does not join just because another file has the same size",
    not ra._keep_send_queue_entry(same_size_hold, declared_new, [], burst_new),
    same_size_hold.get("file_name"),
)
retry_declared = [("old-notes(2).txt", len(b"held notes"))]
retry_hold = {
    "file_name": "old-notes.txt",
    "raw_bytes": b"held notes",
    "upload_reason": "retained_safe_file",
    "cache_uid": "retry-hold",
}
check(
    "held file can be retried under the site rename",
    ra._keep_send_queue_entry(retry_hold, retry_declared, [], set()),
    retry_hold.get("file_name"),
)
turn_body = {
    "prompt": "vericle",
    "thinking_mode": "auto",
    "rendering_mode": "messages",
    "completion_request_id": "33333333-3333-4333-8333-333333333333",
    "turn_message_uuids": {
        "human_message_uuid": "22222222-2222-4222-8222-222222222222",
        "assistant_message_uuid": "11111111-1111-4111-8111-111111111111",
    },
    "attachments": [{"file_name": "folder.zip", "file_size": 12}],
    "files": ["folder.zip"],
}
isolated = ra._isolate_active_send_message(json.dumps(turn_body))
check("completion turn drops message uuids from file matching", "22222222-2222-4222-8222-222222222222" not in isolated, isolated)
check("completion turn keeps this Send attachment", "folder.zip" in isolated, isolated)
check(
    "zip Send label is the uploaded file name",
    ra._display_label_for_upload("folder.zip", new_zip["raw_bytes"], "application/zip") == "folder.zip",
    ra._display_label_for_upload("folder.zip", new_zip["raw_bytes"], "application/zip"),
)
for label, raw, ct, name in (
    ("first", mixed[0]["raw_bytes"], mixed[0]["content_type"], mixed[0]["file_name"]),
    ("middle", mixed[500]["raw_bytes"], mixed[500]["content_type"], mixed[500]["file_name"]),
    ("last", mixed[999]["raw_bytes"], mixed[999]["content_type"], mixed[999]["file_name"]),
):
    text = eob.extract_upload_text_for_rules(raw, ct, "", name)
    check(f"{label} mixed file extracted", bool((text or "").strip()), (text or "")[:80])

print("5) Type detect then extract for mixed kinds")
samples = [
    (b"plain text extract marker ALPHA\n" * 4, "text/plain", "note.txt", "plain"),
    (b'{"customer":"ACME","note":"json extract marker BETA"}', "application/json", "row.json", "plain"),
    (b"col1,col2\ncsv extract,marker GAMMA\n", "text/csv", "rows.csv", "plain"),
    (_tiny_png(), "image/png", "dot.png", "image"),
]
for raw, ct, name, want_kind in samples:
    kind = eob._classify_upload_kind(raw, ct, name)
    text = eob.extract_upload_text_for_rules(raw, ct, "", name)
    check(f"{name} classified as {want_kind}", kind == want_kind, kind)
    check(f"{name} extracted non-empty", bool((text or "").strip()), (text or "")[:80])

print("6) 200 tiny text files extract in parallel")
jobs = [(f"p-{i}.txt", f"parallel extract row {i} marker\n".encode() * 8) for i in range(200)]

def _one(item):
    name, raw = item
    return eob.extract_upload_text_for_rules(raw, "text/plain", "", name)

t0 = time.time()
serial = [_one(j) for j in jobs]
serial_s = time.time() - t0
from concurrent.futures import ThreadPoolExecutor
workers = 16
t1 = time.time()
with ThreadPoolExecutor(max_workers=workers) as pool:
    parallel = list(pool.map(_one, jobs))
parallel_s = time.time() - t1
check("every parallel extract returned text", all((t or "").strip() for t in parallel), "")
check(
    "parallel extract is not slower than serial by a large margin",
    parallel_s <= max(serial_s * 1.5, serial_s + 1.0) or parallel_s < 2.0,
    f"serial={serial_s:.3f}s parallel={parallel_s:.3f}s",
)

print("7) One extract exception does not drop sibling results")
from concurrent.futures import ThreadPoolExecutor, as_completed

def _scan(i):
    if i == 17:
        raise RuntimeError("forced extract failure")
    return eob.extract_upload_text_for_rules(f"ok file {i} weekly notes\n".encode() * 3, "text/plain", "", f"ok-{i}.txt")

ok_n = 0
fail_n = 0
with ThreadPoolExecutor(max_workers=8) as pool:
    futs = {pool.submit(_scan, i): i for i in range(40)}
    for fut in as_completed(futs):
        try:
            text = fut.result()
            if (text or "").strip():
                ok_n += 1
        except Exception:
            fail_n += 1
check("39 siblings still extracted after one crash", ok_n == 39, ok_n)
check("the crashed file is isolated", fail_n == 1, fail_n)

print("8) TAR members extract (parallel path) keeps every inner file")
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode="w") as tf:
    for i in range(6):
        data = f"tar member {i} extract marker\n".encode() * 3
        info = tarfile.TarInfo(name=f"m{i}.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
tar_text = eob._extract_tar_archive_members_text(buf.getvalue())
check("all 6 tar members extracted", all(f"tar member {i} extract marker" in tar_text for i in range(6)), tar_text[:200])

print("9) ZIP members still extract")
zbuf = io.BytesIO()
with zipfile.ZipFile(zbuf, "w") as zf:
    zf.writestr("one.txt", "zip member one extract marker\n")
    zf.writestr("two.txt", "zip member two extract marker\n")
zip_text = eob._extract_zip_archive_members_text(zbuf.getvalue())
check("zip members extracted", "zip member one extract marker" in zip_text and "zip member two extract marker" in zip_text, zip_text[:200])

print(f"\npassed={passed} failed={failed}")
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if failed else 0)
