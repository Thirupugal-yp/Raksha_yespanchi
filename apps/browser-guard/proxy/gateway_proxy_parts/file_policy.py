from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import struct
import sys
import threading
import time
import urllib
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET

# Coding-agent API hosts formerly listed Cursor / Antigravity here; those Target Apps
# were removed. Keep empty so attachment policy does not special-case retired IDEs.
_CODING_AGENT_API_HOSTS = ()


_FILES_HEADING_RE = re.compile(r"^\s*#{1,6}\s*files?\s+(?:mentioned|attached|referenced)\b", re.I | re.M)

_FILE_CHECK_FOOTER = (
    "Nothing was sent. Remove Blocked/Redacted/unchecked files, then send again."
)


def _file_check_section(label: str, names: list[str]) -> str:
    """One spaced section for the Guard File-check toast (title stays separate)."""
    lines = [f"{label}:"]
    for n in names:
        name = (n or "").strip()
        if name:
            lines.append(f"  • {name}")
    return "\n".join(lines) if len(lines) > 1 else ""


def format_file_send_full_stop_message(
    *,
    blocked: list[str] | None = None,
    redacted: list[str] | None = None,
    verification_failed: list[str] | None = None,
    held: list[str] | None = None,
    fallback_names: list[str] | None = None,
) -> str:
    """Neat multi-line FULL STOP body for Guard HUD (blank line between sections)."""
    sections: list[str] = []
    for label, names in (
        ("Blocked", blocked or []),
        ("Redacted", redacted or []),
        ("Verification Failed", verification_failed or []),
        ("Allowed (held)", held or []),
    ):
        clean = [str(n).strip() for n in names if str(n or "").strip()]
        if clean:
            sec = _file_check_section(label, clean)
            if sec:
                sections.append(sec)
    if not sections:
        fb = [str(n).strip() for n in (fallback_names or []) if str(n or "").strip()]
        if fb:
            sections.append(_file_check_section("Blocked", fb))
    if sections:
        return "\n\n".join(sections) + "\n\n" + _FILE_CHECK_FOOTER
    return _FILE_CHECK_FOOTER


def _responses_user_message_has_file(raw_text: str):
    """None = not a Responses-API user Send; True/False = does THIS message carry a file."""
    s = (raw_text or "").lstrip()
    if not s.startswith("{") or '"input"' not in s[:200000]:
        return None
    try:
        data = json.loads(s)
    except Exception:
        return None
    items = data.get("input") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
        return None
    from helpers_prompts import responses_turn_tail

    last = responses_turn_tail(items)
    if str(last.get("role") or "").lower() != "user":
        return False  # agent continuation — never a new attachment
    content = last.get("content")
    if isinstance(content, str):
        return bool(_FILES_HEADING_RE.search(content))
    if not isinstance(content, list):
        return False
    for c in content:
        if not isinstance(c, dict):
            continue
        t = str(c.get("type") or "").lower()
        if t in ("input_file", "input_image", "input_audio", "file", "image"):
            return True
        if t in ("input_text", "text") and _FILES_HEADING_RE.search(str(c.get("text") or "")):
            return True
    return False


FILE_NOT_READ_MESSAGE = (
    "Guard could not read the attached file, so nothing was sent. "
    "Remove the file, attach it again, wait for the upload to finish, then send."
)
# Admin-side detail for the Prompt Log row.
FILE_NOT_READ_REASON = (
    "File Verification Failed - Guard received no file bytes "
    "(attached before Guard started, upload still running, or uploaded another way)"
)


def _send_shape_sketch(raw_text: str) -> str:
    """Diagnostics only: the active message's part types/keys — never any content."""
    try:
        act = json.loads(_isolate_active_send_message(raw_text) or "{}")
        c = act.get("content") if isinstance(act, dict) else None
        if isinstance(c, list):
            bits = []
            for p in c[:12]:
                if isinstance(p, dict):
                    bits.append(str(p.get("type") or "?") + "[" + ",".join(sorted(k for k in p if k != "type"))[:60] + "]")
            return f"role={act.get('role')} parts=" + " ".join(bits)
        return "keys=" + ",".join(sorted(act.keys()))[:120] if isinstance(act, dict) else "non-dict"
    except Exception:
        return "unparsed"


def _is_coding_agent_api_host(host: str) -> bool:
    h = (host or "").lower().strip(".").split(":", 1)[0]
    return bool(h) and any(h == d or h.endswith("." + d) or h.endswith("-" + d) for d in _CODING_AGENT_API_HOSTS)


_STRONG_ATTACH_MARKERS = (
    "file-service://", "attachment://", "asset_pointer", "input_file", "input_image",
    '"attachmentids"', '"referencedattachments"', '"parttype":"file"', '"contentorigin":"upload"',
    "extracted_content", '"inline_data"', '"inlinedata"', '"filedata"', '"file_data"',
    '"messagetype":"image"', "converted_file",
)

# Matched against space-stripped lowercase Send text.
_STRONG_ATTACH_OBJ_FIELD = (
    r"(?:file_name|filename|file_id|fileid|file_uuid|fileuuid|file_type|filetype|"
    r"media_type|mime_type|extracted_content|extractedcontent|content_type|contenttype|"
    r"file_size|filesize|file_uri|fileuri|asset_pointer|base64|inline_data|inlinedata)"
)


def _strong_attachment_evidence(raw_text: str) -> bool:
    """A real file part / pointer in THIS Send (not just a generic array or URL key)."""
    try:
        low = (_isolate_active_send_message(raw_text) or "").lower().replace(" ", "")
    except Exception:
        low = (raw_text or "").lower().replace(" ", "")
    if not low:
        return False
    if any(m in low for m in _STRONG_ATTACH_MARKERS):
        return True
    if re.search(
        r'"(?:attachments|files|file_ids|file_uuids|attachment_ids|uploaded_files|uploadedfiles|'
        r'fileattachments|imageattachments|ref_file_ids)":\["\'][a-z0-9_\-\.]{4,}',
        low,
    ):
        return True
    return bool(re.search(
        r'"(?:attachments|files|file_ids|file_uuids|attachment_ids|uploaded_files|uploadedfiles|'
        r'fileattachments|imageattachments|ref_file_ids)":\[[^\]]{0,12000}?"'
        + _STRONG_ATTACH_OBJ_FIELD
        + r'"\s*:',
        low,
    ))


_FILE_LOG_COALESCE: dict = {}
_FILE_LOG_COALESCE_LOCK = threading.Lock()
_FILE_LOG_COALESCE_SEC = 0.25


_RECENT_FILE_LOGS: dict[str, float] = {}
_RECENT_FILE_LOGS_LOCK = threading.Lock()
_POSTED_FILE_LOGS: dict[str, float] = {}
_POSTED_FILE_LOGS_LOCK = threading.Lock()


def _file_logged_recently(name: str, ttl: float = 1.5) -> bool:
    key = (name or "").strip().lower()
    if not key:
        return False
    now = time.time()
    with _RECENT_FILE_LOGS_LOCK:
        ts = _RECENT_FILE_LOGS.get(key)
        if ts and (now - ts) < ttl:
            return True
    return False


_FILE_POST_POOL = None
_FILE_POST_POOL_LOCK = threading.Lock()


def _run_file_post(post, label: str = "") -> None:
    """Send one log row + View copy without holding the user's Send.

    The verdict is already decided. Posting inline made the chat request wait for every copy
    to reach the server, so many or large files ended in a browser timeout.
    """
    global _FILE_POST_POOL
    job = (globals().get("wrap_client_ctx") or (lambda fn: fn))(post)

    def _safe() -> None:
        try:
            job()
        except Exception as e:
            print(f"[Gateway Proxy WARNING] File log failed | {label}: {e}")

    with _FILE_POST_POOL_LOCK:
        if _FILE_POST_POOL is None:
            from concurrent.futures import ThreadPoolExecutor

            _FILE_POST_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="gateway-file-log")
        _FILE_POST_POOL.submit(_safe)


_FAILED_FILE_POSTS: list = []  # (post, label, first failure): rows the server has not accepted yet
_FAILED_FILE_POSTS_LOCK = threading.Lock()
_FAILED_FILE_POSTS_RUNNING = False
_FAILED_FILE_POST_DELAY = 30.0
_FAILED_FILE_POST_MAX_AGE = 24 * 3600.0  # = fileRowRepostWindow on the server


def _retry_file_post_later(post, label: str) -> None:
    """Keep a file row until the server takes it (the row ID stops duplicates)."""
    global _FAILED_FILE_POSTS_RUNNING
    print(f"[Gateway Proxy WARNING] File log not accepted yet, will retry | {label}", flush=True)
    job = (globals().get("wrap_client_ctx") or (lambda fn: fn))(post)
    with _FAILED_FILE_POSTS_LOCK:
        _FAILED_FILE_POSTS.append((job, label, time.time()))
        if _FAILED_FILE_POSTS_RUNNING:
            return
        _FAILED_FILE_POSTS_RUNNING = True

    def _loop() -> None:
        global _FAILED_FILE_POSTS_RUNNING
        while True:
            time.sleep(_FAILED_FILE_POST_DELAY)
            with _FAILED_FILE_POSTS_LOCK:
                if not _FAILED_FILE_POSTS:
                    _FAILED_FILE_POSTS_RUNNING = False
                    return
                waiting = list(_FAILED_FILE_POSTS)
            for item in waiting:  # one refused row must not hold back the others
                job, label, since = item
                try:
                    ok = job()
                except Exception as e:
                    print(f"[Gateway Proxy WARNING] File log retry failed | {label}: {e}", flush=True)
                    ok = False
                expired = time.time() - since > _FAILED_FILE_POST_MAX_AGE
                if ok or expired:
                    with _FAILED_FILE_POSTS_LOCK:
                        _FAILED_FILE_POSTS.remove(item)
                        left = len(_FAILED_FILE_POSTS)
                    state = "accepted on retry" if ok else "given up after 24h"
                    print(f"[Gateway Proxy] File log {state} | {label} | left={left}", flush=True)

    threading.Thread(target=_loop, daemon=True, name="file-log-retry").start()


def _remember_log_id(resp, reply: dict | None) -> None:
    """Keep the id of the log row the server wrote, so its text can be completed later."""
    if reply is None:
        return
    try:
        reply["log_id"] = str((json.loads(resp.read() or b"{}").get("log") or {}).get("id") or "")
    except Exception:
        reply["log_id"] = ""


def _post_rest_of_file_text(cached: dict, log_id: str, label: str) -> None:
    """Wait for the whole file to be read, then replace the partial text of its log row."""
    evt = cached.get("_extract_evt")
    if evt is not None:
        evt.wait()
    text = str(cached.get("extracted_text") or "").strip()
    if not text or not log_id or not GATEWAY_BACKEND_URL:
        return
    body = json.dumps({
        "log_id": log_id, "agent_id": GATEWAY_AGENT_ID or "", "extracted_text": text,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/intercept-file-text",
        data=body, headers=_backend_headers({"Content-Type": "application/json"}), method="POST",
    )
    ok = _post_file_copy(req, len(body))
    print(f"[Gateway Proxy{'' if ok else ' WARNING'}] FILE text {'completed' if ok else 'stays partial'} in log | {label} | {len(text)} chars")


def _post_file_copy(request, size: int, opener=None, reply: dict | None = None) -> bool:
    """POST one file row. The wait grows with the file; a busy server is retried, not skipped."""
    timeout = 180 + size / (128 * 1024)  # still completes on a 1 Mbit/s uplink
    for attempt in range(8):
        try:
            with (opener or urllib.request.urlopen)(request, timeout=timeout) as resp:
                _remember_log_id(resp, reply)
                return 200 <= getattr(resp, "status", 200) < 300
        except urllib.error.HTTPError as e:
            if e.code not in (429, 502, 503, 504):
                print(f"[Gateway Proxy WARNING] file copy rejected by server: HTTP {e.code}")
                return False
            reason = f"HTTP {e.code}"
        except TimeoutError as e:
            # The server may have stored it already; sending again would duplicate the row.
            print(f"[Gateway Proxy WARNING] file copy timed out: {e}")
            return False
        except OSError as e:
            reason = str(e)
        print(f"[Gateway Proxy] file copy retry {attempt + 1}/8 in {min(30, 2 ** attempt)}s | {reason}")
        time.sleep(min(30, 2 ** attempt))
    return False


def _claim_file_row_post(name: str, has_caption: bool, ttl: float = 1.5) -> bool:
    """One Prompt Log row per filename burst. Real captions replace caption-less claims."""
    key = (name or "").strip().lower()
    if not key:
        return True
    now = time.time()
    with _POSTED_FILE_LOGS_LOCK:
        prev = _POSTED_FILE_LOGS.get(key)
        if isinstance(prev, tuple) and (now - float(prev[0])) < ttl:
            if prev[1] or not has_caption:
                return False
        _POSTED_FILE_LOGS[key] = (now, bool(has_caption))
        return True


def _mark_file_logged(name: str) -> None:
    key = (name or "").strip().lower()
    if not key:
        return
    now = time.time()
    with _RECENT_FILE_LOGS_LOCK:
        _RECENT_FILE_LOGS[key] = now
        if len(_RECENT_FILE_LOGS) > 400:
            cutoff = now - 60.0
            for k, ts in list(_RECENT_FILE_LOGS.items()):
                if ts < cutoff:
                    _RECENT_FILE_LOGS.pop(k, None)


def _looks_like_file_syntax(text: str) -> bool:
    """Spreadsheet XML, CSV rows, MIME headers, and build-file lines are file body, not a typed note."""
    t = (text or "").strip()
    if not t:
        return False
    low = t.lower()
    if low.startswith(("content-type:", "content-disposition:", "content-transfer-encoding:", "mime-version:")):
        return True
    if "application/vnd." in low or "application/octet-stream" in low or "multipart/" in low:
        return True
    if re.match(r"^(?:application|image|audio|video|text)/[a-z0-9.+-]+$", low):
        return True
    if "xmlns" in low or "</" in t or (t.startswith("<") and (">" in t or ":" in t[:48])):
        return True
    if "$(" in t:
        return True
    if t.count(",") >= 3 and "\n" not in t:
        return True
    if "\\b" in t:
        return True
    return False


def _usable_file_caption(text: str) -> str:
    """Typed note beside a file. Filenames and file-body dumps are not captions."""
    t = (text or "").strip()
    if not t or len(t) > 2000:
        return ""
    low = t.lower()
    if (
        low.startswith((
            "content-type:", "content-disposition:", "content-length:",
            "content-transfer-encoding:", "boundary=", "host:", "accept:",
            "user-agent:", "authorization:", "cookie:", "x-",
        ))
        or "application/vnd." in low
        or "application/octet-stream" in low
        or "spreadsheetml" in low
        or "wordprocessingml" in low
        or "presentationml" in low
        or "multipart/form-data" in low
        or ("text/plain" in low and ("charset=" in low or "boundary=" in low))
    ):
        return ""
    if _looks_like_file_syntax(t):
        return ""
    if not looks_like_user_prompt(t):
        return ""
    if _looks_like_filename_only(t) or _looks_like_document_body_dump(t):
        return ""
    if _is_chat_metadata_token(t) or _is_opaque_wire_blob(t) or _is_claude_wire_noise(t):
        return ""
    return t


def _caption_echoes_uploaded_file(caption: str, file_rows: list) -> bool:
    """True when the supposed caption is a slice of an uploaded file."""
    cap = " ".join((caption or "").split())
    if len(cap) < 12:
        return False
    needle = cap[:120].lower()
    for row in file_rows or []:
        for blob in _file_body_blobs(row):
            if needle in " ".join(blob.split()).lower():
                return True
    return False


def _file_body_blobs(row: dict) -> list[str]:
    blobs: list[str] = []
    scanned = (row.get("scanned") or "")
    if scanned:
        blobs.append(scanned)
    raw = row.get("cached_bytes") or b""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        return blobs
    if raw[:2] == b"PK":
        try:
            import io
            import zipfile
            with zipfile.ZipFile(io.BytesIO(bytes(raw))) as zf:
                for info in zf.infolist():
                    if info.file_size <= 0:
                        continue
                    blobs.append(zf.read(info).decode("utf-8", errors="ignore"))
        except Exception:
            pass
    else:
        blobs.append(bytes(raw).decode("utf-8", errors="ignore"))
    return blobs


def _caption_strings_from_body(raw_text: str, raw_bytes: bytes = b"") -> list[str]:
    """Short user lines from a chat Send, any wire shape. Explicit prompt fields first."""
    found: list[str] = []

    def add(val: str) -> None:
        t = _usable_file_caption(val)
        if t and t not in found:
            found.append(t)

    body = raw_text or ""
    for m in re.finditer(
        r'"(?:prompt|user_message|userMessage|message|query|input_text|rawUserQuery)"\s*:\s*"((?:[^"\\]|\\.){1,2000})"',
        body,
        re.I,
    ):
        try:
            add(json.loads(f'"{m.group(1)}"'))
        except Exception:
            add(m.group(1))
    blobs = []
    if raw_bytes:
        blobs.append(raw_bytes)
        data = raw_bytes
        idx = 0
        while idx + 5 <= len(data):
            flag = data[idx]
            if flag not in (0, 1, 2):
                break
            frame_len = int.from_bytes(data[idx + 1:idx + 5], "big")
            if frame_len <= 0 or idx + 5 + frame_len > len(data):
                break
            frame = data[idx + 5:idx + 5 + frame_len]
            idx += 5 + frame_len
            if flag == 1:
                try:
                    import gzip
                    frame = gzip.decompress(frame)
                except Exception:
                    pass
            blobs.append(frame)
    if body:
        blobs.append(body.encode("utf-8", errors="ignore"))
    for blob in blobs:
        try:
            strings = extract_protobuf_strings(blob)
        except Exception:
            strings = []
        for s in strings:
            if " " in (s or "") and len(s.strip()) <= 240:
                add(s)
    return found


def _pick_file_caption(*sources: str, extra: list[str] | None = None) -> str:
    """Prefer an explicit prompt field. Scraped file-body lines are only a fallback."""
    for src in sources:
        t = _usable_file_caption(src)
        if t:
            return t
    pool: list[str] = []
    for src in extra or []:
        t = _usable_file_caption(src)
        if t and t not in pool:
            pool.append(t)
    if not pool:
        return ""
    short = [c for c in pool if len(c) <= 240]
    return (short or pool)[-1]


def _coalesce_file_log(domain: str, file_label: str, *, has_caption: bool, is_blocked: bool = False, post) -> None:
    """One Prompt Log row per file. A later Send within a few seconds can add the caption."""
    key = f"{(domain or '').strip().lower()}|{(file_label or '').strip().lower()}"
    _mark_file_logged(file_label)

    # Immediately fire for blocked files or files that already have caption attached
    if is_blocked or has_caption:
        _run_file_post(post, key)
        return

    def _fire(k=key) -> None:
        time.sleep(_FILE_LOG_COALESCE_SEC)
        with _FILE_LOG_COALESCE_LOCK:
            item = _FILE_LOG_COALESCE.pop(k, None)
        if not item:
            return
        try:
            item["post"]()
        except Exception as e:
            print(f"[Gateway Proxy WARNING] File log async failed | {k}: {e}")

    with _FILE_LOG_COALESCE_LOCK:
        prev = _FILE_LOG_COALESCE.get(key)
        now = time.time()
        if prev is not None and (now - float(prev.get("ts") or 0)) < _FILE_LOG_COALESCE_SEC:
            if has_caption and not prev.get("has_caption"):
                prev["post"] = post
                prev["has_caption"] = True
            return
        _FILE_LOG_COALESCE[key] = {"post": post, "has_caption": has_caption, "ts": now}
        threading.Thread(target=(globals().get("wrap_client_ctx") or (lambda f: f))(_fire), daemon=True, name="gateway-file-log").start()


def _send_excluded_names(domain: str, ttl: float = 180.0, hashes_out: dict | None = None) -> dict:
    """Files the extension / desktop agent dropped on Send ({lower name: verdict}).

    Written by the Guard EXE to excluded_send_files.json (see record_excluded_send_files).
    hashes_out (optional) is filled with {sha256: verdict} for entries that carry a
    content fingerprint, and {"name:<lower name>": sha256} so a same-name file with
    different bytes is not mistaken for the dropped one.
    """
    out: dict = {}
    try:
        if sys.platform == "win32":
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        elif sys.platform == "darwin":
            base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
        else:
            base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        dom = (domain or "").lower().strip(".")
        if dom.startswith("www."):
            dom = dom[4:]
        now = time.time()
        for cp in (
            os.path.join(base, "Gateway", "Guard", "excluded_send_files.json"),
            os.path.join(base, "YP", "Raksha", "excluded_send_files.json"),
        ):
            if not os.path.isfile(cp):
                continue
            try:
                with open(cp, "r", encoding="utf-8") as fh:
                    items = json.load(fh)
            except Exception:
                continue
            for it in items if isinstance(items, list) else []:
                if not isinstance(it, dict) or now - float(it.get("time") or 0) > ttl:
                    continue
                h = str(it.get("host") or "").lower().strip(".")
                if h.startswith("www."):
                    h = h[4:]
                if dom and h and not (h == dom or h.endswith("." + dom) or dom.endswith("." + h)):
                    continue
                n = str(it.get("name") or "").strip().lower()
                if n:
                    out[n] = str(it.get("verdict") or "Blocked")
                sha = str(it.get("sha256") or "").strip().lower()
                if hashes_out is not None and sha:
                    hashes_out[sha] = str(it.get("verdict") or "Blocked")
                    if n:
                        hashes_out["name:" + n] = sha
    except Exception as e:
        print(f"[Gateway Proxy] excluded_send_files read failed: {e}")
    return out


# 'md (redacted).docx', 'md _redacted_.docx', and site renames 'md (redacted)(9).docx' / 'md _redacted_9_.docx'
_MASKED_COPY_RE = re.compile(
    r"^(.*?)[\s_]*[\(_]redacted[\)_]?(?:\s*\(\d[\d-]*\)|_?\d[\d-]*_)?(\.[a-z0-9]{1,8})$", re.I
)


def _masked_copy_original(name: str, excluded_names: dict) -> str:
    """Original name when `name` is the extension's masked copy of a Redact file.

    The extension swaps 'md.docx' for 'md (redacted).docx' (ChatGPT shows it as
    'md _redacted_.docx') and records 'md.docx' as excluded/Redacted. Only trust
    the masked name when that original was really recorded, so renaming a file
    to '* (redacted).*' cannot bypass the Redact strip.
    """
    m = _MASKED_COPY_RE.match((name or "").strip())
    if not m:
        return ""
    orig = (m.group(1).strip() + m.group(2)).lower()
    for cand in (orig, _file_alias_key(orig)):
        v = excluded_names.get(cand)
        if v is None:
            for k, kv in excluded_names.items():
                if _file_alias_key(k) == cand:
                    v = kv
                    break
        if v is not None and str(v).lower().startswith("redact"):
            return orig
    return ""


def _file_alias_key(name: str) -> str:
    """'md(5).docx' / 'md (5).docx' / 'md_5_.docx' / 'md(20261111-031546).docx' /
    'md_20261111-031546_.docx' -> 'md.docx' (same file renamed by the site)."""
    return re.sub(r"(?:\s*\(\d[\d-]*\)|_\d[\d-]*_)(?=\.[a-z0-9]{1,8}$)", "", (name or "").strip().lower())


def _strip_dropped_files_from_send(raw_text: str, rows: list) -> tuple[bool, str, bool]:
    """Remove not-sent files from a chat Send body.

    Returns (ok, new_text, still_referenced). new_text is "" when nothing changed.
    JSON bodies are edited structurally (attachment objects / file ids removed);
    other wire formats can only be checked, not edited.
    """
    names: set = set()
    ids: set = set()
    for r in rows or []:
        for n in (r.get("store_name"), r.get("file_label")):
            n = (n or "").strip()
            if n and _is_real_user_upload_name(n):
                names.add(n.lower())
        fid = str(r.get("file_id") or "").strip()
        if fid:
            ids.add(fid.lower())
    try:
        for fid in _extract_file_ids_from_chat(raw_text or ""):
            nm = (lookup_upload_filename(fid) or "").strip().lower()
            if nm and nm in names:
                ids.add(str(fid).lower())
    except Exception:
        pass
    ids = {i for i in ids if len(i) >= 6}
    if not names and not ids:
        return True, "", False
    txt = raw_text or ""

    def id_hit(v: str) -> bool:
        lv = v.strip().lower()
        return any(lv == i or (len(i) >= 8 and i in lv) for i in ids)

    def name_hit(v: str) -> bool:
        return v.strip().lower() in names

    if txt.lstrip()[:1] in ("{", "["):
        try:
            obj = json.loads(txt)
        except Exception:
            obj = None
        if obj is not None:
            changed = [False]

            def dict_hit(d: dict) -> bool:
                return any(isinstance(v, str) and (id_hit(v) or name_hit(v)) for v in d.values())

            def walk(node, depth: int = 0) -> None:
                if depth > 14:
                    return
                if isinstance(node, list):
                    for i in range(len(node) - 1, -1, -1):
                        el = node[i]
                        if isinstance(el, str) and id_hit(el):
                            del node[i]
                            changed[0] = True
                        elif isinstance(el, dict) and dict_hit(el):
                            del node[i]
                            changed[0] = True
                        else:
                            walk(el, depth + 1)
                elif isinstance(node, dict):
                    for v in node.values():
                        if isinstance(v, (dict, list)):
                            walk(v, depth + 1)

            def refs(node, depth: int = 0) -> bool:
                if depth > 14:
                    return False
                if isinstance(node, str):
                    return id_hit(node) or name_hit(node)
                if isinstance(node, list):
                    return any(refs(x, depth + 1) for x in node)
                if isinstance(node, dict):
                    return any(refs(v, depth + 1) for v in node.values())
                return False

            walk(obj)
            still = refs(obj)
            new_text = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) if changed[0] else ""
            return (not still), new_text, still
    low = txt.lower()
    still = any(n in low for n in names) or any(i in low for i in ids)
    return (not still), "", still


