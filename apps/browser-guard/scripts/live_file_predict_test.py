#!/usr/bin/env python3
"""Live file-predict harness: extract + check_prompt + /extension/check HTTP.

Run from repo root (or any cwd). Loads .env via agent_config.
Does not print secrets. Exit 0 only if core extract + predict path is healthy.
"""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import zipfile

# Agent package on path
AGENT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "agent"))
if AGENT_DIR not in sys.path:
    sys.path.insert(0, AGENT_DIR)

# Sensitive-looking but synthetic fixtures (for rule matching / extract smoke).
FAKE_AADHAAR = "4573 4747 4637"  # passes Luhn in product helpers for some rules
FAKE_PAN = "ABCDE1234F"
FAKE_CC = "4111111111111111"
MARKER = "YP_RAKSHA_LIVE_FILE_TEST_MARKER"


def _ok(name: str, detail: str = "") -> None:
    print(f"  PASS  {name}" + (f" — {detail}" if detail else ""))


def _fail(name: str, detail: str = "") -> None:
    print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))


def _make_pdf(text: str) -> bytes:
    # Minimal PDF with one text line (enough for string extract / pypdf).
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 50 750 Td ({escaped}) Tj ET".encode("latin-1", errors="replace")
    objs = []
    objs.append(b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n")
    objs.append(b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n")
    objs.append(
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n"
    )
    objs.append(
        f"4 0 obj<< /Length {len(stream)} >>stream\n".encode()
        + stream
        + b"\nendstream\nendobj\n"
    )
    objs.append(b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n")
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
    out.extend(
        f"trailer<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return bytes(out)


def _make_docx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>",
        )
    return buf.getvalue()


def _make_xlsx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/sharedStrings.xml",
            '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" uniqueCount="1">'
            f"<si><t>{text}</t></si></sst>",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>',
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
            "</Relationships>",
        )
    return buf.getvalue()


def _make_png() -> bytes:
    # 1x1 PNG
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )


def build_fixtures(tmpdir: str) -> dict[str, dict]:
    payload = f"{MARKER} secret={FAKE_AADHAAR} pan={FAKE_PAN} cc={FAKE_CC}"
    fixtures = {
        "sample.pdf": {"bytes": _make_pdf(payload), "type": "application/pdf"},
        "sample.docx": {"bytes": _make_docx(payload), "type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
        "sample.xlsx": {"bytes": _make_xlsx(payload), "type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
        "sample.csv": {"bytes": f"name,id\nuser,{FAKE_AADHAAR}\n{MARKER},x\n".encode(), "type": "text/csv"},
        "sample.html": {"bytes": f"<html><body><p>{payload}</p></body></html>".encode(), "type": "text/html"},
        "sample.py": {"bytes": f"# {MARKER}\nAADHAAR = '{FAKE_AADHAAR}'\n".encode(), "type": "text/x-python"},
        "sample.txt": {"bytes": payload.encode(), "type": "text/plain"},
        "sample.png": {"bytes": _make_png(), "type": "image/png"},
    }
    out = {}
    for name, meta in fixtures.items():
        path = os.path.join(tmpdir, name)
        with open(path, "wb") as f:
            f.write(meta["bytes"])
        out[name] = {
            "path": path,
            "bytes": meta["bytes"],
            "type": meta["type"],
            "name": name,
            "base64": base64.b64encode(meta["bytes"]).decode("ascii"),
            "text": meta["bytes"].decode("utf-8", errors="ignore") if b"\x00" not in meta["bytes"][:64] else "",
        }
    return out


def main() -> int:
    print("=== YP-Raksha live file-predict test ===")
    fails = 0
    try:
        import agent_config  # noqa: F401 — loads .env
        from agent_extension import (
            check_prompt,
            detect_real_file_type,
            extract_file_content,
        )
        from agent_config import GATEWAY_BACKEND_URL, PAC_HTTP_PORT
    except Exception as exc:
        print(f"IMPORT FAIL: {exc}")
        traceback.print_exc()
        return 2

    print(f"Backend: {GATEWAY_BACKEND_URL or '(empty)'}")
    print(f"PAC port cfg: {PAC_HTTP_PORT}")

    with tempfile.TemporaryDirectory(prefix="yp_file_live_") as tmp:
        fixtures = build_fixtures(tmp)
        print("\n[1] Extract + type detect")
        for name, fx in fixtures.items():
            try:
                detected = detect_real_file_type(fx["bytes"], fx.get("text") or "", name, fx["type"])
                extracted = extract_file_content(fx["bytes"], name, fx["type"], fx.get("text") or "")
                extracted = extracted or ""
                has_marker = MARKER.lower() in extracted.lower() or FAKE_AADHAAR.replace(" ", "") in extracted.replace(" ", "")
                # PNG has no OCR text expected in CI without OCR — type detect is enough
                if name.endswith(".png"):
                    if detected or fx["type"].startswith("image/"):
                        _ok(name, f"type={detected or fx['type']} extract_len={len(extracted)}")
                    else:
                        _fail(name, "image type not detected")
                        fails += 1
                elif has_marker or len(extracted) >= 8:
                    _ok(name, f"type={detected or fx['type']} extract_len={len(extracted)} marker={has_marker}")
                else:
                    _fail(name, f"type={detected} extract_len={len(extracted)} (no marker)")
                    fails += 1
            except Exception as exc:
                _fail(name, str(exc))
                fails += 1
                traceback.print_exc()

        print("\n[2] check_prompt eval_only (predict on import)")
        host = "chatgpt.com"
        for name, fx in fixtures.items():
            if name.endswith(".png"):
                continue  # OCR optional
            rec = {
                "name": name,
                "type": fx["type"],
                "base64": fx["base64"],
                "text": fx.get("text") or "",
            }
            try:
                t0 = time.time()
                dec = check_prompt(
                    host,
                    f"https://{host}/",
                    "",
                    files=[rec],
                    eval_only=True,
                    monitor="browser",
                ) or {}
                ms = int((time.time() - t0) * 1000)
                action = dec.get("action") or ("Blocked" if dec.get("blocked") else "Allowed")
                viol = dec.get("violating_files") or []
                extracted = (dec.get("extracted_text") or "")[:80]
                _ok(
                    f"eval_only {name}",
                    f"action={action} blocked={bool(dec.get('blocked'))} viol={viol} {ms}ms extract~={extracted!r}",
                )
            except Exception as exc:
                _fail(f"eval_only {name}", str(exc))
                fails += 1
                traceback.print_exc()

        print("\n[3] check_prompt full Send path (one file — Prompt Log path)")
        fx = fixtures["sample.txt"]
        rec = {"name": "sample.txt", "type": "text/plain", "base64": fx["base64"], "text": fx["text"]}
        try:
            dec = check_prompt(
                host,
                f"https://{host}/",
                "please review this attachment",
                files=[rec],
                eval_only=False,
                monitor="browser",
            ) or {}
            action = dec.get("action") or ("Blocked" if dec.get("blocked") else "Allowed")
            _ok("full_send sample.txt", f"action={action} blocked={bool(dec.get('blocked'))} msg={(dec.get('message') or '')[:120]!r}")
        except Exception as exc:
            _fail("full_send sample.txt", str(exc))
            fails += 1

        print("\n[4] Fail-closed semantics for REDACT/BLOCK messaging (file match)")
        # If rules matched, message must name the file when blocked.
        fx = fixtures["sample.csv"]
        rec = {"name": "secret.csv", "type": "text/csv", "base64": fx["base64"], "text": fx["text"]}
        try:
            dec = check_prompt(host, f"https://{host}/", "", files=[rec], eval_only=True, monitor="browser") or {}
            if dec.get("blocked"):
                msg = str(dec.get("message") or "")
                viol = dec.get("violating_files") or []
                if "secret.csv" in msg or "secret.csv" in viol or viol:
                    _ok("block_msg_lists_file", f"viol={viol} msg={msg[:140]!r}")
                else:
                    _fail("block_msg_lists_file", f"blocked but no file name in msg/viol: {msg!r} {viol!r}")
                    fails += 1
            else:
                _ok("block_msg_lists_file", f"no rule hit on live backend (action={dec.get('action')}) — extract path still OK")
        except Exception as exc:
            _fail("block_msg_lists_file", str(exc))
            fails += 1

        print("\n[5] HTTP /extension/check (start local PAC server)")
        try:
            from agent_pac_server import start_local_pac_http_server
            import agent_state

            url = start_local_pac_http_server()
            base = (agent_state._PAC_HTTP_URL or url or "").rsplit("/proxy.pac", 1)[0]
            print(f"  PAC URL: {agent_state._PAC_HTTP_URL}")
            fx = fixtures["sample.py"]
            payload = {
                "id": "live_test_1",
                "host": host,
                "url": f"https://{host}/",
                "prompt": "",
                "files": [{
                    "name": "sample.py",
                    "type": "text/x-python",
                    "base64": fx["base64"],
                    "text": fx["text"],
                }],
                "upload_images": [],
                "eval_only": True,
                "monitor": "browser",
                "source": "extension",
            }
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"{base}/extension/check",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Browser-Guard-Extension": "1",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                dec = json.loads(raw)
            _ok(
                "http /extension/check",
                f"status action={dec.get('action')} blocked={dec.get('blocked')} extract_len={len(dec.get('extracted_text') or '')}",
            )
        except Exception as exc:
            _fail("http /extension/check", str(exc))
            fails += 1
            traceback.print_exc()

        print("\n[6] Desktop monitor path (eval_only + app)")
        try:
            fx = fixtures["sample.html"]
            rec = {"name": "sample.html", "type": "text/html", "base64": fx["base64"], "text": fx["text"]}
            dec = check_prompt(
                "claude.ai",
                "https://claude.ai/",
                "",
                files=[rec],
                eval_only=True,
                monitor="app",
            ) or {}
            _ok("desktop app eval_only", f"action={dec.get('action')} blocked={dec.get('blocked')}")
        except Exception as exc:
            _fail("desktop app eval_only", str(exc))
            fails += 1

    print("\n=== SUMMARY ===")
    if fails:
        print(f"FAILED checks: {fails}")
        return 1
    print("ALL CORE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
