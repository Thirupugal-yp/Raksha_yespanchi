#!/usr/bin/env python3
"""Uploaded file count == Prompt Log file rows, for every site shape, browser and desktop app.

Each file of a Send must give exactly one row with its own name and its own bytes.
Run one case with ONLY="browser | ..." text, e.g. ONLY="app Claude same name".
"""
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-filecount-")
for _k in ("HOME", "APPDATA", "LOCALAPPDATA"):
    os.environ[_k] = TMP
if not os.environ.get("GATEWAY_GUARD_CODE_DIR"):
    shutil.copytree(BG / "proxy" / "gateway_proxy_parts", Path(TMP) / "src" / "gateway_proxy_parts",
                    ignore=shutil.ignore_patterns("*.enc", "__pycache__"))
    os.environ["GATEWAY_GUARD_CODE_DIR"] = str(Path(TMP) / "src")

rows: list = []   # (file name, bytes length) for every Prompt Log file row the server got
busy = {"left": 0}
lock = threading.Lock()


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        status = 200
        if self.path.endswith("/intercept-file"):
            with lock:
                if busy["left"] > 0:
                    busy["left"] -= 1
                    status = 503
                else:
                    m = re.search(rb'name="file_name"\r\n\r\n([^\r]*)\r\n', body)
                    p = re.search(rb'name="prompt"\r\n\r\n(.*?)\r\n--', body, re.S)
                    f = re.search(rb'name="file"; filename="[^"]*"\r\n[^\r]*\r\n\r\n(.*)\r\n--[^\r]+--\r\n$', body, re.S)
                    rows.append(((m.group(1) if m else b"?").decode("utf-8", "replace"), f.group(1) if f else b"",
                                 (p.group(1) if p else b"").decode("utf-8", "replace")))
        b = b'{"ok": true, "allowed": true, "action": "Allowed"}'
        self.send_response(status)
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    do_GET = do_POST = _reply


srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["GATEWAY_BACKEND_URL"] = os.environ["SERVER_DOMAIN"] = URL
os.chdir(TMP)
Path(TMP, "gateway_guard_config.json").write_text(json.dumps({"backend_url": URL, "guard_secret": "test"}))
sys.path.insert(0, str(BG / "agent"))
_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(BG / "proxy" / "browser_ai_proxy.py"))
ra = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = ra
_spec.loader.exec_module(ra)
for _m in list(sys.modules.values()):
    if getattr(_m, "GATEWAY_BACKEND_URL", None) not in (None, URL) and str(BG) in str(getattr(_m, "__file__", "") or ""):
        _m.GATEWAY_BACKEND_URL = URL
assert ra.GATEWAY_BACKEND_URL == URL, ra.GATEWAY_BACKEND_URL
from mitmproxy.test import tflow, tutils  # noqa: E402

failed = 0


def check(name, ok, detail=""):
    global failed
    failed += 0 if ok else 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else detail}")



ra.get_guard_rules = lambda *a, **k: []
TARGETS = {"chatgpt.com": ("chatgpt.com", "ChatGPT"), "oaiusercontent.com": ("chatgpt.com", "ChatGPT"),
           "claude.ai": ("claude.ai", "Claude"), "newai.example": ("newai.example", "NewAI")}


def _target(host, *a, **k):
    for d, (dom, plat) in TARGETS.items():
        if host == d or host.endswith("." + d):
            return True, dom, plat
    return False, "", ""


ra.detect_target = _target
ra.is_monitored_ai_site = _target
ra.is_apps_monitor_enabled = lambda *a, **k: True
icept = ra.BrowserAIInterceptor()
CHROME = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
APP = {"chatgpt.com": "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 ChatGPT/1.2 Electron/30.0 Chrome/124.0 Safari/537.36",
       "claude.ai": "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Claude/1.0 Electron/30.0 Chrome/124.0 Safari/537.36",
       "newai.example": "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 NewAI/1.0 Electron/30.0 Chrome/124.0 Safari/537.36"}