def enforce_file_send_policy(
    *,
    platform: str,
    domain: str,
    host: str,
    client_ip: str,
    url: str,
    method: str,
    raw_text: str,
    content_type: str = "",
    file_name_hint: str = "",
    path: str = "",
    raw_bytes: bytes = b"",
    user_prompt_hint: str = "",
    rewrite_out: dict | None = None,
) -> tuple[bool, str, str, int, bool]:
    """
    On chat Send with a real attached file (any monitored AI domain):
      - Block Upload ON  → block on Send only (file may attach in UI first)
      - Block Upload OFF → extract PDF/image/Office/voice text → Guard Rules
          BLOCK        → block Send
          REDACT       → log Redacted, allow Send (+ chat notice when possible)
          no match     → Allowed

    Multi-file + caption: EACH file is extracted + rule-checked separately; typed
    chat text is rule-checked separately. Any file BLOCK or caption BLOCK → block the
    whole Send on the site (ChatGPT/Gemini/…). Prompt Logs still show the truth per
    file: matching file = Blocked, non-matching = Allowed. Caption attached when present.

    Returns (should_block, block_message, redact_notice, files_processed, caption_consumed).
    """
    # Browser rule (all Target Websites): a file is predicted + logged only when the user
    # presses Send. Upload / import requests (file still attaching) are never a Send —
    # e.g. Gemini's push.clients6 /upload/ logged "File name: X" before Send was pressed.
    try:
        _p_low = (path or url or "").lower().split("?", 1)[0]
        if not _p_low.startswith("/") and "://" in _p_low:
            _p_low = "/" + _p_low.split("://", 1)[1].split("/", 1)[-1]
        if _path_looks_like_upload(_p_low):
            return False, "", "", 0, False
        # Post-upload file processing (import step, not a Send): Gemini
        # BardFrontendService/ProcessFile, ChatGPT files/process_upload_stream, and the
        # same naming on other sites. Blocking it hung the upload spinner forever.
        _p_flat = _p_low.replace("_", "").replace("-", "")
        if any(m in _p_flat for m in ("processfile", "processupload", "fileprocess", "uploadprocess", "/preprocess")):
            return False, "", "", 0, False
        # Anti-bot / proof-of-work / captcha handshakes are never a Send. DeepSeek
        # pre-fetches create_pow_challenge {"target_path":"/api/v0/file/upload_file"}
        # on page open — "upload_file" in that body logged a fake attachment row.
        if any(m in _p_flat for m in ("powchallenge", "/challenge", "captcha", "turnstile", "checkdevice", "authtoken")):
            return False, "", "", 0, False
        try:
            if is_control_handshake_request(_p_low, raw_text or ""):
                return False, "", "", 0, False
        except Exception:
            pass
        _rt = (raw_text or "").strip()
        if _rt.startswith("{") and len(_rt) < 600:
            try:
                _obj = json.loads(_rt)
            except Exception:
                _obj = None
            _ctrl_keys = {"target_path", "targetpath", "target", "path", "url", "device_id", "device_model"}
            if isinstance(_obj, dict) and _obj and {str(k).lower() for k in _obj} <= _ctrl_keys:
                return False, "", "", 0, False
    except Exception:
        pass
    repeat_msg = file_send_block_matches(domain, raw_text or "")
    if repeat_msg:
        print(f"[Gateway Proxy] FILE SEND BLOCKED (repeat after rule hit) | {host}")
        return True, repeat_msg, "", 0, False

    # Files written inside the Send are complete as they are; only uploads need cache matching.
    if send_files_logged_at_upload(domain, raw_text):
        return False, "", "", 0, False
    inline_rows, upload_text = split_inline_send_files(raw_text or "")
    if inline_rows or send_file_items(raw_text or ""):
        refused = refuse_send_of_personal_account(domain, raw_text or "")
        if refused:
            return True, refused, "", 0, False
    if inline_rows and not send_file_items(upload_text):
        cached_list = []
        caption = _file_send_caption(domain, host, url, path, upload_text, raw_bytes, content_type, user_prompt_hint)
    else:
        early, cached_list, caption = _collect_send_uploads(
            platform=platform, domain=domain, host=host, client_ip=client_ip, url=url, method=method,
            raw_text=upload_text, content_type=content_type, file_name_hint=file_name_hint, path=path,
            raw_bytes=raw_bytes, user_prompt_hint=user_prompt_hint, quiet_miss=bool(inline_rows),
        )
        if early is not None and not inline_rows:
            return early
        waiting = drop_files_logged_at_upload(domain, cached_list)
        if cached_list and not waiting and not inline_rows:
            send_files_logged_at_upload(domain, raw_text, mark=True)
            return False, "", "", 0, False  # every file has its row; the typed message gets its own
        cached_list = waiting
    return _judge_send_files(
        platform=platform, domain=domain, host=host, client_ip=client_ip, url=url, method=method,
        raw_text=raw_text, content_type=content_type, file_name_hint=file_name_hint, path=path,
        raw_bytes=raw_bytes, rewrite_out=rewrite_out, cached_list=cached_list + inline_rows, caption=caption,
    )


def _file_send_caption(
    domain: str, host: str, url: str, path: str, raw_text: str, raw_bytes: bytes, content_type: str,
    user_prompt_hint: str,
) -> str:
    """The note typed beside the files of this Send ("" when there is none)."""
    caption = ""
    try:
        caption = _extract_file_send_user_caption(
            raw_text or "",
            content_type or "",
            host,
            url,
        )
    except Exception:
        caption = ""
    composer_caption = ""
    try:
        composer_caption = peek_recent_composer_caption(domain, max_age=120.0) or ""
    except Exception:
        composer_caption = ""
    from_body = ""
    try:
        from_body = extract_prompt_universal(
            raw_bytes or (raw_text or "").encode("utf-8", errors="ignore"),
            content_type or "",
            host,
            url,
        ) or ""
    except Exception:
        from_body = ""
    parts_caption = ""
    form_caption = ""
    try:
        fields = multipart_text_fields(raw_bytes or b"", content_type or "")
        if fields:
            form_caption = (
                fields.get("prompt")
                or fields.get("message")
                or fields.get("text")
                or fields.get("query")
                or fields.get("q")
                or ""
            )
    except Exception:
        form_caption = ""
    if raw_text:
        for m in re.finditer(
            r'"parts"\s*:\s*\[[^\]]{0,80000}?"((?:[^"\\]|\\.){1,400})"',
            raw_text or "",
            re.I,
        ):
            try:
                t = json.loads(f'"{m.group(1)}"')
            except Exception:
                t = (m.group(1) or "").replace("\\n", "\n").replace('\\"', '"')
            t = (t or "").strip()
            if not t or len(t) > 500:
                continue
            if t.startswith(("file-", "sediment://", "file-service://", "http")):
                continue
            if "." in t and len(t) < 180 and re.search(r"\.[A-Za-z0-9]{2,5}$", t):
                continue
            if looks_like_user_prompt(t) and not _looks_like_filename_only(t):
                parts_caption = t
                break
    try:
        extra_caps = _caption_strings_from_body(raw_text or "", raw_bytes or b"")
    except Exception:
        extra_caps = []
    # Caption = typed chat note only. Never scrape file-body / wire leftovers into
    # the Prompt Log (that looked like random "predict" text next to Allowed rows).
    caption = _pick_file_caption(
        form_caption,
        user_prompt_hint,
        caption,
        composer_caption,
        from_body,
        parts_caption,
        extra=None,
    )
    _ = extra_caps  # kept for debug callers; not used as Prompt Log caption
    if caption:
        print(f"[Gateway Proxy] FILE CAPTION | {domain} | {caption[:80]!r} | path={(path or '')[:120]}")
        try:
            consume_composer_caption(domain)
        except Exception:
            pass
    return caption


