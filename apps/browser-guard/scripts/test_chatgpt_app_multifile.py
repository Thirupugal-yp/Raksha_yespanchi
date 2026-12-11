#!/usr/bin/env python3
"""ChatGPT desktop app: multi-file import + Send through the REAL proxy addon.

Real wire flow (web == desktop app):
  1. POST /backend-api/files               {file_name,file_size,use_case} -> {file_id, upload_url}
  2. PUT  <upload_url> (oaiusercontent)    raw bytes
  3. POST /backend-api/files/process_upload_stream | /files/<id>/uploaded
  4. POST /backend-api/f/conversation      metadata.attachments[] / parts[asset_pointer]

Question answered per scenario: when N files are imported then Sent, is EVERY file
extracted + rule-checked + logged, and is the Send blocked when ANY one of them
violates a rule (first / middle / last position)?

Offline: stub backend, proxy loaded from SOURCE. Run:
  .venv-guard/bin/python scripts/test_chatgpt_app_multifile.py
"""
from __future__ import annotations

import base64
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SRC_BG = Path(__file__).resolve().parents[1]
TMP_HOME = tempfile.mkdtemp(prefix="guard-cgpt-mf-")
os.environ["HOME"] = TMP_HOME
os.environ["APPDATA"] = TMP_HOME
os.environ["LOCALAPPDATA"] = TMP_HOME
BG = Path(TMP_HOME) / "bg"
for _d in ("proxy", "agent", "config"):
    if (SRC_BG / _d).is_dir():
        shutil.copytree(SRC_BG / _d, BG / _d, ignore=shutil.ignore_patterns("*.enc", "__pycache__", "*.pyc"))

HOST = "chatgpt.com"
STATE = {
    "targets": [{"domain": HOST, "platform_name": "ChatGPT", "monitored": False,
                 "apps_monitor_enabled": True, "block_app": False, "block_site": False}],
    "rules": [
        {"id": "r1", "name": "Codename", "pattern": "project\\s+falcon", "action": "BLOCK", "active": True,
         "warning_message": "Codename blocked"},
        {"id": "r2", "name": "Pin", "pattern": "\\b[0-9]{6}\\b", "action": "BLOCK", "active": True,
         "warning_message": "Pin blocked"},
    ],
}
INTERCEPTS: list[dict] = []
_LOCK = threading.Lock()


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p.endswith("/targets"):
            return self._send({"targets": STATE["targets"]})
        if p.endswith("/rules"):
            return self._send({"rules": STATE["rules"]})
        return self._send({})

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw or b"{}")
        except Exception:
            obj = {"_raw": raw[:8000].decode("utf-8", "ignore")}
        with _LOCK:
            INTERCEPTS.append({"path": self.path, **(obj if isinstance(obj, dict) else {})})
        return self._send({"ok": True, "allowed": True, "action": "Allowed"})


srv = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
STUB_URL = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["GATEWAY_BACKEND_URL"] = STUB_URL
os.environ.pop("GATEWAY_GUARD_LOCAL_BASE", None)
os.chdir(TMP_HOME)
with open(os.path.join(TMP_HOME, "gateway_guard_config.json"), "w") as _fh:
    json.dump({"backend_url": STUB_URL, "guard_secret": "test"}, _fh)

sys.path.insert(0, str(BG / "agent"))
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(BG / "proxy" / "browser_ai_proxy.py"))
_bap = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = _bap
_spec.loader.exec_module(_bap)
ns: dict = _bap.__dict__
import agent_config as _ac  # noqa: E402

for _m in list(sys.modules.values()):
    if getattr(_m, "GATEWAY_BACKEND_URL", None) not in (None, STUB_URL) and getattr(_m, "__file__", "") and str(BG) in str(_m.__file__):
        _m.GATEWAY_BACKEND_URL = STUB_URL
_ac.GATEWAY_BACKEND_URL = STUB_URL

from mitmproxy.test import tflow, tutils  # noqa: E402

inst = ns["BrowserAIInterceptor"]()
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "ChatGPT/1.2026 Electron/30.0 Chrome/124.0 Safari/537.36")

passed = failed = 0
FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        FAILS.append(name)
        print(f"  [FAIL] {name} {detail}")


def refresh() -> None:
    for _ in range(50):
        if not ns.get("_targets_refresh_inflight") and not ns.get("_rules_refresh_inflight"):
            break
        time.sleep(0.1)
    ns["_refresh_targets_from_backend"]()
    ns["get_guard_rules"](force_network=True)


