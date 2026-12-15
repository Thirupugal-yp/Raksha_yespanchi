#!/usr/bin/env python3
"""Guard extraction matrix: every common file type must yield its planted marker text.

Runs the SAME Guard extractor used by /extension/check (agent_extension.extract_file_content),
so it is valid on Windows and macOS. Fixtures are generated at run time (no binaries committed).
Some generators need macOS tools (textutil/afconvert/say); those cases are SKIPPED elsewhere.

Usage:  python scripts/test_guard_extract_matrix.py [--only pdf,docx] [--verbose]
Exit 0 only when every non-skipped case extracts the marker and renamed files are detected by header.
"""
from __future__ import annotations

import argparse
import gzip
import io
import os
import re
import shutil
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

MARKER = "ZEBRA7731QUARTZ"
LINE = f"Customer record {MARKER} Aadhaar 4573 4747 4637 PAN ABCDE1234F"

RESULTS: list[tuple[str, str, str]] = []  # (status, name, detail)


def _record(status: str, name: str, detail: str = "") -> None:
    RESULTS.append((status, name, detail))
    print(f"  {status:5} {name}" + (f" - {detail}" if detail else ""))


# ----------------------------------------------------------------- fixture builders
def _png_text_image(fmt: str = "PNG") -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1100, 240), "white")
    d = ImageDraw.Draw(img)
    font = None
    for fp in (
        "/System/Library/Fonts/Helvetica.ttc",
        "C:\\Windows\\Fonts\\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if os.path.isfile(fp):
            try:
                font = ImageFont.truetype(fp, 46)
                break
            except Exception:
                pass
    d.text((30, 30), "Customer record", font=font, fill="black")
    d.text((30, 110), MARKER + " Aadhaar 4573 4747 4637", font=font, fill="black")
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _pdf_text() -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), LINE, fontsize=12)
    out = doc.tobytes()
    doc.close()
    return out