def _collect_send_uploads(
    *,
    platform: str,
    domain: str,
    host: str,
    client_ip: str,
    url: str,
    method: str,
    raw_text: str,
    content_type: str,
    file_name_hint: str,
    path: str,
    raw_bytes: bytes,
    user_prompt_hint: str,
    quiet_miss: bool = False,
) -> tuple[tuple | None, list[dict], str]:
    """Find the uploaded files of this Send: (final answer or None, upload rows, caption).

    quiet_miss: an upload that was never captured becomes an unread row instead of ending here.
    """
    has_pending = bool(domain and _domain_has_pending_upload_cache(domain))
    # Pending domain cache alone must NOT mark a Send as "has attachment" — that pulled
    # every old cached file into the next Prompt Log row (1 attach → N old files).
    wire_attach = (
        chat_carries_attachment(raw_text)
        or messages_parts_carries_file(raw_text)
        or bool((file_name_hint or "").strip())
        or event_send_carries_binary_attach(raw_text)
    )
    # Coding-agent APIs (legacy host list; currently empty after IDE Target Apps removal):
    # background agent steps may resend workspace context that NAMES files. Those are
    # never user uploads — only real inline bytes count.
    if wire_attach and _is_coding_agent_api_host(host or domain):
        try:
            wire_attach = bool(extract_all_inline_attachment_bytes(raw_text or ""))
        except Exception:
            wire_attach = False
    # Responses-API wire: an attachment is always an input_file / input_image part or a
    # "files mentioned" heading in THIS user message. A text-only turn (ids / file-ish words
    # in the typed text) was failing closed as "attachment" Verify Fail and blocking the Send.
    if wire_attach:
        try:
            _rk = _responses_user_message_has_file(raw_text or "")
            if _rk is False:
                wire_attach = False
        except Exception:
            pass
    has_attach = wire_attach
    # Bytes the Send itself carries (exact file paths the app wrote, inline base64) beat any
    # earlier cache or name-only disk search — every desktop app / site, single or multi-file.
    if wire_attach:
        try:
            from uploads_detect import seed_upload_cache_from_send_body

            seed_upload_cache_from_send_body(domain or host or "", raw_text or "")
        except Exception as _seed_exc:
            print(f"[Gateway Proxy WARNING] send-body file seed failed: {_seed_exc}", flush=True)
    cached_list = take_all_cached_uploads_for_send(
        domain,
        raw_text,
        allow_latest=bool(wire_attach),
    )
    # A pure text prompt (no attachment markers and no cached upload matched by file id)
    # must NEVER be treated as a file upload or consume pending upload cache.
    if not has_attach and not cached_list:
        return (False, "", "", 0, False), [], ""

    expected_n = 0
    try:
        expected_n = _expected_send_attachment_count(raw_text or "")
    except Exception:
        expected_n = 0
    # Top-up ONLY when this Send still needs more files than already matched (multi-select
    # under-count). Never dump the whole domain queue onto a 1-file Send.
    if wire_attach and expected_n > 0 and len(cached_list) < expected_n:
        more = take_all_cached_uploads_for_send(domain, raw_text, allow_latest=True)
        if more:
            seen = {str(e.get("cache_uid") or id(e)) for e in cached_list}
            for e in more:
                uid = str(e.get("cache_uid") or id(e))
                if uid not in seen:
                    cached_list.append(e)
                    seen.add(uid)
            try:
                cached_list = _dedupe_cached_uploads_by_bytes(cached_list)
            except Exception:
                pass
    # Unknown count → queue max (not 1). Cap=1 dropped multi-select siblings when Send JSON under-counted.
    try:
        _recent_cap = expected_n if expected_n > 0 else int(_UPLOAD_FILE_QUEUE_MAX or 5000)
    except Exception:
        _recent_cap = expected_n if expected_n > 0 else 5000
    if not cached_list and wire_attach and is_chat_path(path or "", host, raw_text or ""):
        cached_list = take_recent_confident_caches_for_send(domain, max_files=_recent_cap, raw_text=raw_text or "")
    # Claude/Gemini/…: only bind recent upload when THIS Send carries attachment markers.
    if not cached_list and wire_attach and has_pending:
        if _is_persistent_chat_websocket(path) and ("\x1e" in (raw_text or "") or '"target":' in (raw_text or "").lower() or '"invocationid"' in (raw_text or "").lower()) and not (
            _copilot_frame_is_user_send(raw_text or "")
            or _is_confident_chat_send(path, raw_text or "")
        ):
            pass
        else:
            cached_list = take_all_cached_uploads_for_send(domain, raw_text or "", allow_latest=True)
            if not cached_list:
                cached_list = take_recent_confident_caches_for_send(domain, max_files=_recent_cap, raw_text=raw_text or "")
            if cached_list:
                has_attach = True

    # The typed prompt must not become its own attachment next to the real file.
    if cached_list and len(cached_list) > 1:
        caption_peek = ""
        try:
            caption_peek = extract_prompt_universal(
                (raw_text or "").encode("utf-8", errors="ignore"),
                content_type or "",
                host,
                url,
            ) or ""
        except Exception:
            caption_peek = ""
        cached_list = _drop_prompt_echo_uploads(cached_list, caption_peek)

    # Contiguous newest batch only — never [:1] when multi-select under-counted.
    if cached_list and len(cached_list) > 1:
        try:
            from uploads_detect import retain_cached_uploads_for_send as _retain_uploads
            cached_list = _retain_uploads(cached_list, expected_n, raw_text or "")
        except Exception:
            try:
                from uploads_detect import newest_contiguous_upload_burst as _burst_keep
                cached_list = _burst_keep(cached_list)
            except Exception:
                pass
        try:
            cached_list = _dedupe_cached_uploads_by_bytes(cached_list)
        except Exception:
            pass

    if not has_attach and not cached_list:
        return (False, "", "", 0, False), [], ""

    if has_attach:
        inlines = extract_all_inline_attachment_bytes(raw_text or "")
        if inlines and not cached_list:
            cached_list = []
            for idx, (inline_bytes, inline_ct, inline_name) in enumerate(inlines):
                cached_list.append({
                    "file_name": inline_name or "",
                    "content_type": inline_ct or content_type,
                    "raw_bytes": inline_bytes,
                    "ts": time.time(),
                    "cache_uid": f"inline|{time.time():.6f}|{idx}|{len(inline_bytes)}",
                })
        elif inlines and cached_list:
            expected_n = 0
            try:
                expected_n = _expected_send_attachment_count(raw_text or "")
            except Exception:
                expected_n = 0
            if expected_n == 0 or len(cached_list) < expected_n:
                cached_names = {(e.get("file_name") or "").strip().lower() for e in cached_list if (e.get("file_name") or "").strip()}
                cached_fps = set()
                for e in cached_list:
                    cb = e.get("raw_bytes") or b""
                    if cb:
                        cached_fps.add(_bytes_name_fingerprint(cb))
                for idx, (inline_bytes, inline_ct, inline_name) in enumerate(inlines):
                    if inline_name and inline_name.lower().strip() in cached_names:
                        continue
                    if_fp = _bytes_name_fingerprint(inline_bytes)
                    if if_fp and if_fp in cached_fps:
                        continue
                    final_name = inline_name or ""
                    cached_list.append({
                        "file_name": final_name,
                        "content_type": inline_ct or content_type,
                        "raw_bytes": inline_bytes,
                        "ts": time.time(),
                        "cache_uid": f"inline|{time.time():.6f}|{idx}|{len(inline_bytes)}",
                    })
                    if if_fp:
                        cached_fps.add(if_fp)
                    if final_name:
                        cached_names.add(final_name.lower().strip())
                    if expected_n > 0 and len(cached_list) >= expected_n:
                        break
        elif not cached_list:
            inline_bytes, inline_ct, inline_name = extract_inline_attachment_bytes(raw_text or "")
            if inline_bytes:
                cached_list = [{
                    "file_name": inline_name or "",
                    "content_type": inline_ct or content_type,
                    "raw_bytes": inline_bytes,
                    "ts": time.time(),
                    "cache_uid": f"inline|{time.time():.6f}",
                }]

    # CDN race (any Target Website/App): wait for upload bytes before fail-closed VF so
    # extract→rules→server always runs when files are still landing (large/multi OK).
    if has_attach:
        try:
            _want_n = int(expected_n or 0)
        except Exception:
            _want_n = 0
        if _want_n <= 0:
            try:
                _want_n = int(_expected_send_attachment_count(raw_text or "") or 0)
            except Exception:
                _want_n = 0
        _have_bytes = sum(1 for e in (cached_list or []) if len(e.get("raw_bytes") or b"") >= 1)
        if _have_bytes < max(int(_want_n or 0), 1):
            try:
                from uploads_detect import wait_for_cached_uploads_for_send as _wait_bytes

                cached_list = _wait_bytes(
                    domain,
                    raw_text or "",
                    expected_n=max(int(_want_n or 0), 1),
                    have=cached_list or [],
                    retries=20,
                    delay=0.25,
                )
            except Exception as _wait_exc:
                print(f"[Gateway Proxy WARNING] FILE bytes wait failed: {_wait_exc}", flush=True)

    # No bytes captured: only a REAL attachment reference may fail-closed. A file name that
    # merely appears in text / a URL field ("image_url": ".../avatar.png", "sources":[…])
    # is not an attachment — blocking it popped "Blocked: File Policy … content not
    # captured" on ordinary background calls with nothing attached. Prompt rules still run.
    if not cached_list and has_attach:
        _rt = raw_text or ""
        _real_ref = bool(
            _extract_file_ids_from_chat(_rt)
            or _strong_attachment_evidence(_rt)
            or _extract_transcript_fields_from_json(_rt)
            or (file_name_hint or "").strip()
        )
        if not _real_ref:
            print(
                f"[Gateway Proxy] FILE SEND skipped — no file id/part/bytes (names in text only) | "
                f"{host} {path[:120]!r}",
                flush=True,
            )
            return (False, "", "", 0, False), [], ""

    # Cache miss but Send clearly carries file/voice — never fail-open for Block Upload.
    all_hints: list[str] = []
    guessed_hint = ""
    if not cached_list and has_attach:
        get_control_settings()
        for n in extract_all_attachment_filenames_from_send(raw_text or ""):
            n_clean = (n or "").strip()
            if " -- $" in n_clean:
                n_clean = n_clean.split(" -- $", 1)[0].strip()
            if _is_real_user_upload_name(n_clean) and n_clean not in all_hints:
                all_hints.append(n_clean)
        if file_name_hint:
            fnh = (file_name_hint or "").strip()
            if " -- $" in fnh:
                fnh = fnh.split(" -- $", 1)[0].strip()
            if _is_real_user_upload_name(fnh) and fnh not in all_hints:
                all_hints.insert(0, fnh)
        if not all_hints:
            try:
                p = peek_pending_upload_name_for_domain(domain)
                if p and _is_real_user_upload_name(p):
                    all_hints.append(p)
                    guessed_hint = p
            except Exception:
                pass
        if not all_hints:
            single = extract_attachment_filename_from_send(raw_text or "")
            if single and _is_real_user_upload_name(single):
                all_hints.append(single)
        if not all_hints:
            all_hints = ["attachment"]

        # Copilot / Graph / SharePoint often upload outside MitM. Hydrate bytes from
        # desktop-staged paths or local disk before fail-closed Verification Failed.
        try:
            from uploads_detect import hydrate_upload_cache_from_local_files

            # Only names THIS Send states. A guessed name (last announced upload) loaded an old
            # screenshot from disk and judged it in place of the zip that was really attached.
            real_hints = [h for h in all_hints if _is_real_user_upload_name(h) and h != guessed_hint]
            if real_hints and hydrate_upload_cache_from_local_files(domain or host or "", real_hints):
                cached_list = take_all_cached_uploads_for_send(
                    domain, raw_text or "", allow_latest=True
                )
                if not cached_list:
                    cached_list = take_recent_confident_caches_for_send(
                        domain, max_files=max(1, len(real_hints)), raw_text=raw_text or ""
                    )
        except Exception as _hyd_exc:
            print(f"[Gateway Proxy WARNING] local file hydrate failed: {_hyd_exc}", flush=True)

    if quiet_miss and not cached_list and has_attach:
        # The same Send also carries files we did read: keep one unread row per missing upload
        # so every file is judged and logged together.
        cached_list = [
            {
                "file_name": it["name"] or lookup_upload_filename(it["id"]) or f"unread-file-{i + 1}.bin",
                "content_type": "application/octet-stream",
                "raw_bytes": b"",
                "ts": time.time(),
                "cache_uid": f"send-unread|{time.time():.6f}|{i}",
            }
            for i, it in enumerate(send_file_items(raw_text or "") or [{"name": "", "id": ""}])
        ]

    if not cached_list and has_attach:
        if not all_hints:
            all_hints = ["attachment"]
        n_files = len(all_hints)
        hint = all_hints[0]

        # Generic "attachment": no file name, no file id, no transcript. Only fail-closed when
        # the body carries STRONG upload evidence (file pointer / upload part). Weak markers
        # alone — "sources":[…], "media":[…], "image_url":"https://…" — appear in ordinary
        # background calls on every chat site, and fail-closing them popped
        # "Blocked: File Policy … content not captured" with no file attached.
        if (
            hint == "attachment"
            and not _extract_file_ids_from_chat(raw_text or "")
            and not _extract_transcript_fields_from_json(raw_text or "")
            and not _strong_attachment_evidence(raw_text or "")
        ):
            print(
                f"[Gateway Proxy] FILE SEND weak markers, no file name/id/bytes — not a file Send | "
                f"{host} {path[:120]!r}",
                flush=True,
            )
            return (False, "", "", 0, False), [], ""
        if (
            hint == "attachment"
            and not _extract_file_ids_from_chat(raw_text or "")
            and not _extract_transcript_fields_from_json(raw_text or "")
        ):
            print(
                f"[Gateway Proxy] FILE SEND VF (generic attachment, strong markers, no bytes) | "
                f"{client_ip} -> {host} {path[:120]!r}",
                flush=True,
            )
            vf_msg = FILE_NOT_READ_MESSAGE
            prompt_log = _user_prompt_log_text(voice=False, file_label="attachment", caption="", index=1, total=1)
            post_upload_intercept(
                platform=platform,
                prompt=prompt_log,
                client_ip=client_ip,
                domain=domain,
                url=url,
                method=method,
                file_name="attachment",
                is_blocked=True,
                blocked_reason=FILE_NOT_READ_REASON,
                scan_guard={
                    "cache_miss": True,
                    "scan_guard_decided": True,
                    "scan_guard_action": "Verification Failed",
                    "is_blocked": True,
                },
            )
            remember_file_send_block(
                domain,
                names=["attachment"],
                ids=[],
                message=vf_msg,
            )
            return (True, vf_msg, "", 1, False), [], ""
        is_voice = bool((
            chat_carries_attachment(raw_text) and _extract_transcript_fields_from_json(raw_text or "")
        ) or _looks_like_audio(b"", content_type, hint))
        if is_voice and (_is_fake_upload_name(hint) or hint.lower() in ("attachment", "file")):
            hint = ""
        if controls_active("block_upload") and _upload_site_applies(domain or host or ""):
            warn = (get_control_settings().get("upload_warning") or "").strip() or "File/voice uploads are blocked by admin policy."
            msg = warn
            for idx, h_item in enumerate(all_hints):
                dedupe_key = f"upload-send-block-all-nocache|{h_item}"
                if not is_duplicate_event(domain, dedupe_key, ttl=BLOCK_DEDUPE_TTL, mark=False):
                    print(f"[Gateway Proxy] FILE/VOICE SEND BLOCKED (no cache, Block Upload ON) | {client_ip} -> {host} | {h_item} ({idx + 1}/{n_files})")
                    p_log = _user_prompt_log_text(voice=is_voice, file_label=h_item, index=idx + 1, total=n_files)
                    ok = post_upload_intercept(
                        platform=platform,
                        prompt=p_log,
                        client_ip=client_ip,
                        domain=domain,
                        url=url,
                        method=method,
                        file_name=h_item,
                        is_blocked=True,
                        blocked_reason="Block Upload",
                        scan_guard={"cache_miss": True, "multi_file_count": n_files, "multi_file_index": idx + 1},
                    )
                    if ok:
                        mark_duplicate_event(domain, dedupe_key)
            remember_file_send_block(
                domain,
                names=all_hints,
                ids=_extract_file_ids_from_chat(raw_text or ""),
                message=msg,
            )
            return (True, msg, "", 0, False), [], ""

        # Voice/transcript or caption text still get regex+bot even without file bytes.
        transcript = _extract_transcript_fields_from_json(raw_text or "")
        caption = ""
        try:
            from_body = extract_prompt_universal((raw_text or "").encode("utf-8", errors="ignore"), content_type or "", host, url)
            caption = _usable_file_caption(from_body or "")
        except Exception:
            caption = ""
        scan_text = "\n".join(x for x in (transcript, caption) if x).strip()
        if scan_text:
            rule_hit, rule_name, rule_action = match_guard_rules_on_text(scan_text)
            rule_action = (rule_action or "").upper()
            if rule_action == "ALERT":
                rule_action = "WARN"
            plat = (platform or domain or "Browser AI").strip()
            dom = (domain or host or "").strip()
            _ollama_on = False
            try:
                from config_caches_rules import is_ollama_inspection_enabled
                _ollama_on = bool(is_ollama_inspection_enabled(dom))
            except Exception:
                _ollama_on = False
            # Local regex already decided above — only Layer-2 (Ollama / AI bot) needs HTTP.
            if (
                dom
                and (has_ai_bot_rules() or _ollama_on)
                and not (rule_hit and rule_action == "BLOCK")
            ):
                try:
                    allowed, rt, action, _, _, eval_err = send_to_backend(
                        plat, dom, scan_text, client_ip, url, method or "POST",
                        evaluation_only=True,
                        extracted_text=scan_text,
                    )
                    is_rule_backend = (not allowed) or (action or "").upper() in ("BLOCK", "BLOCKED", "REDACT", "REDACTED", "WARN", "WARNED")
                    if is_rule_backend or not eval_err:
                        rule_hit, rule_name, rule_action = _merge_file_scan_backend(
                            rule_hit, rule_name, rule_action, allowed, rt or "AI Guard Bot Policy", action or ("Blocked" if not allowed else "Allowed"),
                        )
                        rule_action = (rule_action or "").upper()
                        if rule_action == "ALERT":
                            rule_action = "WARN"
                except Exception as e:
                    print(f"[Gateway Proxy] transcript/caption scan failed (allowed): {e}")
            cap_done = bool(caption)
            if rule_hit and rule_action == "BLOCK":
                msg = _security_reply_text(rule_name, "") or f"Blocked by Guard Rule ({rule_name})"
                for idx, h_item in enumerate(all_hints):
                    dedupe_key = f"upload-send-block-nocache|{rule_name}|{h_item}"
                    if not is_duplicate_event(domain, dedupe_key, ttl=BLOCK_DEDUPE_TTL, mark=False):
                        print(
                            f"[Gateway Proxy] FILE/VOICE SEND BLOCKED (transcript/caption) | {rule_name} | {h_item} "
                            f"({idx + 1}/{n_files}) | path={(path or '')[:100]} | scanned={scan_text[:60]!r}"
                        )
                        p_log = _user_prompt_log_text(voice=is_voice, file_label=h_item, caption=(caption or transcript or "")[:500], index=idx + 1, total=n_files)
                        ok = post_upload_intercept(
                            platform=platform,
                            prompt=p_log,
                            client_ip=client_ip,
                            domain=domain,
                            url=url,
                            method=method,
                            file_name=h_item,
                            is_blocked=True,
                            blocked_reason=rule_name,
                            extracted_text=scan_text,
                            scan_guard={
                                "cache_miss": True,
                                "scan_rule_hit": True,
                                "scan_rule_name": rule_name,
                                "scan_rule_action": "BLOCK",
                                "multi_file_count": n_files,
                                "multi_file_index": idx + 1,
                            },
                        )
                        if ok:
                            mark_duplicate_event(domain, dedupe_key)
                remember_file_send_block(
                    domain,
                    names=all_hints,
                    ids=_extract_file_ids_from_chat(raw_text or ""),
                    message=msg,
                )
                return (True, msg, "", 1, cap_done), [], ""
            if rule_hit and rule_action == "REDACT":
                notice = _warning_for_rule_name(rule_name) or "Gateway Guard redaction policy."
                for idx, h_item in enumerate(all_hints):
                    dedupe_key = f"upload-send-redact-nocache|{rule_name}|{h_item}"
                    if not is_duplicate_event(domain, dedupe_key, ttl=BLOCK_DEDUPE_TTL, mark=False):
                        p_log = _user_prompt_log_text(voice=is_voice, file_label=h_item, caption=(caption or transcript or "")[:500], index=idx + 1, total=n_files)
                        post_upload_intercept(
                            platform=platform,
                            prompt=p_log,
                            client_ip=client_ip,
                            domain=domain,
                            url=url,
                            method=method,
                            file_name=h_item,
                            extracted_text=scan_text,
                            scan_guard={
                                "cache_miss": True,
                                "scan_rule_hit": True,
                                "scan_rule_name": rule_name,
                                "scan_rule_action": "REDACT",
                                "multi_file_count": n_files,
                                "multi_file_index": idx + 1,
                            },
                        )
                        mark_duplicate_event(domain, dedupe_key)
            try:
                from config_caches_rules import is_already_handled_by_extension
                if is_already_handled_by_extension(domain, caption or "", (all_hints[0] if all_hints else "")):
                    print(f"[Gateway Proxy] Extension already handled file/prompt on {domain}. Skipping proxy wire duplicate rows.")
                    return (False, "", "", 1, cap_done), [], ""
            except Exception:
                pass

            # Voice/transcript: caption/transcript scan is the content — Allowed log OK.
            # Real file attach without bytes: fail-closed VF (must not miss extract→rules).
            if not is_voice:
                vf_msg = FILE_NOT_READ_MESSAGE
                for idx, h_item in enumerate(all_hints):
                    print(f"[Gateway Proxy] FILE SEND VF (cache miss + caption) | {h_item} | {client_ip} -> {host} ({idx + 1}/{n_files})"
                          f" | path={(path or '')[:100]} | shape={_send_shape_sketch(raw_text or '')}")
                    prompt_log = _user_prompt_log_text(
                        voice=False, file_label=h_item, caption=(caption or "")[:500], index=idx + 1, total=n_files
                    )
                    def _make_post_vf(_prompt=prompt_log, _hint=h_item, _i=idx):
                        def _post_vf() -> None:
                            if not _claim_file_row_post(_hint, True):
                                return
                            post_upload_intercept(
                                platform=platform,
                                prompt=_prompt,
                                client_ip=client_ip,
                                domain=domain,
                                url=url,
                                method=method,
                                file_name=_hint,
                                is_blocked=True,
                                blocked_reason=FILE_NOT_READ_REASON,
                                extracted_text=scan_text,
                                scan_guard={
                                    "cache_miss": True,
                                    "scan_guard_decided": True,
                                    "scan_guard_action": "Verification Failed",
                                    "is_blocked": True,
                                    "multi_file_count": n_files,
                                    "multi_file_index": _i + 1,
                                },
                            )
                        return _post_vf
                    _coalesce_file_log(domain, h_item, has_caption=True, post=_make_post_vf())
                remember_file_send_block(
                    domain,
                    names=all_hints,
                    ids=_extract_file_ids_from_chat(raw_text or ""),
                    message=vf_msg,
                )
                return (True, vf_msg, "", 1, cap_done), [], ""

            log_caption = (caption or "")[:500]
            for idx, h_item in enumerate(all_hints):
                prompt_log = _user_prompt_log_text(voice=is_voice, file_label=h_item, caption=log_caption, index=idx + 1, total=n_files)

                def _make_post_nocache(_prompt=prompt_log, _caption=log_caption, _hint=h_item, _i=idx):
                    def _post_nocache() -> None:
                        if not _claim_file_row_post(_hint, bool(_caption)):
                            return
                        post_upload_intercept(
                            platform=platform,
                            prompt=_prompt,
                            client_ip=client_ip,
                            domain=domain,
                            url=url,
                            method=method,
                            file_name=_hint,
                            extracted_text=scan_text,
                            scan_guard={
                                "cache_miss": True,
                                "scan_guard_decided": True,
                                "scan_guard_action": "Allowed",
                                "multi_file_count": n_files,
                                "multi_file_index": _i + 1,
                            },
                        )
                    return _post_nocache

                _coalesce_file_log(domain, h_item, has_caption=bool(log_caption), post=_make_post_nocache())
            return (False, "", "", 1, cap_done), [], ""

        # Cache miss + real attachment markers, but bytes were never captured:
        # NEVER Allow / never skip extract+rules. Fail-closed Verification Failed + Prompt Log.
        try:
            from config_caches_rules import is_already_handled_by_extension
            if is_already_handled_by_extension(domain, "", (all_hints[0] if all_hints else "")):
                print(f"[Gateway Proxy] Extension already handled file (no caption) on {domain}. Skipping proxy wire duplicate rows.")
                return (False, "", "", 1, cap_done), [], ""
        except Exception:
            pass

        vf_msg = FILE_NOT_READ_MESSAGE
        for idx, h_item in enumerate(all_hints):
            print(f"[Gateway Proxy] FILE SEND VF (cache miss, no bytes) | {h_item} | {client_ip} -> {host} ({idx + 1}/{n_files})")
            prompt_log = _user_prompt_log_text(voice=is_voice, file_label=h_item, caption="", index=idx + 1, total=n_files)

            def _make_post_empty(_prompt=prompt_log, _hint=h_item, _i=idx):
                def _post_empty() -> None:
                    if not _claim_file_row_post(_hint, False):
                        return
                    post_upload_intercept(
                        platform=platform,
                        prompt=_prompt,
                        client_ip=client_ip,
                        domain=domain,
                        url=url,
                        method=method,
                        file_name=_hint,
                        is_blocked=True,
                        blocked_reason=FILE_NOT_READ_REASON,
                        scan_guard={
                            "cache_miss": True,
                            "scan_guard_decided": True,
                            "scan_guard_action": "Verification Failed",
                            "empty_caption": True,
                            "is_blocked": True,
                            "multi_file_count": n_files,
                            "multi_file_index": _i + 1,
                        },
                    )
                return _post_empty

            _coalesce_file_log(domain, h_item, has_caption=False, post=_make_post_empty())
        remember_file_send_block(
            domain,
            names=all_hints,
            ids=_extract_file_ids_from_chat(raw_text or ""),
            message=vf_msg,
        )
        return (True, vf_msg, "", 1, False), [], ""

    # Partial cache: some attachments were captured (or a safe sibling was RETAINED after an
    # earlier blocked Send) but this Send names MORE files than the cache holds. The missing
    # ones used to become empty name-only stubs -> "bytes not captured" -> Verification Failed
    # block. Hydrate exactly the missing names from the user's disk (desktop-app flow: the app
    # never routes the bytes through the MitM).
    if cached_list and has_attach:
        try:
            _decl = [
                n for n in extract_all_attachment_filenames_from_send(raw_text or "")
                if _is_real_user_upload_name(n)
            ]
            _have = {(e.get("file_name") or "").strip().lower() for e in cached_list}
            _missing = [n for n in _decl if n.lower() not in _have]
            _need = max(0, len(_decl) - len(cached_list))
            if _missing and _need > 0:
                from uploads_detect import hydrate_upload_cache_from_local_files as _hyd2

                if _hyd2(domain or host or "", _missing):
                    _more = take_all_cached_uploads_for_send(domain, raw_text or "", allow_latest=True)
                    _seen_u = {str(e.get("cache_uid") or id(e)) for e in cached_list}
                    for _e in _more or []:
                        _u = str(_e.get("cache_uid") or id(_e))
                        if _u not in _seen_u:
                            cached_list.append(_e)
                            _seen_u.add(_u)
        except Exception as _hyd_exc:
            print(f"[Gateway Proxy WARNING] partial-cache hydrate failed: {_hyd_exc}", flush=True)

    # Dedup by cache_uid ONLY — many ChatGPT/Claude images share name "attachment".
    deduped: list[dict] = []
    seen_uids: set[str] = set()
    for entry in cached_list:
        uid = str(entry.get("cache_uid") or id(entry))
        if uid in seen_uids:
            continue
        seen_uids.add(uid)
        deduped.append(entry)
    # No count cap: every cached upload in this Send is judged (queue max is unbounded).
    cached_list = deduped
    # Prefer real filenames from Send body over placeholders.
    cached_list = _bind_real_filenames_to_cached_uploads(cached_list, raw_text or "")
    try:
        cached_list = _dedupe_cached_uploads_by_bytes(cached_list)
    except Exception:
        pass

    caption = _file_send_caption(domain, host, url, path, raw_text, raw_bytes, content_type, user_prompt_hint)

    cached_list = _trim_phantom_upload_caches(
        cached_list,
        raw_text or "",
        caption or "",
    )
    cached_list = _dedupe_cached_uploads_by_bytes(cached_list)
    # Final hard drop: never process bare "attachment" when Send JSON has a real name.
    send_real_names = send_real_names_counted(raw_text or "")
    if send_real_names:
        # Same real name cached more than the Send lists it = a STALE copy (a safe file held
        # after an earlier blocked Send, or an old attach). The user may have edited the file and
        # re-uploaded it under the same name: the NEWEST bytes must be the ones scanned, never the
        # stale clean copy (that let an edited "report.csv" with a secret slip past the check).
        try:
            _want: dict[str, int] = {}
            for _n in send_real_names:
                _want[_n.lower()] = _want.get(_n.lower(), 0) + 1
            _seen_cnt: dict[str, int] = {}
            _keep_uids: set[int] = set()
            for _e in sorted(cached_list, key=lambda x: float(x.get("ts") or 0), reverse=True):
                _k = (_e.get("file_name") or "").strip().lower()
                if _k in _want:
                    if _seen_cnt.get(_k, 0) >= _want[_k]:
                        continue
                    _seen_cnt[_k] = _seen_cnt.get(_k, 0) + 1
                _keep_uids.add(id(_e))
            _dropped = [e for e in cached_list if id(e) not in _keep_uids]
            if _dropped:
                print(
                    f"[Gateway Proxy] FILE SEND stale same-name copies ignored | {domain} | "
                    + ", ".join((e.get('file_name') or '?') for e in _dropped)[:200],
                    flush=True,
                )
                cached_list = [e for e in cached_list if id(e) in _keep_uids]
        except Exception as _stale_exc:
            print(f"[Gateway Proxy WARNING] stale same-name filter failed: {_stale_exc}", flush=True)
        # Multi-file alignment: match cached entries to send_real_names without dropping duplicate
        # filenames or sibling uploads from the same burst.
        avail_names = list(send_real_names)
        matched: list[dict] = []
        for e in list(cached_list):
            cur = (e.get("file_name") or "").strip().lower()
            idx = next((i for i, n in enumerate(avail_names) if n.lower() == cur), -1)
            if idx >= 0:
                e["file_name"] = avail_names.pop(idx)
                matched.append(e)
        remaining = [e for e in cached_list if e not in matched]
        # Send lists names in attach order -> pair them with caches oldest-first
        # (newest-first put file A's content under file B's name). Within that order,
        # prefer the first name whose type fits the bytes (a PNG must not get "x.pdf").
        remaining.sort(key=lambda x: float(x.get("ts") or 0))
        for e in list(remaining):
            if not avail_names:
                break
            eb = e.get("raw_bytes") or b""
            eb = bytes(eb) if isinstance(eb, (bytes, bytearray)) else b""
            pick = 0
            try:
                pick = max(0, _pick_fitting_pending_index(avail_names, eb, e.get("content_type") or ""))
            except Exception:
                pick = 0
            n = avail_names.pop(pick)
            e["file_name"] = n
            matched.append(e)
            remaining.remove(e)
        # Empty-name stubs only fill MISSING slots for THIS Send — never invent
        # rows from leftover history names when real bytes already cover expected_n.
        real_matched = [e for e in matched if len(e.get("raw_bytes") or b"") >= 32]
        if avail_names:
            if expected_n > 0 and len(real_matched) >= expected_n:
                avail_names = []
            elif expected_n <= 0 and real_matched:
                # Unknown count but we already bound real file(s) → do not invent more.
                avail_names = []
            elif expected_n > 0:
                avail_names = avail_names[: max(0, expected_n - len(matched))]
            else:
                avail_names = avail_names[:1]
        # Identical-content copies were folded into ONE cache row (dup_n): give each remaining
        # declared name its own scan row carrying the same bytes instead of an empty stub.
        try:
            for n in list(avail_names):
                src = next(
                    (
                        e for e in matched
                        if (e.get("raw_bytes") or b"")
                        and int(e.get("dup_n") or 0) > int(e.get("_dup_used") or 0)
                    ),
                    None,
                )
                if src is None:
                    break
                src["_dup_used"] = int(src.get("_dup_used") or 0) + 1
                clone = dict(src)
                clone["file_name"] = n
                clone["dup_n"] = 0
                clone["declared_row"] = True
                clone["_dup_used"] = 0
                clone["cache_uid"] = f"{src.get('cache_uid') or id(src)}|dup{src['_dup_used']}"
                matched.append(clone)
                avail_names.remove(n)
        except Exception as _dup_exc:
            print(f"[Gateway Proxy WARNING] duplicate-content clone failed: {_dup_exc}", flush=True)
        for n in avail_names:
            matched.append({
                "file_name": n,
                "content_type": content_type or "application/octet-stream",
                "raw_bytes": b"",
                "ts": time.time(),
                "cache_uid": f"send-name|{time.time():.6f}|{n}",
            })
        # Prefer name-matched rows; reclaim contiguous same-batch caches name-align missed
        # (under-counted Send JSON used to drop 99/100 multi-select files here).
        cached_list = matched
        if remaining:
            try:
                from uploads_detect import newest_contiguous_upload_burst as _reclaim_burst
                burst = _reclaim_burst(matched + remaining)
                if len(burst) > len(matched):
                    print(
                        f"[Gateway Proxy] FILE SEND reclaim multi-batch | {domain} | "
                        f"named={len(matched)} burst={len(burst)}",
                        flush=True,
                    )
                    cached_list = burst
                else:
                    print(
                        f"[Gateway Proxy] FILE SEND drop stale cache | {domain} | "
                        f"kept={len(matched)} dropped_old={len(remaining)}",
                        flush=True,
                    )
            except Exception:
                print(
                    f"[Gateway Proxy] FILE SEND drop stale cache | {domain} | "
                    f"kept={len(matched)} dropped_old={len(remaining)}",
                    flush=True,
                )
    # Final retain: keep every file in this Send batch (100–1000 OK); only drop prior gestures.
    try:
        from uploads_detect import retain_cached_uploads_for_send as _retain_uploads_final
        cached_list = _retain_uploads_final(cached_list, expected_n, raw_text or "")
    except Exception:
        pass
    # Pending names → nameless upload caches.
    still_fake = [e for e in cached_list if not _is_real_user_upload_name((e.get("file_name") or "").strip())]
    if still_fake:
        try:
            pending_names = list_pending_upload_names_for_domain(domain)
        except Exception:
            pending_names = []
        already = {
            (e.get("file_name") or "").strip().lower()
            for e in cached_list
            if _is_real_user_upload_name((e.get("file_name") or "").strip())
        }
        leftover_p = [n for n in pending_names if n.lower() not in already]
        for e in still_fake:
            _eb = e.get("raw_bytes") or b""
            _eb = bytes(_eb) if isinstance(_eb, (bytes, bytearray)) else b""
            pick = next((n for n in leftover_p if _pending_name_fits(n, _eb, e.get("content_type") or "")), "")
            if pick:
                leftover_p.remove(pick)
                e["file_name"] = pick

    # ChatGPT/Gemini/Copilot: create-file name often lands a beat after bytes.
    # Wait + bind before any Prompt Log so we never write "attachment" on Send.
    try:
        cached_list = wait_bind_real_upload_names(cached_list, raw_text or "", domain, retries=8, delay=0.20)
    except Exception as e:
        print(f"[Gateway Proxy WARNING] FILE NAME wait-bind failed: {e}")
    # Last step: the dedupe passes above would fold these copies again.
    cached_list = match_uploads_to_send(cached_list, raw_text or "", raw_bytes or b"")
    return None, cached_list, caption


