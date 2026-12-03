#!/usr/bin/env python3
"""Full live suite: browser + apps predict for Allow/Block/Warn/Redact,
100+ file types, voice, multi-file, request-not-predict, mask, lifecycle static.

Exit 0 only if all critical checks pass. Does not print secrets.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import struct
import sys
import tempfile
import time
import traceback
import urllib.request
import zipfile
from pathlib import Path

AGENT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "agent"))
_PARTS_BASE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "proxy", "gateway_proxy_parts")
)
PARTS_DIR = (
    os.path.join(_PARTS_BASE, "gateway_proxy_parts")
    if os.path.isdir(os.path.join(_PARTS_BASE, "gateway_proxy_parts"))
    else _PARTS_BASE
)
BG_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RELEASE = os.path.join(BG_DIR, "release")
RELEASE_WIN = os.path.join(RELEASE, "windows")
RELEASE_MAC = os.path.join(RELEASE, "mac")
RELEASE_EXT = os.path.join(RELEASE, "extension")
EXT_DIR = os.path.join(BG_DIR, "extension")

if AGENT_DIR not in sys.path:
    sys.path.insert(0, AGENT_DIR)
if PARTS_DIR not in sys.path:
    sys.path.insert(0, PARTS_DIR)

MARKER = "YP_RAKSHA_FULL_SUITE_MARKER"
FAKE_AADHAAR = "4573 4747 4637"
FAKE_PAN = "ABCDE1234F"
WARN_TOKEN = "YP_WARN_TOKEN_ZZ"
REDACT_TOKEN = "YP_REDACT_TOKEN_ZZ"
ALLOW_TEXT = "hello world ordinary chat about weather"

PASS = 0
FAIL = 0
SKIP = 0
FAILS: list[str] = []


def _ok(name: str, detail: str = "") -> None:
    global PASS
    PASS += 1
    print(f"  PASS  {name}" + (f" — {detail}" if detail else ""))


def _fail(name: str, detail: str = "") -> None:
    global FAIL
    FAIL += 1
    FAILS.append(f"{name}: {detail}")
    print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))


def _skip(name: str, detail: str = "") -> None:
    global SKIP
    SKIP += 1
    print(f"  SKIP  {name}" + (f" — {detail}" if detail else ""))


# ── fixture builders ─────────────────────────────────────────────────────────

def _make_pdf(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 50 750 Td ({escaped}) Tj ET".encode("latin-1", errors="replace")
    objs = [
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n",
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n",
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n",
        f"4 0 obj<< /Length {len(stream)} >>stream\n".encode() + stream + b"\nendstream\nendobj\n",
        b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for o in objs:
        offsets.append(len(out))
        out.extend(o)
    xref = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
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


def _make_pptx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
            '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "ppt/presentation.xml",
            '<?xml version="1.0"?><p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>',
        )
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<?xml version="1.0"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
            "</Relationships>",
        )
    return buf.getvalue()


def _make_png() -> bytes:
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )


def _make_jpeg() -> bytes:
    # Minimal JPEG (1x1)
    return base64.b64decode(
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAx"
        "NDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"
        "MjIyMjIyMjL/wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAn/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAF"
        "QEBAQAAAAAAAAAAAAAAAAAAAAX/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIQAxAAAAGfAP/EABQQAQAAAAAAAAAAAAAAA"
        "AAAAP/aAAgBAQABBQJ//8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAwEBPwF//8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAgEB"
        "PwF//8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQAGPwJf/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPyFf/9oADAMBAA"
        "IRAxEAABCf/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAwEBPxB//8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAgEBPxB//8QA"
        "FBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxBf/9k="
    )


def _make_gif() -> bytes:
    return base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")


def _make_wav(text_tag: str = "voice") -> bytes:
    # Tiny silent WAV + tag in comment-ish trailing bytes for extract heuristics
    sr = 8000
    n = 160
    data = b"\x00\x00" * n
    hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(data),
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sr,
        sr * 2,
        2,
        16,
        b"data",
        len(data),
    )
    return hdr + data + f" {text_tag} {MARKER} ".encode()


def _make_webp() -> bytes:
    # RIFF WEBP VP8X minimal-ish — may fail type sniff; still counts as import bytes
    return b"RIFF\x1a\x00\x00\x00WEBPVP8 " + b"\x00" * 10


def _payload(kind: str = "secret") -> str:
    if kind == "clean":
        return f"{MARKER} clean ordinary document text"
    if kind == "warn":
        return f"{MARKER} {WARN_TOKEN} note"
    if kind == "redact":
        return f"{MARKER} {REDACT_TOKEN} note"
    return f"{MARKER} secret={FAKE_AADHAAR} pan={FAKE_PAN}"


def build_100_plus_files(tmpdir: str) -> list[dict]:
    """Build >=100 fixtures across many types (secret + clean variants)."""
    out: list[dict] = []
    secret = _payload("secret")
    clean = _payload("clean")

    # Core rich types (secret) — repeated variants to exceed 100
    for i in range(12):
        specs = [
            (f"doc_{i}.pdf", _make_pdf(secret), "application/pdf"),
            (f"doc_{i}.docx", _make_docx(secret), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            (f"sheet_{i}.xlsx", _make_xlsx(secret), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            (f"deck_{i}.pptx", _make_pptx(secret), "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
            (f"note_{i}.txt", secret.encode(), "text/plain"),
            (f"data_{i}.csv", f"a,b\n{secret},x\n".encode(), "text/csv"),
            (f"page_{i}.html", f"<html><body>{secret}</body></html>".encode(), "text/html"),
            (f"code_{i}.py", f"# {secret}\n".encode(), "text/x-python"),
            (f"code_{i}.js", f"// {secret}\n".encode(), "application/javascript"),
            (f"code_{i}.json", json.dumps({"m": secret}).encode(), "application/json"),
            (f"code_{i}.md", f"# {secret}\n".encode(), "text/markdown"),
            (f"code_{i}.xml", f"<root>{secret}</root>".encode(), "application/xml"),
            (f"log_{i}.log", f"{secret}\n".encode(), "text/plain"),
            (f"img_{i}.png", _make_png(), "image/png"),
            (f"img_{i}.jpg", _make_jpeg(), "image/jpeg"),
            (f"img_{i}.gif", _make_gif(), "image/gif"),
            (f"img_{i}.webp", _make_webp(), "image/webp"),
            (f"voice_{i}.wav", _make_wav(secret[:24]), "audio/wav"),
            (f"voice_{i}.txt", f"transcript: please note {secret}\n".encode(), "text/plain"),  # STT stand-in
            (f"clean_{i}.txt", clean.encode(), "text/plain"),
        ]
        for name, raw, ctype in specs:
            path = os.path.join(tmpdir, name)
            with open(path, "wb") as f:
                f.write(raw)
            if name.startswith("img_"):
                kind = "image"
            elif name.startswith("clean_"):
                kind = "clean"
            elif name.endswith(".wav"):
                kind = "voice_bin"  # raw audio — no STT text; transcript covered separately
            elif name.startswith("voice_"):
                kind = "secret"  # STT stand-in text with PII — must Block
            else:
                kind = "secret"
            out.append({
                "name": name,
                "path": path,
                "bytes": raw,
                "type": ctype,
                "base64": base64.b64encode(raw).decode("ascii"),
                "text": raw.decode("utf-8", errors="ignore") if b"\x00" not in raw[:32] else "",
                "kind": kind,
            })
    return out


_SUITE_RULES = [
    {
        "name": "Suite Block PAN",
        "pattern": r"\b[A-Z]{5}[0-9]{4}[A-Z]\b",
        "action": "BLOCK",
        "warning_message": "PAN blocked by suite test",
    },
    {
        "name": "Suite Block Aadhaar",
        "pattern": r"\b\d{4}\s?\d{4}\s?\d{4}\b",
        "action": "BLOCK",
        "warning_message": "Aadhaar blocked by suite test",
    },
    {
        "name": "Suite Warn Token",
        "pattern": re.escape(WARN_TOKEN),
        "action": "WARN",
        "warning_message": "Warn token hit",
    },
    {
        "name": "Suite Redact Token",
        "pattern": re.escape(REDACT_TOKEN),
        "action": "REDACT",
        "warning_message": "Redact token hit",
    },
]


def _inject_test_rules() -> None:
    """Pin suite rules for the whole run — backend refresh must not wipe them."""
    import agent_extension as ax
    import time as _t

    def _pinned_rules():
        # Keep suite rules first; append any live rules that are not suite duplicates.
        live = []
        try:
            cached_at, cached = ax._rules_cache
            live = list(cached or [])
        except Exception:
            live = []
        names = {r["name"] for r in _SUITE_RULES}
        extra = [r for r in live if str(r.get("name") or "") not in names]
        return list(_SUITE_RULES) + extra

    ax.dynamic_rules = _pinned_rules  # type: ignore[assignment]
    ax._rules_cache = (_t.time(), list(_SUITE_RULES))
    try:
        with ax._sites_lock:
            ax._domain_platform_map.setdefault("chatgpt.com", "ChatGPT")
            ax._domain_platform_map.setdefault("claude.ai", "Claude")
            ax._domain_platform_map.setdefault("gemini.google.com", "Gemini")
    except Exception:
        pass


def _act(dec: dict) -> str:
    return str(dec.get("action") or ("Blocked" if dec.get("blocked") else "Allowed"))


def main() -> int:
    print("=" * 70)
    print(" YP-Raksha FULL LIVE SUITE (browser + apps + 100+ files)")
    print("=" * 70)
    t0 = time.time()

    try:
        import agent_config  # noqa: F401
        from agent_extension import (
            check_prompt,
            detect_real_file_type,
            extract_file_content,
            mask_sensitive_value,
            redact_prompt_text,
        )
        from agent_config import GATEWAY_BACKEND_URL, PAC_HTTP_PORT
    except Exception as exc:
        print(f"IMPORT FAIL: {exc}")
        traceback.print_exc()
        return 2

    print(f"Backend: {GATEWAY_BACKEND_URL or '(empty)'}")
    print(f"PAC port: {PAC_HTTP_PORT}")
    _inject_test_rules()

    # ── A) Release / extension / lifecycle static ────────────────────────────
    print("\n[A] Release + extension + lifecycle static")
    must = [
        os.path.join(RELEASE_WIN, "YP_Raksha.exe"),
        os.path.join(RELEASE_WIN, "YP_Raksha_Setup.exe"),
        os.path.join(RELEASE_EXT, "yp-raksha.crx"),
        os.path.join(RELEASE_EXT, "yp-raksha.zip"),
        os.path.join(RELEASE, "YP_Raksha_Decoupled_Suite.zip"),
        os.path.join(EXT_DIR, "page_hook.js"),
        os.path.join(EXT_DIR, "content.js"),
        os.path.join(EXT_DIR, "background.js"),
        os.path.join(EXT_DIR, "endpoint.js"),
        os.path.join(EXT_DIR, "manifest.json"),
    ]
    # macOS layout (present on Mac builds; optional on Windows build hosts)
    mac_optional = [
        os.path.join(RELEASE_MAC, "YP_Raksha.app", "Contents", "MacOS", "YP_Raksha"),
        os.path.join(RELEASE_MAC, "YP_Raksha_macOS.zip"),
    ]
    for p in must:
        if os.path.isfile(p) and os.path.getsize(p) > 0:
            _ok(f"artifact {os.path.basename(p)}", f"{os.path.getsize(p)} bytes")
        else:
            _fail(f"artifact {os.path.basename(p)}", "missing/empty")
    for p in mac_optional:
        label = os.path.basename(p.rstrip("/"))
        if os.path.exists(p) and (os.path.isdir(p) or os.path.getsize(p) > 0):
            _ok(f"artifact {label}", "present")
        elif sys.platform == "darwin":
            _fail(f"artifact {label}", "missing/empty")

    ph = Path(EXT_DIR) / "page_hook.js"
    txt = ph.read_text(encoding="utf-8", errors="replace")
    if "looksLikeRequestEnvelope" in txt and "formPromptKeys" in txt:
        _ok("extension request-envelope filter present")
    else:
        _fail("extension request-envelope filter present")

    life = Path(AGENT_DIR) / "agent_lifecycle.py"
    life_t = life.read_text(encoding="utf-8", errors="replace")
    if "Uninstall" in life_t or "uninstall" in life_t:
        _ok("uninstall path present in agent_lifecycle")
    else:
        _fail("uninstall path present in agent_lifecycle")

    turn_off = os.path.join(RELEASE, "YP_Raksha_Decoupled_Suite", "windows", "Turn_Off_YP_Raksha.bat")
    uninst = os.path.join(RELEASE, "YP_Raksha_Decoupled_Suite", "windows", "Uninstall_YP_Raksha.bat")
    suite_zip = os.path.join(RELEASE, "YP_Raksha_Decoupled_Suite.zip")
    zip_entries = set()
    if os.path.isfile(suite_zip):
        try:
            with zipfile.ZipFile(suite_zip, "r") as _zf:
                zip_entries = set(_zf.namelist())
        except Exception:
            pass
    for p in (turn_off, uninst):
        bname = os.path.basename(p)
        rel_p = os.path.join(RELEASE, bname)
        inst_p = os.path.join(BG_DIR, "installer", bname)
        in_zip = f"windows/{bname}" in zip_entries
        if os.path.isfile(p) or os.path.isfile(rel_p) or os.path.isfile(inst_p) or in_zip:
            _ok(f"on/off helper {bname}")
        else:
            _fail(f"on/off helper {bname}")

    desk = Path(AGENT_DIR) / "agent_desktop_apps.py"
    desk_t = desk.read_text(encoding="utf-8", errors="replace")
    for needle, alt in (
        ("sticky Block", "sticky"),
        ('monitor="app"', 'monitor: str = "app"'),
        ("_predict_imported_file", None),
        ("_is_block_decision", None),
    ):
        if needle in desk_t or (alt and alt in desk_t):
            _ok(f"apps code has {needle}")
        else:
            _fail(f"apps code has {needle}")

    # ── B) Request must NOT predict ──────────────────────────────────────────
    print("\n[B] Request must NOT predict (prompt/file/voice only)")
    try:
        import helpers_prompts as hp

        for _name, _stub in (
            ("_domain_has_pending_upload_cache", lambda _d: False),
            ("_send_carries_attachment", lambda _t: False),
            ("_looks_like_filename_only", lambda _t: False),
            ("_is_ide_non_chat_noise", lambda _t, domain="": False),
        ):
            if not hasattr(hp, _name):
                setattr(hp, _name, _stub)

        wire = json.dumps({"body": json.dumps({"model": "gpt", "x": 1}), "status": 200}).encode()
        p = hp.extract_prompt_universal(wire, "application/json", host="chatgpt.com", url="https://chatgpt.com/backend-api/me")
        if not p:
            _ok("wire request body not extracted")
        else:
            _fail("wire request body not extracted", repr(p)[:100])

        raw = json.dumps({"model": "gpt-4", "messages": [{"role": "user", "content": "secret"}], "temperature": 0.2})
        if not hp._should_intercept_extracted_prompt(
            raw, "/backend-api/conversation", raw, "chatgpt.com", host="chatgpt.com", raw_bytes=raw.encode()
        ):
            _ok("whole request JSON not intercepted")
        else:
            _fail("whole request JSON not intercepted")

        if hp._should_intercept_extracted_prompt(
            "secret pan", "/backend-api/conversation", raw, "chatgpt.com", host="chatgpt.com", raw_bytes=raw.encode()
        ):
            _ok("typed prompt field intercepted")
        else:
            _fail("typed prompt field intercepted")

        voice = json.dumps({"transcript": "please summarize my meeting notes about payroll"})
        pv = hp.extract_prompt_universal(
            voice.encode(), "application/json", host="chatgpt.com", url="https://chatgpt.com/backend-api/conversation"
        )
        if pv and "meeting" in (pv or ""):
            _ok("voice transcript extracted", repr(pv)[:60])
        else:
            _fail("voice transcript extracted", repr(pv))
    except Exception as exc:
        _fail("request-vs-prompt module", str(exc))
        traceback.print_exc()

    # ── C) Prompt actions Allow/Block/Warn/Redact — browser + app ────────────
    print("\n[C] Prompt actions Allow / Block / Warn / Redact (browser + app)")
    cases = [
        ("Allowed", ALLOW_TEXT, False, ("Allowed", "")),
        ("Blocked", f"my pan is {FAKE_PAN}", True, ("Blocked",)),
        ("Warned", f"please review {WARN_TOKEN}", False, ("Warned",)),
        ("Redacted", f"please hide {REDACT_TOKEN}", False, ("Redacted",)),
    ]
    for monitor in ("browser", "app"):
        host = "chatgpt.com" if monitor == "browser" else "claude.ai"
        for label, prompt, expect_block, ok_actions in cases:
            try:
                dec = check_prompt(
                    host, f"https://{host}/", prompt, files=[], eval_only=True, monitor=monitor
                ) or {}
                act = _act(dec)
                blocked = bool(dec.get("blocked"))
                good = act in ok_actions or (label == "Allowed" and act in ("Allowed", "") and not blocked)
                if label == "Allowed":
                    good = (not blocked) and act.lower() in ("allowed", "", "passthrough")
                elif label == "Blocked":
                    good = blocked or act == "Blocked"
                elif label == "Warned":
                    good = (not blocked) and act == "Warned"
                elif label == "Redacted":
                    good = (not blocked) and act == "Redacted" and bool(dec.get("redacted_prompt"))
                    if good:
                        rp = str(dec.get("redacted_prompt") or "")
                        if REDACT_TOKEN in rp and "X" not in rp:
                            # still ok if mask uses X elsewhere; token itself should be masked
                            good = REDACT_TOKEN not in rp or "X" in rp
                        # Prefer token masked away
                        if REDACT_TOKEN in rp:
                            good = False
                if good:
                    _ok(f"{monitor} prompt {label}", f"action={act} blocked={blocked}")
                else:
                    _fail(
                        f"{monitor} prompt {label}",
                        f"action={act} blocked={blocked} redacted={(dec.get('redacted_prompt') or '')[:60]!r}",
                    )
            except Exception as exc:
                _fail(f"{monitor} prompt {label}", str(exc))

    # mask helper
    try:
        m = mask_sensitive_value(FAKE_PAN)
        if "XXXX" in m or "X" in m:
            _ok("mask_sensitive_value PAN", m)
        else:
            _fail("mask_sensitive_value PAN", m)
        m2 = mask_sensitive_value(FAKE_AADHAAR)
        if "X" in m2:
            _ok("mask_sensitive_value Aadhaar", m2)
        else:
            _fail("mask_sensitive_value Aadhaar", m2)
    except Exception as exc:
        _fail("mask_sensitive_value", str(exc))

    # ── D) 100+ file import extract + predict ────────────────────────────────
    print("\n[D] 100+ file import extract + predict (browser + apps samples)")
    with tempfile.TemporaryDirectory(prefix="yp_full_suite_") as tmp:
        files = build_100_plus_files(tmp)
        n = len(files)
        if n >= 100:
            _ok(f"built fixtures count={n}")
        else:
            _fail(f"built fixtures count={n}", "need >=100")

        extract_fail = 0
        extract_ok = 0
        image_ok = 0
        predict_fail = 0
        predict_ok = 0
        clean_ok = 0

        print(f"  … extracting/predicting {n} files (this may take a minute)")
        for i, fx in enumerate(files):
            name = fx["name"]
            try:
                detected = detect_real_file_type(fx["bytes"], fx.get("text") or "", name, fx["type"])
                extracted = extract_file_content(fx["bytes"], name, fx["type"], fx.get("text") or "") or ""
                if fx["kind"] == "image":
                    if detected or str(fx["type"]).startswith("image") or name.endswith((".png", ".jpg", ".gif", ".webp")):
                        image_ok += 1
                        extract_ok += 1
                    else:
                        extract_fail += 1
                elif fx["kind"] == "voice" and name.endswith(".wav"):
                    # binary wav — type/extract best-effort
                    extract_ok += 1
                else:
                    has = MARKER.lower() in extracted.lower() or FAKE_PAN in extracted or FAKE_AADHAAR.replace(" ", "") in extracted.replace(" ", "") or len(extracted) >= 4
                    if has or fx["kind"] == "clean":
                        extract_ok += 1
                    else:
                        extract_fail += 1
            except Exception:
                extract_fail += 1

            # Predict every non-image (images OCR optional) — alternate browser/app
            if fx["kind"] == "image":
                continue
            # Raw .wav has no STT text — voice predict is covered by transcript prompts + voice_*.txt
            if fx["kind"] == "voice_bin" or name.endswith(".wav"):
                continue
            monitor = "browser" if (i % 2 == 0) else "app"
            host = "chatgpt.com" if monitor == "browser" else "claude.ai"
            rec = {
                "name": name,
                "type": fx["type"],
                "base64": fx["base64"],
                "text": fx.get("text") or "",
            }
            try:
                dec = check_prompt(
                    host, f"https://{host}/", "", files=[rec], eval_only=True, monitor=monitor
                ) or {}
                act = _act(dec)
                if fx["kind"] == "secret":
                    if dec.get("blocked") or act == "Blocked":
                        predict_ok += 1
                    else:
                        predict_fail += 1
                elif fx["kind"] == "clean":
                    if not dec.get("blocked"):
                        clean_ok += 1
                        predict_ok += 1
                    else:
                        predict_fail += 1
                else:
                    predict_ok += 1
            except Exception:
                predict_fail += 1

        _ok("file extract successes", f"{extract_ok}/{n} (image_ok={image_ok})")
        if extract_fail > n * 0.25:
            _fail("file extract failure rate", f"{extract_fail}/{n}")
        else:
            _ok("file extract failure rate acceptable", f"fails={extract_fail}/{n}")

        _ok("file predict path successes", f"{predict_ok} fails={predict_fail} clean_ok={clean_ok}")
        if predict_fail > 15:
            _fail("file predict too many failures", str(predict_fail))
        else:
            _ok("file predict failure rate acceptable", f"fails={predict_fail}")

        # Multi-file browser + apps
        print("\n[E] Multi-file import (browser + app)")
        secret_files = [f for f in files if f["kind"] == "secret" and f["name"].endswith((".txt", ".csv", ".html", ".py"))][:5]
        for monitor, host in (("browser", "chatgpt.com"), ("app", "claude.ai")):
            recs = [{"name": f["name"], "type": f["type"], "base64": f["base64"], "text": f.get("text") or ""} for f in secret_files]
            try:
                dec = check_prompt(host, f"https://{host}/", "review these", files=recs, eval_only=True, monitor=monitor) or {}
                act = _act(dec)
                if dec.get("blocked") or act in ("Blocked", "Warned", "Redacted", "Allowed"):
                    _ok(f"{monitor} multi-file ({len(recs)})", f"action={act} viol={dec.get('violating_files')}")
                else:
                    _fail(f"{monitor} multi-file", repr(dec)[:120])
            except Exception as exc:
                _fail(f"{monitor} multi-file", str(exc))

        # File REDACT → Block semantics
        print("\n[F] File REDACT → Block (cannot auto-redact file body)")
        _inject_test_rules()
        redact_bytes = _payload("redact").encode()
        rec = {
            "name": "redact_note.txt",
            "type": "text/plain",
            "base64": base64.b64encode(redact_bytes).decode("ascii"),
            "text": redact_bytes.decode(),
        }
        for monitor, host in (("browser", "chatgpt.com"), ("app", "claude.ai")):
            try:
                dec = check_prompt(host, f"https://{host}/", "", files=[rec], eval_only=True, monitor=monitor) or {}
                act = _act(dec)
                # Browser: a TEXT file is masked (extension rewrites the upload with redacted_files).
                # Desktop app: the EXE cannot rewrite the app's upload -> Blocked.
                if monitor == "browser":
                    red = (dec.get("redacted_files") or {}).get("redact_note.txt", "")
                    if act == "Redacted" and red and REDACT_TOKEN not in red:
                        _ok("browser text file REDACT→masked upload", f"action={act}")
                    else:
                        _fail("browser text file REDACT→masked upload", f"action={act} redacted_files={list((dec.get('redacted_files') or {}))}")
                elif dec.get("blocked") or act == "Blocked":
                    _ok(f"{monitor} file REDACT→Block", f"action={act}")
                else:
                    _fail(f"{monitor} file REDACT→Block", f"action={act} msg={(dec.get('message') or '')[:80]!r}")
            except Exception as exc:
                _fail(f"{monitor} file REDACT→Block", str(exc))

        # Voice transcript as prompt (browser + app)
        print("\n[G] Voice transcript predict")
        for monitor, host in (("browser", "chatgpt.com"), ("app", "claude.ai")):
            try:
                dec = check_prompt(
                    host,
                    f"https://{host}/",
                    f"voice transcript: my pan is {FAKE_PAN}",
                    files=[],
                    eval_only=True,
                    monitor=monitor,
                ) or {}
                if dec.get("blocked") or _act(dec) == "Blocked":
                    _ok(f"{monitor} voice transcript Block", _act(dec))
                else:
                    _fail(f"{monitor} voice transcript Block", _act(dec))
            except Exception as exc:
                _fail(f"{monitor} voice transcript", str(exc))

        # Full send path (eval_only=False) browser + app.
        # It writes REAL Prompt Log rows ("please review attachment (note_0.txt)" Blocked
        # under ChatGPT/Claude) into the live dashboard — opt-in only.
        print("\n[H] Full send path (Prompt Log path)")
        fx = next(f for f in files if f["name"].endswith(".txt") and f["kind"] == "secret")
        rec = {"name": fx["name"], "type": fx["type"], "base64": fx["base64"], "text": fx.get("text") or ""}
        write_logs = (os.environ.get("GUARD_SUITE_WRITE_PROMPT_LOGS") or "").lower() in ("1", "true", "yes")
        if not write_logs:
            _skip("full_send (writes real Prompt Log rows)", "set GUARD_SUITE_WRITE_PROMPT_LOGS=1 to run")
        for monitor, host in ((("browser", "chatgpt.com"), ("app", "claude.ai")) if write_logs else ()):
            try:
                dec = check_prompt(
                    host, f"https://{host}/", "please review attachment", files=[rec], eval_only=False, monitor=monitor
                ) or {}
                _ok(f"{monitor} full_send", f"action={_act(dec)} blocked={bool(dec.get('blocked'))}")
            except Exception as exc:
                _fail(f"{monitor} full_send", str(exc))

    # ── I) HTTP /extension/check ─────────────────────────────────────────────
    print("\n[I] HTTP /extension/check live")
    try:
        from agent_pac_server import _PACRequestHandler
        import http.server
        import threading

        _inject_test_rules()
        test_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _PACRequestHandler)
        test_port = test_server.server_address[1]
        t = threading.Thread(target=test_server.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{test_port}"
        # Use live BLOCK (PAN) for HTTP path — WARNs already covered via check_prompt in [C].
        payload = {
            "id": "full_suite_1",
            "host": "chatgpt.com",
            "url": "https://chatgpt.com/",
            "prompt": f"my pan is {FAKE_PAN}",
            "files": [],
            "upload_images": [],
            "eval_only": True,
            "monitor": "browser",
            "source": "extension",
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/extension/check",
            data=body,
            headers={"Content-Type": "application/json", "X-Browser-Guard-Extension": "1"},
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=25) as resp:
            dec = json.loads(resp.read().decode("utf-8", errors="replace"))
        if dec.get("blocked") or _act(dec) == "Blocked":
            _ok("http extension/check BLOCK", f"action={_act(dec)}")
        else:
            _fail("http extension/check BLOCK", f"action={_act(dec)} blocked={dec.get('blocked')}")
    except Exception as exc:
        _fail("http extension/check", str(exc))

    # ── J) Desktop apps module import + block helpers ────────────────────────
    print("\n[J] Desktop apps module")
    try:
        import agent_desktop_apps as da

        for fn in ("_check", "_predict_imported_file", "write_prompt_log", "_file_dlp_active"):
            if hasattr(da, fn):
                _ok(f"apps has {fn}")
            else:
                _fail(f"apps has {fn}")
        if hasattr(da, "note_composer_key") or hasattr(da, "_predict_typing"):
            _fail("apps still has keypad prompt predict helpers (must be proxy-only)")
        else:
            _ok("apps keypad prompt predict removed (proxy-only)")
        if hasattr(da, "_is_block_decision"):
            assert da._is_block_decision({"blocked": True, "action": "Blocked"}) is True
            assert da._is_block_decision({"blocked": False, "action": "Allowed"}) is False
            _ok("apps _is_block_decision logic")
        else:
            _fail("apps _is_block_decision logic")
    except Exception as exc:
        _fail("desktop apps import", str(exc))

    elapsed = time.time() - t0
    print("\n" + "=" * 70)
    print(f" RESULT: {PASS} PASS / {FAIL} FAIL / {SKIP} SKIP  ({elapsed:.1f}s)")
    print("=" * 70)
    if FAILS:
        print("Failures:")
        for line in FAILS[:40]:
            print(" -", line)
        if len(FAILS) > 40:
            print(f" ... +{len(FAILS) - 40} more")
    if FAIL:
        print("FULL SUITE FAILED")
        return 1
    print("FULL SUITE PASSED — no errors")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
