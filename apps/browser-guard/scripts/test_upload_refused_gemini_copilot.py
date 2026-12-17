#!/usr/bin/env python3
"""Gemini and Copilot: a file with Block/Redact content is refused while it uploads.

Same result on the website, in the side panel and in the app. Other sites keep judging on Send.
Run: python3 scripts/test_upload_refused_gemini_copilot.py
"""
import json
import os
import time
from pathlib import Path

os.environ["GATEWAY_GUARD_NO_POPUP"] = "1"  # a test must never show a warning on the desktop
_base = Path(__file__).resolve().parent / "test_many_files_none_missed.py"
_src = _base.read_text()
env = {"__name__": "upload_refused", "__file__": str(_base)}
exec(compile(_src[:_src.index("N = 1000\n")], str(_base), "exec"), env)  # stub server + isolated Guard
ra, check, Stub, icept = env["ra"], env["check"], env["Stub"], env["icept"]
tflow, tutils = env["tflow"], env["tutils"]
live = ra.cache_upload_file.__globals__

TARGETS = {
    "gemini.google.com": "Gemini", "copilot.microsoft.com": "Copilot", "microsoftpersonalcontent.com": "Copilot",
    "chatgpt.com": "ChatGPT", "claude.ai": "Claude", "githubcopilot.com": "GitHub Copilot",
}


def detect(host, *_a, **_k):
    h = (host or "").lower()
    for d, p in TARGETS.items():
        if h == d or h.endswith("." + d):
            return True, d, p
    return False, "", ""


for m in {id(g): g for g in (live, ra.__dict__, ra.make_blocked_response.__globals__)}.values():
    m["detect_target"] = detect
ra._monitored_domain_set = live["_monitored_domain_set"] = lambda: set(TARGETS)

rows: list = []


def reply(self):
    body = self.rfile.read(int(self.headers.get("content-length") or 0))
    if self.path.endswith("/intercept-file"):
        rows.append(body.decode("utf-8", "ignore"))
    b = b'{"ok": true, "allowed": true, "action": "Allowed", "log": {"id": "x"}}'
    self.send_response(200)
    self.send_header("content-length", str(len(b)))
    self.end_headers()
    self.wfile.write(b)


Stub.do_POST = reply