def _judge_send_files(
    *,
    platform: str,
    domain: str,
    host: str,
    client_ip: str,
    url: str,
    method: str,
    raw_text: str,
    content_type: str,
    file_name_hint: str,
    path: str,
    raw_bytes: bytes,
    rewrite_out: dict | None,
    cached_list: list[dict],
    caption: str,
) -> tuple[bool, str, str, int, bool]:
    """Extract, rule-check and log every file row of one Send."""
    has_attach = True
    get_control_settings()
    try:
        cached_list = _repair_names_by_size(cached_list)
    except Exception:
        pass
    # Block Upload only on upload_target_websites (ALL = Target Websites) — Extension OFF parity
    block_all = controls_active("block_upload") and _upload_site_applies(domain or host or "")
    base_upload_msg = (get_control_settings().get("upload_warning") or "").strip() or "Upload block"
    # File-type policy on Send (works with or without extension)
    try:
        for _ce in list(cached_list or []):
            _cn = (_ce.get("file_name") or "").strip()
            _viol, _vmsg = file_extension_violates(domain or host or "", _cn)
            if _viol:
                block_all = True
                base_upload_msg = _vmsg or base_upload_msg
                break
    except Exception:
        pass

    # Prepare rows first (names/labels), then extract+local-regex in parallel for speed.
    prepared: list[dict] = []
    hint = (file_name_hint or "").strip()
    n_cached = len(cached_list)
    for i, cached in enumerate(cached_list):
        fname = (cached.get("file_name") or "").strip() or (hint if i == 0 else "") or ""
        # Resolve real name from file_id registry before inventing document-N.pdf
        fid = (cached.get("file_id") or "").strip()
        if fid and not _is_real_user_upload_name(fname):
            remembered = lookup_upload_filename(fid)
            if remembered:
                fname = remembered
                cached["file_name"] = remembered
        cached_bytes = cached.get("raw_bytes") or b""
        if not isinstance(cached_bytes, (bytes, bytearray)):
            cached_bytes = b""
        cached_ct = (cached.get("content_type") or content_type or "").strip()

        # A code line such as "in data_12000_ or b" is not a fake placeholder,
        # but it is not the file name Claude shows. Replace it with the real name.
        if not _is_real_user_upload_name(fname):
            send_real = _prefer_real_filenames(
                n for n in extract_all_attachment_filenames_from_send(raw_text or "")
                if _is_real_user_upload_name(n)
            )
            if i < len(send_real):
                fname = send_real[i]
            else:
                by_bytes = ""
                try:
                    by_bytes = lookup_upload_name_by_bytes(bytes(cached_bytes))
                except Exception:
                    by_bytes = ""
                if by_bytes and _is_real_user_upload_name(by_bytes):
                    fname = by_bytes
                else:
                    pending = ""
                    try:
                        pending = peek_pending_upload_name_for_domain(domain)
                    except Exception:
                        pending = ""
                    if pending and _is_real_user_upload_name(pending) and _pending_name_fits(
                        pending, bytes(cached_bytes), cached_ct
                    ):
                        fname = pending
                    else:
                        fname = ""
            cached["file_name"] = fname
            if _is_real_user_upload_name(fname) and cached_bytes:
                try:
                    remember_upload_name_by_bytes(bytes(cached_bytes), fname)
                except Exception:
                    pass
        display_label = _display_label_for_upload(fname, bytes(cached_bytes), cached_ct)
        if display_label.lower() in ("attachment", "audio.bin", "image.png", "document.pdf", "unknown", "file.bin"):
            display_label = ""
        prepared.append({
            "file_label": display_label,
            "store_name": fname,
            "cached_bytes": bytes(cached_bytes),
            "cached_ct": cached_ct,
            "cache_uid": str(cached.get("cache_uid") or id(cached)),
            "cached": cached,
        })

    # One row per distinct file: same bytes collapse unless both carry different real names.
    unique_prep: list[dict] = []
    seen_fps: dict[str, set[str]] = {}
    for p in prepared:
        b = p.get("cached_bytes") or b""
        fp = _bytes_name_fingerprint(b)
        lbl = (p.get("store_name") or p.get("file_label") or "").strip()
        lbl_key = lbl.lower()
        real = bool(lbl_key) and _is_real_user_upload_name(lbl)
        if fp and fp in seen_fps and not p["cached"].get("declared_row"):
            names_for_fp = seen_fps[fp]
            if not real or lbl_key in names_for_fp or "" in names_for_fp:
                continue
        if fp:
            seen_fps.setdefault(fp, set()).add(lbl_key if real else "")
        unique_prep.append(p)
    if unique_prep:
        prepared = [p for p in unique_prep if _keep_logged_upload(p)]
        if not prepared and has_attach:
            # This Send does carry a file and these are the only bytes for it (a few bytes, no
            # extension). Dropping the row lost the capture and failed the Send as unread.
            prepared = [p for p in unique_prep if p.get("cached_bytes")]
        n_cached = len(prepared)

    def _scan_one(prep: dict) -> dict:
        label = (prep.get("store_name") or prep.get("file_label") or "attachment") or "attachment"
        extract_failed = False
        if not prep.get("cached_bytes") and (prep.get("cached") or {}).get("known_empty"):
            scanned = ""
            local_hit, local_name, local_action, excerpt, upload_images = False, "", "", "", []
            scan_evaluated, scan_eval_error = True, ""
        elif not prep.get("cached_bytes"):
            # Name seen in the Send body but its bytes were never captured: say so in the
            # log instead of showing a clean "Allowed" for a file nobody read.
            print(f"[Gateway Proxy WARNING] FILE not checked (bytes not captured) | {domain} | {label}")
            scanned = f"[UNSCANNED:{label}] file content not captured"
            local_hit, local_name, local_action, excerpt, upload_images = False, "", "", scanned[:500], []
            scan_evaluated, scan_eval_error = False, "file content not captured - not checked"
            extract_failed = True
        else:
            try:
                scanned, local_hit, local_name, local_action, excerpt, upload_images, scan_evaluated, scan_eval_error = _scan_upload_for_rules(
                    prep["cached_bytes"],
                    prep["cached_ct"],
                    raw_text or "",
                    prep["store_name"],
                    prep["cached"],
                    platform=platform,
                    domain=domain,
                    client_ip=client_ip,
                    url=url,
                    method=method,
                    # Local extract + regex only here — optional AI-bot calls below.
                    skip_backend=True,
                    extra_context="",
                )
            except Exception as scan_err:
                # One bad file must not abort prediction for the other files in this Send.
                print(f"[Gateway Proxy WARNING] FILE scan failed | {domain} | {label} | {scan_err}")
                scanned, local_hit, local_name, local_action, excerpt, upload_images = "", False, "", "", "", []
                scan_evaluated, scan_eval_error = False, f"scan failed: {str(scan_err)[:200]}"
                extract_failed = True
            # Bytes present but nothing came back (upload-time extract raced, failed or was
            # restarted): read the whole file again here, once, with no size or page limit.
            if not (scanned or "").strip() and prep.get("cached_bytes"):
                print(f"[Gateway Proxy] FILE re-extract on Send | {domain} | {label} | reason={scan_eval_error or 'empty'}")
                try:
                    _again = extract_upload_text_for_rules(
                        bytes(prep["cached_bytes"]), prep["cached_ct"], "", prep["store_name"] or label
                    ) or ""
                except Exception as _re_err:
                    print(f"[Gateway Proxy WARNING] FILE re-extract failed | {domain} | {label} | {_re_err}")
                    _again = ""
                if _again.strip():
                    _c = prep.get("cached")
                    if isinstance(_c, dict):
                        _c["extracted_text"] = _again
                        _c.pop("_extract_evt", None)
                        _c.pop("_wake_evt", None)
                    try:
                        scanned, local_hit, local_name, local_action, excerpt, upload_images, scan_evaluated, scan_eval_error = _scan_upload_for_rules(
                            prep["cached_bytes"],
                            prep["cached_ct"],
                            raw_text or "",
                            prep["store_name"],
                            _c if isinstance(_c, dict) else {"extracted_text": _again},
                            platform=platform,
                            domain=domain,
                            client_ip=client_ip,
                            url=url,
                            method=method,
                            skip_backend=True,
                            extra_context="",
                        )
                        extract_failed = False
                    except Exception as _re_scan:
                        print(f"[Gateway Proxy WARNING] FILE re-scan failed | {domain} | {label} | {_re_scan}")
            # Bytes present but extract empty → never silent blank (rules/log must see marker).
            if not (scanned or "").strip():
                scanned = f"[UNSCANNED:{label}|bytes:{len(prep.get('cached_bytes') or b'')}] no extractable text"
                excerpt = scanned[:500]
                extract_failed = True
                if not scan_eval_error:
                    scan_eval_error = "empty extract"
        return {
            "file_label": prep["file_label"],
            "store_name": prep["store_name"],
            "cached_bytes": prep["cached_bytes"],
            "cached_ct": prep["cached_ct"],
            "scanned": scanned or "",
            "excerpt": excerpt or "",
            "upload_images": upload_images or [],
            "rule_hit": bool(local_hit),
            "rule_name": local_name or "",
            "rule_action": (local_action or "").upper(),
            "scan_evaluated": bool(scan_evaluated),
            "scan_eval_error": scan_eval_error or "",
            # Blocked at its first match while the rest is still being read in the background.
            "partial_text": bool(scanned) and (prep.get("cached") or {}).get("_early_text") == scanned,
            "cache_uid": prep["cache_uid"],
            "cached": prep.get("cached"),
            "file_id": str(((prep.get("cached") or {}).get("file_id") or "")).strip(),
            "extract_failed": bool(extract_failed),
        }

    def _fail_row(prep: dict, err: str) -> dict:
        """Never silently drop a file from a multi-file Send — always emit a scannable fail marker."""
        label = (prep.get("file_label") or prep.get("store_name") or "attachment")
        marker = f"[UNSCANNED:{label}] extract/scan failed: {str(err)[:160]}"
        return {
            "file_label": prep.get("file_label") or label,
            "store_name": prep.get("store_name") or label,
            "cached_bytes": prep.get("cached_bytes") or b"",
            "cached_ct": prep.get("cached_ct") or "",
            "scanned": marker,
            "excerpt": marker[:500],
            "upload_images": [],
            "rule_hit": False,
            "rule_name": "",
            "rule_action": "",
            "scan_evaluated": False,
            "scan_eval_error": str(err)[:200],
            "cache_uid": prep.get("cache_uid") or "",
            "cached": prep.get("cached"),
            "file_id": str(((prep.get("cached") or {}).get("file_id") or "")).strip(),
            "extract_failed": True,
        }

    file_rows: list[dict] = []
    if len(prepared) <= 1:
        file_rows = []
        for p in prepared:
            try:
                file_rows.append(_scan_one(p))
            except Exception as e:
                file_rows.append(_fail_row(p, e))
    else:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        try:
            workers = bulk_extract_workers(len(prepared), floor=4, ceiling=64)
        except Exception:
            workers = min(16, max(4, len(prepared)))
        print(f"[Gateway Proxy] FILE bulk extract | files={len(prepared)} | workers={workers}")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_scan_one, p): idx for idx, p in enumerate(prepared)}
            ordered: list = [None] * len(prepared)
            for fut in as_completed(futs):
                idx = futs[fut]
                try:
                    ordered[idx] = fut.result()
                except Exception as e:
                    ordered[idx] = _fail_row(prepared[idx], e)
            # Never drop a slot — fill any residual None with fail marker
            file_rows = []
            for idx, r in enumerate(ordered):
                if r is None:
                    file_rows.append(_fail_row(prepared[idx], "scan returned empty"))
                else:
                    file_rows.append(r)
        if len(file_rows) != len(prepared):
            print(
                f"[Gateway Proxy WARNING] FILE bulk row count mismatch "
                f"rows={len(file_rows)} prepared={len(prepared)} | {domain}"
            )

    try:
        # The files in THIS Send are what is in the composer now — older upload
        # verdicts (files the user removed) must not stop a later Send in the EXE.
        import hashlib
        _live = {str(r.get("cache_uid") or "") for r in file_rows} | {
            hashlib.sha256(bytes(r.get("cached_bytes") or b"")).hexdigest()
            for r in file_rows if r.get("cached_bytes")
        }
        _dom_keep = (domain or "").strip().lower()
        _rw_upload_verdicts(lambda items: [
            i for i in items
            if str(i.get("domain") or "") != _dom_keep
            or str(i.get("uid") or "") in _live
            or str(i.get("sha256") or "") in _live
        ])
    except Exception:
        pass
    if caption and (_looks_like_file_syntax(caption) or _caption_echoes_uploaded_file(caption, file_rows)):
        print(f"[Gateway Proxy] FILE CAPTION dropped (file body) | {caption[:60]!r}")
        caption = ""

    # Optional AI bot pass on combined extract (skip if regex-only).
    plat = (platform or domain or "Browser AI").strip()
    dom = (domain or host or "").strip()
    # Ollama ON: the backend looks for the same Guard Rules by meaning, file by file.
    need_bot = is_ollama_inspection_enabled(dom)
    any_local_block = any(
        r.get("rule_hit") and (r.get("rule_action") or "").upper() == "BLOCK" for r in file_rows
    )
    if need_bot:  # Ollama ON: asked even when a pattern already blocked, its verdict is final
        # One AI-bot verdict PER FILE. The old single call joined every file and cut at
        # 40k chars, so later files never reached the bot, and its one verdict was stamped
        # on every file (clean files showed Blocked, risky late files passed).

        def _bot_one(r: dict) -> None:
            text = (r.get("scanned") or "").strip()
            imgs: list[str] = []
            for img in (r.get("upload_images") or []):
                if img and img not in imgs:
                    imgs.append(img)
                if len(imgs) >= _MULTI_FILE_VISION_MAX:
                    break
            if not text and not imgs:
                return
            # The whole file text goes in one call: the backend checks all of it with the
            # patterns, and Ollama's "clear" only overrules a match in text Ollama read.
            chunks = [text]
            for ci, chunk in enumerate(chunks):
                try:
                    allowed, rt, action, _, _, eval_err = send_to_backend(
                        plat,
                        dom,
                        chunk,
                        client_ip,
                        url,
                        method or "POST",
                        upload_images=(imgs or None) if ci == 0 else None,
                        evaluation_only=True,
                        extracted_text=chunk,
                    )
                except Exception as e:
                    print(f"[Gateway Proxy] file bot scan failed (allowed) | {r.get('store_name') or 'attachment'} | {e}")
                    return
                is_rule_backend = (not allowed) or (action or "").upper() in ("BLOCK", "BLOCKED", "REDACT", "REDACTED", "WARN", "WARNED")
                if not (is_rule_backend or not eval_err):
                    continue
                if not eval_err:  # Ollama ON: the backend's verdict on this file is final
                    act_b = (action or ("Blocked" if not allowed else "Allowed")).upper()
                    act_b = {"BLOCKED": "BLOCK", "REDACTED": "REDACT", "WARNED": "WARN"}.get(act_b, act_b)
                    hit_b = act_b in ("BLOCK", "REDACT", "WARN") or not allowed
                    r["rule_hit"], r["rule_name"], r["rule_action"] = hit_b, (rt or "") if hit_b else "", act_b if hit_b else ""
                    r["scan_evaluated"] = True
                    if hit_b:
                        return
                    continue
                hit, name, act = _merge_file_scan_backend(
                    bool(r.get("rule_hit")),
                    r.get("rule_name") or "",
                    (r.get("rule_action") or "").upper(),
                    allowed,
                    rt or "AI Guard Bot Policy",
                    action or ("Blocked" if not allowed else "Allowed"),
                )
                r["rule_hit"] = bool(hit)
                r["rule_name"] = name or ""
                r["rule_action"] = (act or "").upper()
                r["scan_evaluated"] = True
                if (r["rule_action"] or "") == "BLOCK":
                    return  # strongest verdict reached; no need to scan further chunks

        bot_rows = [r for r in file_rows if (r.get("scanned") or "").strip() or r.get("upload_images")]
        if len(bot_rows) <= 1:
            for r in bot_rows:
                _bot_one(r)
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(4, len(bot_rows))) as pool:
                for _f in [pool.submit(_bot_one, r) for r in bot_rows]:
                    try:
                        _f.result()
                    except Exception as e:
                        print(f"[Gateway Proxy] file bot scan failed (allowed): {e}")

    cap_hit = False
    cap_name = ""
    cap_action = ""
    if caption:
        cap_hit, cap_name, cap_action = match_guard_rules_on_text(caption)
        cap_action = (cap_action or "").upper()
        if cap_action == "ALERT":
            cap_action = "WARN"
        # Caption AI bot only when bots configured and caption not already BLOCK.
        if (
            not (cap_hit and cap_action == "BLOCK")
            and need_bot
            and not any_local_block
        ):
            try:
                allowed, rt, action, _, _, eval_err = send_to_backend(
                    plat,
                    dom,
                    caption[:40_000],
                    client_ip,
                    url,
                    method or "POST",
                    evaluation_only=True,
                )
                is_rule_backend = (not allowed) or (action or "").upper() in ("BLOCK", "BLOCKED", "REDACT", "REDACTED", "WARN", "WARNED")
                if is_rule_backend or not eval_err:
                    cap_hit, cap_name, cap_action = _merge_file_scan_backend(
                        cap_hit, cap_name, cap_action, allowed, rt or "AI Guard Bot Policy", action or ("Blocked" if not allowed else "Allowed"),
                    )
                    cap_action = (cap_action or "").upper()
                    if cap_action == "ALERT":
                        cap_action = "WARN"
            except Exception as e:
                print(f"[Gateway Proxy] caption rule scan failed (allowed): {e}")

    any_file_blocked = any(
        r.get("rule_hit") and (r.get("rule_action") or "").upper() == "BLOCK"
        for r in file_rows
    )
    caption_blocked = bool(cap_hit and cap_action == "BLOCK")

    blocking_rule = ""
    for r in file_rows:
        if r.get("rule_hit") and (r.get("rule_action") or "").upper() == "BLOCK":
            blocking_rule = r.get("rule_name") or "Guard Rule (file content)"
            break
    if not blocking_rule and caption_blocked:
        blocking_rule = cap_name or "Guard Rule (prompt)"

    any_file_redacted = any(
        r.get("rule_hit") and (r.get("rule_action") or "").upper() in ("REDACT", "WARN")
        for r in file_rows
    )
    caption_redacted = bool(cap_hit and cap_action in ("REDACT", "WARN"))

    redact_rule = ""
    for r in file_rows:
        if r.get("rule_hit") and (r.get("rule_action") or "").upper() in ("REDACT", "WARN"):
            redact_rule = r.get("rule_name") or ""
            break
    if not redact_rule and caption_redacted:
        redact_rule = cap_name or ""

    should_block = False
    block_msg = ""
    redact_notice = ""

    # ── Per-file Send filter (FULL STOP) ────────────────────────────────────
    # ANY Blocked or Redacted file → block the ENTIRE Send (prompt + other files).
    # User must remove those files and Send again. Warn + Allowed only may proceed.
    excluded_hashes: dict = {}
    excluded_names = _send_excluded_names(domain, hashes_out=excluded_hashes)
    # Earlier Send drops are matched by EXACT name (the extension already sends the
    # site's rename aliases explicitly) or by identical content (sha256). Never by a
    # loose alias key: "x(6).docx" -> "x.docx" made a clean new upload inherit the
    # Blocked verdict of an older, different file with the same base name.
    dropped_rows: list[dict] = []
    for r in file_rows:
        key = (r.get("store_name") or r.get("file_label") or "").strip().lower()
        act_r = (r.get("rule_action") or "").upper()
        row_sha = ""
        rb = r.get("cached_bytes") or b""
        if excluded_hashes and isinstance(rb, (bytes, bytearray)) and len(rb) >= 32:
            try:
                import hashlib

                row_sha = hashlib.sha256(bytes(rb)).hexdigest()
            except Exception:
                row_sha = ""
        pre = bool(key) and key in excluded_names
        if pre and row_sha:
            known_sha = excluded_hashes.get("name:" + key) or ""
            if known_sha and known_sha != row_sha:
                # Same name, different bytes → a new file; judge it on its own content.
                pre = False
        if not pre and row_sha and row_sha in excluded_hashes:
            pre = True
            if key:
                excluded_names[key] = excluded_hashes[row_sha]
        scan_err = str(r.get("scan_eval_error") or "").strip()
        no_bytes = not r.get("cached_bytes")
        # Unchecked / unextracted file must never ride as Allowed — fail-closed VF.
        if scan_err or no_bytes:
            r["_drop"] = True
            r["_drop_pre_logged"] = False
            r["_drop_verdict"] = "Verification Failed"
            r["rule_name"] = r.get("rule_name") or "File Verification Failed"
            dropped_rows.append(r)
            continue
        if pre or (r.get("rule_hit") and act_r in ("BLOCK", "REDACT")):
            r["_drop"] = True
            r["_drop_pre_logged"] = pre
            pre_v = (excluded_names.get(key) or "").lower()
            r["_drop_verdict"] = "Redacted" if (act_r == "REDACT" or pre_v.startswith("redact")) else "Blocked"
            dropped_rows.append(r)
    kept_rows = [r for r in file_rows if not r.get("_drop")]
    dropped_names = [
        (r.get("file_label") or r.get("store_name") or "").strip() for r in dropped_rows
    ]
    dropped_names = [n for n in dropped_names if n]
    if rewrite_out is not None:
        rewrite_out["dropped"] = [
            {"name": (r.get("file_label") or r.get("store_name") or "").strip(), "verdict": r.get("_drop_verdict") or "Blocked"}
            for r in dropped_rows
        ]

    if block_all or caption_blocked:
        should_block = True
        if block_all:
            block_msg = base_upload_msg
        else:
            violating_fnames = [f for f in dropped_names if _is_real_user_upload_name(f)]
            # The Guard Rule's own block message, exactly — a generic sentence only when the rule has none.
            try:
                from config_caches_rules import rule_block_message as _rule_block_message
                _rule_msg = _rule_block_message(blocking_rule)
            except Exception:
                _rule_msg = ""
            if _rule_msg:
                block_msg = _rule_msg
            elif violating_fnames:
                f_str = ", ".join(f"'{fn}'" for fn in violating_fnames)
                block_msg = f"Prompt and file(s) {f_str} contain restricted content ({blocking_rule}). Request blocked by security policy."
            else:
                block_msg = f"Prompt contains restricted content ({blocking_rule}). Request blocked by security policy."
    elif dropped_rows:
        # Full stop — do not strip-and-send the rest. Spell out Blocked vs Redacted vs held.
        should_block = True
        blocked_n = [
            (r.get("store_name") or r.get("file_label") or "").strip()
            for r in dropped_rows
            if (r.get("_drop_verdict") or "").lower().startswith("block")
        ]
        redacted_n = [
            (r.get("store_name") or r.get("file_label") or "").strip()
            for r in dropped_rows
            if (r.get("_drop_verdict") or "").lower().startswith("redact")
        ]
        vf_n = [
            (r.get("store_name") or r.get("file_label") or "").strip()
            for r in dropped_rows
            if (r.get("_drop_verdict") or "").lower().startswith("verification")
        ]
        blocked_n = [n for n in blocked_n if n]
        redacted_n = [n for n in redacted_n if n]
        vf_n = [n for n in vf_n if n]
        held_n = [
            (r.get("store_name") or r.get("file_label") or "").strip()
            for r in kept_rows
        ]
        held_n = [n for n in held_n if n]
        block_msg = format_file_send_full_stop_message(
            blocked=blocked_n,
            redacted=redacted_n,
            verification_failed=vf_n,
            held=held_n,
            fallback_names=dropped_names,
        )
        detail = " | ".join(
            p
            for p in (
                f"blocked={len(blocked_n)}" if blocked_n else "",
                f"redacted={len(redacted_n)}" if redacted_n else "",
                f"vf={len(vf_n)}" if vf_n else "",
                f"held={len(held_n)}" if held_n else "",
            )
            if p
        ) or "attachment"
        print(f"[Gateway Proxy] FILE SEND FULL STOP | {domain} | {detail} | kept_unused={len(kept_rows)}")
    if not should_block and (caption_redacted or any(
        r.get("rule_hit") and (r.get("rule_action") or "").upper() in ("WARN", "ALERT") for r in kept_rows
    )):
        redact_notice = _redact_notice_for_rule(redact_rule)

    n_files = len(file_rows)
    # Prompt Logs format: realname.pdf -- typed caption  (Claude-style, all Targets)
    if caption:
        c_clean = caption.strip()
        if (
            not looks_like_user_prompt(c_clean)
            or _is_chat_metadata_token(c_clean)
            or _UUID_LIKE_RE.search(c_clean)
            or (c_clean.startswith("$") and (len(c_clean) >= 12 or "-" in c_clean))
            or _looks_like_filename_only(c_clean)
            or _is_opaque_wire_blob(c_clean)
        ):
            caption = ""
    caption_bit = caption

    for idx, row in enumerate(file_rows):
        if row.get("_drop_pre_logged") and not block_all and not caption_blocked:
            # Extension / desktop agent already logged this not-sent file — no duplicate row.
            continue
        if " -- $" in row.get("file_label", ""):
            row["file_label"] = row["file_label"].split(" -- $", 1)[0].strip()
        voice = _upload_is_voice(row["file_label"], row["cached_ct"], row["cached_bytes"])
        row_text = (row.get("scanned") or "").strip()
        row_imgs = row.get("upload_images") or []
        row_hit = bool(row.get("rule_hit"))
        row_act = (row.get("rule_action") or "").upper()
        row_name = (row.get("rule_name") or "").strip()
        row_eval = bool(row.get("scan_evaluated"))
        row_err = str(row.get("scan_eval_error") or "")

        this_scan_guard = _file_scan_guard_metadata(
            row_text,
            row_imgs,
            row_hit,
            row_name,
            row_act,
            scan_evaluated=row_eval,
            scan_eval_error=row_err,
        )
        this_scan_guard["multi_file_count"] = n_files
        this_scan_guard["multi_file_index"] = idx + 1
        if n_files > 1 and should_block:
            # Site blocked the whole Send even if this particular file row is Allowed.
            this_scan_guard["multi_file_send_blocked"] = True
            if blocking_rule:
                this_scan_guard["multi_file_send_block_rule"] = blocking_rule
        if caption:
            this_scan_guard["user_caption"] = caption[:500]

        if block_all:
            file_is_blocked = True
            file_status = "Blocked (Block Upload)"
            file_reason = "Block Upload"
            dedupe_type = "block-all"
        elif row.get("_drop") and not caption_blocked:
            # Per-file Send filter: this file is NOT sent (Blocked / Redact / VF).
            verdict = row.get("_drop_verdict") or "Blocked"
            file_is_blocked = True
            if str(verdict).lower().startswith("verification"):
                file_status = "Verification Failed - not sent"
                file_reason = "File Verification Failed"
                this_scan_guard["scan_guard_decided"] = True
                this_scan_guard["scan_guard_action"] = "Verification Failed"
                this_scan_guard["action"] = "Verification Failed"
                this_scan_guard["status"] = file_status
                this_scan_guard["is_blocked"] = True
            else:
                file_status = f"{verdict} - not sent ({row_name or 'policy'})"
                file_reason = row_name or "Guard Rule (file content)"
                if verdict == "Redacted":
                    file_reason = f"{file_reason} - Redact (file not sent)"
                    # Prompt Log shows "Redacted" (still not sent) instead of "Blocked".
                    this_scan_guard["action"] = "Redacted"
                    this_scan_guard["status"] = f"Redacted - not sent ({row_name or 'policy'})"
            dedupe_type = f"drop|{file_reason}"
        elif caption_blocked:
            file_is_blocked = True
            file_status = f"Blocked ({blocking_rule or cap_name or 'Guard Rule (prompt)'})"
            file_reason = blocking_rule or cap_name or "Guard Rule (prompt)"
            dedupe_type = f"block|{file_reason}"
            this_scan_guard["scan_guard_decided"] = True
            this_scan_guard["scan_guard_action"] = "Blocked"
            this_scan_guard["scan_rule_triggered"] = file_reason
        elif should_block:
            # Sibling file blocked the Send — THIS file was clean but NOT sent.
            # Held ≠ Warned: no WARN rule matched, so do not fake Warned / warn toast.
            file_is_blocked = False
            file_status = "Allowed (held - not sent)"
            file_reason = ""
            dedupe_type = "held"
            this_scan_guard["scan_guard_decided"] = True
            this_scan_guard["scan_guard_action"] = "Held"
            this_scan_guard["action"] = "Held"
            this_scan_guard["status"] = file_status
            this_scan_guard["is_warned"] = False
            this_scan_guard["scan_rule_triggered"] = ""
            this_scan_guard["multi_file_send_blocked"] = True
            if blocking_rule:
                this_scan_guard["multi_file_send_block_rule"] = blocking_rule
        elif row.get("_masked_copy"):
            # Masked copy made by the extension: sent, logged as Redacted.
            file_is_blocked = False
            file_status = f"Redacted - masked copy sent ({row_name or redact_rule or 'policy'})"
            file_reason = ""
            dedupe_type = f"masked|{row_name}"
            this_scan_guard["action"] = "Redacted"
            this_scan_guard["status"] = file_status
        elif caption_redacted:
            file_is_blocked = False
            file_status = f"Redacted ({redact_rule or cap_name or 'policy'})"
            file_reason = ""
            dedupe_type = f"redact|{redact_rule}"
        elif row_hit and row_act in ("WARN", "ALERT"):
            file_is_blocked = False
            file_status = f"Warned ({row_name or 'policy'})"
            file_reason = ""
            dedupe_type = f"warn|{row_name}"
        else:
            file_is_blocked = False
            file_status = "Allowed"
            file_reason = ""
            dedupe_type = "allowed"
            this_scan_guard["scan_guard_decided"] = True
            this_scan_guard["scan_guard_action"] = "Allowed"
            this_scan_guard["scan_rule_triggered"] = ""

        # One Prompt Log row per file of ONE Send: "name(i/n) -- typed prompt".
        # The typed prompt rides on every file row, so no separate caption row is written.
        prompt_log = _user_prompt_log_text(
            voice=voice,
            file_label=row.get("store_name") or row["file_label"],
            caption=caption_bit or "",
            index=idx + 1,
            total=n_files,
        )

        dedupe_key = f"upload-send-{dedupe_type}|{row['cache_uid']}"
        if is_duplicate_event(domain, dedupe_key, ttl=BLOCK_DEDUPE_TTL, mark=False):
            continue

        print(
            f"[Gateway Proxy] FILE SEND LOG | {client_ip} -> {host} | {row['file_label']} | "
            f"verdict={file_status} (is_blocked={file_is_blocked}) | multi={idx + 1}/{n_files}"
        )

        # Extension often Allowed text-only before MitM finishes PDF extract. File Warn/Redact
        # must still toast — do not rely on in-page UI that never saw the content hit.
        # Held siblings (FULL STOP) must never toast as Warned — only real WARN/ALERT hits.
        _is_held_sibling = (
            (this_scan_guard.get("action") or "").strip() == "Held"
            or (this_scan_guard.get("scan_guard_action") or "").strip() == "Held"
            or (
                bool(this_scan_guard.get("multi_file_send_blocked"))
                and "held" in (file_status or "").lower()
            )
        )
        if not _is_held_sibling and (
            (row_hit and row_act in ("WARN", "ALERT"))
            or (not file_is_blocked and "Warned (" in (file_status or ""))
        ):
            try:
                _notify_warn_redact(
                    host or domain,
                    "Warned",
                    row_name or "policy",
                    "",
                    prompt=(caption_bit or "").strip() or (prompt_log or ""),
                )
            except Exception:
                pass
        elif (row_hit and row_act == "REDACT" and not file_is_blocked) or (
            "Redacted" in (file_status or "") and not file_is_blocked
        ):
            try:
                _notify_warn_redact(
                    host or domain,
                    "Redacted",
                    row_name or redact_rule or "policy",
                    "",
                    prompt=(caption_bit or "").strip() or (prompt_log or ""),
                )
            except Exception:
                pass

        def _post_row(
            *,
            _prompt_log=prompt_log,
            _store_name=row.get("store_name") or row["file_label"],
            _blocked=file_is_blocked,
            _reason=file_reason,
            _bytes=row["cached_bytes"],
            _ct=row["cached_ct"],
            _text=row_text,
            _imgs=row_imgs,
            _sg=this_scan_guard,
            _dedupe=dedupe_key,
            _label=row["file_label"],
            _cached=row.get("cached"),
            _partial=bool(row.get("partial_text")),
            _row_id=f"{idx + 1}/{n_files}",
        ) -> None:
            import hashlib as _hl

            _file_row_id = _hl.sha256(f"{GATEWAY_AGENT_ID}|{domain}|{_dedupe}|{_row_id}".encode()).hexdigest()[:32]
            # Only a repeat of THIS request is dropped. Name + content was not enough: the same
            # file sent to another site, or in the next Send, within 1.5 s lost its row.
            _send_key = (_cached or {}).get("send_key") if isinstance(_cached, dict) else ""
            if not _claim_file_row_post(f"{domain}|{_send_key}|{_row_id}" if _send_key else _file_row_id, False):
                return
            if _partial:
                _sg = {**(_sg or {}), "file_text_partial": True}
            # The server keeps one row per ID, so a re-post can never add or merge a file.
            _sg["file_row_id"] = _file_row_id

            def _post() -> bool:
                _reply: dict = {}
                ok = post_upload_intercept(
                    platform=platform,
                    prompt=_prompt_log,
                    client_ip=client_ip,
                    domain=domain,
                    url=url,
                    method=method,
                    file_name=_store_name,
                    is_blocked=_blocked,
                    blocked_reason=_reason,
                    raw_bytes=_bytes,
                    content_type=_ct,
                    extracted_text=_text,
                    upload_images=_imgs,
                    scan_guard=_sg,
                    reply=_reply,
                )
                if ok and _partial and isinstance(_cached, dict):
                    # Own thread: a long read must not occupy one of the few log-post workers.
                    threading.Thread(
                        target=_post_rest_of_file_text, args=(_cached, _reply.get("log_id") or "", _label),
                        daemon=True, name="gateway-file-log-rest",
                    ).start()
                return ok

            try:
                ok = _post()
                if ok:
                    mark_duplicate_event(domain, _dedupe)
                else:
                    _sg["file_row_repost"] = True
                    _retry_file_post_later(_post, _label)
            except Exception as e:
                print(f"[Gateway Proxy WARNING] File log async failed | {_label}: {e}")

        # File rows post immediately (caption is no longer merged into the file row).
        _coalesce_file_log(
            domain,
            row["file_label"],
            has_caption=True,
            is_blocked=file_is_blocked,
            post=_post_row,
        )

    # Typed note with NO file rows (caption-only Send): its own row. With file rows the note is
    # already on each "name(i/n) -- prompt" row, so a second row would duplicate the Send.
    if caption_bit and looks_like_user_prompt(caption_bit) and not file_rows:
        # Caption rides the same Send: full-stop → caption was not delivered either.
        cap_blocked = bool(should_block or caption_blocked)
        cap_action = (
            "Blocked" if cap_blocked else ("Redacted" if caption_redacted else "Allowed")
        )
        cap_reason = (blocking_rule or cap_name or "Send stopped") if cap_blocked else ""
        cap_meta = {
            "domain": domain,
            "url": url,
            "method": method,
            "is_blocked": cap_blocked,
            "phase": "caption",
            "user_caption": caption_bit[:500],
            "scan_guard_decided": True,
            "scan_guard_action": cap_action,
            "action": cap_action,
            "status": (
                f"Blocked ({cap_reason})" if cap_blocked else (
                    f"Redacted ({redact_rule or cap_name or 'policy'})"
                    if caption_redacted
                    else "Allowed"
                )
            ),
            **_agent_metadata_fields(),
        }
        try:
            from extract_office_backend import classify_client_monitor

            _cap_app = classify_client_monitor(domain) == "app"
            cap_meta["monitor"] = "app" if _cap_app else "browser"
            cap_meta["source"] = "desktop_app" if _cap_app else "proxy"
        except Exception:
            pass
        if cap_reason:
            cap_meta["blocked_reason"] = cap_reason
            cap_meta["scan_rule_triggered"] = cap_reason
        if caption_redacted and not cap_blocked:
            cap_meta["is_redacted"] = True
        try:
            payload_json = json.dumps({
                "platform": platform,
                "prompt": caption_bit[:4000],
                "client_ip": client_ip,
                **_agent_wire_fields(),
                "upload_images": [],
                "metadata": cap_meta,
            }).encode("utf-8")
            posted = False
            if GATEWAY_BACKEND_URL:
                req = urllib.request.Request(
                    f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/intercept",
                    data=payload_json,
                    headers=_backend_headers({"Content-Type": "application/json"}),
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=4) as resp:
                    posted = 200 <= getattr(resp, "status", 200) < 300
            print(
                f"[Gateway Proxy] CAPTION LOG (separate) | {domain} | {cap_action} | "
                f"posted={posted} | {caption_bit[:60]!r}",
                flush=True,
            )
        except Exception as exc:
            print(f"[Gateway Proxy WARNING] Caption log failed: {exc}", flush=True)

    if should_block:
        violating_names = []
        if block_all or caption_blocked:
            violating_names = [
                (r.get("file_label") or r.get("store_name") or "").strip()
                for r in file_rows
            ]
        elif dropped_rows:
            violating_names = list(dropped_names)

        remember_file_send_block(
            domain,
            names=[vn for vn in violating_names if vn],
            ids=(
                _extract_file_ids_from_chat(raw_text or "")
                if (caption_blocked or block_all)
                else _dropped_upload_ids(dropped_rows, raw_text or "")
            ),
            message=block_msg,
        )

        # Re-cache safe files so that if user removes the violating file and retries,
        # the safe file's cached bytes remain immediately available for evaluation!
        safe_rows = [r for r in file_rows if not r.get("_drop")]
        for sr in safe_rows:
            c_entry = sr.get("cached")
            if c_entry and isinstance(c_entry, dict):
                try:
                    cache_upload_file(
                        domain,
                        file_name=sr.get("store_name") or sr.get("file_label") or c_entry.get("file_name") or "",
                        raw_bytes=c_entry.get("raw_bytes") or b"",
                        content_type=c_entry.get("content_type") or "",
                        upload_reason="retained_safe_file",
                        file_id=c_entry.get("file_id") or "",
                        extracted_text=sr.get("scanned") or c_entry.get("extracted_text") or "",
                    )
                except Exception:
                    pass
    else:
        try:
            from uploads_detect import clear_domain_upload_caches
            clear_domain_upload_caches(domain, keep_other_chats=True)
        except Exception:
            pass
    return should_block, block_msg, redact_notice, n_files, bool(caption) or n_files > 0


