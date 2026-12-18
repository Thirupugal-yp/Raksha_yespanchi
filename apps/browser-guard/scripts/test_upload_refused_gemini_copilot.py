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
popups: list = []
shown = ra.make_blocked_response.__globals__
shown["_show_desktop_notification"] = lambda *a, **k: popups.append(a)
for _ in range(3):  # Gemini's page sends the refused file again with the same upload id
    f = req("POST", G, f"/upload/?upload_id=u{n}&upload_protocol=resumable", BAD, "gemini.google.com",
            x_goog_upload_command="upload, finalize", x_goog_upload_offset="0")
check("retries of the page are refused without a second row or popup", refused(f) and wait_rows(2, 1.5) == 1 and not popups, (len(rows), popups))
check("the page may read that it must not retry", "X-Goog-Upload-Status" in f.response.headers.get("access-control-expose-headers", ""))
gemini("area.txt", [BAD])
check("the person picks the file again: a new row", wait_rows(2) == 2, len(rows))


def row_of(name):
    got = [r for r in rows if f'filename="{name}"' in r]
    return len(got), (got or [""])[0]


check("clean file uploads", gemini("plan.txt", [OK])[-1].response is None)
wait_rows(3)
check("clean file has one Allowed row", row_of("plan.txt")[0] == 1 and '"scan_guard_action": "Allowed"' in row_of("plan.txt")[1], rows[-1][:600])
gemini("plan.txt", [OK])
wait_rows(4)
check("the same clean file uploaded twice: two rows", row_of("plan.txt")[0] == 2)
half = len(BAD) - 20  # the PIN is cut in two
parts = gemini("long.txt", [BAD[:half], BAD[half:]])
check("file in pieces: first piece passes, last is refused", parts[0].response is None and refused(parts[1]))

print("== Gemini login whose upload never names the file (shapes captured from the live site)")
TARGETS["clients6.google.com"] = "Gemini"


def nameless(pieces, uid, answer=b""):
    off, f = 0, None
    for i, p in enumerate(pieces):
        f = req("POST", G, f"/upload/?upload_id={uid}&upload_protocol=resumable", p, "gemini.google.com", x_goog_upload_offset=str(off),
                x_goog_upload_command="upload, finalize" if i == len(pieces) - 1 else "upload", content_type="application/x-www-form-urlencoded;charset=utf-8")
        off += len(p)
        if f.response is None and answer and i == len(pieces) - 1:
            f.response = tutils.tresp(status_code=200, content=answer, headers=((b"content-type", b"text/html"),))
            icept.responseheaders(f)
            icept.response(f)
    return f


def pick(*files):
    return req("POST", "gemini.google.com", "/__yp_guard/files", json.dumps([[a, len(b)] for a, b in files]).encode(), "gemini.google.com")


big = OK * 60 + PIN
check("the page helper's report is answered by Guard", pick(("area (2).txt", big), ("notes one.txt", OK + b"1")).response.status_code == 200)
k = len(rows)
third = len(big) // 3
f = nameless([big[:third], big[third:2 * third], big[2 * third:]], "n1")
nameless([big], "n1")
wait_rows(k + 1)
check("blocked file sent in pieces: one row with its name", refused(f) and len(rows) == k + 1 and row_of("area (2).txt")[0] == 1, [r[:200] for r in rows[k:]])
check("pieces are not kept as files", not any(len(e.get("raw_bytes") or b"") == third for e in ra.take_all_cached_uploads_for_send("gemini.google.com", "", allow_latest=True)))
nameless([OK + b"1"], "n2")
wait_rows(k + 2)
check("allowed file has the picked name", row_of("notes one.txt")[0] == 1)
token = "/contrib_service/ttl_1d/fm2xo3fl7nuon2qke4sujyyszzgduq1797510512"
nameless([OK + b"22"], "n3", token.encode())
inner = json.dumps([[[token, None, 1, "text/plain"], "plan notes (1).txt", None]])
import urllib.parse  # noqa: E402
req("POST", "gemini.google.com", "/_/BardChatUi/data/assistant.lamda.BardFrontendService/ProcessFile?bl=x",
    ("f.req=" + urllib.parse.quote(json.dumps([None, inner]))).encode(), "gemini.google.com", content_type="application/x-www-form-urlencoded")
wait_rows(k + 3)
check("no page helper: name taken from the call that registers the file", row_of("plan notes (1).txt")[0] == 1, [r[:200] for r in rows[k:]])
check("registering a file is not a prompt", not any('"prompt": "plan notes' in r for r in rows))