ua_now = {"v": CHROME}
# PICK=1: the page helper reports the picked files first, so browser uploads are judged while they upload.
PICK = os.environ.get("PICK") == "1"
ra.make_blocked_response.__globals__["_judges_picked_files"] = lambda d: PICK and ua_now["v"] == CHROME and _target(d)[0]


def req(method, host, path, raw, ct, site, answer=None):
    f = tflow.tflow(req=tutils.treq(method=method.encode(), scheme=b"https", host=host, port=443, authority=host.encode(),
                                    path=path.encode(), content=raw))
    for k, v in {"host": host, "content-type": ct, "content-length": str(len(raw)), "origin": f"https://{site}",
                 "referer": f"https://{site}/", "user-agent": ua_now["v"]}.items():
        f.request.headers[k] = v
    icept.request(f)
    if answer is not None:
        f.response = tutils.tresp(status_code=200, content=json.dumps(answer).encode())
        f.response.headers["content-type"] = "application/json"
        icept.response(f)
        f.response = None
    return f


def multipart(files, fields=()):
    b = b"----WebKitFormBoundaryCount"
    out = b""
    for k, v in fields:
        out += b"--" + b + b'\r\nContent-Disposition: form-data; name="' + k.encode() + b'"\r\n\r\n' + v.encode() + b"\r\n"
    for name, raw, mime in files:
        out += (b"--" + b + b'\r\nContent-Disposition: form-data; name="file"; filename="' + name.encode()
                + b'"\r\nContent-Type: ' + mime.encode() + b"\r\n\r\n" + raw + b"\r\n")
    return out + b"--" + b + b"--\r\n", "multipart/form-data; boundary=" + b.decode()


def send_chatgpt(files, n, note):
    atts = []
    for i, (name, raw, mime) in enumerate(files):
        fid = f"{n:08d}-{i:04d}-8211-905e-f3150b442c40"
        req("POST", "chatgpt.com", "/backend-api/files", json.dumps({"file_name": name, "file_size": len(raw), "use_case": "my_files"}).encode(),
            "application/json", "chatgpt.com")
        req("PUT", "sdmntpr.oaiusercontent.com", f"/files/{fid}/raw?sig=x", raw, mime, "chatgpt.com")
        atts.append({"id": "file_" + fid.replace("-", ""), "name": name, "size": len(raw), "mime_type": mime})
    return req("POST", "chatgpt.com", "/backend-api/f/conversation", json.dumps({"action": "next", "messages": [
        {"id": f"m{n}", "author": {"role": "user"}, "content": {"content_type": "text", "parts": [note]},
         "metadata": {"attachments": atts}}]}).encode(), "application/json", "chatgpt.com")


def send_claude(files, n, note):
    ids = []
    for i, f in enumerate(files):
        raw, ct = multipart([f])
        ids.append(f"{n:08d}-{i:04d}-4211-905e-f3150b442c40")
        req("POST", "claude.ai", "/api/organizations/o1/conversations/c1/wiggle/upload-file", raw, ct, "claude.ai",
            {"file_kind": "blob", "file_uuid": ids[-1], "file_name": f[0]})
    return req("POST", "claude.ai", "/api/organizations/o1/chat_conversations/c1/completion", json.dumps(
        {"prompt": note, "timezone": "Asia/Kolkata", "attachments": [], "files": ids}).encode(), "application/json", "claude.ai")


def send_claude_inline(files, n, note, uploaded=0):
    """claude.ai puts small text files INSIDE the Send (attachments[].extracted_content); others are uploaded."""
    ids = []
    for i, f in enumerate(files[:uploaded]):
        raw, ct = multipart([f])
        ids.append(f"{n:08d}-{i:04d}-4211-905e-f3150b442c40")
        req("POST", "claude.ai", "/api/organizations/o1/conversations/c1/wiggle/upload-file", raw, ct, "claude.ai",
            {"file_kind": "blob", "file_uuid": ids[-1], "file_name": f[0]})
    att = [{"file_name": f[0], "file_type": f[2], "file_size": len(f[1]), "extracted_content": f[1].decode()} for f in files[uploaded:]]
    return req("POST", "claude.ai", "/api/organizations/o1/chat_conversations/c1/completion", json.dumps(
        {"prompt": note, "timezone": "Asia/Kolkata", "attachments": att, "files": ids}).encode(), "application/json", "claude.ai")