def _dropped_upload_ids(dropped_rows: list[dict], raw_text: str) -> list[str]:
    """Upload ids of the Blocked/Redacted files in this Send (cache id, else the Send body's
    attachment entry with that name). Ids are unique per upload, so a later NEW upload —
    even with the same name — is always judged fresh on its own bytes."""
    ids: list[str] = []
    names: set[str] = set()
    for r in dropped_rows:
        c = r.get("cached") if isinstance(r.get("cached"), dict) else {}
        fid = str((c or {}).get("file_id") or "").strip()
        if fid:
            ids.append(fid)
        else:
            n = (r.get("file_label") or r.get("store_name") or "").strip().lower()
            if n:
                names.add(n)
    if names and raw_text:
        try:
            data = json.loads(raw_text)
        except Exception:
            data = None

        def _walk(o, depth: int = 0) -> None:
            if depth > 8:
                return
            if isinstance(o, dict):
                nm = str(o.get("name") or o.get("file_name") or o.get("filename") or "").strip().lower()
                fid = str(o.get("id") or o.get("file_id") or o.get("fileId") or "").strip()
                if nm in names and fid and len(fid) >= 6:
                    ids.append(fid)
                for v in o.values():
                    if isinstance(v, (dict, list)):
                        _walk(v, depth + 1)
            elif isinstance(o, list):
                for v in o:
                    _walk(v, depth + 1)

        if data is not None:
            _walk(data)
    return list(dict.fromkeys(ids))


def _extract_file_send_user_caption(
    raw_text: str,
    content_type: str = "",
    host: str = "",
    url: str = "",
) -> str:
    """
    Pull the short typed chat text that accompanies a file Send (Claude/Gemini/ChatGPT).
    Must not return PDF/doc dumps or filename-only tokens.
    """
    # ChatGPT multimodal JSON keys often get scraped as "captions" (e.g. asset_pointer).
    _WIRE_CAPTION_REJECT = frozenset({
        "asset_pointer", "content_type", "file_id", "mime_type", "multimodal_text",
        "text", "parts", "author", "role", "user", "assistant", "system", "tool",
        "image_asset_pointer", "audio_asset_pointer", "file", "files", "attachments",
        "sediment", "name", "size", "width", "height", "id", "type", "model",
    })

    candidates: list[str] = []

    def _accept(got: str) -> None:
        t = (got or "").strip()
        if not t or len(t) > 50_000:
            return
        low = t.lower()
        if low in _WIRE_CAPTION_REJECT:
            return
        if "/contrib_service" in low or "contrib_service" in low or "/contrib/" in low:
            return
        if low in ("@ upload_attachment", "@upload_attachment", "upload_attachment") or low.startswith(("@ upload_attachment", "@upload_attachment", "upload_attachment")):
            return
        if re.fullmatch(r"(?:gemini|gpt|claude|llama|mistral)[-\d\.]+[a-z0-9\-]*", low):
            return
        if any(m in low for m in ("openxmlformats", "wordprocessingml", "spreadsheetml", "presentationml", "2fvnd.")):
            return
        if low.endswith("_pointer") or low.endswith("_id") or low.endswith("_type"):
            return
        if re.fullmatch(r"[a-z][a-z0-9_]{2,40}", low) and "_" in low:
            return  # snake_case schema keys, not typed chat
        if not looks_like_user_prompt(t):
            return
        if _is_chat_metadata_token(t):
            return
        if _UUID_LIKE_RE.search(t):
            return
        if t.startswith("$") and (re.search(r"[0-9a-fA-F]{4,}", t) or "-" in t):
            return
        if _looks_like_document_body_dump(t):
            return
        if _looks_like_filename_only(t):
            return
        if _is_google_wire_blob(t) or _is_opaque_wire_blob(t):
            return
        if t.startswith(("[null,", '[[["', '{"type":', '{"counters":', "[FILE UPLOAD", "[VOICE UPLOAD")):
            return
        # Prefer short captions; still allow longer typed instructions with a file.
        candidates.append(t)

    try:
        from_body = extract_prompt_universal(
            (raw_text or "").encode("utf-8", errors="ignore"),
            content_type or "",
            host,
            url,
        )
        if from_body:
            _accept(from_body)
    except Exception:
        pass

    body = raw_text or ""
    # Claude / Anthropic: {"type":"text","text":"..."}
    for m in re.finditer(
        r'"type"\s*:\s*"text"\s*,\s*"text"\s*:\s*"((?:[^"\\]|\\.)*)"',
        body,
    ):
        try:
            _accept(json.loads(f'"{m.group(1)}"'))
        except Exception:
            _accept(m.group(1).replace("\\n", "\n").replace('\\"', '"'))
    # Alternate order: "text":"...","type":"text"
    for m in re.finditer(
        r'"text"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"type"\s*:\s*"text"',
        body,
    ):
        try:
            _accept(json.loads(f'"{m.group(1)}"'))
        except Exception:
            _accept(m.group(1).replace("\\n", "\n").replace('\\"', '"'))
    # Gemini / Google: parts[].text (skip huge blobs)
    for m in re.finditer(r'"text"\s*:\s*"((?:[^"\\]|\\.){1,2000})"', body):
        try:
            t = json.loads(f'"{m.group(1)}"')
        except Exception:
            t = m.group(1).replace("\\n", "\n").replace('\\"', '"')
        if len((t or "").strip()) <= 2000:
            _accept(t or "")
    # ChatGPT parts that are a bare number: "parts":[9080808782] or "parts":["9080"]
    for m in re.finditer(r'"parts"\s*:\s*\[\s*(-?\d+(?:\.\d+)?)', body):
        _accept(m.group(1))
    for m in re.finditer(r'"parts"\s*:\s*\[[^\]]{0,8000}?"(\d{1,32})"', body):
        _accept(m.group(1))
    # ChatGPT parts: "parts":["hello"]
    for m in re.finditer(
        r'"content_type"\s*:\s*"text"\s*,\s*"parts"\s*:\s*\[\s*"((?:[^"\\]|\\.)*)"',
        body,
    ):
        try:
            _accept(json.loads(f'"{m.group(1)}"'))
        except Exception:
            _accept(m.group(1))
    # ChatGPT reverse order: "parts":["hello"],"content_type":"text"
    for m in re.finditer(
        r'"parts"\s*:\s*\[\s*"((?:[^"\\]|\\.)*)"\s*\]\s*,\s*"content_type"\s*:\s*"text"',
        body,
    ):
        try:
            _accept(json.loads(f'"{m.group(1)}"'))
        except Exception:
            _accept(m.group(1))
    # ChatGPT multimodal_text: parts may mix file objects + a trailing string caption
    for m in re.finditer(
        r'"content_type"\s*:\s*"multimodal_text"\s*,\s*"parts"\s*:\s*\[([\s\S]{0,80000}?)\]',
        body,
        re.I,
    ):
        block = m.group(1) or ""
        for sm in re.finditer(r'"((?:[^"\\]|\\.){1,2000})"', block):
            try:
                t = json.loads(f'"{sm.group(1)}"')
            except Exception:
                t = sm.group(1).replace("\\n", "\n").replace('\\"', '"')
            t = (t or "").strip()
            # Skip file ids / pointers / mime junk / JSON key names
            if not t or t.startswith(("file-", "sediment://", "file-service://", "http")):
                continue
            if t.lower() in (
                "asset_pointer", "image_asset_pointer", "audio_asset_pointer",
                "content_type", "file_id", "mime_type", "multimodal_text",
            ):
                continue
            if "." in t and len(t) < 180 and re.search(r"\.[A-Za-z0-9]{2,5}$", t):
                continue  # filename-looking token
            if looks_like_user_prompt(t):
                _accept(t)
    # Loose ChatGPT author:user parts string after a file part
    for m in re.finditer(
        r'"author"\s*:\s*\{\s*"role"\s*:\s*"user"[\s\S]{0,4000}?"parts"\s*:\s*\[[\s\S]{0,20000}?"((?:[^"\\]|\\.){1,2000})"',
        body,
        re.I,
    ):
        try:
            t = json.loads(f'"{m.group(1)}"')
        except Exception:
            t = m.group(1)
        if looks_like_user_prompt(t or ""):
            _accept(t or "")
    # ChatGPT conversation create: top-level "messages" with string part after file_id
    for m in re.finditer(
        r'"role"\s*:\s*"user"[\s\S]{0,12000}?"parts"\s*:\s*\[[\s\S]{0,40000}?\]\s*,\s*"content_type"\s*:\s*"(?:text|multimodal_text)"',
        body,
        re.I,
    ):
        block = m.group(0) or ""
        for sm in re.finditer(r'"((?:[^"\\]|\\.){1,500})"', block):
            try:
                t = json.loads(f'"{sm.group(1)}"')
            except Exception:
                t = sm.group(1)
            t = (t or "").strip()
            if not t or len(t) > 500:
                continue
            if t.startswith(("file-", "sediment://", "file-service://", "http", "{", "[")):
                continue
            if "." in t and len(t) < 180 and re.search(r"\.[A-Za-z0-9]{2,5}$", t):
                continue
            if looks_like_user_prompt(t):
                _accept(t)
    # ChatGPT / Copilot: message string fields next to attachments
    for m in re.finditer(
        r'"(?:input_text|message|prompt|query|text|user_message|content)"\s*:\s*"((?:[^"\\]|\\.){1,2000})"',
        body,
        re.I,
    ):
        try:
            t = json.loads(f'"{m.group(1)}"')
        except Exception:
            t = m.group(1).replace("\\n", "\n").replace('\\"', '"')
        if looks_like_user_prompt(t or ""):
            _accept(t or "")
    # Copilot event / messages parts: {"text":"hiii"} inside event payloads
    for m in re.finditer(
        r'"role"\s*:\s*"user"[\s\S]{0,8000}?"(?:text|content)"\s*:\s*"((?:[^"\\]|\\.){1,2000})"',
        body,
        re.I,
    ):
        try:
            t = json.loads(f'"{m.group(1)}"')
        except Exception:
            t = m.group(1)
        if looks_like_user_prompt(t or ""):
            _accept(t or "")

    if not candidates:
        return ""
    # The first candidate is the extracted user message. A typed number or symbol
    # string must not lose to a longer field scraped from the same request.
    primary = candidates[0].strip()
    if primary.isdigit() or _is_typed_numeric_prompt(primary) or _is_symbol_prompt(primary):
        return primary
    for c in candidates:
        s = (c or "").strip()
        if s.isdigit() or _is_typed_numeric_prompt(s):
            return s
    if primary and looks_like_user_prompt(primary) and len(primary) <= 500 and not _looks_like_document_body_dump(primary):
        return primary
    short = [c for c in candidates if len(c) <= 500]
    pool = short or candidates
    pool.sort(key=lambda s: (len(s), candidates.index(s)))
    return pool[0].strip()