def req(method, host, path, raw, page, **headers):
    f = tflow.tflow(req=tutils.treq(method=method.encode(), scheme=b"https", host=host, port=443,
                                    authority=host.encode(), path=path.encode(), content=raw))
    base = {"host": host, "content-length": str(len(raw)), "user-agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36"}
    if page:
        base.update({"origin": f"https://{page}", "referer": f"https://{page}/app"})
    for k, v in {**base, **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
        f.request.headers[k] = v
    icept.request(f)
    return f


def refused(f):
    return f.response is not None and f.response.status_code == 403


PIN = b"delivery area 600042 for the order\n"
BAD = b"weekly notes line\n" * 40 + PIN
OK = b"weekly notes about the plan\n" * 40
G, n = "push.clients6.google.com", 0


def gemini(name, pieces, path="/upload/"):
    """Google resumable upload: start (names the file), then one or more pieces."""
    global n
    n += 1
    start = f"File name={name}".encode()
    s = req("POST", G, path, start, "gemini.google.com", x_goog_upload_command="start", x_goog_upload_protocol="resumable",
        content_type="application/x-www-form-urlencoded;charset=UTF-8")
    s.response = tutils.tresp(headers=((b"x-goog-upload-url", f"https://{G}{path}?upload_id=u{n}&upload_protocol=resumable".encode()),))
    icept.response(s)
    out, off = [], 0
    for i, p in enumerate(pieces):
        cmd = "upload, finalize" if i == len(pieces) - 1 else "upload"
        out.append(req("POST", G, f"{path}?upload_id=u{n}&upload_protocol=resumable", p, "gemini.google.com",
                       x_goog_upload_command=cmd, x_goog_upload_offset=str(off),
                       content_type="application/x-www-form-urlencoded;charset=utf-8"))
        off += len(p)
    return out


def wait_rows(k, limit=10.0):
    end = time.time() + limit
    while len(rows) < k and time.time() < end:
        time.sleep(0.05)
    time.sleep(0.3)
    return len(rows)


print("== Gemini website / side panel")
f = gemini("area.txt", [BAD])[-1]
check("file with a PIN is refused", refused(f), f.response)
check("the page is told not to retry", f.response and f.response.headers.get("X-Goog-Upload-Status") == "final")
check("logged once with name, rule and Gemini", wait_rows(1) == 1 and "area.txt" in rows[0] and '"Pin"' in rows[0] and "Gemini" in rows[0], len(rows))
gemini("area.txt", [BAD])
check("a retry is refused without a second row", wait_rows(2, 1.5) == 1, len(rows))
check("clean file uploads", gemini("plan.txt", [OK])[-1].response is None)
half = len(BAD) - 20  # the PIN is cut in two
parts = gemini("long.txt", [BAD[:half], BAD[half:]])
check("file in pieces: first piece passes, last is refused", parts[0].response is None and refused(parts[1]))

print("== Copilot website")
BD = "----WebKitFormBoundaryAb12"


def form(*files):
    body = b"".join(f'--{BD}\r\nContent-Disposition: form-data; name="file"; filename="{a}"\r\nContent-Type: text/plain\r\n\r\n'.encode()
                    + b + b"\r\n" for a, b in files)
    return body + f"--{BD}--\r\n".encode()


MP = f"multipart/form-data; boundary={BD}"
C = "copilot.microsoft.com"
check("file with a PIN is refused", refused(req("POST", C, "/c/api/attachments", form(("c1.txt", BAD)), C, content_type=MP)))
check("clean file uploads", req("POST", C, "/c/api/attachments", form(("c2.txt", OK)), C, content_type=MP).response is None)
check("one bad file among two refuses the request",
      refused(req("POST", C, "/c/api/attachments", form(("c3.txt", OK), ("c4.txt", PIN * 3)), C, content_type=MP)))

print("== Copilot app (OneDrive upload session)")
O, P = "my.microsoftpersonalcontent.com", "/personal/abc/_api/v2.0/drive/items/01X/uploadSession?guid='{}'&path='doc{}.txt'"
check("file with a PIN is refused", refused(req("PUT", O, P.format(1, 1), BAD, "", content_range=f"bytes 0-{len(BAD) - 1}/{len(BAD)}")))
check("clean file uploads", req("PUT", O, P.format(2, 2), OK, "", content_range=f"bytes 0-{len(OK) - 1}/{len(OK)}").response is None)
a = req("PUT", O, P.format(3, 3), BAD[:half], "", content_range=f"bytes 0-{half - 1}/{len(BAD)}")
b = req("PUT", O, P.format(3, 3), BAD[half:], "", content_range=f"bytes {half}-{len(BAD) - 1}/{len(BAD)}")
check("file in pieces is refused at its last piece", a.response is None and refused(b))

print("== Redact rule")
rules = live["get_guard_rules"]
redact = lambda *_a, **_k: [{**env["RULE"][0], "action": "REDACT"}]  # noqa: E731
ra.get_guard_rules = live["get_guard_rules"] = redact
check("a Redact match is refused too", refused(gemini("red.txt", [BAD + b"v2"])[-1]))
ra.get_guard_rules = live["get_guard_rules"] = rules

print("== requests that are not files pass")
rpc = json.dumps([243, "", None, ["600042"]]).encode() * 1
check("Google RPC", req("POST", "ogads-pa.clients6.google.com", "/$rpc/x/GetAsyncData", rpc, "gemini.google.com",
                         content_type="application/json+protobuf").response is None)
check("Copilot JSON call", req("POST", C, "/c/api/user/settings", b'{"theme":"dark","id":"600042"}', C,
                                content_type="application/json").response is None)

print("== other sites are judged on Send")
for host in ("claude.ai", "chatgpt.com", "api.githubcopilot.com"):
    check(f"{host} upload is not held", req("POST", host, "/api/files/upload", form(("o.txt", BAD)), host, content_type=MP).response is None)

print(f"\nfailed={env['failed']}", flush=True)
os._exit(1 if env["failed"] else 0)