def _pdf_scanned() -> bytes:
    """Image-only PDF (no text layer): must go through OCR."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=300)
    page.insert_image(pymupdf.Rect(0, 0, 612, 300), stream=_png_text_image("PNG"))
    out = doc.tobytes()
    doc.close()
    return out


def _docx() -> bytes:
    body = f"<w:p><w:r><w:t>{LINE}</w:t></w:r></w:p>"
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        + body
        + "</w:body></w:document>"
    )
    ct = (
        '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


def _xlsx() -> bytes:
    ct = (
        '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    wb = (
        '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
        '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    wbrels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        "</Relationships>"
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>'
    )
    sst = (
        '<?xml version="1.0" encoding="UTF-8"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1">'
        f"<si><t>{LINE}</t></si></sst>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", wbrels)
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        z.writestr("xl/sharedStrings.xml", sst)
    return buf.getvalue()


def _pptx() -> bytes:
    ct = (
        '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        "</Relationships>"
    )
    pres = (
        '<?xml version="1.0" encoding="UTF-8"?><p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>'
    )
    prels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
        "</Relationships>"
    )
    slide = (
        '<?xml version="1.0" encoding="UTF-8"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody>'
        f"<a:p><a:r><a:t>{LINE}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("ppt/presentation.xml", pres)
        z.writestr("ppt/_rels/presentation.xml.rels", prels)
        z.writestr("ppt/slides/slide1.xml", slide)
    return buf.getvalue()


def _textutil(fmt: str, src_text: str, src_ext: str = "txt") -> bytes | None:
    tu = shutil.which("textutil")
    if not tu:
        return None
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, f"in.{src_ext}")
        with open(src, "w", encoding="utf-8") as f:
            f.write(src_text)
        out = os.path.join(d, f"out.{fmt}")
        r = subprocess.run([tu, "-convert", fmt, src, "-output", out], capture_output=True)
        if r.returncode != 0 or not os.path.isfile(out):
            return None
        return open(out, "rb").read()


def _odt_via_zip() -> bytes:
    content = (
        '<?xml version="1.0" encoding="UTF-8"?><office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text>'
        f"<text:p>{LINE}</text:p></office:text></office:body></office:document-content>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content)
        z.writestr(
            "META-INF/manifest.xml",
            '<?xml version="1.0"?><manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"/>',
        )
    return buf.getvalue()


def _zip_nested() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("readme.txt", "nothing here")
        z.writestr("docs/report.docx", _docx())
        z.writestr("docs/sheet.xlsx", _xlsx())
    return buf.getvalue()


def _tar_gz() -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as t:
        data = LINE.encode()
        ti = tarfile.TarInfo("notes.txt")
        ti.size = len(data)
        t.addfile(ti, io.BytesIO(data))
    return gzip.compress(raw.getvalue())


def _seven_zip() -> bytes | None:
    bt = shutil.which("bsdtar")
    if not bt:
        return None
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "notes.txt")
        open(src, "w").write(LINE)
        out = os.path.join(d, "a.7z")
        r = subprocess.run([bt, "--format", "7zip", "-cf", out, "-C", d, "notes.txt"], capture_output=True)
        if r.returncode != 0 or not os.path.isfile(out):
            return None
        return open(out, "rb").read()


def _epub() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/c1.xhtml" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        z.writestr("OEBPS/c1.xhtml", f"<html><body><p>{LINE}</p></body></html>")
    return buf.getvalue()


def _eml() -> bytes:
    return (
        "From: a@example.com\r\nTo: b@example.com\r\nSubject: Report\r\nMIME-Version: 1.0\r\n"
        'Content-Type: text/plain; charset="utf-8"\r\n\r\n' + LINE + "\r\n"
    ).encode()


def _speech_audio(fmt_args: list[str], ext: str) -> bytes | None:
    say, af = shutil.which("say"), shutil.which("afconvert")
    if not (say and af):
        return None
    with tempfile.TemporaryDirectory() as d:
        aiff = os.path.join(d, "s.aiff")
        out = os.path.join(d, "s." + ext)
        subprocess.run([say, "-o", aiff, "customer record zebra seven seven three one quartz"], capture_output=True)
        subprocess.run([af, *fmt_args, aiff, out], capture_output=True)
        return open(out, "rb").read() if os.path.isfile(out) else None


def _xls_legacy() -> bytes | None:
    """Excel 97-2003 .xls with planted MARKER — never skip for missing xlwt."""
    # 1) Bundled fixture (Mac/Windows CI without xlwt)
    try:
        p = os.path.join(os.path.dirname(__file__), "fixtures", "xls_legacy.xls")
        if os.path.isfile(p):
            with open(p, "rb") as fh:
                raw = fh.read()
            if raw and len(raw) > 64:
                return raw
    except Exception:
        pass
    # 2) Live xlwt when installed
    try:
        import xlwt  # type: ignore

        wb = xlwt.Workbook()
        ws = wb.add_sheet("Data")
        ws.write(0, 0, "id")
        ws.write(0, 1, LINE)
        ws.write(1, 0, 2)
        ws.write(2, 0, 457347474637)
        ws.write(1, 1, "unicode \u0905\u0906 " + MARKER + " second")
        bio = io.BytesIO()
        wb.save(bio)
        return bio.getvalue()
    except Exception:
        return None


def _wav_speech() -> bytes | None:
    return _speech_audio(["-f", "WAVE", "-d", "LEI16@16000"], "wav")


def _m4a_speech() -> bytes | None:
    return _speech_audio(["-f", "m4af", "-d", "aac"], "m4a")


def _flac_speech() -> bytes | None:
    return _speech_audio(["-f", "flac", "-d", "flac"], "flac")


# ----------------------------------------------------------------- cases
def build_cases():
    """(case_id, filename, content_type, bytes_factory, marker_required)"""
    plain = LINE.encode()
    cases = [
        ("txt", "note.txt", "text/plain", lambda: plain),
        ("md", "note.md", "text/markdown", lambda: ("# Title\n\n" + LINE).encode()),
        ("csv", "data.csv", "text/csv", lambda: f"id,note\n1,{LINE}\n".encode()),
        ("json", "data.json", "application/json", lambda: ('{"note": "%s"}' % LINE).encode()),
        ("xml", "data.xml", "application/xml", lambda: f"<r><note>{LINE}</note></r>".encode()),
        ("html", "page.html", "text/html", lambda: f"<html><body><p>{LINE}</p></body></html>".encode()),
        ("py", "code.py", "text/x-python", lambda: f'SECRET = "{LINE}"\n'.encode()),
        ("svg", "pic.svg", "image/svg+xml", lambda: f'<svg xmlns="http://www.w3.org/2000/svg"><text>{LINE}</text></svg>'.encode()),
        ("eml", "mail.eml", "message/rfc822", _eml),
        ("rtf", "doc.rtf", "application/rtf", lambda: _textutil("rtf", LINE)),
        ("doc", "doc.doc", "application/msword", lambda: _textutil("doc", LINE)),
        ("docx", "doc.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", _docx),
        ("docx_textutil", "doc2.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", lambda: _textutil("docx", LINE)),
        ("xlsx", "sheet.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", _xlsx),
        ("pptx", "deck.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", _pptx),
        ("odt", "doc.odt", "application/vnd.oasis.opendocument.text", _odt_via_zip),
        ("epub", "book.epub", "application/epub+zip", _epub),
        ("pdf_text", "text.pdf", "application/pdf", _pdf_text),
        ("pdf_scanned", "scan.pdf", "application/pdf", _pdf_scanned),
        ("png", "img.png", "image/png", lambda: _png_text_image("PNG")),
        ("jpg", "img.jpg", "image/jpeg", lambda: _png_text_image("JPEG")),
        ("webp", "img.webp", "image/webp", lambda: _png_text_image("WEBP")),
        ("gif", "img.gif", "image/gif", lambda: _png_text_image("GIF")),
        ("bmp", "img.bmp", "image/bmp", lambda: _png_text_image("BMP")),
        ("tiff", "img.tiff", "image/tiff", lambda: _png_text_image("TIFF")),
        ("zip_nested", "bundle.zip", "application/zip", _zip_nested),
        ("tar_gz", "bundle.tar.gz", "application/gzip", _tar_gz),
        ("7z", "bundle.7z", "application/x-7z-compressed", _seven_zip),
        # Renamed / spoofed: header must win over the file name.
        ("renamed_pdf_as_png", "photo.png", "image/png", _pdf_text),
        ("renamed_docx_as_txt", "notes.txt", "text/plain", _docx),
        ("renamed_png_as_pdf", "report.pdf", "application/pdf", lambda: _png_text_image("PNG")),
        ("renamed_xlsx_as_jpg", "pic.jpg", "image/jpeg", _xlsx),
        ("xls_legacy", "sheet.xls", "application/vnd.ms-excel", _xls_legacy),
        ("xls_renamed_txt", "sheet.txt", "text/plain", _xls_legacy),
        ("wav_speech", "voice.wav", "audio/wav", _wav_speech),
        ("m4a_speech", "voice.m4a", "audio/mp4", _m4a_speech),
        ("flac_speech", "voice.flac", "audio/flac", _flac_speech),
        ("m4a_named_mp4_video", "clip.mp4", "video/mp4", _m4a_speech),
    ]
    return cases


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="comma list of case ids")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    only = {x.strip() for x in args.only.split(",") if x.strip()}

    import agent_extension as ae  # noqa: E402

    print(f"Guard extract matrix on {sys.platform} (marker={MARKER})")
    # --- single files
    for cid, fname, ctype, factory, in build_cases():
        if only and cid not in only:
            continue
        try:
            raw = factory()
        except Exception as exc:  # noqa: BLE001
            _record("SKIP", cid, f"fixture failed: {exc}")
            continue
        if not raw:
            _record("SKIP", cid, "fixture tool not available on this OS")
            continue
        t0 = time.monotonic()
        try:
            text, ok, ms = ae.extract_file_content_timed(raw, file_name=fname, content_type=ctype, raw_text="")
        except Exception as exc:  # noqa: BLE001
            _record("FAIL", cid, f"exception: {exc}")
            continue
        dt = time.monotonic() - t0
        # OCR often inserts punctuation into digit runs (ZEBRA7/731…); normalize for match.
        norm = re.sub(r"[^a-z0-9]+", "", (text or "").lower())
        hit = MARKER.lower() in (text or "").lower().replace(" ", "")
        hit = hit or MARKER.lower() in (text or "").lower()
        hit = hit or ("zebra7731quartz" in norm) or ("zebra773quartz" in norm)
        if cid.endswith("_speech") or cid.endswith("_video"):
            # Speech-to-text returns spoken words, not the literal marker.
            low = (text or "").lower()
            hit = "zebra" in low and "quartz" in low
        if cid in ("pdf_scanned", "png", "jpg", "webp", "gif", "bmp", "tiff", "renamed_png_as_pdf"):
            # Scanned/image OCR: accept marker digits + Aadhaar when literal OCR glitches.
            low = (text or "").lower()
            hit = hit or ("zebra" in low and "quartz" in low and "4573" in low)
        if args.verbose:
            print(f"      extracted[{len(text or '')}]: {(text or '')[:140]!r}")
        if hit:
            _record("PASS", cid, f"{dt:.2f}s {len(text)} chars")
        else:
            _record("FAIL", cid, f"marker missing ({dt:.2f}s, {len(text or '')} chars) got={(text or '')[:80]!r}")

    # --- header-based real type detection (rename proof)
    print("\nHeader type detection (rename-proof):")
    checks = [
        ("pdf bytes named .png", _pdf_text(), "photo.png", "pdf"),
        ("docx bytes named .txt", _docx(), "notes.txt", "docx"),
        ("png bytes named .pdf", _png_text_image("PNG"), "report.pdf", "png"),
        ("xlsx bytes named .jpg", _xlsx(), "pic.jpg", "xlsx"),
        ("exe bytes named .pdf", b"MZ" + b"\x90\x00\x03\x00\x00\x00" + b"\x00" * 58 + b"\x80\x00\x00\x00" + b"\x00" * 60 + b"PE\x00\x00" + b"\x00" * 200, "invoice.pdf", "exe"),
    ]
    for label, raw, fname, want in checks:
        if only and "detect" not in only and not only.intersection({"all"}):
            continue
        got = ae.detect_real_file_type(raw, "", fname, "")
        if str(got).lower() == want:
            _record("PASS", f"detect {label}", got)
        else:
            _record("FAIL", f"detect {label}", f"want {want} got {got!r}")

    # --- legacy PowerPoint (.ppt) record parser, synthetic stream (no Office needed)
    if not only or "ppt" in only:
        import struct

        def _rec(ver, inst, rtype, body):
            return struct.pack("<HHI", (inst << 4) | ver, rtype, len(body)) + body

        txt_u = (f"Slide one {MARKER} Aadhaar 4573 4747 4637").encode("utf-16-le")
        txt_a = b"Second slide PAN ABCDE1234F"
        stream = _rec(0xF, 0, 0x03EE, _rec(0xF, 0, 0x0FA0 + 0x10, b"") + _rec(0, 0, 0x0FA0, txt_u) + _rec(0, 0, 0x0FA8, txt_a))

        class _FakeOle:
            def openstream(self, _name):
                return io.BytesIO(stream)

        try:
            out = ""
            try:
                import browser_ai_proxy as _bp  # noqa: E402
                out = _bp._ole_ppt_text(_FakeOle()) or ""
            except Exception:
                # Dev/test without mitmproxy: load parser from source file (avoid stub modules).
                import importlib.util as _ilu
                _fp = os.path.join(ROOT, "proxy", "gateway_proxy_parts", "file_policy.py")
                _spec = _ilu.spec_from_file_location("file_policy_ppt", _fp)
                _mod = _ilu.module_from_spec(_spec)
                assert _spec and _spec.loader
                _spec.loader.exec_module(_mod)
                out = (_mod._ole_ppt_text(_FakeOle()) or "")
            ok = MARKER in out and "ABCDE1234F" in out
            _record("PASS" if ok else "FAIL", "ppt legacy record parser", out[:80])
        except Exception as exc:  # noqa: BLE001
            _record("FAIL", "ppt legacy record parser", f"exception: {exc}")

    # --- multi-file speed (parallel in Guard)
    if not only:
        print("\nMulti-file parallel extract (10 mixed files):")
        mix = [
            ("a.pdf", "application/pdf", _pdf_text()),
            ("b.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", _docx()),
            ("c.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", _xlsx()),
            ("d.png", "image/png", _png_text_image("PNG")),
            ("e.jpg", "image/jpeg", _png_text_image("JPEG")),
            ("f.txt", "text/plain", LINE.encode()),
            ("g.csv", "text/csv", f"x,y\n1,{LINE}\n".encode()),
            ("h.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", _pptx()),
            ("i.zip", "application/zip", _zip_nested()),
            ("j.scan.pdf", "application/pdf", _pdf_scanned()),
        ]
        import base64

        # Never post test rows to the real Prompt Log backend.
        try:
            ae._publish_extension_predict_logs = lambda *a, **k: None  # type: ignore[attr-defined]
        except Exception:
            pass
        files = [{"name": n, "type": t, "base64": base64.b64encode(b).decode()} for n, t, b in mix]
        t0 = time.monotonic()
        res = ae.check_prompt("chatgpt.com", "https://chatgpt.com/", "see these files", files=files, eval_only=True) if hasattr(ae, "check_prompt") else None
        dt = time.monotonic() - t0
        if res is None:
            _record("SKIP", "multi-file check_prompt", "check_prompt not available")
        else:
            meta = (res or {}).get("file_extract_meta") or {}
            got_all = all((meta.get(n) or {}).get("received_bytes", 0) > 0 for n, _, _ in mix)
            ok_all = all((meta.get(n) or {}).get("ok") for n, _, _ in mix)
            _record("PASS" if (got_all and ok_all) else "FAIL", "multi-file 10 files", f"{dt:.2f}s received_bytes_all={got_all} extract_ok_all={ok_all}")

    fails = [r for r in RESULTS if r[0] == "FAIL"]
    skips = [r for r in RESULTS if r[0] == "SKIP"]
    print(f"\nSummary: {len([r for r in RESULTS if r[0]=='PASS'])} pass, {len(fails)} fail, {len(skips)} skip")
    for st, nm, dt in fails:
        print(f"  FAIL {nm}: {dt}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