def _keep_logged_upload(prep: dict) -> bool:
    """Predict every uploaded file. Type and filename do not decide this."""
    raw = prep.get("cached_bytes") or b""
    if isinstance(raw, (bytes, bytearray)) and len(raw) >= 32:
        return True
    name = (prep.get("store_name") or prep.get("file_label") or "").strip()
    return _is_real_user_upload_name(name)


def _user_prompt_log_text(*, voice: bool = False, file_label: str = "", caption: str = "", index: int = 1, total: int = 1) -> str:
    """Prompt Log text. Uniform across all AI domains: name -- prompt, name(1/2) -- prompt, voice."""
    cap = (caption or "").strip()
    if cap:
        cap_l = cap.lower()
        if (
            "/contrib_service" in cap_l
            or "contrib_service" in cap_l
            or "/contrib/" in cap_l
            or cap_l in ("@ upload_attachment", "@upload_attachment", "upload_attachment")
            or cap_l.startswith(("@ upload_attachment", "@upload_attachment", "upload_attachment"))
            or re.fullmatch(r"(?:gemini|gpt|claude|llama|mistral)[-\d\.]+[a-z0-9\-]*", cap_l)
            or any(m in cap_l for m in ("openxmlformats", "wordprocessingml", "spreadsheetml", "presentationml", "2fvnd."))
        ):
            cap = ""
        # Empty file Send: drop JSON crumbs like "]}," so Prompt Log shows filename only.
        if cap and not looks_like_user_prompt(cap):
            cap = ""
    if voice:
        return f"voice -- {cap}" if cap else "voice"
    name = (file_label or "").strip()
    if not _is_real_user_upload_name(name):
        name = ""
    if (not name or name.lower() in ("file", "attachment", "document", "image")) and cap:
        m = re.search(r'\b([A-Za-z0-9_\-\.]{1,60}\.(?:pdf|docx?|xlsx?|csv|txt|png|jpe?g|pptx?|json|py|zip))\b', cap, re.I)
        if m:
            candidate_fn = m.group(1).strip()
            if _is_real_user_upload_name(candidate_fn):
                name = candidate_fn
    if not name or not _is_real_user_upload_name(name):
        name = "file"
    if total > 1:
        name = f"{name}({index}/{total})"
    # Prompt Logs: one row per file as "prompt (filename)". Never a separate prompt-only
    # row when files exist (caller must skip caption-only when file_rows is non-empty).
    return f"{cap} ({name})" if cap else name


def _upload_is_voice(file_name: str = "", content_type: str = "", raw_bytes: bytes = b"") -> bool:
    if _looks_like_audio(raw_bytes or b"", content_type, file_name):
        return True
    fn = (file_name or "").lower()
    return fn.endswith((".wav", ".mp3", ".m4a", ".ogg", ".webm", ".flac", ".aac", ".opus", ".wma"))


def _invent_upload_log_name(raw_bytes: bytes | None, content_type: str = "", file_name: str = "") -> str:
    """When site omits filename, still log a stable type-based label (never blank)."""
    if _is_real_user_upload_name(file_name):
        return (file_name or "").strip()
    raw = raw_bytes if isinstance(raw_bytes, (bytes, bytearray)) else b""
    try:
        from uploads_detect import _sniff_upload_content_type
        from extract_office_backend import _classify_upload_kind
        ct = _sniff_upload_content_type(bytes(raw), file_name or "", content_type)
        kind = _classify_upload_kind(bytes(raw), ct, file_name or "")
    except Exception:
        kind = ""
        ct = (content_type or "").lower()
    ext_map = {
        "pdf": "document.pdf",
        "docx": "document.docx",
        "xlsx": "spreadsheet.xlsx",
        "pptx": "presentation.pptx",
        "ole": "document.doc",
        "plain": "document.txt",
        "csv": "data.csv",
        "zip": "archive.zip",
        "tar": "archive.tar",
        "image": "image.png",
        "audio": "audio.wav",
        "video": "video.mp4",
        "rtf": "document.rtf",
        "html": "page.html",
        "odf": "document.odt",
        "binary": "file.bin",
    }
    if kind in ext_map:
        return ext_map[kind]
    if "pdf" in ct:
        return "document.pdf"
    if "csv" in ct:
        return "data.csv"
    if "zip" in ct:
        return "archive.zip"
    if raw and len(raw) >= 32:
        return "attachment.bin"
    return ""


def post_upload_intercept(
    *,
    platform: str,
    prompt: str,
    client_ip: str,
    domain: str,
    url: str,
    method: str,
    file_name: str = "",
    is_blocked: bool = False,
    blocked_reason: str = "",
    raw_bytes: bytes | None = None,
    content_type: str = "",
    extracted_text: str = "",
    upload_images: list[str] | None = None,
    scan_guard: dict | None = None,
    reply: dict | None = None,
) -> bool:
    """
    Log file event on Send. reply (if given) receives the server's log_id.
    Always posts filename + extracted text (permanent in Prompt Logs).
    Also attaches file bytes (when present, capped) so backend can temp-store
    for ~10 minutes of View/Download, then auto-delete the file only.
    """
    platform = target_platform_name(platform, domain)
    # A slow database can take over 4s per row. Only background posts may wait that out; an
    # inline post is holding the user's Send.
    row_timeout = 30 if threading.current_thread().name.startswith("gateway-file-log") else 4
    if not _is_real_user_upload_name(file_name):
        file_name = _invent_upload_log_name(raw_bytes, content_type, file_name)

    safe_name = (file_name or "").replace('"', "").replace("\r", "").replace("\n", "")

    if not is_blocked:
        try:
            from config_caches_rules import is_already_handled_by_extension
            if is_already_handled_by_extension(domain, prompt, file_name or safe_name):
                print(f"[Gateway Proxy] Extension already handled file upload for {domain} ({file_name or safe_name}). Skipping proxy duplicate log.")
                return True
        except Exception:
            pass

    if "[FILE UPLOAD] attachment" in prompt:
        prompt = prompt.replace("[FILE UPLOAD] attachment", f"[FILE UPLOAD] {safe_name}")
    _mark_file_logged(safe_name)
    try:
        from config_caches_rules import record_proxy_eval
        record_proxy_eval(domain, prompt, safe_name, is_blocked)
    except Exception:
        pass

    metadata = {
        "domain": domain,
        "url": url,
        "method": method,
        "is_blocked": bool(is_blocked),
        "upload_scan": True,
        "file_name": safe_name,
        **_agent_metadata_fields(),
    }
    # Which client sent it (chrome.exe → Browser, ChatGPT.exe → App). Without this the
    # backend defaulted every proxy file row to Monitor=Browser, even desktop-app Sends.
    try:
        from extract_office_backend import classify_client_monitor

        _is_app = classify_client_monitor(domain) == "app"
        metadata["monitor"] = "app" if _is_app else "browser"
        metadata["source"] = "desktop_app" if _is_app else "proxy"
    except Exception:
        pass
    if scan_guard:
        metadata.update(scan_guard)
    if blocked_reason:
        metadata["blocked_reason"] = blocked_reason
    ext = (extracted_text or "").strip()
    if ext:
        # Keep full extract for Prompt Log View (align with rule window — no 50k cut).
        metadata["extracted_text"] = ext
    if upload_images:
        metadata["upload_images"] = upload_images[:_MULTI_FILE_VISION_MAX]

    ctype = (content_type or "application/octet-stream").strip() or "application/octet-stream"

    # Prefer clean payload (multipart unwrap / PDF island) for View storage
    file_payload = b""
    file_ctype = ctype
    file_label = safe_name
    try:
        if raw_bytes and len(raw_bytes) >= 1:
            payload, sniffed_ct, sniffed_name = extract_upload_file_payload(
                raw_bytes, content_type, safe_name,
            )
            is_real_file = _is_real_user_upload_name(safe_name) or _has_any_file_extension(safe_name)
            if payload and (len(payload) >= 32 or (is_real_file and len(payload) >= 1)):
                file_payload = payload
                if sniffed_ct:
                    file_ctype = sniffed_ct
                if (
                    sniffed_name
                    and (_is_fake_upload_name(file_label) or not _is_real_user_upload_name(file_label))
                    and _is_real_user_upload_name(sniffed_name)
                ):
                    file_label = sniffed_name.replace('"', "").replace("\r", "").replace("\n", "")
            else:
                # Raw body if it does not look like chat JSON metadata
                sample = raw_bytes[:64].lstrip()
                if sample[:1] not in (b"{", b"[") or _name_can_hold_text(safe_name):
                    file_payload = raw_bytes
    except Exception as e:
        print(f"[Gateway Proxy] upload payload prepare failed (log without file): {e}")
        file_payload = b""

    # The check above already read the whole file. This only bounds the copy kept for View,
    # matching the server (browserAIAttachmentMaxBytes).
    max_attach = 4 << 30
    if len(file_payload) > max_attach:
        print(
            f"[Gateway Proxy] upload file too large for temp View store "
            f"({len(file_payload)} bytes) — logging name+extract only"
        )
        file_payload = b""

    try:
        boundary = f"----Gateway{int(time.time() * 1000)}"
        parts: list[bytes] = []

        def add_field(name: str, value: str) -> None:
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
            )

        add_field("platform", platform)
        add_field("prompt", prompt)
        add_field("client_ip", client_ip)
        add_field("agent_id", GATEWAY_AGENT_ID or "")
        add_field("agent_hostname", GATEWAY_AGENT_HOSTNAME or "")
        add_field("agent_type", GATEWAY_AGENT_TYPE or "endpoint")
        add_field("file_name", file_label)
        add_field("content_type", file_ctype)
        add_field("metadata", json.dumps(metadata))
        if file_payload:
            # Backend reads form file field "file" for 10-minute temp View storage
            hdr = (
                f"--{boundary}\r\n"
                f"Content-Disposition: form-data; name=\"file\"; filename=\"{file_label}\"\r\n"
                f"Content-Type: {file_ctype}\r\n\r\n"
            ).encode("utf-8")
            parts.append(hdr)
            parts.append(file_payload)
            parts.append(b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)
        candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
        for base in candidates:
            try:
                req = urllib.request.Request(
                    f"{base}/api/browser-ai/intercept-file",
                    data=body,
                    headers=_backend_headers({"Content-Type": f"multipart/form-data; boundary={boundary}"}),
                    method="POST",
                )
                if file_payload:
                    if _post_file_copy(req, len(body), reply=reply):
                        return True
                    continue
                with urllib.request.urlopen(req, timeout=row_timeout) as resp:
                    _remember_log_id(resp, reply)
                    if 200 <= getattr(resp, "status", 200) < 300:
                        return True
            except Exception:
                continue
    except Exception as e:
        print(f"[Gateway Proxy WARNING] intercept-file failed, falling back to JSON: {e}")

    try:
        payload_json = json.dumps({
            "platform": platform,
            "prompt": prompt,
            "client_ip": client_ip,
            **_agent_wire_fields(),
            "upload_images": upload_images or [],
            "metadata": metadata,
        }).encode("utf-8")
        candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
        for base in candidates:
            try:
                req = urllib.request.Request(
                    f"{base}/api/browser-ai/intercept",
                    data=payload_json,
                    headers=_backend_headers({"Content-Type": "application/json"}),
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=row_timeout) as resp:
                    _remember_log_id(resp, reply)
                    if 200 <= getattr(resp, "status", 200) < 300:
                        return True
            except Exception:
                continue
        return False
    except Exception as e:
        print(f"[Gateway Proxy WARNING] upload intercept JSON failed: {e}")
        return False


def _extract_pdf_pypdf(data: bytes) -> str:
    """PDF text via pypdf library."""
    if not data:
        return ""
    if b"%PDF" not in data[:1024] and not data.startswith(b"%PDF"):
        start = data.find(b"%PDF")
        if start < 0:
            return ""
        data = data[start:]
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data), strict=False)
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:
                pass
            try:
                _ = len(reader.pages)
            except Exception:
                return "[ENCRYPTED_FILE: Password-Protected PDF Document]"
        parts: list[str] = []
        for page in reader.pages:
            try:
                t = page.extract_text() or ""
            except Exception:
                t = ""
            if t.strip():
                parts.append(t)
        return "\n".join(parts).strip()
    except Exception:
        return ""


_PDF_SYNTAX_RE = re.compile(
    r"<<|>>|\b\d+ \d+ (?:R|obj)\b|^\s*(?:endobj|endstream|stream|xref|trailer|startxref)\b|^%|^\d{10} \d{5} [nf]"
    r"|^[\d.\s-]+$"
)


def _extract_pdf_regex(data: bytes) -> str:
    """PDF text via regex / printable runs (no pypdf) — includes UTF-16BE literal strings."""
    if not data:
        return ""
    if b"%PDF" not in data[:1024] and not data.startswith(b"%PDF"):
        start = data.find(b"%PDF")
        if start < 0:
            return ""
        data = data[start:]
    try:
        raw = data.decode("latin-1", errors="ignore")
    except Exception:
        return ""
    texts: list[str] = []

    # UTF-16BE string literals: (fee\xff\xfe... or <FEFF....> hex)
    for m in re.finditer(rb"\(\xfe\xff((?:\\.|[^\\\)]|\\\r?\n){2,})\)", data):
        try:
            body = m.group(1).replace(b"\\\n", b"").replace(b"\\\r", b"")
            body = re.sub(rb"\\([0-7]{1,3})", lambda mm: bytes([int(mm.group(1), 8) & 0xFF]), body)
            # Odd length pad
            if len(body) % 2:
                body = body + b"\x00"
            s = body.decode("utf-16-be", errors="ignore").strip()
            if len(s) >= 2:
                texts.append(s)
        except Exception:
            continue
    for m in re.finditer(rb"<((?:FEFF|feff)[0-9A-Fa-f\s]{4,})>", data):
        try:
            hx = re.sub(rb"\s+", b"", m.group(1))
            s = bytes.fromhex(hx.decode("ascii")).decode("utf-16-be", errors="ignore").strip()
            if len(s) >= 2:
                texts.append(s)
        except Exception:
            continue

    chunks = re.findall(r"\((?:\\.|[^\\)]){3,}\)|\[[^\]]{3,}\]", raw)
    for c in chunks:
        s = c.strip("()[]")
        s = s.replace("\\n", "\n").replace("\\r", "").replace("\\t", "\t")
        s = re.sub(r"\\[0-9]{3}", " ", s)
        s = re.sub(r"[^\x09\x0a\x0d\x20-\x7e\u00a0-\uffff]+", " ", s)
        if len(s.strip()) >= 3:
            texts.append(s.strip())
    for m in re.finditer(r"[ -~]{12,}", raw):
        texts.append(m.group(0))
    # File structure is not document text: "4 0 R", "<</Type/Catalog", xref rows, producer comments.
    texts = [t for t in texts if not _PDF_SYNTAX_RE.search(t)]
    # De-dupe while keeping order
    out: list[str] = []
    seen: set[str] = set()
    for t in texts:
        key = t[:120]
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return "\n".join(out)


def _normalize_pdf_bytes(data: bytes) -> bytes:
    """Return PDF payload bytes (direct or embedded in wrapper)."""
    if not data:
        return b""
    if data.startswith(b"%PDF-"):
        return data
    if b"%PDF" in data[:1024]:
        start = data.find(b"%PDF")
        if start >= 0:
            return data[start:]
    start = data.find(b"%PDF-")
    if start >= 0:
        return data[start:]
    return data


def _pdf_text_sufficient(text: str, min_chars: int = 40) -> bool:
    """True when PDF text layer looks usable (not empty/garbage)."""
    if not text:
        return False
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) < min_chars:
        return False
    printable = sum(1 for ch in compact if ch.isprintable())
    if printable / max(1, len(compact)) < 0.85:
        return False
    return _looks_like_real_text(compact)


def _looks_like_real_text(compact: str) -> bool:
    """Reject binary bytes decoded as text (JPEG/Flate streams in scanned PDFs).

    Real text: mostly letters/digits/spaces and real words. Binary junk: dense
    punctuation and Latin-1 noise ("!0*21/*.-4;K@48G9 ÿÛ C 'Q6.6QQQ").
    """
    sample = compact[:20000]
    if not sample:
        return False
    alnum_space = sum(1 for ch in sample if ch.isalnum() or ch.isspace())
    latin1_noise = sum(1 for ch in sample if "\x80" <= ch <= "\xff")
    words = re.findall(r"[^\W\d_]{3,}", sample)
    if alnum_space / len(sample) < 0.72:
        return False
    if latin1_noise / len(sample) > 0.08:
        return False
    return len(words) >= 3 and sum(len(w) for w in words) / len(sample) >= 0.30


def _extract_pdf_embedded_images_ocr(data: bytes, max_images: int = 10) -> str:
    """OCR embedded raster images inside a PDF (common for scanned documents)."""
    parts: list[str] = []
    for b64 in _extract_pdf_images(data, max_images=max_images):
        try:
            raw = base64.b64decode(b64)
        except Exception:
            continue
        t = _extract_image_windows_ocr(raw)
        if not (t or "").strip():
            t = _extract_image_tesseract(raw)
        if (t or "").strip():
            parts.append(t.strip())
    return "\n\n".join(parts)


_PYMUPDF_LOCK = None  # set below (shared across gateway + agent modules)


def _shared_mupdf_lock():
    """One process-wide lock for MuPDF + subprocess spawns.

    MuPDF is not thread-safe, and a fork() taken while another thread is inside MuPDF leaves the child with
    half-updated MuPDF state (crash report: "multi-threaded process forked ... crashed on child side of fork").
    So every PyMuPDF call and every subprocess spawn takes this same lock.
    """
    import builtins
    lk = getattr(builtins, "_YP_MUPDF_LOCK", None)
    if lk is None:
        lk = threading.RLock()
        setattr(builtins, "_YP_MUPDF_LOCK", lk)
    return lk


_PYMUPDF_LOCK = _shared_mupdf_lock()


def _install_spawn_lock():
    import subprocess
    if getattr(subprocess.Popen, "_yp_mupdf_locked", False):
        return
    _orig_init = subprocess.Popen.__init__

    def _locked_init(self, *a, **kw):
        with _PYMUPDF_LOCK:
            return _orig_init(self, *a, **kw)

    subprocess.Popen.__init__ = _locked_init
    subprocess.Popen._yp_mupdf_locked = True


_install_spawn_lock()


def _pymupdf_serialized(fn):
    """MuPDF is not thread-safe: concurrent parses from proxy worker threads can corrupt state and segfault."""
    import functools

    @functools.wraps(fn)
    def _wrapper(*a, **kw):
        with _PYMUPDF_LOCK:
            return fn(*a, **kw)

    return _wrapper


def _open_real_pdf(fitz, data: bytes):
    """Open bytes as a PDF with PyMuPDF; return None when the bytes are not a genuine PDF.

    MuPDF may open mislabeled data (zip/xps/epub/...) through another handler even with filetype="pdf". PDF-only
    APIs (embfile_names, xref_*, trailer access) on such a document dereference a NULL pdf_document and crash the
    whole process with SIGSEGV (asserts are stripped in optimized/frozen builds) — so reject them up front.
    """
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        return None  # not a PDF MuPDF can parse at all — caller treats as "no PDF text"
    try:
        if getattr(doc, "is_pdf", False) and not getattr(doc, "is_closed", False):
            return doc
    except Exception:
        pass
    try:
        doc.close()
    except Exception:
        pass
    return None


@_pymupdf_serialized
def _extract_pdf_pymupdf_ocr(data: bytes, max_pages: int | None = None) -> str:
    """Render ALL PDF pages (downscaled) and OCR — scanned PDFs without a text layer."""
    data = _normalize_pdf_bytes(data)
    if not data:
        return ""
    try:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
    except ImportError:
        return ""
    parts: list[str] = []
    doc = None
    _OCR_DIM = 1600
    _page_cap = int(max_pages) if max_pages is not None else int(_PDF_OCR_MAX_PAGES)
    try:
        doc = _open_real_pdf(fitz, data)
        if doc is None:
            return ""
        for i, page in enumerate(doc):
            if i >= _page_cap:
                break
            try:
                rect = page.rect
                long_edge = max(float(rect.width or 1), float(rect.height or 1))
                scale = min(1.5, _OCR_DIM / long_edge) if long_edge > 0 else 1.0
                pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                png = pix.tobytes("png")
            except Exception:
                continue
            t = _extract_image_windows_ocr(png)
            if not (t or "").strip():
                t = _extract_image_tesseract(png)
            if (t or "").strip():
                parts.append(t.strip())
    except Exception as e:
        print(f"[Gateway Proxy] PDF page OCR failed (allowed): {e}")
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass
    return "\n\n".join(parts)


def _extract_pdf_ocr(data: bytes, max_pages: int | None = None) -> str:
    """OCR fallback for scanned / low-text PDFs — all pages (same as smart path)."""
    data = _normalize_pdf_bytes(data)
    if not data:
        return ""
    _page_cap = int(max_pages) if max_pages is not None else int(_PDF_OCR_MAX_PAGES)
    rendered = _extract_pdf_pymupdf_ocr(data, max_pages=_page_cap)
    if _pdf_text_sufficient(rendered or ""):
        return rendered
    embedded = _extract_pdf_embedded_images_ocr(data, max_images=_page_cap)
    if rendered and embedded:
        return (embedded + "\n\n" + rendered)
    return (rendered or embedded or "")


_PDF_MAX_PAGES = 1 << 31
_PDF_OCR_MAX_PAGES = 1 << 31
_PDF_OCR_LONG_EDGE = 1800


def _pdf_extras_text(doc) -> str:
    """Annotations/comments, form-field values, metadata, bookmarks, link targets, attached files."""
    out: list[str] = []
    if not getattr(doc, "is_pdf", False) or getattr(doc, "is_closed", False):
        return ""
    try:
        md = doc.metadata or {}
        props = "; ".join(f"{k}={v}" for k, v in md.items() if v and k in ("title", "author", "subject", "keywords", "creator"))
        if props:
            out.append("[PDF PROPERTIES] " + props)
    except Exception:
        pass
    try:
        titles = [t[1] for t in (doc.get_toc(simple=True) or []) if len(t) > 1 and str(t[1]).strip()]
        if titles:
            out.append("[BOOKMARKS]\n" + "\n".join(titles))
    except Exception:
        pass
    notes: list[str] = []
    fields: list[str] = []
    links: list[str] = []
    seen_links: set[str] = set()
    try:
        for i, page in enumerate(doc):
            if i >= _PDF_MAX_PAGES:
                break
            try:
                for a in (page.annots() or []):
                    c = ((a.info or {}).get("content") or "").strip()
                    if c:
                        notes.append(c)
            except Exception:
                pass
            try:
                for w in (page.widgets() or []):
                    v = w.field_value
                    if v not in (None, "", False, "Off"):
                        fields.append(f"{w.field_name}: {v}")
            except Exception:
                pass
            try:
                for lk in page.get_links() or []:
                    u = (lk.get("uri") or "").strip()
                    if u and u not in seen_links and len(links) < 200:
                        seen_links.add(u)
                        links.append(u)
            except Exception:
                pass
    except Exception:
        pass
    if notes:
        out.append("[ANNOTATIONS]\n" + "\n".join(notes))
    if fields:
        out.append("[FORM FIELDS]\n" + "\n".join(fields))
    if links:
        out.append("[LINKS]\n" + "\n".join(links))
    try:
        depth = getattr(_ooxml_tls, "depth", 0)
        names = list(doc.embfile_names() or []) if depth < 2 else []
        for nm in names:
            try:
                raw = doc.embfile_get(nm)
            except Exception:
                continue
            _ooxml_tls.depth = depth + 1
            try:
                txt = _extract_text_from_file_bytes(raw, "", nm)
            except Exception:
                txt = ""
            finally:
                _ooxml_tls.depth = depth
            if (txt or "").strip():
                out.append(f"[ATTACHED:{nm}]\n{txt.strip()}")
    except Exception:
        pass
    return "\n".join(out)