resp = tutils.tresp(status_code=200, content=b"<html><head></head></html>", headers=(
    (b"content-security-policy", b"script-src * 'unsafe-inline'; object-src *"), (b"content-security-policy", b"require-trusted-types-for 'script'"),
    (b"content-security-policy", b"script-src 'nonce-site' 'unsafe-inline' 'strict-dynamic'")))
shown["_csp_allow_nonce"](resp, "ours")
policies = resp.headers.get_all("content-security-policy")
check("our script is allowed by every policy of the page", len(policies) == 3 and "'nonce-ours'" in policies[2] and "nonce" not in policies[0], policies)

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

wait_rows(len(rows) + 1, 1.0)
check("clean file has one Allowed row", row_of("c2.txt")[0] == 1, row_of("c2.txt")[0])
k = len(rows)
req("POST", C, "/c/api/attachments", json.dumps({"fileName": "c5.txt", "size": 9}).encode(), C, content_type="application/json")
check("announcing a file makes no row", wait_rows(k + 1, 1.0) == k, rows[-1][:300])
kept = [{"raw_bytes": OK, "ts": time.time()}, {"raw_bytes": b"never uploaded", "ts": time.time()}]
check("Send does not log an uploaded file again", shown["drop_files_logged_at_upload"](C, kept) == kept[1:])


def image(*lines):
    """PNG whose base64 text holds a six-digit number, as any large image does by chance."""
    import io
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (1000, 320), "white")
    for i, t in enumerate(lines):
        ImageDraw.Draw(im).text((30, 30 + 90 * i), t, fill="black", font=ImageFont.load_default(48))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue() + base64.b64decode("+/600042/+++")


def form64(png, *fields):
    import base64 as b64
    pairs = [("scenario", "UploadImage"), ("conversationId", "6c773b52-fe83-423e-9f59-e21450ee7397"),
             ("FileBase64", "data:image/png;base64," + b64.b64encode(png).decode()), *fields]
    return "".join(f'--{BD}\r\nContent-Disposition: form-data; name="{a}"\r\n\r\n{b}\r\n' for a, b in pairs).encode() + f"--{BD}--\r\n".encode()


import base64  # noqa: E402

M365 = "copilot.microsoft.com"
png = image("team lunch photo")
png += b"\0" * (-len(png) % 3)
k = len(rows)
f = req("POST", M365, "/m365Copilot/UploadFile", form64(png), C, content_type=MP)
wait_rows(k + 1, 20)
got = rows[k:]
check("image sent as base64 text is read as the image, not as text", f.response is None and len(got) == 1
      and 'filename="image.png"' in got[0] and '"scan_guard_action": "Allowed"' in got[0], [g[:500] for g in got])
f = req("POST", M365, "/m365Copilot/UploadFile", form64(png + b"123", ("fileName", "lunch.png")), C, content_type=MP)
wait_rows(k + 2, 20)
check("its stated name is used", row_of("lunch.png")[0] == 1, [g[:300] for g in rows[k:]])
f = req("POST", M365, "/m365Copilot/UploadFile", form64(image("delivery area", "pin code 600042")), C, content_type=MP)
check("image that really shows a PIN is refused", refused(f), f.response)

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

warn = lambda *_a, **_k: [{**env["RULE"][0], "action": "WARN"}]  # noqa: E731
ra.get_guard_rules = live["get_guard_rules"] = warn
notes: list = []
shown["_notify_warn_redact"] = lambda *a, **k: notes.append(a)
k = len(rows)
f = gemini("warn.txt", [BAD + b"v3"])[-1]
wait_rows(k + 1)
check("a Warn match uploads, warns once and has a Warned row",
      f.response is None and len(notes) == 1 and row_of("warn.txt")[0] == 1 and '"scan_guard_action": "Warned"' in row_of("warn.txt")[1], (notes, row_of("warn.txt")))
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

print("== platform label variants still check at upload")
check(
    "Microsoft Copilot platform name matches upload-time check",
    ra._platform_is_gemini_or_copilot("Microsoft Copilot", "copilot.microsoft.com"),
)
check(
    "Google Gemini platform name matches upload-time check",
    ra._platform_is_gemini_or_copilot("Google Gemini", "gemini.google.com"),
)
check(
    "GitHub Copilot is NOT an upload-time product",
    not ra._platform_is_gemini_or_copilot("GitHub Copilot", "githubcopilot.com"),
)

print(f"\nfailed={env['failed']}", flush=True)
os._exit(1 if env["failed"] else 0)
