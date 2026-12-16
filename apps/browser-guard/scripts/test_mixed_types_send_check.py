#!/usr/bin/env python3
"""Mixed file types in one Send: PDF, Office, ZIP/TAR, image, csv/json must extract and check.

Also: Send JSON under-counts to 1 attachment; every sibling is still logged; a PIN inside
a PDF / ZIP / last Office file blocks the Send.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-mixed-types-")
for _k in ("HOME", "APPDATA", "LOCALAPPDATA"):
    os.environ[_k] = TMP
if not os.environ.get("GATEWAY_GUARD_CODE_DIR"):
    shutil.copytree(
        BG / "proxy" / "gateway_proxy_parts",
        Path(TMP) / "src" / "gateway_proxy_parts",
        ignore=shutil.ignore_patterns("*.enc", "__pycache__"),
    )
    os.environ["GATEWAY_GUARD_CODE_DIR"] = str(Path(TMP) / "src")

copies: dict = {}
lock = threading.Lock()


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        if self.path.endswith("/intercept-file"):
            m = re.search(rb'name="file"; filename="([^"]+)"\r\n[^\r]*\r\n\r\n', body)
            if m:
                copies[m.group(1).decode()] = len(body)
        b = b'{"ok": true, "allowed": true, "action": "Allowed"}'
        self.send_response(200)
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
from mitmproxy.test import tflow, tutils  # noqa: E402

failed = 0
MARKER = "ZEBRA7731QUARTZ"
PIN = "600042"


def check(name, ok, detail=""):
    global failed
    failed += 0 if ok else 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {'' if ok else detail}")


RULE = [{
    "id": "r1",
    "name": "Pin",
    "pattern": "p",
    "action": "BLOCK",
    "warning_message": "no pin",
    "regex": re.compile(r"(?:^|\D)[1-9]\d{5}(?:\D|$)"),
}]
ra.get_guard_rules = lambda *a, **k: RULE
ra.detect_target = lambda host, *a, **k: (True, "chatgpt.com" if "chatgpt" in host else "oaiusercontent.com", "ChatGPT")
icept = ra.BrowserAIInterceptor()


def req(method, host, path, raw, ct):
    f = tflow.tflow(req=tutils.treq(
        method=method.encode(), scheme=b"https", host=host, port=443,
        authority=host.encode(), path=path.encode(), content=raw,
    ))
    for k, v in {
        "host": host, "content-type": ct, "content-length": str(len(raw)),
        "origin": "https://chatgpt.com", "referer": "https://chatgpt.com/",
        "user-agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36",
    }.items():
        f.request.headers[k] = v
    icept.request(f)
    return f


def send(files, n, *, undercount=False):
    ra.clear_domain_upload_caches("chatgpt.com")
    with lock:
        copies.clear()
    atts = []
    for i, (name, raw, mime) in enumerate(files):
        fid = f"{n:08d}-{i:04d}-8211-905e-f3150b442c40"
        req(
            "POST", "chatgpt.com", "/backend-api/files",
            json.dumps({"file_name": name, "file_size": len(raw), "use_case": "my_files"}).encode(),
            "application/json",
        )
        req("PUT", "sdmntpr.oaiusercontent.com", f"/files/{fid}/raw?sig=x", raw, mime)
        atts.append({"id": "file_" + fid.replace("-", ""), "name": name, "size": len(raw), "mime_type": mime})
    send_atts = atts[:1] if undercount else atts
    body = {
        "action": "next",
        "messages": [{
            "id": f"m{n}",
            "author": {"role": "user"},
            "content": {"content_type": "text", "parts": [f"please read mixed batch {n}"]},
            "metadata": {"attachments": send_atts},
        }],
    }
    f = req("POST", "chatgpt.com", "/backend-api/f/conversation", json.dumps(body).encode(), "application/json")
    return f.response is not None


def wait_copies(n, limit):
    end = time.time() + limit
    while len(copies) < n and time.time() < end:
        time.sleep(0.2)
    return len(copies)


def make_pdf(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 50 750 Td ({escaped}) Tj ET".encode("latin-1", errors="replace")
    objs = [
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n",
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n",
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n",
        f"4 0 obj<< /Length {len(stream)} >>stream\n".encode() + stream + b"\nendstream\nendobj\n",
        b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for o in objs:
        offsets.append(len(out))
        out.extend(o)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode())
    return bytes(out)


def make_docx(text: str) -> bytes:
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


def make_xlsx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>')
        z.writestr("xl/sharedStrings.xml", f'<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1"><si><t>{text}</t></si></sst>')
    return buf.getvalue()


def make_pptx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/><Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/></Relationships>')
        z.writestr("ppt/presentation.xml", '<?xml version="1.0"?><p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>')
        z.writestr("ppt/_rels/presentation.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/></Relationships>')
        z.writestr("ppt/slides/slide1.xml", f'<?xml version="1.0"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
    return buf.getvalue()


def make_odt(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", f'<?xml version="1.0"?><office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text><text:p>{text}</text:p></office:text></office:body></office:document-content>')
    return buf.getvalue()


def make_png() -> bytes:
    try:
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGB", (900, 180), "white")
        d = ImageDraw.Draw(img)
        font = None
        for fp in ("/System/Library/Fonts/Helvetica.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            if os.path.isfile(fp):
                try:
                    font = ImageFont.truetype(fp, 36)
                    break
                except Exception:
                    pass
        d.text((20, 60), f"image marker {MARKER}", font=font, fill="black")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\xf8\xcf\xc0"
            b"\x00\x00\x00\x03\x00\x01\x00\x05\xfe\xd4\xef\x00\x00\x00\x00IEND\xaeB`\x82"
        )


def make_zip(inner: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, raw in inner:
            z.writestr(name, raw)
    return buf.getvalue()


def make_tar(name: str, raw: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        info = tarfile.TarInfo(name)
        info.size = len(raw)
        tf.addfile(info, io.BytesIO(raw))
    return buf.getvalue()


print("== extract + classify every common type")
samples = [
    ("notes.txt", f"plain {MARKER} notes\n".encode() * 3, "text/plain", "plain"),
    ("rows.csv", f"a,b\ncsv,{MARKER}\n".encode(), "text/csv", "plain"),
    ("row.json", json.dumps({"note": MARKER, "ok": True}).encode(), "application/json", "plain"),
    ("doc.pdf", make_pdf(f"pdf {MARKER} line"), "application/pdf", "pdf"),
    ("doc.docx", make_docx(f"docx {MARKER} line"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    ("sheet.xlsx", make_xlsx(f"xlsx {MARKER} line"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    ("deck.pptx", make_pptx(f"pptx {MARKER} line"), "application/vnd.openxmlformats-officedocument.presentationml.presentation", "pptx"),
    ("doc.odt", make_odt(f"odt {MARKER} line"), "application/vnd.oasis.opendocument.text", "odf"),
    ("pack.zip", make_zip([("inner.txt", f"zip inner {MARKER}\n".encode()), ("inner.pdf", make_pdf(f"zip pdf {MARKER}"))]), "application/zip", "zip"),
    ("pack.tar", make_tar("inner.txt", f"tar inner {MARKER}\n".encode()), "application/x-tar", "tar"),
    ("pic.png", make_png(), "image/png", "image"),
]
for name, raw, ct, want in samples:
    kind = ra._classify_upload_kind(raw, ct, name)
    text = ra.extract_upload_text_for_rules(raw, ct, "", name) or ""
    check(f"{name} classified as {want}", kind == want, kind)
    if want == "image":
        check(f"{name} image extract completed", bool(text.strip()), text[:80])
    else:
        check(f"{name} extract contains marker", MARKER in text, text[:120])

print("== Send mixed types; JSON under-counts to 1 file")
clean = [(n, b, m) for n, b, m, _k in samples]
blocked = send(clean, 11, undercount=True)
got = wait_copies(len(clean), 90)
missing = [n for n, _b, _m in clean if n not in copies]
check("mixed clean batch is sent", not blocked)
check("every mixed file is logged", got >= len(clean) and not missing, f"{got}/{len(clean)} missing={missing}")

print("== PIN inside PDF / ZIP / last PPTX blocks")
pdf_pin = list(clean)
pdf_pin[3] = ("doc.pdf", make_pdf(f"delivery area {PIN} inside pdf"), "application/pdf")
check("PIN inside PDF blocks the Send", send(pdf_pin, 12, undercount=True))

zip_pin = list(clean)
zip_pin[8] = ("pack.zip", make_zip([("secret.txt", f"zip pin {PIN}\n".encode())]), "application/zip")
check("PIN inside ZIP member blocks the Send", send(zip_pin, 13, undercount=True))

ppt_pin = list(clean)
ppt_pin[-2] = ("deck.pptx", make_pptx(f"pptx pin {PIN}"), "application/vnd.openxmlformats-officedocument.presentationml.presentation")
check("PIN inside last Office file blocks the Send", send(ppt_pin, 14, undercount=True))

print(f"\nfailed={failed}")
sys.stdout.flush()
os._exit(1 if failed else 0)