def _extract_pdf_text_smart(data: bytes) -> str:
    """
    PDF: PyMuPDF text layer for EVERY page (up to 5000), per-page OCR only for pages with no/weak text or a large
    picture (mixed text+scanned PDFs, screenshots pasted into PDFs), OCR run in parallel; plus annotations, form
    fields, metadata, bookmarks, links and attached files.
    """
    data = _normalize_pdf_bytes(data)
    if not data:
        return ""
    fitz_t = ""
    try:
        import pymupdf as fitz

        n = 0
        texts: list[str] = []
        ocr_pool = None
        ocr_jobs: dict = {}  # page index -> Future
        extras = ""

        def _ocr_page(png: bytes) -> str:
            page_text = _ocr_image_bytes(png)
            report_extracted_text(page_text)
            return page_text

        # MuPDF section: holds the lock. Pages go to OCR as soon as they are drawn, but nothing here
        # WAITS for OCR: workers may spawn subprocesses (tesseract) that also need the lock, and
        # waiting on them while holding it would deadlock.
        with _PYMUPDF_LOCK:
            doc = _open_real_pdf(fitz, data)
            if doc is None:
                raise ValueError("not a genuine PDF (PyMuPDF opened it as another format)")
            if getattr(doc, "is_encrypted", False):
                try:
                    doc.authenticate("")
                except Exception:
                    pass
                if getattr(doc, "is_encrypted", False) and getattr(doc, "needs_pass", 0):
                    doc.close()
                    return "[ENCRYPTED_FILE: Password-Protected PDF Document]"
            n = min(len(doc), _PDF_MAX_PAGES)
            texts = [""] * n
            for i in range(n):
                page = doc[i]
                t = (page.get_text() or "").strip()
                texts[i] = t
                report_extracted_text(t)
                compact = len(re.sub(r"\s+", "", t))
                need_ocr = compact < 25
                if not need_ocr and compact < 800:
                    try:
                        need_ocr = any(
                            (im.get("width", 0) * im.get("height", 0)) >= 90_000
                            for im in (page.get_image_info() or [])
                        )
                    except Exception:
                        need_ocr = False
                if need_ocr and len(ocr_jobs) < _PDF_OCR_MAX_PAGES:
                    try:
                        rect = page.rect
                        long_edge = max(float(rect.width or 1), float(rect.height or 1))
                        scale = max(0.5, min(2.5, _PDF_OCR_LONG_EDGE / long_edge))
                        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                        if ocr_pool is None:
                            from concurrent.futures import ThreadPoolExecutor

                            ocr_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="pdf-ocr")
                        ocr_jobs[i] = ocr_pool.submit(with_extract_progress(_ocr_page), pix.tobytes("png"))
                    except Exception:
                        pass
            try:
                extras = _pdf_extras_text(doc)
            except Exception:
                extras = ""
            doc.close()
        ocr_text: dict[int, str] = {}
        for idx, job in ocr_jobs.items():
            txt = job.result()
            if txt:
                ocr_text[idx] = txt
        if ocr_pool is not None:
            ocr_pool.shutdown(wait=False)
        pieces: list[str] = []
        for i in range(n):
            if texts[i]:
                pieces.append(texts[i])
            if i in ocr_text:
                pieces.append(ocr_text[i])
        if extras.strip():
            pieces.append(extras)
        fitz_t = "\n".join(pieces).strip()
        if ocr_text:
            print(f"[Gateway Proxy] PDF per-page OCR | pages={len(ocr_text)}/{n}")
        if _pdf_text_sufficient(fitz_t) or ocr_text:
            return fitz_t
    except Exception:
        pass

    # 2. PyPDF fallback
    text = _extract_pdf_pypdf(data)
    if text.startswith("[ENCRYPTED_FILE"):
        return text
    if _pdf_text_sufficient(text):
        return text
    regex_t = _extract_pdf_regex(data)
    if _pdf_text_sufficient(regex_t):
        return regex_t
    ocr_t = _extract_pdf_ocr(data)
    if ocr_t.strip():
        print(f"[Gateway Proxy] PDF OCR extracted {len(ocr_t.strip())} chars (scanned/low-text PDF)")
        return ocr_t
    # Never return binary/Flate-stream junk from regex as "PDF text".
    for cand in (fitz_t, text, regex_t):
        if cand and _looks_like_real_text(re.sub(r"\s+", " ", cand).strip()):
            return cand
    return (ocr_t or "").strip()


def _pdf_sound_page_count(data: bytes) -> int:
    """Pages of an intact PDF; 0 when it is damaged (MuPDF had to rebuild it) or cannot be opened."""
    try:
        import pymupdf as fitz

        with _PYMUPDF_LOCK:
            doc = _open_real_pdf(fitz, _normalize_pdf_bytes(data))
            if doc is None:
                return 0
            try:
                return 0 if getattr(doc, "is_repaired", False) else len(doc)
            finally:
                doc.close()
    except Exception:
        return 0


def _extract_pdf_images(data: bytes, max_images: int = 10) -> list[str]:
    """Extract embedded images from PDF pages as base64 strings (in-memory only)."""
    if not data:
        return []
    if b"%PDF" not in data[:1024] and not data.startswith(b"%PDF"):
        start = data.find(b"%PDF")
        if start < 0:
            return []
        data = data[start:]
    out: list[str] = []
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data), strict=False)
        for page in reader.pages:
            if len(out) >= max_images:
                break
            images = getattr(page, "images", None)
            if not images:
                continue
            for img in images:
                if len(out) >= max_images:
                    break
                raw = getattr(img, "data", None)
                if raw and len(raw) >= 64:
                    out.append(base64.b64encode(raw).decode("ascii"))
    except Exception as e:
        print(f"[Gateway Proxy] pdf image extract failed (allowed): {e}")
    return out


def _extract_office_images(data: bytes, max_images: int = 10) -> list[str]:
    """Extract embedded images from docx/xlsx/pptx for LLaVA vision rules."""
    zdata = _office_zip_bytes(data)
    if not zdata:
        return []
    out: list[str] = []
    image_ext = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            for name in zf.namelist():
                if len(out) >= max_images:
                    break
                low = name.lower()
                if not (
                    low.startswith("word/media/")
                    or low.startswith("xl/media/")
                    or low.startswith("ppt/media/")
                ):
                    continue
                if not any(low.endswith(ext) for ext in image_ext):
                    continue
                raw = zf.read(name)
                if raw and len(raw) >= 64:
                    out.append(base64.b64encode(raw).decode("ascii"))
    except Exception as e:
        print(f"[Gateway Proxy] office image extract failed (allowed): {e}")
    return out


def _upload_images_for_vision(raw_bytes: bytes, content_type: str = "", file_name: str = "", max_images: int = 20) -> list[str]:
    """Build base64 image list from an upload for LLaVA vision rules."""
    if not raw_bytes:
        return []
    kind = _classify_upload_kind(raw_bytes, content_type, file_name)
    if kind == "image":
        return [base64.b64encode(raw_bytes).decode("ascii")]
    if kind == "pdf":
        return _extract_pdf_images(raw_bytes, max_images=max_images)
    if kind in ("docx", "xlsx", "pptx"):
        return _extract_office_images(raw_bytes, max_images=max_images)
    return []


def _xml_local(tag: str) -> str:
    if "}" in tag:
        tag = tag.rsplit("}", 1)[-1]
    if ":" in tag:
        tag = tag.split(":", 1)[-1]
    return tag


def _office_zip_bytes(data: bytes) -> bytes | None:
    """Return ZIP payload for OOXML (docx/xlsx/pptx), including multipart-wrapped bodies."""
    if not data:
        return None
    if data[:2] == b"PK":
        return data
    # Multipart / prefix noise: locate ZIP local-file header
    idx = data.find(b"PK\x03\x04")
    if idx >= 0 and idx < len(data) - 30:
        return data[idx:]
    return None


def _is_encrypted_office_document(data: bytes) -> bool:
    """True when Office file is password-protected/encrypted (stored in OLE compound wrapper)."""
    if not data or len(data) < 512:
        return False
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        head = data[:8192]
        if (
            b"EncryptedPackage" in head
            or b"EncryptionInfo" in head
            or b"E\x00n\x00c\x00r\x00y\x00p\x00t\x00e\x00d\x00P\x00a\x00c\x00k\x00a\x00g\x00e" in head
            or b"E\x00n\x00c\x00r\x00y\x00p\x00t\x00i\x00o\x00n\x00I\x00n\x00f\x00o" in head
        ):
            return True
    return False


_OOXML_IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic", ".heif")
_OOXML_EXTRA_PATTERNS = {
    "docx": (
        r"word/header\d*\.xml", r"word/footer\d*\.xml", r"word/footnotes\.xml", r"word/endnotes\.xml",
        r"word/comments\w*\.xml", r"word/glossary/document\.xml", r"word/charts/chart\d+\.xml",
        r"word/diagrams/data\d*\.xml",
    ),
    "pptx": (
        r"ppt/notesSlides/notesSlide\d+\.xml", r"ppt/comments/[\w\-]+\.xml", r"ppt/charts/chart\d+\.xml",
        r"ppt/diagrams/data\d*\.xml",
    ),
    "xlsx": (
        r"xl/comments\d*\.xml", r"xl/threadedComments/[\w\-]+\.xml", r"xl/drawings/drawing\d+\.xml",
        r"xl/charts/chart\d+\.xml", r"xl/diagrams/data\d*\.xml",
    ),
}
_ooxml_tls = threading.local()


def _extract_image_tesseract(data: bytes) -> str:
    """Local tesseract OCR for PDF page rasters / embedded images (file_policy path)."""
    if not data or len(data) < 32:
        return ""
    try:
        import pytesseract  # type: ignore
        from PIL import Image, ImageOps, ImageEnhance
    except Exception:
        return ""
    try:
        try:
            from extract_office_backend import _resolve_tesseract_cmd
        except Exception:
            _resolve_tesseract_cmd = None  # type: ignore
        _cmd = (_resolve_tesseract_cmd() if _resolve_tesseract_cmd else "") or ""
        if not _cmd:
            import shutil as _shutil
            for path in (
                [(_shutil.which("tesseract") or "")]
                + (
                    [
                        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                    ]
                    if sys.platform == "win32"
                    else ["/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract"]
                )
            ):
                if path and os.path.isfile(path):
                    _cmd = path
                    break
        if _cmd:
            pytesseract.pytesseract.tesseract_cmd = _cmd
        img = Image.open(io.BytesIO(data))
        img.load()
        try:
            img = ImageOps.autocontrast(img.convert("RGB"), cutoff=1)
            img = ImageEnhance.Sharpness(img).enhance(1.25)
        except Exception:
            img = img.convert("RGB")
        text = (pytesseract.image_to_string(img, config="--psm 6") or "").strip()
        if not text:
            text = (pytesseract.image_to_string(img) or "").strip()
        return text
    except Exception:
        return ""


def _extract_image_windows_ocr(data: bytes) -> str:
    """Delegate to extract_office_backend when available (Apple Vision / WinOCR)."""
    try:
        from extract_office_backend import _extract_image_windows_ocr as _win
        return (_win(data) or "").strip()
    except Exception:
        return ""


def _ocr_image_bytes(raw: bytes) -> str:
    """OCR one image: Apple Vision (Mac) / Windows.Media.Ocr (Windows) / tesseract. Never raises."""
    if not raw or len(raw) < 64:
        return ""
    for fn in (_extract_image_windows_ocr, _extract_image_tesseract):
        if fn is _extract_image_tesseract:
            try:
                from extract_office_backend import native_ocr_is_enough

                if native_ocr_is_enough():
                    break
            except Exception:
                pass
        try:
            t = fn(raw)
            if (t or "").strip():
                return t.strip()
        except Exception:
            continue
    return ""


def _natural_sort_key(s: str) -> list:
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)]


def _ooxml_para_text(root) -> str:
    """Paragraph-structured text (w:p / a:p) incl. tracked-deletion text; falls back to raw text nodes."""
    parts: list[str] = []
    for el in root.iter():
        if _xml_local(el.tag) != "p":
            continue
        bits: list[str] = []
        for node in el.iter():
            loc = _xml_local(node.tag)
            if loc in ("t", "delText") and node.text:
                bits.append(node.text)
            elif loc == "tab":
                bits.append("\t")
            elif loc in ("br", "cr"):
                bits.append("\n")
        line = "".join(bits).strip()
        if line:
            parts.append(line)
    if not parts:
        for el in root.iter():
            if _xml_local(el.tag) in ("t", "delText", "text") and (el.text or "").strip():
                parts.append(el.text.strip())
    return "\n".join(parts)


def _ooxml_chart_text(root) -> str:
    vals: list[str] = []
    for el in root.iter():
        if _xml_local(el.tag) in ("v", "t") and (el.text or "").strip():
            vals.append(el.text.strip())
    return "\n".join(vals)


def _ooxml_props_text(zf) -> str:
    """Title/author/subject/keywords/company/custom properties (DLP-relevant metadata)."""
    out: list[str] = []
    for name in ("docProps/core.xml", "docProps/app.xml", "docProps/custom.xml"):
        try:
            root = ET.fromstring(zf.read(name))
        except Exception:
            continue
        for el in root.iter():
            loc = _xml_local(el.tag)
            txt = (el.text or "").strip()
            if txt and len(txt) >= 2 and loc not in ("created", "modified", "lastPrinted", "TotalTime", "Pages",
                                                      "Words", "Characters", "Application", "AppVersion", "DocSecurity",
                                                      "Lines", "Paragraphs", "CharactersWithSpaces", "Template",
                                                      "TitlesOfParts", "HeadingPairs", "i4", "vector"):
                out.append(f"{loc}: {txt}")
    return ("[DOC PROPERTIES]\n" + "\n".join(out)) if out else ""


def _ooxml_links_text(zf) -> str:
    """External hyperlink targets (URLs can carry secrets / tokens / internal hosts)."""
    links: list[str] = []
    seen: set[str] = set()
    for name in zf.namelist():
        if not name.lower().endswith(".rels"):
            continue
        try:
            root = ET.fromstring(zf.read(name))
        except Exception:
            continue
        for rel in root:
            if (rel.attrib.get("TargetMode") or "").lower() != "external":
                continue
            tgt = (rel.attrib.get("Target") or "").strip()
            if tgt and tgt not in seen:
                seen.add(tgt)
                links.append(tgt)
            if len(links) >= 300:
                break
    return ("[LINKS]\n" + "\n".join(links)) if links else ""


def _ooxml_media_ocr_text(zf, max_images: int = 1 << 31) -> str:
    """OCR images embedded in the package (screenshots pasted into Word / Excel / PowerPoint)."""
    cands: list[tuple[str, bytes]] = []
    for name in zf.namelist():
        low = name.lower()
        if not ("/media/" in low or low.startswith("data/")) or not low.endswith(_OOXML_IMG_EXT):
            continue
        try:
            info = zf.getinfo(name)
            if info.file_size < 4000 or info.file_size > (1 << 40):
                continue
            cands.append((name, zf.read(name)))
        except Exception:
            continue
        if len(cands) >= max_images:
            break
    if not cands:
        return ""
    out: list[str] = []
    try:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(4, len(cands))) as pool:
            for (name, _raw), txt in zip(cands, pool.map(lambda c: _ocr_image_bytes(c[1]), cands)):
                if txt:
                    out.append(f"[IMAGE:{name.rsplit('/', 1)[-1]}]\n{txt}")
    except Exception:
        pass
    return "\n".join(out)


def _ooxml_embedded_text(zf, max_items: int = 1 << 31) -> str:
    """Embedded workbooks / documents / PDFs (OLE-embedded objects) — recurse once."""
    depth = getattr(_ooxml_tls, "depth", 0)
    if depth >= 2:
        return ""
    out: list[str] = []
    n = 0
    for name in zf.namelist():
        low = name.lower()
        if "/embeddings/" not in low or name.endswith("/"):
            continue
        try:
            info = zf.getinfo(name)
            if info.file_size < 64 or info.file_size > (1 << 40):
                continue
            raw = zf.read(name)
        except Exception:
            continue
        _ooxml_tls.depth = depth + 1
        try:
            txt = _extract_text_from_file_bytes(raw, "", name.rsplit("/", 1)[-1])
        except Exception:
            txt = ""
        finally:
            _ooxml_tls.depth = depth
        if (txt or "").strip():
            out.append(f"[EMBEDDED:{name.rsplit('/', 1)[-1]}]\n{txt.strip()}")
        n += 1
        if n >= max_items:
            break
    return "\n".join(out)


def _ooxml_extra_text(zf, kind: str) -> str:
    """Everything beyond the main body: headers/footers/footnotes/comments/notes/charts/shapes,
    metadata, hyperlinks, embedded objects and OCR of embedded pictures."""
    names = zf.namelist()
    chunks: list[str] = []
    pats = [re.compile("^" + p + "$", re.I) for p in _OOXML_EXTRA_PATTERNS.get(kind, ())]
    for name in sorted((n for n in names if any(p.match(n) for p in pats)), key=_natural_sort_key):
        try:
            root = ET.fromstring(zf.read(name))
        except Exception:
            continue
        txt = _ooxml_chart_text(root) if "/charts/" in name.lower() else _ooxml_para_text(root)
        if txt.strip():
            label = name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            chunks.append(f"[{label}]\n{txt.strip()}")
    for fn in (_ooxml_props_text, _ooxml_links_text, _ooxml_embedded_text, _ooxml_media_ocr_text):
        try:
            t = fn(zf)
            if t.strip():
                chunks.append(t.strip())
        except Exception as e:
            print(f"[Gateway Proxy] ooxml extra part skipped ({fn.__name__}): {e}")
    return "\n".join(chunks)


def _extract_docx_text(data: bytes) -> str:
    """.docx: body + headers/footers/footnotes/endnotes/comments/tracked deletions/charts + props, links, embedded, image OCR."""
    if _is_encrypted_office_document(data):
        return "[ENCRYPTED_FILE: Password-Protected Word Document]"
    zdata = _office_zip_bytes(data)
    if not zdata:
        return ""
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            if "word/document.xml" not in zf.namelist():
                return ""
            try:
                body = _ooxml_para_text(ET.fromstring(zf.read("word/document.xml")))
            except Exception:
                body = ""
            extra = _ooxml_extra_text(zf, "docx")
    except Exception:
        return ""
    return "\n".join(x for x in (body.strip(), extra.strip()) if x)


def _xlsx_num(v) -> str:
    """Numeric cell as full digits (Aadhaar/card/phone stored as numbers): never '4.5e+15'."""
    v = (v or "").strip()
    if not v:
        return ""
    if re.fullmatch(r"-?\d+(?:\.\d+)?[eE][+-]?\d+", v):
        try:
            import decimal

            return format(decimal.Decimal(format(float(v), ".15g")), "f")
        except Exception:
            return v
    return v


def _xlsx_shared_strings(zf) -> list[str]:
    out: list[str] = []
    try:
        fp = zf.open("xl/sharedStrings.xml")
    except KeyError:
        return out
    try:
        with fp:
            cur: list[str] = []
            in_phonetic = 0
            for ev, el in ET.iterparse(fp, events=("start", "end")):
                loc = _xml_local(el.tag)
                if ev == "start":
                    if loc == "rPh":
                        in_phonetic += 1
                    elif loc == "si":
                        cur = []
                else:
                    if loc == "t" and not in_phonetic and el.text:
                        cur.append(el.text)
                    elif loc == "rPh":
                        in_phonetic -= 1
                    elif loc == "si":
                        out.append("".join(cur))
                        el.clear()
    except Exception:
        pass
    return out


def _xlsx_sheet_targets(zf) -> list[tuple[str, str, str]]:
    """(sheet name, part path, state) in workbook order; falls back to numeric sheet files."""
    import posixpath

    names = set(zf.namelist())
    res: list[tuple[str, str, str]] = []
    try:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for r in ET.fromstring(zf.read("xl/_rels/workbook.xml.rels")):
                rels[r.attrib.get("Id", "")] = r.attrib.get("Target", "")
        for sh in wb.iter():
            if _xml_local(sh.tag) != "sheet":
                continue
            rid = next((v for k, v in sh.attrib.items() if k.endswith("}id") or k == "id"), "")
            tgt = rels.get(rid, "")
            if not tgt:
                continue
            path = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath("xl/" + tgt)
            if path in names and "/worksheets/" in path:
                res.append((sh.attrib.get("name", ""), path, (sh.attrib.get("state") or "visible").lower()))
    except Exception:
        res = []
    if not res:
        for n in sorted((n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)), key=_natural_sort_key):
            res.append((n.rsplit("/", 1)[-1], n, "visible"))
    return res


def _xlsx_sheet_rows(zf, path: str, shared: list[str], budget: int) -> list[str]:
    rows: list[str] = []
    cur: list[str] = []
    ctype = ""
    vtxt = None
    is_parts: list[str] = []
    in_is = False
    used = 0
    try:
        with zf.open(path) as fp:
            for ev, el in ET.iterparse(fp, events=("start", "end")):
                loc = _xml_local(el.tag)
                if ev == "start":
                    if loc == "c":
                        ctype = (el.attrib.get("t") or "").lower()
                        vtxt = None
                        is_parts = []
                    elif loc == "is":
                        in_is = True
                    elif loc == "row":
                        cur = []
                    continue
                if loc == "t" and in_is and el.text:
                    is_parts.append(el.text)
                elif loc == "v":
                    vtxt = el.text
                elif loc == "is":
                    in_is = False
                elif loc == "c":
                    val = ""
                    if ctype == "s":
                        try:
                            idx = int((vtxt or "").strip())
                            val = shared[idx] if 0 <= idx < len(shared) else ""
                        except Exception:
                            val = ""
                    elif ctype == "inlinestr":
                        val = "".join(is_parts)
                    elif ctype == "str":
                        val = vtxt or ""
                    elif ctype == "b":
                        val = "TRUE" if (vtxt or "").strip() == "1" else "FALSE"
                    elif ctype == "e":
                        val = ""
                    else:
                        val = _xlsx_num(vtxt)
                    val = val.strip()
                    if val:
                        cur.append(val)
                    el.clear()
                elif loc == "row":
                    if cur:
                        line = "\t".join(cur)
                        rows.append(line)
                        used += len(line) + 1
                    el.clear()
                    if used >= budget:
                        break
    except Exception as e:
        print(f"[Gateway Proxy] xlsx sheet stream failed ({path}): {e}")
    return rows


