#!/usr/bin/env python3
"""A Send is checked and logged with its own files only, never with files of an earlier one.

Run: python3 scripts/test_previous_files_not_resent.py
"""
import io
import json
import os
import re
import uuid
import zipfile
from pathlib import Path

os.environ["GATEWAY_GUARD_NO_POPUP"] = "1"  # a test must never show a warning on the desktop
_base = Path(__file__).resolve().parent / "test_many_files_none_missed.py"
_src = _base.read_text()
env = {"__name__": "previous_files", "__file__": str(_base)}
exec(compile(_src[:_src.index("N = 1000\n")], str(_base), "exec"), env)  # stub server + isolated Guard
ra, req, check = env["ra"], env["req"], env["check"]
live = ra.cache_upload_file.__globals__

SITE = "claude.ai"
ORG = "/api/organizations/85f8b99d-4391-499e-a460-8c041d80bd90"
ra.detect_target = lambda host, *a, **k: (True, SITE, "Claude") if SITE in host else (False, "", "")
BD = "----WebKitFormBoundaryAbCd1234"
CT = f"multipart/form-data; boundary={BD}"
checked: list = []
_scan = ra._scan_upload_for_rules if hasattr(ra, "_scan_upload_for_rules") else live["_scan_upload_for_rules"]


def spy(raw, ct, text, label, *a, **k):
    if not k.get("extra_context") and k.get("url"):
        checked.append(label)
    return _scan(raw, ct, text, label, *a, **k)


for m in {id(g): g for g in (live, ra.__dict__, ra._file_policy_applies_on_send.__globals__)}.values():
    if "_scan_upload_for_rules" in m:
        m["_scan_upload_for_rules"] = spy


def part(headers, body):
    return f"--{BD}\r\n{headers}\r\n\r\n".encode() + body + b"\r\n"


def upload(chat, name, raw, mime):
    fid = str(uuid.uuid4())
    body = part(f'Content-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: {mime}', raw)
    req("POST", SITE, f"{ORG}/conversations/{chat}/wiggle/upload-file", body + f"--{BD}--\r\n".encode(), CT)
    return fid


def upload_with_params(name, raw, mime):
    """One request: a nameless JSON parameter part, then the file."""
    meta = json.dumps({"file_path": f"/uploads/{name}", "size_bytes": len(raw), "overwrite": True, "purpose": "chat"}).encode()
    body = part('Content-Disposition: form-data; name="params"; filename="blob"\r\nContent-Type: application/json', meta)
    body += part(f'Content-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: {mime}', raw)
    req("POST", SITE, "/v1/filestore/fs/createFile", body + f"--{BD}--\r\n".encode(), CT)
    return str(uuid.uuid4())


def send(chat, text, fids):
    checked.clear()
    body = json.dumps({"prompt": text, "attachments": [], "files": fids, "rendering_mode": "messages"}).encode()
    f = req("POST", SITE, f"{ORG}/chat_conversations/{chat}/completion", body, "application/json")
    return f.response is not None, sorted(set(checked))


buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("inside.txt", "delivery area 600042 for the order\n" * 20)
ZIP = buf.getvalue()
PIN = b"delivery area 600042 for the order\n" * 4
OK = b"weekly notes about the project plan\n" * 4
A, B, C, D = (str(uuid.uuid4()) for _ in range(4))

print("== zip upload that carries a JSON parameter part")
blocked, names = send(A, "new life", [upload_with_params("folder.zip", ZIP, "application/zip")])
check("zip is checked once and blocked", blocked and len(names) == 1 and names[0].startswith("folder.zip"), (blocked, names))

print("== file left in another chat")
upload(A, "old-shot.txt", PIN, "text/plain")
blocked, names = send(B, "how are you", [upload(B, "Document 6.txt", OK, "text/plain")])
check("only this Send's file is checked", names == ["Document 6.txt"], names)
check("a clean file is not blocked by old files", not blocked)

print("== the other chat still checks its own file")
blocked, names = send(A, "back here", [str(uuid.uuid4())])
check("file waiting in the first chat is still blocked there", blocked and "old-shot.txt" in names, (blocked, names))

print("== several files in one chat")
fids = [upload(C, f"n{i}.txt", PIN if i == 3 else OK + str(i).encode(), "text/plain") for i in range(5)]
blocked, names = send(C, "all", fids)
check("all five files are checked", len(names) == 5 and blocked, (blocked, names))

print("== a chat id that changed between upload and Send misses nothing")
upload(D, "moved.txt", PIN, "text/plain")
blocked, names = send(str(uuid.uuid4()), "moved", [str(uuid.uuid4())])
check("the file is still checked and blocked", blocked and "moved.txt" in names, (blocked, names))

print("== scope is read from the URL only when it names a chat")
scope = live["chat_scope_from_path"]
check("organization id is not a chat", scope(ORG + "/files") == "")
check("chat/completions is not a chat id", scope("/v1/chat/completions") == "")
check("upload and Send of one chat agree", scope(f"{ORG}/conversations/{A}/upload") == scope(f"{ORG}/chat_conversations/{A}/completion") == A)

print(f"\nfailed={env['failed']}", flush=True)
os._exit(1 if env["failed"] else 0)