def send_claude_mixed(files, n, note):
    return send_claude_inline(files, n, note, uploaded=1)


def send_new_names(files, n, note):
    """Unknown site: one upload per file, the Send lists id + name."""
    atts = []
    for i, f in enumerate(files):
        raw, ct = multipart([f])
        req("POST", "newai.example", "/api/upload", raw, ct, "newai.example")
        atts.append({"id": f"u{n}x{i}", "file_name": f[0], "size": len(f[1])})
    return req("POST", "newai.example", "/api/chat/send", json.dumps({"message": note, "attachments": atts}).encode(),
               "application/json", "newai.example")


def send_new_oneshot(files, n, note):
    """Unknown site: prompt and every file in one multipart Send."""
    raw, ct = multipart(files, [("message", note)])
    return req("POST", "newai.example", "/api/chat/send", raw, ct, "newai.example")


def T(i, tag="notes"):
    return f"{tag} part {i} of the weekly project sync, nothing secret here\n".encode() * 3


PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
SETS = {
    "25 different files": [(f"report-{i:02d}.txt", T(i), "text/plain") for i in range(25)],
    "names inside names (1.txt, 11.txt, 111.txt)": [(n, T(n), "text/plain") for n in ("1.txt", "11.txt", "111.txt", "a1.txt", "21.txt")],
    "same name, different content": [("notes.txt", T(i), "text/plain") for i in range(4)],
    "same content, different names": [(f"copy-{i}.txt", T(0), "text/plain") for i in range(4)],
    "same name and same content twice": [("twin.txt", T(7), "text/plain")] * 2,
    "very small files": [("a.txt", b"hi", "text/plain"), ("b.txt", b"ok then", "text/plain"), ("c.txt", b"x" * 20, "text/plain")],
    "empty file beside a normal one": [("empty.txt", b"", "text/plain"), ("full.txt", T(1), "text/plain")],
    "mixed and unknown types": [("data.csv", b"a,b\n1,2\n" * 9, "text/csv"), ("cfg.json", b'{"k": "some value", "n": [1,2,3]}' * 2, "application/json"),
                                ("Makefile", b"all:\n\techo hi\n" * 5, "application/octet-stream"), ("x.weird", T(3), "application/octet-stream"),
                                ("main.py", b"print('hello world')\n" * 4, "text/x-python")],
    "unicode names": [("\u0bb5\u0ba3\u0b95\u0bcd\u0b95\u0bae\u0bcd.txt", T(1), "text/plain"), ("Shot at 8.08.17\u202fPM.txt", T(2), "text/plain"),
                      ("Shot at 8.08.58\u202fPM.txt", T(3), "text/plain")],
    "files with (1) (2) suffix": [("doc.txt", T(1), "text/plain"), ("doc (1).txt", T(2), "text/plain"), ("doc (2).txt", T(3), "text/plain")],
    # Names that look like site traffic or editor settings are still files when a person attaches them.
    "odd names": [(nm, T(nm), "application/octet-stream") for nm in (
        "launch.json", "tasks.json", "app_name.txt", "gemini-pro notes.txt", "analytics.js", "openxmlformats list.csv", "index.php",
        "Intel(R) Core(TM) spec.txt", "English (India) letter.txt", "wordprocessingml notes.txt", "vendor.js", "app.js.map",
        "claude-3 review.md", "file.txt", "image.txt", "attachment.txt", "my.company.com", "a1b2c3d4e5f6a7b8c9d0e1f2.txt", ".env", "v1.2.3", "Bob's notes; v2.txt", "Notes", "my_notes", "report  final.txt")],
}
SITES = {"ChatGPT": ("chatgpt.com", send_chatgpt), "Claude": ("claude.ai", send_claude),
         "Claude inline": ("claude.ai", send_claude_inline), "Claude upload + inline": ("claude.ai", send_claude_mixed),
         "new site": ("newai.example", send_new_names), "new site, one request": ("newai.example", send_new_oneshot)}