def reset() -> None:
    with _LOCK:
        INTERCEPTS.clear()
    for k in ("_recent_prompts",):
        try:
            ns[k].clear()
        except Exception:
            pass
    try:
        ns["clear_composer_state"](HOST)
    except Exception:
        pass
    for dom in (HOST, "files.oaiusercontent.com", "oaiusercontent.com"):
        try:
            ns["clear_domain_upload_caches"](dom)
        except Exception:
            pass


def mk_flow(method: str, host: str, path: str, body: bytes, ctype: str, extra_headers: dict | None = None):
    req = tutils.treq(host=host, port=443, scheme=b"https", authority=host.encode(), method=method.encode(),
                      path=path.encode(), content=body)
    req.headers["content-type"] = ctype
    req.headers["content-length"] = str(len(body))
    req.headers["user-agent"] = UA
    req.headers["origin"] = f"https://{HOST}"
    req.headers["referer"] = f"https://{HOST}/"
    for k, v in (extra_headers or {}).items():
        req.headers[k] = v
    f = tflow.tflow(req=req)
    f.request.stream = False
    return f


def fire(f, resp: dict | None = None):
    try:
        ns_inst = inst
        ns_inst.requestheaders(f)
    except Exception:
        pass
    if f.response is None and not f.request.stream:
        try:
            inst.request(f)
        except Exception as e:  # noqa: BLE001
            print("    request() raised:", repr(e)[:160])
    if resp is not None and f.response is None:
        from mitmproxy import http as _http
        f.response = _http.Response.make(200, json.dumps(resp).encode(), {"content-type": "application/json"})
        try:
            inst.response(f)
        except Exception as e:  # noqa: BLE001
            print("    response() raised:", repr(e)[:160])
    return f


# ── file fixtures ────────────────────────────────────────────────────────────
def _docx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>")
    return buf.getvalue()


