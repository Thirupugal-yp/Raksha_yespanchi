#!/usr/bin/env python3
"""Create REAL sample files of every supported type on disk, then run the Guard extractor on them.

Phase 1  generate  -> scripts/sample_files/<name>.<ext>   (real files, each with its own unique marker)
Phase 2  single    -> read each file back from disk and extract; marker must appear
Phase 3  multi     -> 2-file and 3-file combos sent together (parallel extract + check_prompt)

Usage:
  python scripts/test_guard_real_files.py [--keep] [--only pdf,docx] [--verbose]

Optional libs (python-docx, openpyxl, python-pptx, xlwt, odfpy, reportlab) are loaded from
/tmp/libs if present: pip install --target /tmp/libs python-docx openpyxl python-pptx xlwt odfpy reportlab
Cases whose generator tool is missing are SKIPPED (never silently passed).
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures as cf
import gzip
import io
import json
import os
import pickle
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for sub in ("agent", os.path.join("proxy", "gateway_proxy_parts")):
    p = os.path.join(ROOT, sub)
    if p not in sys.path:
        sys.path.insert(0, p)
if os.path.isdir("/tmp/libs"):
    sys.path.append("/tmp/libs")  # appended: never shadows the venv's own packages

OUT = os.path.join(os.path.dirname(__file__), "sample_files")
RESULTS: list[tuple[str, str, str]] = []
_N = [0]


def marker() -> str:
    _N[0] += 1
    return f"ZEBRA{_N[0]:03d}QUARTZ"


def line(m: str) -> str:
    return f"Customer record {m} Aadhaar 4573 4747 4637 PAN ABCDE1234F"


def rec(status: str, name: str, detail: str = "") -> None:
    RESULTS.append((status, name, detail))
    print(f"  {status:5} {name:26} {detail}")


# --------------------------------------------------------------------------- generators
class Skip(Exception):
    pass


def text_of(m):  # plain text payload
    return line(m).encode()


def g_json(m):
    return json.dumps({"customer": {"note": line(m)}}).encode()


def g_jsonl(m):
    return (json.dumps({"id": 1, "note": line(m)}) + "\n" + json.dumps({"id": 2, "note": "other"})).encode()


def g_csv(m):
    return f"id,name,note\n1,Ravi,{line(m)}\n2,Anu,hello\n".encode()


def g_xml(m):
    return f"<root><rec><note>{line(m)}</note></rec></root>".encode()


def g_html(m):
    return f"<html><body><h1>Report</h1><p>{line(m)}</p></body></html>".encode()


def g_svg(m):
    return f'<svg xmlns="http://www.w3.org/2000/svg"><text x="5" y="20">{line(m)}</text></svg>'.encode()


def g_eml(m):
    return (
        "From: a@corp.com\nTo: b@corp.com\nSubject: Report\nMIME-Version: 1.0\n"
        "Content-Type: text/plain; charset=utf-8\n\n" + line(m) + "\n"
    ).encode()


def g_mhtml(m):
    return ("MIME-Version: 1.0\nContent-Type: text/html\n\n<html><body>" + line(m) + "</body></html>").encode()


def g_ipynb(m):
    return json.dumps({"cells": [{"cell_type": "code", "source": [f'secret = "{line(m)}"'], "outputs": []}],
                       "metadata": {}, "nbformat": 4, "nbformat_minor": 5}).encode()


def g_pem(m):
    return f"-----BEGIN PRIVATE KEY-----\n{line(m)}\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\n-----END PRIVATE KEY-----\n".encode()


def g_env(m):
    return f"DB_HOST=prod.internal\nAPI_KEY=sk-live-abc123\nNOTE={line(m)}\n".encode()


def g_code(m):
    return f'# config\nSECRET = "{line(m)}"\nprint(SECRET)\n'.encode()


def g_srt(m):
    return f"1\n00:00:01,000 --> 00:00:03,000\n{line(m)}\n".encode()


def g_vcf(m):
    return f"BEGIN:VCARD\nVERSION:3.0\nFN:Ravi\nNOTE:{line(m)}\nEND:VCARD\n".encode()


def g_ics(m):
    return f"BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:{line(m)}\nEND:VEVENT\nEND:VCALENDAR\n".encode()


def g_kml(m):
    return f'<kml xmlns="http://www.opengis.net/kml/2.2"><Placemark><name>{line(m)}</name></Placemark></kml>'.encode()


def g_sqlite(m):
    p = tempfile.mktemp(suffix=".db")
    c = sqlite3.connect(p)
    c.execute("create table customers(id integer, note text)")
    c.execute("insert into customers values (1, ?)", (line(m),))
    c.commit()
    c.close()
    b = open(p, "rb").read()
    os.remove(p)
    return b


def g_pkl(m):
    return pickle.dumps({"secret": line(m)})


def g_bin(m):
    return b"\x7fELF\x00\x01\x02" + line(m).encode() + b"\x00\x03\x04"


def _textutil(fmt, m):
    if not shutil.which("textutil"):
        raise Skip("textutil (macOS) not available")
    d = tempfile.mkdtemp()
    src = os.path.join(d, "s.txt")
    open(src, "w").write(line(m) + "\n")
    dst = os.path.join(d, "o." + fmt)
    subprocess.run(["textutil", "-convert", fmt, "-output", dst, src], check=True, capture_output=True)
    b = open(dst, "rb").read()
    shutil.rmtree(d, ignore_errors=True)
    return b


def g_docx(m):
    import docx  # python-docx

    d = docx.Document()
    d.add_heading("Confidential report", 1)
    d.add_paragraph(line(m))
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text = "ID"
    t.rows[0].cells[1].text = "Value 9988"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def g_xlsx(m):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "Name"
    ws["B1"] = "Note"
    ws["A2"] = "Ravi"
    ws["B2"] = line(m)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def g_pptx(m):
    from pptx import Presentation

    p = Presentation()
    s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text = "Quarterly review"
    s.placeholders[1].text = line(m)
    buf = io.BytesIO()
    p.save(buf)
    return buf.getvalue()


def g_xls(m):
    import xlwt

    wb = xlwt.Workbook()
    ws = wb.add_sheet("Sheet1")
    ws.write(0, 0, "Name")
    ws.write(0, 1, line(m))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def g_ods(m):
    from odf.opendocument import OpenDocumentSpreadsheet
    from odf.table import Table, TableRow, TableCell
    from odf.text import P

    doc = OpenDocumentSpreadsheet()
    t = Table(name="S1")
    r = TableRow()
    c = TableCell(valuetype="string")
    c.addElement(P(text=line(m)))
    r.addElement(c)
    t.addElement(r)
    doc.spreadsheet.addElement(t)
    buf = io.BytesIO()
    doc.write(buf)
    return buf.getvalue()


def g_odp(m):
    mt = "application/vnd.oasis.opendocument.presentation"
    ns = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
          'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
          'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0"')
    content = (f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {ns} office:version="1.2"><office:body>'
               f'<office:presentation><draw:page draw:name="page1"><draw:frame><draw:text-box>'
               f'<text:p>{line(m)}</text:p></draw:text-box></draw:frame></draw:page></office:presentation>'
               f'</office:body></office:document-content>')
    manifest = ('<?xml version="1.0" encoding="UTF-8"?><manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
                f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mt}"/>'
                '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", mt, compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content)
        z.writestr("META-INF/manifest.xml", manifest)
    return buf.getvalue()


def g_odt(m):
    return _textutil("odt", m)


def g_pdf_text(m):
    try:
        from reportlab.pdfgen import canvas

        buf = io.BytesIO()
        c = canvas.Canvas(buf)
        c.drawString(72, 750, "Confidential statement")
        c.drawString(72, 720, line(m))
        c.save()
        return buf.getvalue()
    except ImportError:
        import pymupdf

        doc = pymupdf.open()
        doc.new_page().insert_text((72, 100), line(m), fontsize=12)
        out = doc.tobytes()
        doc.close()
        return out


def _img(m, fmt, size=(1100, 240)):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    font = None
    for fp in ("/System/Library/Fonts/Helvetica.ttc", "C:\\Windows\\Fonts\\arial.ttf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if os.path.isfile(fp):
            try:
                font = ImageFont.truetype(fp, 46)
                break
            except Exception:
                pass
    d.text((30, 30), "Customer record", font=font, fill="black")
    d.text((30, 110), f"{m} Aadhaar 4573 4747 4637", font=font, fill="black")
    return img


def g_img(fmt):
    def f(m):
        img = _img(m, fmt)
        buf = io.BytesIO()
        img.save(buf, format=fmt)
        return buf.getvalue()
    return f


def g_heic(m):
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except Exception:
        raise Skip("pillow_heif not available")
    buf = io.BytesIO()
    _img(m, "HEIC").save(buf, format="HEIF")
    return buf.getvalue()


def g_pdf_scanned(m):
    import pymupdf

    png = g_img("PNG")(m)
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=300)
    page.insert_image(pymupdf.Rect(0, 0, 612, 300), stream=png)
    out = doc.tobytes()
    doc.close()
    return out


def g_zip(members):
    def f(m):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, gen in members:
                z.writestr(name, gen(m))
        return buf.getvalue()
    return f


def g_tar(mode):
    def f(m):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode=mode) as t:
            data = line(m).encode()
            ti = tarfile.TarInfo("inside.txt")
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
        return buf.getvalue()
    return f


def g_7z(m):
    import py7zr

    d = tempfile.mkdtemp()
    p = os.path.join(d, "inside.txt")
    open(p, "w").write(line(m))
    out = os.path.join(d, "o.7z")
    with py7zr.SevenZipFile(out, "w") as z:
        z.write(p, "inside.txt")
    b = open(out, "rb").read()
    shutil.rmtree(d, ignore_errors=True)
    return b


def g_iwork(m):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("index.xml", f"<doc><text>{line(m)}</text></doc>")
        z.writestr("preview.pdf", g_pdf_text(m))
    return buf.getvalue()


# ---- audio / video
_TMPD = tempfile.mkdtemp()


def _speech_wav() -> str:
    if not (shutil.which("say") and shutil.which("afconvert")):
        raise Skip("say/afconvert (macOS) not available")
    aiff = os.path.join(_TMPD, "s.aiff")
    wav = os.path.join(_TMPD, "s.wav")
    if not os.path.isfile(wav):
        subprocess.run(["say", "-o", aiff, "Customer record zebra seven seven three one quartz"], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", aiff, wav], check=True)
    return wav


def g_audio(fmt):
    def f(m):
        wav = _speech_wav()
        if fmt == "wav":
            return open(wav, "rb").read()
        out = os.path.join(_TMPD, "o." + fmt)
        if fmt in ("m4a", "aac"):
            subprocess.run(["afconvert", "-f", "m4af" if fmt == "m4a" else "adts", "-d", "aac", wav, out], check=True)
        elif fmt == "flac":
            subprocess.run(["afconvert", "-f", "flac", "-d", "flac", wav, out], check=True)
        else:
            _av_audio(wav, out, fmt)
        return open(out, "rb").read()
    return f


def _av_audio(wav, out, fmt):
    try:
        import av
    except ImportError:
        raise Skip("PyAV not available")
    codec = {"mp3": "libmp3lame", "ogg": "libvorbis", "opus": "libopus"}.get(fmt)
    if not codec:
        raise Skip("no encoder for " + fmt)
    try:
        inp = av.open(wav)
        o = av.open(out, "w")
        ins = inp.streams.audio[0]
        outs = o.add_stream(codec, rate=ins.rate if fmt != "opus" else 48000)
        for fr in inp.decode(ins):
            fr.pts = None
            for pkt in outs.encode(fr):
                o.mux(pkt)
        for pkt in outs.encode(None):
            o.mux(pkt)
        o.close()
        inp.close()
    except Exception as e:  # noqa: BLE001
        raise Skip(f"encoder failed: {e}")


def g_video(ext):
    def f(m):
        try:
            import av
            import numpy as np
        except ImportError:
            raise Skip("PyAV/numpy not available")
        wav = _speech_wav()
        out = os.path.join(_TMPD, "v." + ext)
        try:
            o = av.open(out, "w")
            vcodec = {"webm": "libvpx", "avi": "mpeg4"}.get(ext, "mpeg4")
            acodec = {"webm": "libvorbis", "avi": "mp3", "mkv": "aac"}.get(ext, "aac")
            if acodec == "mp3":
                acodec = "libmp3lame"
            vs = o.add_stream(vcodec, rate=10)
            vs.width, vs.height, vs.pix_fmt = 320, 240, "yuv420p"
            inp = av.open(wav)
            ins = inp.streams.audio[0]
            aus = o.add_stream(acodec, rate=ins.rate)
            for i in range(20):
                fr = av.VideoFrame.from_ndarray(np.full((240, 320, 3), (i * 10) % 255, dtype="uint8"), format="rgb24")
                for pkt in vs.encode(fr):
                    o.mux(pkt)
            for pkt in vs.encode(None):
                o.mux(pkt)
            for fr in inp.decode(ins):
                fr.pts = None
                for pkt in aus.encode(fr):
                    o.mux(pkt)
            for pkt in aus.encode(None):
                o.mux(pkt)
            o.close()
            inp.close()
        except Exception as e:  # noqa: BLE001
            raise Skip(f"video encoder failed: {e}")
        return open(out, "rb").read()
    return f


# Opaque binaries cannot be fully read: Guard blocks them fail-closed ("File Verification Failed") BY DESIGN.
# Anything else with ok=False is a real failure.
EXPECT_FAILCLOSED = {"pkl", "bin", "dll"}

SPEECH = {"wav", "m4a", "aac", "flac", "mp3", "ogg", "opus", "mp4", "mov", "mkv", "webm", "avi"}


def build_cases():
    T = text_of
    c = []
    add = lambda ext, ct, gen, note="": c.append((ext, ct, gen, note))
    # text / data / config
    for ext in ["txt", "md", "log", "tsv", "yaml", "yml", "toml", "ini", "cfg", "conf", "properties", "tex", "rst"]:
        add(ext, "text/plain", T)
    add("csv", "text/csv", g_csv)
    add("json", "application/json", g_json)
    add("jsonl", "application/json", g_jsonl)
    add("geojson", "application/json", g_json)
    add("xml", "application/xml", g_xml)
    add("html", "text/html", g_html)
    add("htm", "text/html", g_html)
    add("svg", "image/svg+xml", g_svg)
    add("ipynb", "application/json", g_ipynb)
    add("env", "text/plain", g_env)
    # code
    for ext in ["py", "js", "ts", "tsx", "jsx", "java", "go", "rs", "php", "rb", "sql", "sh", "ps1", "bat",
                "cs", "cpp", "c", "h", "swift", "kt", "scala", "lua", "r", "tf", "sol", "graphql", "proto", "dockerfile"]:
        add(ext, "text/plain", g_code)
    # secrets / certs
    for ext in ["pem", "key", "crt", "cer", "pub", "asc"]:
        add(ext, "application/x-pem-file", g_pem)
    # email / contacts / calendar / subtitles / geo
    add("eml", "message/rfc822", g_eml)
    add("mhtml", "multipart/related", g_mhtml)
    add("vcf", "text/vcard", g_vcf)
    add("ics", "text/calendar", g_ics)
    add("srt", "text/plain", g_srt)
    add("vtt", "text/vtt", g_srt)
    add("kml", "application/vnd.google-earth.kml+xml", g_kml)
    # office
    add("rtf", "application/rtf", lambda m: _textutil("rtf", m))
    add("doc", "application/msword", lambda m: _textutil("doc", m))
    add("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", g_docx)
    add("docx_textutil", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", lambda m: _textutil("docx", m))
    add("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", g_xlsx)
    add("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", g_pptx)
    add("xls", "application/vnd.ms-excel", g_xls)
    add("docm", "application/vnd.ms-word.document.macroEnabled.12", g_docx, "renamed docx (no macro)")
    add("xlsm", "application/vnd.ms-excel.sheet.macroEnabled.12", g_xlsx, "renamed xlsx (no macro)")
    add("pptm", "application/vnd.ms-powerpoint.presentation.macroEnabled.12", g_pptx, "renamed pptx (no macro)")
    add("odt", "application/vnd.oasis.opendocument.text", g_odt)
    add("ods", "application/vnd.oasis.opendocument.spreadsheet", g_ods)
    add("odp", "application/vnd.oasis.opendocument.presentation", g_odp)
    add("pages", "application/vnd.apple.pages", g_iwork, "synthetic iWork bundle")
    add("numbers", "application/vnd.apple.numbers", g_iwork, "synthetic iWork bundle")
    add("key_keynote", "application/vnd.apple.keynote", g_iwork, "synthetic iWork bundle")
    # pdf
    add("pdf", "application/pdf", g_pdf_text)
    add("pdf_scanned", "application/pdf", g_pdf_scanned)
    # images
    add("png", "image/png", g_img("PNG"))
    add("jpg", "image/jpeg", g_img("JPEG"))
    add("jpeg", "image/jpeg", g_img("JPEG"))
    add("webp", "image/webp", g_img("WEBP"))
    add("gif", "image/gif", g_img("GIF"))
    add("bmp", "image/bmp", g_img("BMP"))
    add("tiff", "image/tiff", g_img("TIFF"))
    add("tif", "image/tiff", g_img("TIFF"))
    add("heic", "image/heic", g_heic)
    # archives
    add("zip", "application/zip", g_zip([("a.txt", T), ("b/data.csv", g_csv)]))
    add("zip_office", "application/zip", g_zip([("r.docx", g_docx), ("s.xlsx", g_xlsx)]))
    add("zip_pdf_png", "application/zip", g_zip([("r.pdf", g_pdf_text), ("p.png", g_img("PNG"))]))
    add("tar", "application/x-tar", g_tar("w"))
    add("tar.gz", "application/gzip", g_tar("w:gz"))
    add("tgz", "application/gzip", g_tar("w:gz"))
    add("7z", "application/x-7z-compressed", g_7z)
    # db / binary
    add("sqlite", "application/vnd.sqlite3", g_sqlite)
    add("db", "application/octet-stream", g_sqlite)
    add("sqlite3", "application/octet-stream", g_sqlite)
    add("pkl", "application/octet-stream", g_pkl)
    add("bin", "application/octet-stream", g_bin)
    add("dll", "application/octet-stream", g_bin)
    # audio / video (speech-to-text)
    for ext, ct in [("wav", "audio/wav"), ("m4a", "audio/mp4"), ("aac", "audio/aac"), ("flac", "audio/flac"),
                    ("mp3", "audio/mpeg"), ("ogg", "audio/ogg"), ("opus", "audio/opus")]:
        add(ext, ct, g_audio(ext))
    for ext, ct in [("mp4", "video/mp4"), ("mov", "video/quicktime"), ("mkv", "video/x-matroska"),
                    ("webm", "video/webm"), ("avi", "video/x-msvideo")]:
        add(ext, ct, g_video(ext))
    return c


def real_ext(case_id: str) -> str:
    if case_id == "docx_textutil":
        return "docx"
    if case_id == "key_keynote":
        return "key"
    if case_id == "pdf_scanned":
        return "pdf"
    if case_id.startswith("zip_"):
        return "zip"
    return case_id


def is_hit(case_id: str, text: str, m: str) -> bool:
    low = (text or "").lower()
    if case_id in SPEECH:
        return "zebra" in low and "quartz" in low
    return m.lower() in low or m.lower() in low.replace(" ", "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--keep", action="store_true", help="(default) keep generated files")
    args = ap.parse_args()
    only = {x.strip() for x in args.only.split(",") if x.strip()}

    import agent_extension as ae

    # never write test rows to the real Prompt Log backend
    try:
        ae._publish_extension_predict_logs = lambda *a, **k: None
    except Exception:
        pass

    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT, exist_ok=True)

    print(f"== Phase 1: create real files in {OUT}")
    made: dict[str, dict] = {}
    for cid, ctype, gen, note in build_cases():
        if only and cid not in only:
            continue
        m = marker()
        try:
            raw = gen(m)
        except Skip as s:
            rec("SKIP", cid, f"generate: {s}")
            continue
        except Exception as e:  # noqa: BLE001
            rec("SKIP", cid, f"generate failed: {type(e).__name__}: {e}")
            continue
        if not raw:
            rec("SKIP", cid, "empty fixture")
            continue
        ext = real_ext(cid)
        fname = f"sample_{cid.replace('.', '_')}.{ext}" if "." not in cid else f"sample_{cid.replace('.', '_')}.{cid}"
        if cid == "tar.gz":
            fname = "sample_tar.tar.gz"
        path = os.path.join(OUT, fname)
        open(path, "wb").write(raw)
        made[cid] = {"path": path, "name": fname, "ctype": ctype, "marker": m, "note": note, "size": len(raw)}
    print(f"   created {len(made)} files")

    print("\n== Phase 2: single-file extraction (read back from disk)")
    for cid, info in made.items():
        raw = open(info["path"], "rb").read()
        t0 = time.monotonic()
        try:
            text, ok, ms = ae.extract_file_content_timed(raw, file_name=info["name"], content_type=info["ctype"], raw_text="")
        except Exception as e:  # noqa: BLE001
            rec("FAIL", cid, f"exception {e}")
            continue
        dt = time.monotonic() - t0
        if args.verbose:
            print(f"      [{len(text or '')}] {(text or '')[:120]!r}")
        extra = f" ({info['note']})" if info["note"] else ""
        if cid in EXPECT_FAILCLOSED:
            info["failclosed"] = True
            if not ok:
                rec("PASS", cid, f"{info['name']} opaque binary -> ok=False -> blocked fail-closed (expected by design)")
            else:
                rec("FAIL", cid, f"{info['name']} opaque binary was NOT fail-closed (policy regression)")
        elif is_hit(cid, text, info["marker"]) and not ok:
            rec("FAIL", cid, f"{info['name']} text extracted but Guard ok=False -> would be blocked 'File Verification Failed'{extra}")
        elif is_hit(cid, text, info["marker"]):
            rec("PASS", cid, f"{info['name']} {info['size']}B -> {len(text)} chars {dt:.2f}s{extra}")
        else:
            rec("FAIL", cid, f"{info['name']} marker missing; got={(text or '')[:80]!r}")

    print("\n== Phase 3: multi-file (2 and 3 files sent together)")
    combos = [
        ["pdf", "docx"], ["xlsx", "png"], ["txt", "csv"], ["pptx", "jpg"], ["zip", "json"],
        ["pdf_scanned", "docx"], ["doc", "xls"], ["wav", "pdf"], ["mp4", "txt"], ["py", "env"],
        ["pdf", "docx", "xlsx"], ["txt", "zip", "pptx"], ["pdf_scanned", "jpg", "csv"],
        ["docx", "png", "sqlite"], ["wav", "pdf", "png"], ["odt", "ods", "rtf"], ["eml", "heic", "7z"],
        ["pem", "json", "tar.gz"], ["mp3", "docx", "webp"], ["m4a", "xlsx", "bmp"],
        ["pdf", "pkl"], ["txt", "bin", "png"], ["sqlite", "csv"], ["db", "pdf", "mov"], ["flac", "ogg", "opus"],
        ["docx", "xlsx", "pptx"], ["zip_office", "zip_pdf_png", "tgz"], ["avi", "webm", "mkv"],
    ]
    for combo in combos:
        if any(c not in made for c in combo):
            rec("SKIP", "+".join(combo), "a member file was not generated")
            continue
        label = "+".join(combo)
        # (a) parallel extraction, each file must give back ITS OWN marker
        def one(cid):
            i = made[cid]
            raw = open(i["path"], "rb").read()
            t, ok, ms = ae.extract_file_content_timed(raw, file_name=i["name"], content_type=i["ctype"], raw_text="")
            return cid, is_hit(cid, t, i["marker"])
        t0 = time.monotonic()
        with cf.ThreadPoolExecutor(max_workers=len(combo)) as ex:
            res = list(ex.map(one, combo))
        dt_par = time.monotonic() - t0
        par_ok = all(h for _, h in res)
        # (b) real Guard check_prompt path with all files in ONE request
        files = []
        for cid in combo:
            i = made[cid]
            files.append({"name": i["name"], "type": i["ctype"],
                          "base64": base64.b64encode(open(i["path"], "rb").read()).decode()})
        try:
            r = ae.check_prompt("chatgpt.com", "https://chatgpt.com/", "please review these files", files=files, eval_only=True)
            meta = (r or {}).get("file_extract_meta") or {}
            cp_ok = all((meta.get(made[c]["name"]) or {}).get("ok") for c in combo)
            cp_recv = all((meta.get(made[c]["name"]) or {}).get("received_bytes", 0) > 0 for c in combo)
        except Exception as e:  # noqa: BLE001
            cp_ok = cp_recv = False
            print("      check_prompt error:", e)
        bad = [c for c, h in res if not h and not made[c].get("failclosed")]
        par_ok = not bad
        fc = [c for c in combo if made[c].get("failclosed")]
        if fc:
            others_ok = all((meta.get(made[c]["name"]) or {}).get("ok") for c in combo if c not in fc) if cp_recv else False
            blocked_ok = all(((r or {}).get("file_verdicts") or {}).get(made[c]["name"]) == "Blocked" for c in fc)
            status = "PASS" if (cp_recv and others_ok and blocked_ok) else "FAIL"
            label += f"  [fail-closed: {','.join(fc)}]"
        else:
            status = "PASS" if (par_ok and cp_ok and cp_recv) else "FAIL"
        rec(status, label, f"parallel={par_ok} ({dt_par:.2f}s) check_prompt_ok={cp_ok} bytes_received={cp_recv}" + (f" bad={bad}" if bad else ""))

    fails = [r for r in RESULTS if r[0] == "FAIL"]
    skips = [r for r in RESULTS if r[0] == "SKIP"]
    passed = [r for r in RESULTS if r[0] == "PASS"]
    warns = [r for r in RESULTS if r[0] == "WARN"]
    print(f"\nSummary: {len(passed)} pass, {len(warns)} warn, {len(fails)} fail, {len(skips)} skip")
    for st, nm, dt in fails + warns + skips:
        print(f"  {st} {nm}: {dt}")
    print(f"Files kept in: {OUT}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