only = os.environ.get("ONLY", "")
SECRET = [{"id": "r1", "name": "Pin", "pattern": "p", "action": "BLOCK", "warning_message": "no pin",
           "regex": re.compile(r"(?:^|\D)[1-9]\d{5}(?:\D|$)")}]


def clear():
    for d in ("chatgpt.com", "claude.ai", "newai.example"):
        ra.clear_domain_upload_caches(d)


def wait_rows(n):
    end = time.time() + 12
    while time.time() < end and len(rows) < n:
        time.sleep(0.05)
    time.sleep(0.4)  # an extra row is a wrong count too
    with lock:
        return list(rows)


def same_names(want, got):
    """Guard may add the extension it read from the bytes (Makefile -> Makefile.txt)."""
    g = sorted(got)
    for w in sorted(want, key=len, reverse=True):
        hit = next((x for x in g if x == w), None) or next((x for x in g if not re.search(r"\.[A-Za-z]\w*$", w) and x.startswith(w + ".")), None)
        if hit is None:
            return False
        g.remove(hit)
    return not g


n = 0
for client in ("browser", "app"):
    for site, (dom, fn) in SITES.items():
        ua_now["v"] = CHROME if client == "browser" else APP[dom]
        for title, files in SETS.items():
            if only and only not in f"{client} | {site} | {title}":
                continue
            n += 1
            clear()
            with lock:
                rows.clear()
            if PICK and client == "browser":
                req("POST", dom, "/__yp_guard/files", json.dumps([[x[0], len(x[1])] for x in files]).encode(), "text/plain", dom)
            f = fn(files, n, f"please read batch {n}")
            got = wait_rows(len(files))
            names = [x[0] for x in got]
            full = sorted(x[1] for x in files if x[1])
            bytes_ok = full == sorted(x[1] for x in got if x[1] in full)
            # an uploaded 0-byte file cannot be read, so Guard may hold that Send; its row must still be there
            sent_ok = f.response is None or any(not x[1] for x in files)
            check(f"{client} | {site} | {title}", len(got) == len(files) and same_names([x[0] for x in files], names) and bytes_ok and sent_ok,
                  f"rows {len(got)}/{len(files)} held={f.response is not None} names_ok={same_names([x[0] for x in files], names)} bytes_ok={bytes_ok} missing={sorted(set(x[0] for x in files) - set(names))[:8]} extra={sorted(set(names) - set(x[0] for x in files))[:8]}")

    # A blocked Send, then a new chat with other files: only the new files may be logged.
    if not PICK and (not only or "after a blocked Send" in only):
        for site in ("Claude upload + inline", "Claude", "ChatGPT", "new site"):
            dom, fn = SITES[site]
            ua_now["v"] = CHROME if client == "browser" else APP[dom]
            n += 1
            clear()
            ra.get_guard_rules = lambda *a, **k: SECRET
            f1 = fn([(f"old-{i}.txt", T(i, "older"), "text/plain") for i in range(3)] + [("pin.txt", b"area code 600042 is secret\n" * 3, "text/plain")],
                    9000 + n, "first batch")
            wait_rows(4)
            with lock:
                rows.clear()
            new = [("configure_env.py", b"print('configure')\n" * 9, "text/x-python"), ("bundle.json", b'{"files": 3, "guard": "1.5"}', "application/json"),
                   ("README.md", b"# Product notes\nread me first\n" * 4, "text/markdown")]
            f2 = fn(new, 9100 + n, "hey there friend")
            got = wait_rows(3)
            check(f"{client} | {site} | 3 new files after a blocked Send", f1.response is not None and f2.response is None
                  and same_names([x[0] for x in new], [x[0] for x in got]), f"blocked={f1.response is not None} held={f2.response is not None} got={[x[0] for x in got]}")
            ra.get_guard_rules = lambda *a, **k: []