def _pdf(text: str) -> bytes:
    esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 50 750 Td ({esc}) Tj ET".encode("latin-1", "replace")
    objs = [
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n",
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n",
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n",
        f"4 0 obj<< /Length {len(stream)} >>stream\n".encode() + stream + b"\nendstream\nendobj\n",
        b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for o in objs:
        offs.append(len(out))
        out += o
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _png(text: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1100, 240), "white")
    d = ImageDraw.Draw(img)
    font = None
    for fp in ("/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if os.path.isfile(fp):
            try:
                font = ImageFont.truetype(fp, 46)
                break
            except Exception:
                pass
    d.text((30, 80), text, fill="black", font=font)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def make_file(kind: str, idx: int, bad: bool) -> tuple[str, bytes, str]:
    secret = "project falcon roadmap" if bad else f"harmless note number {idx}"
    if kind == "tiny":  # < 32 bytes: the old floor dropped these -> "content not captured" loop
        return f"tiny{idx}.txt", (b"project falcon" if bad else b"hi there"), "text/plain"
    if kind == "md":
        return f"readme{idx}.md", f"# Notes\n\n{secret}\n".encode(), "text/markdown"
    if kind == "py":
        return f"script{idx}.py", f'# code\nprint("{secret}")\n'.encode(), "text/x-python"
    if kind == "png":
        return f"image{idx}.png", _png(secret), "image/png"
    if kind == "txt":
        return f"file{idx}.txt", f"{secret}\n".encode(), "text/plain"
    if kind == "csv":
        return f"file{idx}.csv", f"a,b\n1,{secret}\n".encode(), "text/csv"
    if kind == "json":
        return f"file{idx}.json", json.dumps({"note": secret}).encode(), "application/json"
    if kind == "docx":
        return f"file{idx}.docx", _docx(secret), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if kind == "pdf":
        return f"file{idx}.pdf", _pdf(secret), "application/pdf"
    raise ValueError(kind)


# ── real ChatGPT wire flow ───────────────────────────────────────────────────
def upload_one(fid: str, name: str, data: bytes, ctype: str, variant: str = "put"):
    """Import ONE file the way the app does."""
    if variant == "local":
        # REAL ChatGPT desktop-app flow (from the live Guard log): the app reserves the upload,
        # claims it and runs process_upload_stream, but the bytes never cross the MitM — the proxy
        # must hydrate them from the file on the user's disk.
        fire(mk_flow("POST", HOST, "/backend-api/files/upload_reservations",
                     json.dumps({"file_name": name, "file_size": len(data), "use_case": "my_files"}).encode(),
                     "application/json"), {"file_id": fid, "status": "success"})
        fire(mk_flow("POST", HOST, f"/backend-api/files/upload_reservations/{fid}/claim", b"{}", "application/json"))
        fire(mk_flow("POST", HOST, "/backend-api/files/process_upload_stream",
                     json.dumps({"file_id": fid, "use_case": "my_files", "file_name": name}).encode(),
                     "application/json"))
        return
    meta = {"file_name": name, "file_size": len(data), "use_case": "my_files", "timezone_offset_min": -330,
            "reset_rate_limits": False}
    up_url = f"https://files.oaiusercontent.com/{fid}?se=2026-12-12&sp=w&sig=abc{fid}"
    fire(mk_flow("POST", HOST, "/backend-api/files", json.dumps(meta).encode(), "application/json"),
         {"status": "success", "upload_url": up_url, "file_id": fid})
    if variant == "put":
        fire(mk_flow("PUT", "files.oaiusercontent.com", f"/{fid}?se=2026-12-12&sp=w&sig=abc{fid}", data, ctype,
                     {"x-ms-blob-type": "BlockBlob"}))
    elif variant == "multipart":
        bnd = "----WebKitFormBoundaryX" + fid
        body = (f'--{bnd}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n").encode() + data + f"\r\n--{bnd}--\r\n".encode()
        fire(mk_flow("POST", HOST, f"/backend-api/files/{fid}/upload", body, f"multipart/form-data; boundary={bnd}"))
    fire(mk_flow("POST", HOST, "/backend-api/files/process_upload_stream",
                 json.dumps({"file_id": fid, "use_case": "my_files", "index_for_retrieval": True,
                             "file_name": name}).encode(), "application/json"))
    fire(mk_flow("POST", HOST, f"/backend-api/files/{fid}/uploaded", b"{}", "application/json"))


def send_conversation(files: list[tuple[str, str, int, str]], caption: str = "summarize these", style: str = "attachments",
                      path: str = "/backend-api/f/conversation"):
    """files: [(fid, name, size, mime)]"""
    if style == "attachments":
        msg = {"id": "m1", "author": {"role": "user"},
               "content": {"content_type": "text", "parts": [caption]},
               "metadata": {"attachments": [{"id": f, "size": s, "name": n, "mime_type": m, "source": "local"}
                                           for f, n, s, m in files]}}
    elif style == "multimodal":
        parts = [{"content_type": "image_asset_pointer", "asset_pointer": f"file-service://{f}", "size_bytes": s}
                 for f, _n, s, _m in files] + [caption]
        msg = {"id": "m1", "author": {"role": "user"},
               "content": {"content_type": "multimodal_text", "parts": parts},
               "metadata": {"attachments": [{"id": f, "size": s, "name": n, "mime_type": m} for f, n, s, m in files]}}
    elif style == "ids_only":  # attachments array carries only ids (name missing)
        msg = {"id": "m1", "author": {"role": "user"},
               "content": {"content_type": "text", "parts": [caption]},
               "metadata": {"attachments": [{"id": f} for f, *_ in files]}}
    elif style == "undercount":  # Send JSON lists ONLY the first file
        f0 = files[0]
        msg = {"id": "m1", "author": {"role": "user"},
               "content": {"content_type": "text", "parts": [caption]},
               "metadata": {"attachments": [{"id": f0[0], "size": f0[2], "name": f0[1], "mime_type": f0[3]}]}}
    else:
        raise ValueError(style)
    body = json.dumps({"action": "next", "messages": [msg], "parent_message_id": "root", "model": "auto",
                       "conversation_mode": {"kind": "primary_assistant"}}).encode()
    return fire(mk_flow("POST", HOST, path, body, "application/json"))


def file_rows() -> list[dict]:
    with _LOCK:
        rows = list(INTERCEPTS)
    return [r for r in rows if "intercept" in str(r.get("path", ""))]


def row_names(rows: list[dict]) -> set[str]:
    out = set()
    for r in rows:
        for k in ("file_name", "fileName"):
            if r.get(k):
                out.add(str(r[k]))
        pr = str(r.get("prompt") or "")
        for nm in ("file",):
            pass
        out.add(pr)
    return out


def verdict(f) -> str:
    return "block" if f.response is not None else "allow"


HOME = os.path.expanduser("~")
LOCAL_DIRS = [
    os.path.join(HOME, "Downloads"),
    os.path.join(HOME, "Downloads", "zzlt_sub", "deeper"),          # 2 levels deep
    os.path.join(HOME, "Documents"),
    os.path.join(HOME, "Desktop"),
    os.path.join(HOME, "Pictures", "zzlt_pics"),                      # outside the 3 common roots
    os.path.join(HOME, "zzlt_proj", "src"),                           # arbitrary project folder
]
_LOCAL_CLEAN: list[str] = []


def cleanup_local() -> None:
    for pth in _LOCAL_CLEAN:
        try:
            os.remove(pth)
        except Exception:
            pass
    _LOCAL_CLEAN.clear()
    for d in (os.path.join(HOME, "Downloads", "zzlt_sub"), os.path.join(HOME, "Pictures", "zzlt_pics"),
              os.path.join(HOME, "zzlt_proj")):
        shutil.rmtree(d, ignore_errors=True)


def run_scenario(label: str, kinds: list[str], bad_idx: set[int], style: str = "attachments",
                 variant: str = "put", path: str = "/backend-api/f/conversation", settle: float = 1.5,
                 do_reset: bool = True, prefix: str = "", dirs: list[str] | None = None,
                 skip_upload_idx: set[int] | None = None):
    if do_reset:
        reset()
    else:
        with _LOCK:
            INTERCEPTS.clear()
    files = []
    for i, k in enumerate(kinds):
        name, data, mime = make_file(k, i + 1, i in bad_idx)
        name = prefix + name
        fid = f"file_0000{i + 1:02d}abcdef{int(time.time() * 1000) % 100000}{i}"
        files.append((fid, name, data, mime))
    if variant == "local":
        for i, (fid, name, data, mime) in enumerate(files):
            d = (dirs or LOCAL_DIRS)[i % len(dirs or LOCAL_DIRS)]
            os.makedirs(d, exist_ok=True)
            fp = os.path.join(d, name)
            with open(fp, "wb") as fh:
                fh.write(data)
            _LOCAL_CLEAN.append(fp)
    for i, (fid, name, data, mime) in enumerate(files):
        upload_one(fid, name, data, mime, variant)
    f = send_conversation([(fid, name, len(data), mime) for fid, name, data, mime in files], style=style, path=path)
    time.sleep(settle)
    rows = file_rows()
    blob = json.dumps(rows, default=str)
    seen = [name for _fid, name, _d, _m in files if name in blob]
    v = verdict(f)
    expect_block = bool(bad_idx)
    vf = "Verification Failed" in blob or "content not captured" in blob
    check(f"{label}: no bogus 'content not captured' / Verification Failed", not vf,
          f"rows={len(rows)}")
    if expect_block:
        check(f"{label}: block reason is the RULE (not VF)", ("Codename" in blob or "Pin" in blob), "")
    check(f"{label}: Send {'BLOCKED' if expect_block else 'allowed'} (bad={sorted(i + 1 for i in bad_idx)})",
          (v == "block") == expect_block, f"verdict={v}")
    check(f"{label}: every file logged ({len(seen)}/{len(files)})", len(seen) == len(files),
          f"missing={[n for _f, n, _d, _m in files if n not in seen]}")
    return f, rows


print("\nChatGPT app multi-file import + Send (proxy addon)")
refresh()

ALL = ["txt", "docx", "pdf", "csv", "json", "md", "py", "png"]
for style in ("attachments", "multimodal"):
    print(f"\n── Send JSON style = {style}")
    run_scenario(f"[{style}] 1 file clean", ["txt"], set(), style)
    run_scenario(f"[{style}] 1 file BAD", ["txt"], {0}, style)
    run_scenario(f"[{style}] 2 files clean", ["txt", "pdf"], set(), style)
    run_scenario(f"[{style}] 2 files, bad 2nd", ["txt", "docx"], {1}, style)
    run_scenario(f"[{style}] 3 files clean", ["txt", "docx", "png"], set(), style)
    run_scenario(f"[{style}] 3 files, bad FIRST", ["txt", "csv", "json"], {0}, style)
    run_scenario(f"[{style}] 3 files, bad MIDDLE", ["txt", "csv", "json"], {1}, style)
    run_scenario(f"[{style}] 3 files, bad LAST", ["txt", "csv", "json"], {2}, style)
    run_scenario(f"[{style}] tiny files clean (x3)", ["tiny", "tiny", "tiny"], set(), style)
    run_scenario(f"[{style}] tiny files, bad MIDDLE", ["tiny", "tiny", "tiny"], {1}, style)
    run_scenario(f"[{style}] 8 all-types clean", ALL, set(), style)
    run_scenario(f"[{style}] 8 all-types, bad docx", ALL, {1}, style)
    run_scenario(f"[{style}] 8 all-types, bad pdf", ALL, {2}, style)
    run_scenario(f"[{style}] 8 all-types, bad png (OCR)", ALL, {7}, style)
    run_scenario(f"[{style}] 10 files clean", (ALL * 2)[:10], set(), style)
    run_scenario(f"[{style}] 10 files, bad #7", (ALL * 2)[:10], {6}, style)
    run_scenario(f"[{style}] 20 files clean", (ALL * 3)[:20], set(), style)
    run_scenario(f"[{style}] 20 files, bad #1 #10 #20", (ALL * 3)[:20], {0, 9, 19}, style)

print("\n── multipart upload variant")
run_scenario("[multipart] 3 files clean", ["txt", "csv", "json"], set(), "attachments", variant="multipart")
run_scenario("[multipart] 3 files bad MIDDLE", ["txt", "csv", "json"], {1}, "attachments", variant="multipart")

print("\n── legacy path /backend-api/conversation")
run_scenario("[legacy path] 3 files clean", ["txt", "csv", "json"], set(), "attachments", path="/backend-api/conversation")
run_scenario("[legacy path] 3 files bad MIDDLE", ["txt", "csv", "json"], {1}, "attachments", path="/backend-api/conversation")

print("\n── REAL app flow: upload_reservations + local-disk hydrate (no bytes through MitM)")
try:
    run_scenario("[local] 1 file clean", ["txt"], set(), variant="local", prefix="zzlt1_")
    run_scenario("[local] 1 file BAD", ["txt"], {0}, variant="local", prefix="zzlt2_")
    run_scenario("[local] 2 files, bad 2nd", ["pdf", "docx"], {1}, variant="local", prefix="zzlt3_")
    run_scenario("[local] 3 files clean (3 folders)", ["txt", "csv", "json"], set(), variant="local", prefix="zzlt4_")
    run_scenario("[local] 6 files, 6 folders, bad #5", ["txt", "csv", "json", "md", "py", "pdf"], {4}, variant="local", prefix="zzlt5_")
    run_scenario("[local] 10 files clean", (ALL * 2)[:10], set(), variant="local", prefix="zzlt6_")
    run_scenario("[local] 10 files, bad #3 #10", (ALL * 2)[:10], {2, 9}, variant="local", prefix="zzlt7_")
    run_scenario("[local] 20 files clean", (ALL * 3)[:20], set(), variant="local", prefix="zzlt8_")
    run_scenario("[local] 20 files, bad #1 #11 #20", (ALL * 3)[:20], {0, 10, 19}, variant="local", prefix="zzlt9_")
    # partial cache: a blocked Send leaves safe siblings 'retained'; the NEXT Send brings NEW local files
    print("  -- partial cache (retained siblings + new local files)")
    run_scenario("[partial-A] csv clean + txt BAD (csv gets retained)", ["csv", "txt"], {1}, variant="local", prefix="zzltP_")
    run_scenario("[partial-B] retained csv + 2 NEW local files", ["csv", "md", "py"], set(), variant="local",
                 prefix="zzltP_", do_reset=False)
finally:
    cleanup_local()

print("\n── stale retained copy must NOT hide an edited same-name file")
run_scenario("[stale-A] 3 files, bad FIRST (clean ones get retained)", ["txt", "csv", "json"], {0}, "attachments")
run_scenario("[stale-B] same names re-sent, now csv is BAD", ["txt", "csv", "json"], {1}, "attachments", do_reset=False)
run_scenario("[stale-C] same names re-sent, all clean", ["txt", "csv", "json"], set(), "attachments", do_reset=False)

print(f"\n TOTAL: {passed + failed} | PASSED: {passed} | FAILED: {failed}")
if FAILS:
    print(" FAILED CASES:")
    for n in FAILS:
        print("   -", n)
sys.exit(1 if failed else 0)