def _extract_xlsx_text(data: bytes) -> str:
    """.xlsx: every sheet (hidden too, streamed, no cell cap) + sheet names, defined names, comments, shapes, charts, props, links, embedded, image OCR."""
    if _is_encrypted_office_document(data):
        return "[ENCRYPTED_FILE: Password-Protected Excel Spreadsheet]"
    zdata = _office_zip_bytes(data)
    if not zdata:
        return ""
    out: list[str] = []
    total = 0
    cap = 1 << 40
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            names = zf.namelist()
            if not any(n.startswith("xl/") for n in names):
                return ""
            shared = _xlsx_shared_strings(zf)
            sheets = _xlsx_sheet_targets(zf)
            for sname, path, state in sheets:
                rows = _xlsx_sheet_rows(zf, path, shared, cap - total)
                label = f"[Sheet: {sname}{' (' + state + ')' if state != 'visible' else ''}]"
                out.append(label)
                out.extend(rows)
                total += len(label) + sum(len(r) + 1 for r in rows)
                if total >= cap:
                    break
            # A sheet part the workbook does not list is still inside the uploaded file.
            listed = {p for _n, p, _s in sheets}
            for path in names:
                if path.startswith("xl/worksheets/") and path.endswith(".xml") and "/_rels/" not in path and path not in listed:
                    rows = _xlsx_sheet_rows(zf, path, shared, cap - total)
                    if rows:
                        out.append(f"[Sheet: {path.rsplit('/', 1)[-1]} (not listed)]")
                        out.extend(rows)
            if not any(len(x) > 0 and not x.startswith("[Sheet:") for x in out) and shared:
                out.extend(s.strip() for s in shared if s and s.strip())  # unusual layouts: dump shared strings
            try:
                wb = ET.fromstring(zf.read("xl/workbook.xml"))
                dn = [(e.attrib.get("name", "") + "=" + (e.text or "").strip())
                      for e in wb.iter() if _xml_local(e.tag) == "definedName" and (e.text or "").strip()]
                if dn:
                    out.append("[DEFINED NAMES]\n" + "\n".join(dn))
            except Exception:
                pass
            extra = _ooxml_extra_text(zf, "xlsx")
            if extra.strip():
                out.append(extra)
    except Exception:
        return ""
    return "\n".join(out)[:cap]


def _extract_pptx_text(data: bytes) -> str:
    """.pptx: every slide (hidden too) + notes, comments, charts, SmartArt + props, links, embedded, image OCR."""
    if _is_encrypted_office_document(data):
        return "[ENCRYPTED_FILE: Password-Protected PowerPoint Presentation]"
    zdata = _office_zip_bytes(data)
    if not zdata:
        return ""
    parts: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            slides = sorted((n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=_natural_sort_key)
            if not slides:
                return ""
            for i, name in enumerate(slides, 1):
                try:
                    txt = _ooxml_para_text(ET.fromstring(zf.read(name)))
                except Exception:
                    continue
                if txt.strip():
                    parts.append(f"[Slide {i}]\n{txt.strip()}")
            extra = _ooxml_extra_text(zf, "pptx")
            if extra.strip():
                parts.append(extra)
    except Exception:
        return ""
    return "\n".join(parts)


def _looks_like_docx(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    if "wordprocessingml" in ct or fn.endswith(".docx"):
        return True
    zdata = _office_zip_bytes(data)
    if not zdata:
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            return "word/document.xml" in zf.namelist()
    except Exception:
        return False


def _looks_like_xlsx(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    if "spreadsheetml" in ct or fn.endswith(".xlsx") or fn.endswith(".xlsm"):
        return True
    zdata = _office_zip_bytes(data)
    if not zdata:
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            names = zf.namelist()
            return any(n.startswith("xl/") for n in names)
    except Exception:
        return False


def _looks_like_pptx(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    if "presentationml" in ct or fn.endswith(".pptx"):
        return True
    zdata = _office_zip_bytes(data)
    if not zdata:
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            return any(n.startswith("ppt/slides/") for n in zf.namelist())
    except Exception:
        return False


def _extract_office_text(data: bytes, content_type: str = "", file_name: str = "") -> str:
    """Best-effort OOXML text (Word / Excel / PowerPoint)."""
    if _looks_like_docx(data, content_type, file_name):
        t = _extract_docx_text(data)
        if t:
            return t
    if _looks_like_xlsx(data, content_type, file_name):
        t = _extract_xlsx_text(data)
        if t:
            return t
    if _looks_like_pptx(data, content_type, file_name):
        t = _extract_pptx_text(data)
        if t:
            return t
    # Unknown ZIP: try all
    if data[:2] == b"PK" or b"PK\x03\x04" in data[:8192]:
        for fn in (_extract_docx_text, _extract_xlsx_text, _extract_pptx_text):
            try:
                t = fn(data)
            except Exception:
                t = ""
            if t:
                return t
    return ""


def _looks_like_ole(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    """True for legacy OLE Compound File binary Office (.doc/.xls/.ppt)."""
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    # Careful: str.endswith(".doc") is also true for ".docx"
    if fn.endswith((".docx", ".xlsx", ".pptx", ".docm", ".xlsm", ".pptm")):
        return False
    if fn.endswith((".doc", ".xls", ".ppt", ".msg")):
        return True
    if any(x in ct for x in (
        "msword", "ms-excel", "ms-powerpoint", "application/vnd.ms-excel",
        "application/vnd.ms-powerpoint", "application/vnd.ms-office",
    )) and "openxmlformats" not in ct:
        # Content-type alone can lie (some clients send msword for docx) —
        # prefer magic bytes when present.
        if data and data[:2] == b"PK":
            return False
        if data and data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            return True
        if data and len(data) >= 8:
            return data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
        return True
    return bool(data) and data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _extract_binary_string_runs(data: bytes, *, min_chars: int = 4) -> str:
    """Harvest printable ASCII + UTF-16LE runs from binary office blobs (DLP-oriented)."""
    if not data:
        return ""
    blob = data
    parts: list[str] = []
    seen: set[str] = set()

    def add(s: str) -> None:
        s = re.sub(r"\s+", " ", (s or "").strip())
        if len(s) < min_chars:
            return
        key = s[:120].lower()
        if key in seen:
            return
        seen.add(key)
        parts.append(s)

    # ASCII printable runs
    for m in re.finditer(rb"[\x20-\x7e]{%d,}" % min_chars, blob):
        try:
            add(m.group(0).decode("ascii", errors="ignore"))
        except Exception:
            continue

    # UTF-16LE printable runs (common in .doc/.xls/.ppt)
    for m in re.finditer(rb"(?:[\x20-\x7e]\x00){%d,}" % min_chars, blob):
        add(m.group(0)[::2].decode("ascii", errors="ignore"))

    # Skip OLE/CFB structural noise tokens
    noise = (
        "root entry", "workbook", "worddocument", "powerpoint document",
        "summaryinformation", "documentsummaryinformation", "compobj",
        "1table", "0table", "data", "current user", "pictures",
    )
    cleaned = []
    for p in parts:
        low = p.lower()
        if low in noise or low.startswith(("_____", "objinfo", "workbook")):
            continue
        if re.fullmatch(r"[0-9A-Fa-f]{8,}", p):
            continue
        cleaned.append(p)
    return "\n".join(cleaned)


def _clean_office_control_chars(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\x07", "\t").replace("\x0b", "\n").replace("\x0c", "\n")
    s = re.sub(r"[\x00-\x08\x0e-\x1f\x7f\ufffe\uffff]", "", s)
    return s


def _ole_doc_text(ole) -> str:
    """Word 97-2003 .doc: read the real text through the piece table (CLX)."""
    wd = ole.openstream("WordDocument").read()
    if len(wd) < 0x01AA or struct.unpack_from("<H", wd, 0)[0] != 0xA5EC:
        return ""
    flags = struct.unpack_from("<H", wd, 0x0A)[0]
    tbl_name = "1Table" if (flags & 0x0200) else "0Table"
    if not ole.exists(tbl_name):
        tbl_name = "0Table" if tbl_name == "1Table" else "1Table"
    tbl = ole.openstream(tbl_name).read()
    # FibRgLw97: character counts of each document part (main, footnotes, headers, comments, ...).
    total_cp = 0
    for off in (0x4C, 0x50, 0x54, 0x58, 0x5C, 0x60, 0x64, 0x68):
        total_cp += struct.unpack_from("<i", wd, off)[0] if off + 4 <= len(wd) else 0
    fc_clx, lcb_clx = struct.unpack_from("<II", wd, 0x01A2)
    clx = tbl[fc_clx : fc_clx + lcb_clx]
    i = 0
    while i < len(clx) and clx[i] == 0x01:  # skip Prc (property modifiers)
        i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
    if i >= len(clx) or clx[i] != 0x02:
        return ""
    lcb = struct.unpack_from("<I", clx, i + 1)[0]
    plc = clx[i + 5 : i + 5 + lcb]
    n = (len(plc) - 4) // 12
    if n <= 0:
        return ""
    cps = struct.unpack_from("<%dI" % (n + 1), plc, 0)
    out: list[str] = []
    for k in range(n):
        fc_raw = struct.unpack_from("<I", plc, (n + 1) * 4 + k * 8 + 2)[0]
        cp_len = max(0, min(cps[k + 1], total_cp if total_cp > 0 else cps[k + 1]) - cps[k])
        if cp_len <= 0:
            continue
        if fc_raw & 0x40000000:
            start = (fc_raw & 0x3FFFFFFF) // 2
            out.append(wd[start : start + cp_len].decode("cp1252", errors="replace"))
        else:
            start = fc_raw
            out.append(wd[start : start + cp_len * 2].decode("utf-16-le", errors="replace"))
    return _clean_office_control_chars("".join(out))


def _ole_xls_text(data: bytes) -> str:
    """Excel 97-2003 .xls via xlrd (pure Python): every sheet, every non-empty cell."""
    import xlrd  # type: ignore

    book = xlrd.open_workbook(file_contents=data, on_demand=True)

    def _fmt(v) -> str:
        # Numbers must keep full digits (Aadhaar/card/phone stored as numeric cells): no "4.5e+15", no "2.0".
        if isinstance(v, float):
            return str(int(v)) if v.is_integer() and abs(v) < 1e18 else format(v, ".15g")
        return str(v).strip()

    lines: list[str] = []
    cells = 0
    for sh in book.sheets():
        lines.append(f"[Sheet: {sh.name}]")
        for r in range(sh.nrows):
            row = [_fmt(v) for v in sh.row_values(r) if _fmt(v) != ""]
            if row:
                lines.append("\t".join(row))
                cells += len(row)
            if cells > 2_000_000:
                break
        book.unload_sheet(sh.name)
    return "\n".join(lines)


def _ole_ppt_text(ole) -> str:
    """PowerPoint 97-2003 .ppt: walk records and collect TextChars / TextBytes / CString atoms."""
    ps = ole.openstream("PowerPoint Document").read()
    out: list[str] = []
    i = 0
    n = len(ps)
    guard = 0
    while i + 8 <= n and guard < 2_000_000:
        guard += 1
        ver_inst, rtype, rlen = struct.unpack_from("<HHI", ps, i)
        ver = ver_inst & 0x0F
        i += 8
        if ver == 0x0F:  # container: descend into children
            continue
        body = ps[i : i + rlen]
        if rtype == 0x0FA0:
            out.append(body.decode("utf-16-le", errors="replace"))
        elif rtype == 0x0FA8:
            out.append(body.decode("cp1252", errors="replace"))
        elif rtype == 0x0FBA:
            out.append(body.decode("utf-16-le", errors="replace"))
        i += rlen
    return _clean_office_control_chars("\n".join(t for t in out if t.strip()))


def _ole_msg_text(ole) -> str:
    """Outlook .msg: subject / sender / recipients / body from MAPI substreams."""
    wanted = {"0037": "Subject", "0C1A": "From", "0E04": "To", "0E03": "Cc", "1000": "Body", "1013": "HTML"}
    out: list[str] = []
    for ent in ole.listdir():
        if len(ent) != 1 or not ent[0].startswith("__substg1.0_"):
            continue
        tag = ent[0][12:]
        prop, typ = tag[:4].upper(), tag[4:].upper()
        if prop not in wanted or typ not in ("001F", "001E"):
            continue
        raw = ole.openstream(ent[0]).read()
        txt = raw.decode("utf-16-le", errors="replace") if typ == "001F" else raw.decode("cp1252", errors="replace")
        if txt.strip():
            out.append(f"{wanted[prop]}: {txt.strip()}")
    return _clean_office_control_chars("\n".join(out))


def _ole_structured_text(data: bytes) -> str:
    """Real parsers for legacy OLE Office. Returns '' when the type is not recognised/parsable."""
    try:
        import olefile  # type: ignore
    except Exception:
        return ""
    if not olefile.isOleFile(data):
        return ""
    ole = olefile.OleFileIO(io.BytesIO(data))
    try:
        parts: list[str] = []
        try:
            if ole.exists("WordDocument"):
                parts.append(_ole_doc_text(ole))
        except Exception as e:
            print(f"[Gateway Proxy] .doc structured extract failed: {e}")
        try:
            if ole.exists("Workbook") or ole.exists("Book"):
                parts.append(_ole_xls_text(data))
        except Exception as e:
            print(f"[Gateway Proxy] .xls structured extract failed: {e}")
        try:
            if ole.exists("PowerPoint Document"):
                parts.append(_ole_ppt_text(ole))
        except Exception as e:
            print(f"[Gateway Proxy] .ppt structured extract failed: {e}")
        try:
            if any(e and e[0].startswith("__substg1.0_") for e in ole.listdir()):
                parts.append(_ole_msg_text(ole))
        except Exception as e:
            print(f"[Gateway Proxy] .msg structured extract failed: {e}")
        return "\n".join(p for p in parts if p and p.strip())
    finally:
        try:
            ole.close()
        except Exception:
            pass


def _extract_ole_office_text(data: bytes, content_type: str = "", file_name: str = "") -> str:
    """Text from legacy .doc / .xls / .ppt / .msg (OLE CFB): real parsers first, string harvest as fallback."""
    if not data:
        return ""
    if _is_encrypted_office_document(data):
        return "[ENCRYPTED_FILE: Password-Protected Office Document]"
    try:
        if not _looks_like_ole(data, content_type, file_name) and data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            fn = (file_name or "").lower()
            if not fn.endswith((".doc", ".xls", ".ppt")):
                return ""
        try:
            structured = _ole_structured_text(data)
        except Exception as e:
            print(f"[Gateway Proxy] OLE structured extract failed, using string harvest: {e}")
            structured = ""
        if structured.strip():
            return structured
        return _extract_binary_string_runs(data, min_chars=4)
    except Exception as e:
        print(f"[Gateway Proxy] OLE office extract failed (allowed): {e}")
        return ""


def _looks_like_rtf(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    if fn.endswith(".rtf") or "rtf" in ct or "richtext" in ct:
        return True
    head = (data or b"")[:64].lstrip()
    return head.startswith(b"{\\rtf")


def _extract_rtf_text(data: bytes) -> str:
    """Strip RTF control words and keep readable text for Guard Rules."""
    if not data:
        return ""
    try:
        raw = data.decode("latin-1", errors="ignore")
    except Exception:
        return ""
    if "\\rtf" not in raw[:200].lower() and not raw.lstrip().startswith("{\\rtf"):
        return ""
    try:
        # Hex escapes \'hh
        def _hex_repl(m: re.Match) -> str:
            try:
                return chr(int(m.group(1), 16))
            except Exception:
                return ""

        text = re.sub(r"\\'([0-9a-fA-F]{2})", _hex_repl, raw)
        # Unicode \uN?
        def _u_repl(m: re.Match) -> str:
            try:
                n = int(m.group(1))
                if n < 0:
                    n = 65536 + n
                return chr(n)
            except Exception:
                return ""

        text = re.sub(r"\\u(-?\d+)\??", _u_repl, text)
        # Drop destinations like {\*\...}
        text = re.sub(r"\{\\\*[^}]*\}", " ", text)
        # Control words / symbols
        text = re.sub(r"\\[a-zA-Z]+\d* ?", " ", text)
        text = re.sub(r"\\[^a-zA-Z\s]", " ", text)
        text = text.replace("{", " ").replace("}", " ")
        text = re.sub(r"\s+", " ", text).strip()
        return text
    except Exception as e:
        print(f"[Gateway Proxy] RTF extract failed (allowed): {e}")
        return ""


def _looks_like_opendocument(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    if fn.endswith((".odt", ".ods", ".odp")) or "opendocument" in ct:
        return True
    zdata = _office_zip_bytes(data) if data else None
    if not zdata:
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            names = set(zf.namelist())
            return "content.xml" in names and (
                "mimetype" in names or any(n.startswith("META-INF/") for n in names)
            )
    except Exception:
        return False


def _extract_opendocument_text(data: bytes) -> str:
    """Extract text from ODF (.odt/.ods/.odp) content.xml."""
    zdata = _office_zip_bytes(data)
    if not zdata:
        return ""
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            if "content.xml" not in zf.namelist():
                return ""
            xml = zf.read("content.xml")
    except Exception:
        return ""
    try:
        root = ET.fromstring(xml)
    except Exception:
        return ""
    parts: list[str] = []
    for el in root.iter():
        loc = _xml_local(el.tag)
        if loc in ("p", "h", "span", "a", "text", "s"):
            if el.text and el.text.strip():
                parts.append(el.text.strip())
            if el.tail and el.tail.strip():
                parts.append(el.tail.strip())
        elif el.text and el.text.strip() and loc not in ("script", "style", "binary-data"):
            # Spreadsheet cell values etc.
            if len(el.text.strip()) >= 2:
                parts.append(el.text.strip())
    # Dedupe adjacent
    out: list[str] = []
    prev = ""
    for p in parts:
        if p == prev:
            continue
        out.append(p)
        prev = p
    return "\n".join(out)


def _looks_like_html(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    if fn.endswith((".html", ".htm", ".xhtml")) or "text/html" in ct or "xhtml" in ct:
        return True
    head = (data or b"")[:256].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html") or b"<html" in head[:64]


def _extract_svg_text(data: bytes) -> str:
    """Pull visible / title / desc text from SVG (XML) without OCR."""
    if not data:
        return ""
    raw = ""
    for enc in ("utf-8", "utf-8-sig", "utf-16", "latin-1"):
        try:
            cand = data.decode(enc, errors="strict")
        except Exception:
            continue
        if cand and cand.strip():
            raw = cand
            break
    if not raw:
        raw = data.decode("utf-8", errors="ignore")
    low = raw.lstrip()[:256].lower()
    if "<svg" not in low and "svg" not in low:
        return ""
    parts: list[str] = []
    for tag in ("text", "tspan", "title", "desc", "textPath"):
        for m in re.finditer(rf"(?is)<{tag}\b[^>]*>(.*?)</{tag}>", raw):
            inner = re.sub(r"(?is)<[^>]+>", " ", m.group(1) or "")
            inner = re.sub(r"\s+", " ", inner).strip()
            if inner and inner not in parts:
                parts.append(inner)
    # Attribute text often holds labels
    for m in re.finditer(
        r'\b(?:aria-label|title|xlink:title|inkscape:label)\s*=\s*"([^"]{1,500})"',
        raw,
        flags=re.I,
    ):
        val = (m.group(1) or "").strip()
        if val and val not in parts:
            parts.append(val)
    if parts:
        return " ".join(parts)
    # Last resort: strip tags from whole SVG
    plain = re.sub(r"(?is)<[^>]+>", " ", raw)
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain if len(plain) >= 2 else ""


def _extract_html_text(data: bytes) -> str:
    """Strip tags from HTML uploads so regex rules can scan page text."""
    if not data:
        return ""
    # Standalone SVG documents: keep vector text (do not strip the <svg> root).
    head = (data or b"").lstrip()[:256].lower()
    if b"<svg" in head or (data or b"")[:5] == b"<?xml" and b"<svg" in (data or b"")[:4096].lower():
        svg_txt = _extract_svg_text(data)
        if svg_txt:
            return svg_txt
    raw = ""
    for enc in ("utf-8", "utf-8-sig", "cp1252", "latin-1", "gb18030", "big5", "shift_jis", "utf-16", "utf-16-le"):
        try:
            cand = data.decode(enc, errors="strict")
        except Exception:
            continue
        if cand and cand.strip():
            raw = cand
            break
    if not raw:
        try:
            raw = data.decode("latin-1", errors="ignore")
        except Exception:
            return ""
    try:
        # Prefer charset meta when present
        m = re.search(r'charset\s*=\s*["\']?\s*([a-zA-Z0-9_\-]+)', raw[:4000], re.I)
        if m:
            enc = m.group(1).strip().lower().replace("utf8", "utf-8")
            try:
                raw2 = data.decode(enc, errors="ignore")
                if raw2.strip():
                    raw = raw2
            except Exception:
                pass
        text = re.sub(r"(?is)<(script|style|noscript|iframe)[^>]*>.*?</\1>", " ", raw)
        # Nested SVG in HTML: keep text nodes, drop markup only
        def _keep_svg_text(mm: re.Match) -> str:
            return " " + (_extract_svg_text(mm.group(0).encode("utf-8", errors="ignore")) or "") + " "

        text = re.sub(r"(?is)<svg\b[^>]*>.*?</svg>", _keep_svg_text, text)
        text = re.sub(r"(?is)<!--.*?-->", " ", text)
        # Keep alt/title/aria-label attribute values (often hold secrets / PII captions)
        attrs = re.findall(
            r'\b(?:alt|title|aria-label|placeholder|value|data-text|content)\s*=\s*"([^"]{2,500})"',
            text,
            flags=re.I,
        )
        attrs += re.findall(
            r"\b(?:alt|title|aria-label|placeholder|value|data-text|content)\s*=\s*'([^']{2,500})'",
            text,
            flags=re.I,
        )
        text = re.sub(r"(?s)<[^>]+>", " ", text)

        def _entity(m: re.Match) -> str:
            name = m.group(1).lower()
            named = {
                "nbsp": " ", "amp": "&", "lt": "<", "gt": ">", "quot": '"',
                "apos": "'", "mdash": "—", "ndash": "–", "hellip": "…",
            }
            if name in named:
                return named[name]
            if name.startswith("#x"):
                try:
                    return chr(int(name[2:], 16))
                except Exception:
                    return " "
            if name.startswith("#"):
                try:
                    return chr(int(name[1:]))
                except Exception:
                    return " "
            return " "

        text = re.sub(r"&([a-zA-Z]+|#x?[0-9a-fA-F]+);", _entity, text)
        if attrs:
            text = text + " " + " ".join(attrs)
        text = re.sub(r"\s+", " ", text).strip()
        return text
    except Exception:
        return ""


def _looks_like_image(data: bytes, content_type: str = "", file_name: str = "") -> bool:
    ct = (content_type or "").lower()
    fn = (file_name or "").lower()
    # SVG is XML text (extractable without OCR) — not a raster image.
    if "svg" in ct or fn.endswith(".svg"):
        return False
    if ct.startswith("image/"):
        return True
    if any(fn.endswith(ext) for ext in (
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff",
        ".heic", ".heif", ".avif", ".jfif", ".ico", ".jpe", ".dib", ".cur", ".icns",
        ".jp2", ".j2k", ".jpx", ".jxl", ".tga", ".pcx", ".dds", ".psd",
        ".ppm", ".pgm", ".pbm", ".pnm",
    )):
        return True
    if not data:
        return False
    if data.startswith((
        b"\x00\x00\x00\x0cjP  \r\n", b"\xff\x4f\xff\x51", b"\x00\x00\x00\x0cJXL ", b"8BPS", b"DDS ",
        b"II*\x00", b"MM\x00*", b"icns",
    )) or re.match(rb"P[1-6]\s+(?:#[^\n]*\n\s*)?\d{1,6}\s+\d{1,6}\s", data[:200]):
        return True
    if data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\xff\xd8\xff") or data.startswith(b"GIF8"):
        return True
    if data.startswith(b"BM") and len(data) > 30:
        return True
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in (
        b"heic", b"heix", b"heif", b"mif1", b"avif", b"avis",
    ):
        return True
    return False


def _run_async(coro):
    """Run a coroutine even if mitmproxy already has an event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result: dict = {}
    exc: dict = {}

    def runner() -> None:
        try:
            result["v"] = asyncio.run(coro)
        except Exception as e:
            exc["e"] = e

    t = threading.Thread(target=runner, daemon=True)
    t.start()
    # Wait until OCR finishes — never abort mid-page on a short timer.
    t.join()
    if "e" in exc:
        raise exc["e"]
    return result.get("v")