# Picked files: a secret one never reaches the site, the others do, and telemetry is left alone.
if PICK:
    ua_now["v"] = CHROME
    for site in ("ChatGPT", "Claude", "new site", "new site, one request"):
        dom, fn = SITES[site]
        n += 1
        clear()
        with lock:
            rows.clear()
        ra.get_guard_rules = lambda *a, **k: SECRET
        files = [("ok.txt", T(n, "fine"), "text/plain"), ("pin.txt", b"area code 600042 is secret\n" * 3 + str(n).encode(), "text/plain")]
        req("POST", dom, "/__yp_guard/files", json.dumps([[x[0], len(x[1])] for x in files]).encode(), "text/plain", dom)
        left = []
        real_req = req

        def req(method, host, path, raw, ct, site_, answer=None):
            f = tflow.tflow(req=tutils.treq(method=method.encode(), scheme=b"https", host=host, port=443, authority=host.encode(), path=path.encode(), content=raw))
            f.request.headers.update({"host": host, "content-type": ct, "content-length": str(len(raw)), "origin": f"https://{site_}", "referer": f"https://{site_}/", "user-agent": ua_now["v"]})
            icept.request(f)
            if f.response is None:
                left.append(raw)
            return f

        fn(files, n, "have a look")
        req("POST", dom, "/api/telemetry/batch", json.dumps({"events": [{"t": 600042, "blob": "x" * 300}]}).encode(), "application/json", dom)
        req = real_req
        got = wait_rows(2)
        check(f"picked | {site} | secret file never leaves, every file has a row", {x[0] for x in got} == {"ok.txt", "pin.txt"}
              and not any(b"600042 is secret" in r for r in left) and any(b"events" in r for r in left), [x[0] for x in got])
        ra.get_guard_rules = lambda *a, **k: []

# Same file name again in the NEXT Send, seconds later, with other content: a new row with the new bytes.
if not only or "next Send" in only:
    for site in ("ChatGPT", "Claude", "Claude inline", "new site", "new site, one request"):
        dom, fn = SITES[site]
        for client in ("browser", "app"):
            ua_now["v"] = CHROME if client == "browser" else APP[dom]
            n += 1
            clear()
            with lock:
                rows.clear()
            want = [T(f"{site}{client}{k}") for k in range(3)]
            for k, raw in enumerate(want):
                fn([("report.txt", raw, "text/plain")], 9500 + n * 10 + k, "check this report")
                wait_rows(k + 1)
            got = wait_rows(3)
            check(f"{client} | {site} | same name, other content, next Send", [x[0] for x in got] == ["report.txt"] * 3
                  and sorted(x[1] for x in got) == sorted(want), f"rows={len(got)}/3 distinct={len({x[1] for x in got})} got={[x[0] for x in got]}")

# The same request repeated by the site (network retry) is one Send: still one row per file.
if not only or "site retry" in only:
    n += 1
    clear()
    ua_now["v"] = CHROME
    with lock:
        rows.clear()
    twice = [(f"retry-{i}.txt", T(i, "retry"), "text/plain") for i in range(3)]
    for _ in range(2):
        send_claude_inline(twice, 9800, "sent once, delivered twice")
    got = wait_rows(4)
    check("site retry | no second row", sorted(x[0] for x in got) == [x[0] for x in twice], [x[0] for x in got])

# The server refuses every post for a while: the rows arrive later, none twice.
if not only or "server down" in only:
    n += 1
    clear()
    ua_now["v"] = CHROME
    with lock:
        rows.clear()
    real_post, down = ra.post_upload_intercept, {"left": 5}

    def flaky(**k):
        with lock:
            if down["left"] > 0:
                down["left"] -= 1
                return False
        return real_post(**k)

    ra.post_upload_intercept, ra._FAILED_FILE_POST_DELAY = flaky, 0.5
    send_claude_mixed([(f"late-{i}.txt", T(i), "text/plain") for i in range(4)], 9900, "read these later")
    got = wait_rows(4)
    check("server down | every row arrives after retry", sorted(x[0] for x in got) == [f"late-{i}.txt" for i in range(4)], [x[0] for x in got])

print(f"\nTOTAL: {n} | FAILED: {failed}")
sys.stdout.flush()
os._exit(1 if failed else 0)
