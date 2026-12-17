%PDF-" or "pdf" in ct
    is_img = (
        (len(data) >= 3 and data[0] == 0xFF and data[1] == 0xD8 and data[2] == 0xFF)
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or data.startswith(b"GIF87a") or data.startswith(b"GIF89a")
        or "image/" in ct
    )
    is_office = data[:2] == b"PK"
    if ext in {".js", ".mjs", ".css", ".map", ".html", ".htm", ".woff", ".woff2"}:
        if is_pdf or is_img or is_office:
            return False
    if is_pdf and ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav"}:
        return False
    if is_office and ext in {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav", ".txt"}:
        return False
    if is_img and ext in {".pdf", ".docx", ".xlsx", ".pptx", ".zip"}:
        return False
    return True


def _upload_name_quality(name: str, raw: bytes = b"", content_type: str = "") -> int:
    """Higher is a better user-picked name. 0 = fake/empty (do not bind)."""
    n = (name or "").strip()
    if not n or not _is_real_user_upload_name(n):
        return 0
    if raw and not _name_fits_upload_bytes(n, raw, content_type):
        return 0
    score = 2 if _has_any_file_extension(n) else 1
    # Document-style names (04-Feature-Buttons.pdf) beat generic leftovers.
    if re.search(r"[\d()]", n):
        score += 2
    if n.lower().endswith((".pdf", ".docx", ".xlsx", ".pptx", ".png", ".jpg", ".jpeg", ".zip")):
        score += 1
    return score


def _has_any_file_extension(name: str) -> bool:
    """True for ANY real file extension (pdf/docx/json/png/zip/code/… — not only a few)."""
    base = (name or "").strip().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if not base:
        return False
    base_l = base.lower()
    if base_l in _STANDALONE_UPLOAD_FILENAMES:
        return True
    # Single-dot dotfiles (.env, .gitignore, etc.)
    if base.startswith(".") and base.count(".") == 1:
        return True
    if "." not in base:
        return False
    ext = "." + base.rsplit(".", 1)[-1].lower()
    # Reject pure numbers after a dot (e.g. .3, .0, .5 in "GLM 5.3", "GPT 4.0", "v2.0")
    if ext[1:].isdigit():
        return False
    # Real extensions start with a letter or digit
    if not re.fullmatch(r"\.[a-z0-9][a-z0-9_+-]{0,15}", ext):
        return False
    if ext in _UPLOAD_NAME_EXTS:
        return True
    return False


def _is_snake_case_wire_filename(name: str) -> bool:
    """True for ChatGPT JSON keys leaked as names: composer_rendered, asset_pointer.

    A real upload has an extension (UnifAI_Competitive_Position_and_Gaps.docx) or a
    human label (Gateway Product (1)). All-lowercase snake_case with no extension
    is a wire field, not the file the user picked.
    """
    n = (name or "").strip()
    if not n or _has_any_file_extension(n):
        return False
    return bool(re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+)+", n))


def _looks_like_site_or_tab_label_not_file(name: str) -> bool:
    """Reject hostnames / AI site labels that ChatGPT sometimes leaks as file names."""
    n = (name or "").strip()
    if not n:
        return True
    base = n.replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    if base in _STANDALONE_UPLOAD_FILENAMES:
        return False
    compact = n.replace(" ", "")
    if _HOSTNAME_LABEL_RE.fullmatch(compact):
        return True
    # Model / agent names like "GLM 5.3", "GPT-4", "Claude 3.5 Sonnet", "Mistral Large"
    if re.match(r"^(?:glm|gpt|claude|gemini|mistral|mixtral|llama|deepseek|qwen|grok|yi|command-r)\b", n.strip(), re.I):
        if not any(ext in n.lower() for ext in _UPLOAD_NAME_EXTS):
            return True
    # Extensionless chat-tab / product titles — not user file picks.
    # Keep Gemini-style extensionless names that include digits/parens (e.g. 'Gateway Product (1)').
    if not _has_any_file_extension(n):
        if _HOSTNAME_LABEL_RE.fullmatch(n.strip()):
            return True
        words = [w for w in re.split(r"\s+", n.strip()) if w]
        # Single brand/chat token ("Gateway", "Greeting") with no digits/parens.
        if (
            len(words) == 1
            and not re.search(r"[\d()_\-./\\]", n)
            and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,48}", words[0] or "")
        ):
            return True
        if (
            2 <= len(words) <= 6
            and not re.search(r"[\d()_\-./\\]", n)
            and all(re.fullmatch(r"[A-Za-z]+", w) for w in words)
        ):
            return True
    return False


def _json_name_field_ok(name: str, field: str = "") -> bool:
    """True when a JSON name/title value is safe as a user filename.

    ChatGPT often puts chat titles / product labels in bare name/title fields.
    Prefer file_name/filename; only accept name/title when file-like.
    """
    n = (name or "").strip()
    if not n or not _is_real_user_upload_name(n):
        return False
    field_l = (field or "").lower()
    if field_l in ("name", "title", "label", "model"):
        # Chat title / model picker. The original upload name is file_name or filename=.
        return _has_any_file_extension(n)
    return True


def _prefer_real_filenames(names: list[str]) -> list[str]:
    """Keep every real file name; prefer ANY extensioned name first, then extensionless."""
    real = [n for n in names if _is_real_user_upload_name(n)]
    with_ext = [n for n in real if _has_any_file_extension(n)]
    without = [n for n in real if not _has_any_file_extension(n)]
    # Stable de-dupe
    out: list[str] = []
    seen: set[str] = set()
    for n in with_ext + without:
        key = n.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(n)
    return out


def _is_real_user_upload_name(name: str) -> bool:
    """True when filename looks like a user-picked name (not Guard/site placeholder).

    Applies to ALL file types (office, images, audio, zip, code, config, …).
    Gemini/Google often send display names WITHOUT an extension (e.g. 'Gateway Product (1)').
    Those are still real user names — do not treat as fake — unless they look like
    a site host or chat-tab title leaked from ChatGPT wire.
    """
    n = (name or "").strip()
    if not n or _is_fake_upload_name(n):
        return False
    if _is_wire_junk_filename(n):
        return False
    if _looks_like_site_or_tab_label_not_file(n):
        return False
    # ChatGPT wire keys (composer_rendered) are not user-picked file names.
    if _is_snake_case_wire_filename(n):
        return False
    # CDN page assets cut out of a URL ("...%2Fen_badge_web_generic_3943bbffa169559934849.png"
    # leaves "2Fen_badge_..."): leading URL-escape remnant + long hash suffix. Never a user file.
    if re.match(r"^(?:2[Ff]|3[Aa]|5[Ff])[A-Za-z]", n) and re.search(r"[_-][0-9a-fA-F]{16,}(?:\.[A-Za-z0-9]{2,5})?$", n):
        return False
    # Reject opaque ids mistaken for names
    if re.fullmatch(r"(?:file-)?[A-Za-z0-9_-]{20,}", n):
        return False
    if re.fullmatch(r"[0-9a-f]{8,}(?:-[0-9a-f]{4,})+", n, re.I):
        return False
    # Reject code snippets / Python syntax / invalid filesystem characters
    if any(c in n for c in (':', '<', '>', '"', '|', '?', '*', ';', '{', '}', '\n', '\r', '\t')):
        return False
    if n.startswith(('in ', 'or ', 'and ', 'if ', 'def ', 'return ', 'import ', 'from ', 'with ')):
        return False
    if n.endswith((' or', ' and', ' in', ' if')):
        return False
    if '[:' in n or '()]' in n or '.lower()' in n or '.strip()' in n or '==' in n or '!=' in n:
        return False

    low = n.lower()
    # Reject MIME types or URL-encoded MIME fragments mistaken for filenames
    if any(m in low for m in (
        "openxmlformats", "wordprocessingml", "spreadsheetml", "presentationml",
        "2fvnd.", "%2fvnd.", "vnd.openxml", "vnd.ms-", "application/vnd", "application%2f",
        "contrib_service", "/contrib_service", "upload_attachment",
    )):
        return False
    if low.startswith(("2f", "%2f")) and any(m in low for m in ("vnd", "application", "text", "image")):
        return False
    if "/contrib" in low or "contrib_service" in low:
        return False
    has_ext = bool(re.search(r"\.[A-Za-z0-9]{1,8}$", n))
    # Extensionless "Name 1.2" labels are UI chrome (model pickers, tabs), not uploads.
    if not has_ext:
        if re.search(r"\d+\.\d+", n):
            return False
        if any(
            term in low
            for term in (
                "microsoft 365",
                "copilot",
                "assign copilot",
                "office 365",
                "admin center",
                "plgenvironmentquery",
                "plsenvironmentquery",
                "productledgrowth",
                "query plg",
                "query pls",
            )
        ):
            return False
        if " -- " in n:
            return False
    # Reject AI model names only when the string is not an actual filename.
    if not has_ext and any(m in low for m in ("opus", "sonnet", "haiku", "fable", "dall-e", "gpt-", "gemini-", "claude-", "llama-", "mistral-")):
        return False
    # Reject language names (e.g. English (India), Chinese (Mandarin), Spanish (Latin America))
    if any(lang in low for lang in ("english", "chinese", "mandarin", "french", "german", "portuguese", "spanish", "japanese", "korean", "hindi", "tamil", "russian", "arabic")) and (
        "(" in low or ")" in low or any(c in low for c in ("brazil", "portugal", "austria", "canada", "india", "latin"))
    ):
        return False
    # Reject web server script endpoints
    if low.endswith((".aspx", ".ascx", ".php", ".jsp", ".cgi", ".axd", ".ashx", ".do", ".action")):
        return False
    return True


def _ensure_name_has_extension(name: str, raw: bytes = b"", content_type: str = "") -> str:
    """If a real display name has no extension, append one from magic/content-type."""
    n = (name or "").strip()
    if not n:
        return n
    if "." in n.rsplit("/", 1)[-1]:
        return n
    kind = ""
    try:
        kind = _classify_upload_kind(raw or b"", content_type, n)
    except Exception:
        kind = ""
    ext = {
        "pdf": ".pdf",
        "zip": ".zip",
        "image": ".png",
        "audio": ".m4a",
        "video": ".mp4",
        "docx": ".docx",
        "xlsx": ".xlsx",
        "pptx": ".pptx",
        "plain": ".txt",
    }.get(kind, "")
    if not ext and (raw or b"")[:5] == b"%PDF-":
        ext = ".pdf"
    return (n + ext) if ext else n


def _name_from_pdf_metadata(raw: bytes) -> str:
    """Last-resort label from PDF Title / metadata when the wire omits filename.

    PDF /Title is a *document* title (often a product brand like "Gateway"), NOT the
    user's picked filesystem name (01-User-Manual.pdf). Only accept metadata that
    already looks like a real filename with an extension.
    """
    if not raw or raw[:5] != b"%PDF-":
        return ""

    def _accept(raw_title: str) -> str:
        got = _sanitize_upload_filename((raw_title or "").strip())
        if not got or not _has_any_file_extension(got):
            return ""
        if not _is_real_user_upload_name(got):
            return ""
        return got

    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw), strict=False)
        meta = getattr(reader, "metadata", None) or {}
        for key in ("/Title", "Title", "/Subject"):
            try:
                val = meta.get(key) if hasattr(meta, "get") else None
            except Exception:
                val = None
            if not val:
                try:
                    val = getattr(meta, key.lstrip("/").lower(), None)
                except Exception:
                    val = None
            accepted = _accept(str(val or "").strip())
            if accepted:
                return accepted
    except Exception:
        pass
    # Lightweight /Title (....) scan without full parse
    try:
        sample = raw[: min(len(raw), 256 * 1024)]
        m = re.search(rb"/Title\s*\(([^\)]{3,120})\)", sample)
        if m:
            accepted = _accept(m.group(1).decode("latin-1", errors="ignore"))
            if accepted:
                return accepted
    except Exception:
        pass
    return ""


def _sanitize_upload_filename(name: str) -> str:
    name = urllib.parse.unquote((name or "").strip().strip("\"'"))
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or _is_fake_upload_name(name):
        return ""
    if _is_wire_junk_filename(name):
        return ""
    # Reject path traversal / absurd lengths
    if ".." in name or len(name) > 180:
        return ""
    return name


def _is_default_generated_upload_name(name: str) -> bool:
    """True for Guard-invented placeholders (document.pdf / attachment / image.png)."""
    n = (name or "").strip()
    if not n:
        return True
    if _is_fake_upload_name(n):
        return True
    low = n.lower()
    if _GENERATED_UPLOAD_NAME_RE.fullmatch(low):
        return True
    # Type labels Guard stamps when the real create-file name is still pending.
    if _INVENTED_UPLOAD_NAME_RE.fullmatch(low):
        return True
    if low in {"archive.zip", "workbook.xlsx", "presentation.pptx", "document.json", "document.odt"}:
        return True
    return False


def _needs_real_upload_filename(name: str) -> bool:
    """True when Prompt Logs would show a useless default instead of the user file name."""
    n = (name or "").strip()
    if not n:
        return True
    if _is_default_generated_upload_name(n):
        return True
    return not _is_real_user_upload_name(n)


def _worth_binding_upload_bytes(stored: bytes) -> bool:
    """Only consume pending real names when we have real file bytes (not tiny probes)."""
    data = stored or b""
    if len(data) < 32:
        return False
    if data[:5] == b"%PDF-" or data[:2] == b"PK":
        return True
    if len(data) >= 3 and data[0] == 0xFF and data[1] == 0xD8 and data[2] == 0xFF:
        return True
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return True
    if data.startswith(b"RIFF") or data.startswith(b"ID3") or data[:4] == b"\x1a\x45\xdf\xa3":
        return True
    # Archives / compressed (RAR, 7z, gzip, xz, bz2)
    if data.startswith((b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b", b"\xfd7zXZ\x00", b"BZh")):
        return True
    s = data.lstrip()
    if s[:1] in (b"{", b"["):
        low = data[:2048].lower()
        if any(k in low for k in (b'"base64"', b'"file_data"', b'"inline_data"', b'"bytes"', b'"content":')):
            return True
        # Tiny File-API create / library JSON — do not consume pending real names.
        # Real document JSON (config.json, etc.) is bindable at ≥64 bytes.
        if len(data) < 8 * 1024 and any(
            k in low
            for k in (
                b'"intended_use_case"',
                b'"target_refs"',
                b'"use_case"',
                b'"turn_analytics"',
                b'"client_event"',
                b'"file_size"',
            )
        ) and not any(
            k in low
            for k in (b'"base64"', b'"file_data"', b'"inline_data"', b'"extracted_content"')
        ):
            return False
        return len(data) >= 64
    if s.lower().startswith((b"<!doctype", b"<html", b"<?xml")):
        # Standalone HTML/XML upload is a real file; bind the pending name.
        return len(data) >= 64
    if b"=" in s[:64] and b"&" in s[:128] and b"\n" not in s[:64]:
        return False
    return len(data) >= 64


def _filename_from_url(url_or_path: str) -> str:
    """ChatGPT/Gemini signed URLs sometimes carry ?filename= / path basename."""
    raw = (url_or_path or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlparse(raw if "://" in raw else ("https://x.invalid" + (raw if raw.startswith("/") else "/" + raw)))
        qs = urllib.parse.parse_qs(parsed.query or "")
        for key in (
            "filename", "file_name", "fileName", "original_filename", "originalFilename",
            "display_name", "displayName", "name", "file",
        ):
            for val in (qs.get(key) or []):
                got = _sanitize_upload_filename(val)
                if got and _is_real_user_upload_name(got):
                    return got
        seg = urllib.parse.unquote((parsed.path or "").rsplit("/", 1)[-1])
        if seg and "." in seg and not seg.startswith("."):
            got = _sanitize_upload_filename(seg)
            if got and _is_real_user_upload_name(got) and _has_any_file_extension(got):
                return got
    except Exception:
        return ""
    return ""


def upload_start_real_name_from_body(raw_text: str, raw_bytes: bytes = b"") -> str:
    """Real file name from Google resumable-upload START (form body ``File name=<name>``).

    Returns "" when the body is not that exact shape (never swallow real files / prompts).
    """
    try:
        if len(raw_bytes or b"") > 4096:
            return ""
        body = (raw_text or "").strip()
        if not body or not re.match(r"(?i)^file[ _+-]?name\s*[=:]", body):
            return ""
        name = ""
        for k, vals in urllib.parse.parse_qs(body, keep_blank_values=True).items():
            if re.sub(r"[ _+-]", "", k).lower() == "filename" and vals:
                name = vals[0]
                break
        if not name:
            name = urllib.parse.unquote_plus(re.split(r"[=:]", body, maxsplit=1)[1])
        name = (name or "").strip()
        if not name:
            return ""
        return name.splitlines()[0].strip()
    except Exception:
        return ""


def _filename_from_multipart_or_headers(raw: bytes = b"", headers=None, raw_text: str = "") -> str:
    """Pull a real user filename from multipart bytes, headers, or JSON text."""
    if headers is not None:
        try:
            cd = headers.get("content-disposition", "") or ""
        except Exception:
            cd = ""
        if "filename" in cd.lower():
            m = re.search(r"filename\*=(?:UTF-8''|utf-8'')([^;\r\n]+)|filename\*?=(?:UTF-8''|utf-8'')?\"?([^\";\r\n]+)\"?", cd, re.I)
            if m:
                got = _sanitize_upload_filename(m.group(1) or m.group(2) or "")
                if got:
                    return got
        for hk in (
            "x-file-name", "x-goog-upload-file-name", "x-goog-upload-header-content-disposition",
            "x-filename", "x-upload-filename",
            "x-ms-file-name", "openai-file-name", "file-name", "x-amz-meta-filename",
            "x-amz-meta-file-name", "x-amz-meta-name",
            # Extra vendor headers seen on ChatGPT/Gemini CDNs
            "x-amz-meta-original-filename", "x-original-file-name", "x-original-filename",
        ):
            try:
                val = headers.get(hk)
            except Exception:
                val = None
            if val:
                # Content-Disposition: attachment; filename="foo.pdf"
                raw_val = str(val)
                if "filename" in raw_val.lower():
                    m = re.search(
                        r'filename\*=(?:UTF-8\'\'|utf-8\'\')([^;\r\n]+)|filename\*?=(?:UTF-8\'\')?\"?([^\";\r\n]+)\"?',
                        raw_val,
                        re.I,
                    )
                    if m:
                        got = _sanitize_upload_filename(m.group(1) or m.group(2) or "")
                        if got:
                            return got
                got = _sanitize_upload_filename(raw_val)
                if got:
                    return got

    blob = raw or b""
    if blob:
        # Only trust filename= inside a multipart part header (Content-Disposition ...
        # blank line). Scanning the whole body picked up code/text INSIDE the uploaded
        # file (e.g. `b"filename=" in low_head or b"...` -> "in low_head or b.pdf").
        sample = blob[: min(len(blob), 96 * 1024)]
        # A multipart body always opens with a "--boundary" line; anything else is file
        # content (text/code/pdf) and must never be scanned for a filename.
        is_multipart_body = sample.lstrip()[:2] == b"--"
        for hdr_m in (
            re.finditer(rb"content-disposition:[^\r\n]*(?:\r?\n[ \t][^\r\n]*)*", sample[:16384], re.I)
            if is_multipart_body else ()
        ):
            hdr = hdr_m.group(0)
            for pat in (
                rb'filename\*=(?:UTF-8\'\'|utf-8\'\')([^;\r\n]+)',
                rb'filename="([^"]+)"',
                rb"filename='([^']+)'",
                rb'filename=([^;\r\n\s]+)',
            ):
                m = re.search(pat, hdr, re.I)
                if m:
                    try:
                        raw_name = m.group(1).decode("utf-8", errors="ignore")
                    except Exception:
                        raw_name = m.group(1).decode("latin-1", errors="ignore")
                    got = _sanitize_upload_filename(raw_name)
                    if got:
                        return got
        # No filename= on the file part: many sites send the name as a sibling text field.
        if is_multipart_body:
            for fm in re.finditer(
                rb'content-disposition:\s*form-data;\s*name="([^"]{1,64})"\s*\r?\n(?:[^\r\n]+\r?\n)*\r?\n([^\r\n]{1,255})\r?\n--',
                sample[:65536],
                re.I,
            ):
                field = fm.group(1).decode("latin-1", errors="ignore").lower().replace("-", "_")
                if field.replace("_", "") not in (
                    "filename", "name", "title", "originalname", "originalfilename",
                    "displayname", "documentname", "uploadname", "filetitle",
                ):
                    continue
                try:
                    val = fm.group(2).decode("utf-8", errors="ignore").strip()
                except Exception:
                    continue
                got = _sanitize_upload_filename(val)
                if got and "." in got and _is_real_user_upload_name(got):
                    return got

    text = raw_text or ""
    if text:
        for pat in (
            r'["\'](?:file_name|fileName|filename|original_name|originalName|original_filename|originalFilename|display_name|displayName|documentName|document_name)["\']\s*:\s*["\']([^"\']+)["\']',
            # filename=... only on a Content-Disposition line (not arbitrary text/code)
            r'content-disposition:[^\r\n]*?filename\s*=\s*["\']([^"\';\r\n]+)["\']',
        ):
            m = re.search(pat, text[:20000], re.I)
            if m:
                got = _sanitize_upload_filename(m.group(1))
                if got:
                    return got
    return ""


def _default_name_from_bytes(raw: bytes, content_type: str = "", idx: int = 0, total_count: int = 1) -> str:
    """Never invent fake filenames like document.pdf, image.png, or Voice Note.
    Returns empty string when no user filename is provided.
    """
    return ""


def _list_zip_member_basenames(data: bytes, max_names: int = 24) -> list[str]:
    if not data:
        return []
    zdata = data if data[:2] == b"PK" else (_office_zip_bytes(data) or b"")
    if not zdata or zdata[:2] != b"PK":
        return []
    out: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
            for info in zf.infolist():
                if len(out) >= max_names:
                    break
                if info.is_dir():
                    continue
                name = (info.filename or "").replace("\\", "/")
                base = name.rsplit("/", 1)[-1]
                low = name.lower()
                if not base or base.startswith("."):
                    continue
                if "__macosx" in low or low.endswith(".ds_store"):
                    continue
                out.append(base)
    except Exception:
        return []
    return out


def _isolate_active_send_message(raw_text: str) -> str:
    """If payload contains conversation history (e.g. ChatGPT / Claude / Gemini messages array),
    isolate ONLY the active/latest user message being submitted in THIS turn.
    Prevents old attachments from previous turns in the chat history from being re-logged!"""
    if not raw_text or not isinstance(raw_text, str):
        return raw_text
    s = raw_text.strip()
    # Some wires prefix a few bytes before JSON; find the first object.
    if not s.startswith("{") and "{" in s[:64]:
        brace = s.find("{")
        if brace > 0:
            s = s[brace:]
    # OpenAI Responses API wire (/v1/responses, ChatGPT app Codex /backend-api/codex/responses,
    # any client on it): history rides in "input": [items]. Every agent step / retry / next turn
    # resends the whole list, so scanning it re-logged the same old attachments as a new Send
    # over and over (Prompt Log "loop"). Only a trailing user message is a real new Send.
    if s.startswith("{") and '"input"' in s:
        try:
            data = json.loads(s)
            items = data.get("input") if isinstance(data, dict) else None
            if (
                isinstance(items, list)
                and items
                and all(isinstance(it, dict) for it in items)
                and any(("role" in it) or ("type" in it) for it in items)
            ):
                from helpers_prompts import responses_turn_tail

                last = responses_turn_tail(items)
                role = str(last.get("role") or "").lower()
                ltype = str(last.get("type") or "message").lower()
                if role == "user" and ltype == "message":
                    return json.dumps(last)
                # Trailing tool output / assistant / reasoning item: a continuation of an
                # earlier turn, not a new user Send — it carries no new attachments.
                return json.dumps({"type": ltype, "role": role, "continuation": True})
        except Exception:
            pass
    if s.startswith("{") and ('"messages"' in s or '"conversation"' in s or '"contents"' in s):
        try:
            data = json.loads(s)
            if isinstance(data, dict):
                msgs = data.get("messages")
                if not msgs and isinstance(data.get("conversation"), dict):
                    msgs = data["conversation"].get("messages")
                if not msgs and isinstance(data.get("contents"), list):
                    msgs = data["contents"]
                # ChatGPT sometimes maps message-id → message object.
                if isinstance(msgs, dict) and msgs:
                    msgs = list(msgs.values())
                if isinstance(msgs, list) and msgs:
                    for m in reversed(msgs):
                        if isinstance(m, dict):
                            author = m.get("author") if isinstance(m.get("author"), dict) else {}
                            role = (author.get("role") or m.get("role") or "").lower()
                            if role in ("user", ""):
                                # Preserve top-level attachments ONLY when the active message
                                # itself has none. Blind merge pulled every prior chat file
                                # into THIS Send (1 attach → N old Prompt Log rows).
                                top_keys = (
                                    "files", "file_ids", "file_uuids", "attachments", "documents",
                                    "document_ids", "uploads", "uploaded_files", "media", "assets",
                                    "sources", "docs", "ref_file_ids", "file_list", "filelist",
                                    "input_files", "input_images",
                                )
                                combined = dict(m)
                                meta = combined.get("metadata") if isinstance(combined.get("metadata"), dict) else {}
                                msg_has_files = any(
                                    (tk in combined and combined.get(tk) not in (None, "", [], {}))
                                    or (tk in meta and meta.get(tk) not in (None, "", [], {}))
                                    for tk in top_keys
                                )
                                if not msg_has_files:
                                    # Also treat content parts with file/image pointers as "has files".
                                    content = combined.get("content")
                                    parts = content.get("parts") if isinstance(content, dict) else None
                                    if isinstance(parts, list):
                                        for p in parts:
                                            if isinstance(p, dict) and (
                                                p.get("content_type") in (
                                                    "audio_asset_pointer", "image_asset_pointer",
                                                    "asset_pointer", "file", "document", "input_file",
                                                    "input_image",
                                                )
                                                or "file-service://" in str(p.get("asset_pointer") or "")
                                                or p.get("type") in ("file", "image", "document", "input_file", "input_image")
                                            ):
                                                msg_has_files = True
                                                break
                                if not msg_has_files:
                                    for tk in top_keys:
                                        if tk in data and tk not in combined and data.get(tk) not in (None, "", [], {}):
                                            combined[tk] = data[tk]
                                return json.dumps(combined)
        except Exception:
            pass
    return raw_text


def _extract_names_from_one_text(raw_text: str) -> list[str]:
    """All real filenames referenced on a chat Send (multi-file).

    Returns names for EVERY file type (not only pdf/pptx/json). Filters out
    ChatGPT site hosts / chat-tab titles that leak into title/name fields.
    """
    raw_text = _isolate_active_send_message(raw_text)
    if not raw_text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(got: str, *, field: str = "") -> None:
        name = _sanitize_upload_filename(got)
        if not name:
            return
        field_l = (field or "").lower()
        # Bare UI "title"/"name" without a file-like shape is almost never a real upload.
        if field_l in ("title", "name") and not _json_name_field_ok(name, field_l):
            return
        if not _is_real_user_upload_name(name):
            return
        key = name.lower()
        if key in seen:
            return
        seen.add(key)
        found.append(name)

    patterns = (
        (r'["\'](file_name|fileName|filename|original_name|originalName|original_filename|originalFilename|display_name|displayName)["\']\s*:\s*["\']([^"\']+)["\']', True),
        (r'["\'](name)["\']\s*:\s*["\']([^"\']+\.[A-Za-z][A-Za-z0-9]{0,7})["\']', True),
        (r'["\'](title)["\']\s*:\s*["\']([^"\']+\.[A-Za-z][A-Za-z0-9]{0,7})["\']', True),
    )
    for pat, _ in patterns:
        for m in re.finditer(pat, raw_text, re.I):
            _add(m.group(2), field=m.group(1))
    # Attachment objects: pull name fields inside attachments/files/parts arrays
    for arr_pat in (
        r'"(?:attachments|files|parts|documents|content|fileattachments|imageattachments|file_list|filelist|uploadedfiles|uploaded_files|uploadedFiles|referencedattachments|hiddenattachments|attachmentids|assets|sources|media|docs|messageinput)"\s*:\s*\[([\s\S]{0,80000}?)\]',
    ):
        for am in re.finditer(arr_pat, raw_text, re.I):
            block = am.group(1) or ""
            for m in re.finditer(
                r'["\'](file_name|fileName|filename|original_name|originalName|original_filename|originalFilename|display_name|displayName|document_name|documentName|doc_name|docName|name|title|file|path|label)["\']\s*:\s*["\']([^"\']+)["\']',
                block,
                re.I,
            ):
                _add(m.group(2), field=m.group(1))
    return _prefer_real_filenames(found)


_POSITIONAL_NAME_RE = re.compile(
    r"^[^\\/\r\n\"]{1,150}\.(?:pdf|docx?|xlsx?|xlsm|pptx?|csv|tsv|txt|md|rtf|json|zip|7z|rar|"
    r"png|jpe?g|gif|webp|bmp|tiff?|heic|svg|mp3|wav|m4a|aac|ogg|flac|webm|mp4|mov|py|ipynb)$",
    re.I,
)
_NESTED_NAME_KEYS = frozenset({
    "file_name", "filename", "original_name", "originalname", "original_filename",
    "originalfilename", "display_name", "displayname", "name", "title",
})


def _nested_json_send_names(raw_text: str) -> list[str]:
    """File names hidden inside JSON-in-JSON / form-encoded wires (Gemini batchexecute).

    STRUCTURAL parse only: a string is descended into only if it is itself valid JSON.
    Free text (the user's typed/pasted prompt, even one that mentions "filename": "x.pdf")
    never parses as JSON, so it can never produce a phantom name.
    """
    body = (raw_text or "").strip()
    if not body or len(body) > 2_000_000:
        return []
    roots: list = []
    if body[0] in "[{":
        try:
            roots.append(json.loads(body))
        except Exception:
            pass
    elif "=" in body[:64]:
        try:
            for _k, v in urllib.parse.parse_qsl(body, keep_blank_values=False):
                vv = (v or "").strip()
                if vv[:1] in "[{":
                    try:
                        roots.append(json.loads(vv))
                    except Exception:
                        continue
        except Exception:
            return []
    out: list[str] = []
    seen: set[str] = set()

    def _add(name: str, field: str = "") -> None:
        got = _sanitize_upload_filename(name or "")
        if not got or not _is_real_user_upload_name(got):
            return
        if field and not _json_name_field_ok(got, field):
            return
        if got.lower() not in seen:
            seen.add(got.lower())
            out.append(got)

    def _walk(obj, nested: bool, depth: int) -> None:
        if depth > 10:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                k_l = str(k).lower()
                if k_l in ("agent", "model", "assistant", "author", "user", "creator", "system_prompt"):
                    continue
                if nested and isinstance(v, str) and str(k).lower() in _NESTED_NAME_KEYS:
                    _add(v, str(k))
                _walk(v, nested, depth + 1)
        elif isinstance(obj, list):
            for v in obj:
                if nested and isinstance(v, str) and _POSITIONAL_NAME_RE.match(v.strip()):
                    _add(v.strip())
                _walk(v, nested, depth + 1)
        elif isinstance(obj, str):
            t = obj.strip()
            if len(t) >= 2 and t[0] in "[{" and t[-1] in "]}":
                try:
                    inner = json.loads(t)
                except Exception:
                    return
                _walk(inner, True, depth + 1)

    for root in roots:
        _walk(root, False, 0)
    return out


def extract_all_attachment_filenames_from_send(raw_text: str) -> list[str]:
    """All real filenames referenced on a chat Send — any wire shape, any AI site."""
    raw_text = _isolate_active_send_message(raw_text)
    if not raw_text:
        return []
    # JSON "\uXXXX" escapes cut names apart: macOS screenshots have U+202F before AM/PM, so
    # "Screenshot … 11.40.10 PM.png" was read as "u202fPM.png". Decode them first.
    if "\\u" in raw_text and raw_text.lstrip()[:1] in ("{", "["):
        try:
            raw_text = json.dumps(json.loads(raw_text), ensure_ascii=False)
        except Exception:
            pass
    names = list(_extract_names_from_one_text(raw_text))
    # Combine nested / form-encoded wires
    try:
        for n in _nested_json_send_names(raw_text):
            if n and _is_real_user_upload_name(n) and n.lower() not in [x.lower() for x in names]:
                names.append(n)
    except Exception:
        pass
    # Protobuf / Connect-RPC payloads (Claude Web PerformAction, etc.)
    try:
        raw_b = raw_text.encode("latin-1", errors="ignore") if isinstance(raw_text, str) else raw_text
        if len(raw_b) >= 8:
            pb_strs = extract_protobuf_strings(raw_b)
            if not pb_strs and isinstance(raw_text, str):
                pb_strs = extract_protobuf_strings(raw_text.encode("utf-8", errors="surrogateescape"))
            if pb_strs:
                for s in pb_strs:
                    s_clean = (s or "").strip()
                    if _POSITIONAL_NAME_RE.match(s_clean) and _is_real_user_upload_name(s_clean):
                        if s_clean.lower() not in [n.lower() for n in names]:
                            names.append(s_clean)
    except Exception:
        pass
    # Names written with their path (desktop agents: "## a b.png: /Users/x/a b.png", @-mentions,
    # any "/abs/path/file.ext" on its own line). Keeps spaces / U+202F that the space-less regex
    # below cuts ("Screenshot … 11.40.10 PM.png" -> "PM.png", then never found on disk).
    try:
        for n in _path_line_attachment_names(raw_text):
            if _is_real_user_upload_name(n) and n.lower() not in [x.lower() for x in names]:
                names.append(n)
    except Exception:
        pass
    # Regex fallback for positional filenames in raw string (e.g. from decoded RPC / binary bodies)
    try:
        raw_str = raw_text if isinstance(raw_text, str) else raw_text.decode("utf-8", errors="ignore")
        if any(ext in raw_str.lower() for ext in (".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".txt", ".png", ".jpg")):
            for m in re.finditer(r'[\w\.-]+\.(?:pdf|docx?|xlsx?|xlsm|pptx?|csv|tsv|txt|md|rtf|json|zip|png|jpe?g|gif|webp|mp3|wav|m4a|py)', raw_str, re.I):
                cand = m.group(0).strip()
                if _is_real_user_upload_name(cand) and cand.lower() not in [x.lower() for x in names]:
                    names.append(cand)
    except Exception:
        pass
    # A name that is only the tail of another name in this request is NOT a second file:
    # the space-less regex cuts "Screenshot 2026-11-02 143157.png" to "143157.png", which
    # took the image bytes (Blocked) while the real name went out unscanned (Allowed).
    names = _drop_partial_names(names)
    return _prefer_real_filenames(names)


_HEADING_NAME_PATH_RE = re.compile(r"^\s*#{1,6}\s+(.+?\.[A-Za-z0-9]{1,8}):\s+((?:/|[A-Za-z]:[\\/]|~/).+?)\s*$")


def _path_line_attachment_names(raw_text: str) -> list[str]:
    """Filenames (spaces kept) from 'name: /path' headings and lines ending in an absolute path."""
    texts: list[str] = []
    try:
        _send_body_strings(json.loads(raw_text), texts)
    except Exception:
        texts = [raw_text or ""]
    out: list[str] = []
    for t in texts:
        if "/" not in t and "\\" not in t:
            continue
        for line in t.splitlines():
            m = _HEADING_NAME_PATH_RE.match(line)
            if m:
                name = m.group(1).strip()
                path_base = os.path.basename(m.group(2).replace("\\", "/").rstrip("/"))
                # Heading name and path basename agree → certain it is the attached file.
                if path_base and path_base.lower() == name.lower():
                    out.append(name)
            # A path typed inside a normal prompt ("read /x/a.py") is NOT an attachment.
    return out


def _drop_partial_names(names: list[str]) -> list[str]:
    low = [(n or "").strip().lower() for n in names]
    keep = []
    for i, n in enumerate(names):
        ni = low[i]
        partial = any(
            # only cuts the space-less regex makes (space / bracket), never "_"/"-":
            # "report.pdf" and "md_report.pdf" are two real files.
            # isspace(): macOS screenshot names use U+202F before "AM"/"PM" ("… 10.53.24\u202fAM.png").
            j != i and len(lj) > len(ni) and lj.endswith(ni)
            and (lj[-len(ni) - 1] in "([)]" or lj[-len(ni) - 1].isspace())
            for j, lj in enumerate(low)
        )
        if not partial:
            keep.append(n)
    return keep


# file_id → real filename (ChatGPT often nameless at upload).
_FILE_ID_NAME_REGISTRY: dict[str, str] = {}
_FILE_ID_NAME_REGISTRY_LOCK = threading.Lock()
_FILE_ID_NAME_REGISTRY_MAX = 20_000  # two keys per file; one Send may carry thousands


def remember_upload_filename(file_id: str, name: str) -> None:
    """Remember a real filename for a file_id so later nameless CDN uploads can bind."""
    fid = (file_id or "").strip()
    got = _sanitize_upload_filename(name or "")
    if not fid or not got or not _is_real_user_upload_name(got):
        return
    keys = {fid}
    if fid.startswith("file-"):
        keys.add(fid[5:])
    else:
        keys.add("file-" + fid)
    with _FILE_ID_NAME_REGISTRY_LOCK:
        for k in keys:
            _FILE_ID_NAME_REGISTRY[k] = got
        while len(_FILE_ID_NAME_REGISTRY) > _FILE_ID_NAME_REGISTRY_MAX:
            _FILE_ID_NAME_REGISTRY.pop(next(iter(_FILE_ID_NAME_REGISTRY)), None)


def lookup_upload_filename(file_id: str) -> str:
    fid = (file_id or "").strip()
    if not fid:
        return ""
    with _FILE_ID_NAME_REGISTRY_LOCK:
        got = _FILE_ID_NAME_REGISTRY.get(fid) or ""
        if not got and fid.startswith("file-"):
            got = _FILE_ID_NAME_REGISTRY.get(fid[5:]) or ""
        if not got and not fid.startswith("file-"):
            got = _FILE_ID_NAME_REGISTRY.get("file-" + fid) or ""
    return got if _is_real_user_upload_name(got) else ""


# Per-domain pending real names (ChatGPT create-file → nameless CDN PUT).
_DOMAIN_PENDING_NAMES: dict[str, list[str]] = {}
_DOMAIN_PENDING_NAMES_LOCK = threading.Lock()
_DOMAIN_PENDING_NAMES_MAX = 5_000
_DOMAIN_PENDING_TTL = 60 * 60.0  # = upload cache lifetime: a slow upload's name must survive until Send
_DOMAIN_PENDING_TS: dict[tuple[str, str], float] = {}


# create-file JSON carries {"file_name", "file_size"}. Multi-file uploads finish out of
# order, so binding names to CDN bytes by queue order swapped names between files
# (an invoice's bytes logged as "Logo Document.pdf"). The exact byte size pins each name.
_PENDING_NAME_SIZES: dict[str, tuple[int, float, str]] = {}
_PENDING_NAME_SIZES_LOCK = threading.Lock()
_PENDING_NAME_SIZE_TTL = 60 * 60.0
_SIZE_KEYS = ("file_size", "filesize", "fileSize", "size", "num_bytes", "byte_size", "byteSize", "content_length")
_NAME_KEYS = (
    "file_name", "filename", "fileName", "original_name", "originalName",
    "original_filename", "originalFilename", "display_name", "displayName", "name",
)


def _remember_name_size(name: str, size: int) -> None:
    n = (name or "").strip().lower()
    if not n or size <= 0:
        return
    now = time.time()
    with _PENDING_NAME_SIZES_LOCK:
        _PENDING_NAME_SIZES[n] = (int(size), now, (name or "").strip())
        if len(_PENDING_NAME_SIZES) > 10_000:
            for k, (_s, ts, _o) in list(_PENDING_NAME_SIZES.items()):
                if now - ts > _PENDING_NAME_SIZE_TTL:
                    _PENDING_NAME_SIZES.pop(k, None)


def _known_size_for_name(name: str) -> int:
    n = (name or "").strip().lower()
    if not n:
        return 0
    with _PENDING_NAME_SIZES_LOCK:
        got = _PENDING_NAME_SIZES.get(n)
    if not got or time.time() - got[1] > _PENDING_NAME_SIZE_TTL:
        return 0
    return got[0]


def _learn_name_sizes_from_json(raw_text: str) -> None:
    """Record (name, size) pairs that sit in the same JSON object of a create-file body."""
    try:
        data = json.loads(raw_text or "")
    except Exception:
        return

    def _walk(o, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(o, dict):
            name = next((o[k] for k in _NAME_KEYS if isinstance(o.get(k), str) and o.get(k)), "")
            size = 0
            for k in _SIZE_KEYS:
                v = o.get(k)
                try:
                    if v is not None and not isinstance(v, bool):
                        size = int(v)
                        break
                except (TypeError, ValueError):
                    continue
            if name and size > 0:
                got = _sanitize_upload_filename(name)
                if got:
                    _remember_name_size(got, size)
            for v in o.values():
                if isinstance(v, (dict, list)):
                    _walk(v, depth + 1)
        elif isinstance(o, list):
            for v in o:
                _walk(v, depth + 1)

    _walk(data)


def _size_agrees(name: str, raw: bytes) -> bool | None:
    """True/False when create-file told us this name's size; None when unknown."""
    if not raw:
        return None
    want = _known_size_for_name(name)
    if want <= 0:
        return None
    return want == len(raw)


def _repair_names_by_size(entries: list[dict]) -> list[dict]:
    """Last check before a Send is judged/logged: every name must fit its bytes' size.

    When create-file told us "X.pdf is N bytes" and an entry named X.pdf holds M != N
    bytes, give it the name whose create-file size is M (swap within this Send, else the
    unique recently-announced name of that size). Content and name then always agree in
    Prompt Logs, the popup, and the rule verdict.
    """
    if not entries or len(entries) < 1:
        return entries
    try:
        def _raw(e: dict) -> bytes:
            r = e.get("raw_bytes") or b""
            return bytes(r) if isinstance(r, (bytes, bytearray)) else b""

        for e in entries:
            raw = _raw(e)
            name = (e.get("file_name") or "").strip()
            if not raw or not name or _size_agrees(name, raw) is not False:
                continue
            # 1) swap with the entry in this Send that carries the right name
            swapped = False
            for other in entries:
                if other is e:
                    continue
                oname = (other.get("file_name") or "").strip()
                if oname and _size_agrees(oname, raw) is True:
                    oraw = _raw(other)
                    if _size_agrees(name, oraw) is not False:
                        e["file_name"], other["file_name"] = oname, name
                        print(f"[Gateway Proxy] FILE NAME size-fix | swapped '{name}' <-> '{oname}'")
                        swapped = True
                        break
            if swapped:
                continue
            # 2) a recently announced name with exactly this size (only if unique)
            with _PENDING_NAME_SIZES_LOCK:
                now = time.time()
                hits = [
                    orig for n, (s, ts, orig) in _PENDING_NAME_SIZES.items()
                    if s == len(raw) and now - ts <= _PENDING_NAME_SIZE_TTL
                ]
            in_use = {(x.get("file_name") or "").strip().lower() for x in entries}
            hits = [h for h in hits if h.lower() not in in_use]
            if len(hits) == 1:
                fixed = _sanitize_upload_filename(hits[0]) or hits[0]
                print(f"[Gateway Proxy] FILE NAME size-fix | '{name}' -> '{fixed}' ({len(raw)} bytes)")
                e["file_name"] = fixed
    except Exception:
        pass
    return entries


def _purge_pending_names_locked(now: float | None = None) -> None:
    """Drop expired pending names. Caller must hold _DOMAIN_PENDING_NAMES_LOCK."""
    now = now if now is not None else time.time()
    for d in list(_DOMAIN_PENDING_NAMES.keys()):
        keep = [
            n for n in (_DOMAIN_PENDING_NAMES.get(d) or [])
            if now - _DOMAIN_PENDING_TS.get((d, (n or "").lower()), now) <= _DOMAIN_PENDING_TTL
        ]
        if keep:
            _DOMAIN_PENDING_NAMES[d] = keep
        else:
            _DOMAIN_PENDING_NAMES.pop(d, None)
    for k in list(_DOMAIN_PENDING_TS.keys()):
        if now - _DOMAIN_PENDING_TS[k] > _DOMAIN_PENDING_TTL:
            _DOMAIN_PENDING_TS.pop(k, None)


def _upload_name_already_cached(domain: str, name: str, *, except_uid: str = "") -> bool:
    """True when this real filename is already on a different cached upload."""
    want = (name or "").strip().lower()
    if not want or not domain:
        return False
    skip = (except_uid or "").strip()
    aliases = []
    try:
        aliases = upload_domain_aliases(domain) or [(domain or "").strip().lower()]
    except Exception:
        aliases = [(domain or "").strip().lower()]
    aliases = [a for a in aliases if a]
    surface = _current_monitor_surface(domain)
    with _UPLOAD_FILE_CACHE_LOCK:
        seen: set[str] = set()
        for alias in aliases:
            for entry in list(_UPLOAD_FILE_QUEUES.get(_upload_queue_key(alias, surface), []) or []):
                if not _entry_matches_surface(entry, surface):
                    continue
                uid = str(entry.get("cache_uid") or id(entry))
                if uid in seen or (skip and uid == skip):
                    continue
                seen.add(uid)
                cur = (entry.get("file_name") or "").strip().lower()
                if cur == want and _is_real_user_upload_name(entry.get("file_name") or ""):
                    return True
            latest = _UPLOAD_FILE_CACHE.get(_upload_cache_key(alias, "latest", surface=surface))
            if latest and _entry_matches_surface(latest, surface):
                uid = str(latest.get("cache_uid") or id(latest))
                if uid not in seen and not (skip and uid == skip):
                    cur = (latest.get("file_name") or "").strip().lower()
                    if cur == want and _is_real_user_upload_name(latest.get("file_name") or ""):
                        return True
    return False


def _pending_name_key(domain: str) -> str:
    """Pending-name map key scoped by monitor surface (desktop vs browser)."""
    d = (domain or "").strip().lower()
    if not d:
        return ""
    return _upload_surface_prefix(d)


def remember_pending_upload_name_for_domain(domain: str, name: str) -> None:
    """Queue a real filename for this Target so the next nameless CDN cache can bind it."""
    d = _pending_name_key(domain)
    got = _sanitize_upload_filename(name or "")
    if not d or not got or not _is_real_user_upload_name(got):
        return
    with _DOMAIN_PENDING_NAMES_LOCK:
        _purge_pending_names_locked()
        q = _DOMAIN_PENDING_NAMES.setdefault(d, [])
        if any((x or "").strip().lower() == got.lower() for x in q):
            return
        q.append(got)
        _DOMAIN_PENDING_TS[(d, got.lower())] = time.time()
        if len(q) > _DOMAIN_PENDING_NAMES_MAX:
            _DOMAIN_PENDING_NAMES[d] = q[-_DOMAIN_PENDING_NAMES_MAX:]


def peek_pending_upload_name_for_domain(domain: str) -> str:
    """Latest pending real name for domain (do not consume)."""
    d = _pending_name_key(domain)
    if not d:
        return ""
    surface = _current_monitor_surface(domain)
    with _DOMAIN_PENDING_NAMES_LOCK:
        _purge_pending_names_locked()
        q = _DOMAIN_PENDING_NAMES.get(d) or []
        if not q:
            # Same-surface aliases only (never cross app↔browser).
            for alias in (upload_domain_aliases(domain) or []):
                key = _upload_surface_prefix(alias, surface)
                if key == d:
                    continue
                qq = _DOMAIN_PENDING_NAMES.get(key) or []
                if qq:
                    got = qq[-1]
                    return got if _is_real_user_upload_name(got) else ""
            return ""
        got = q[-1]
    return got if _is_real_user_upload_name(got) else ""


def _pending_name_fits(name: str, raw: bytes = b"", content_type: str = "") -> bool:
    """True when a queued real name may label these bytes (type family agrees)."""
    if not raw:
        return True
    # Guard placeholder labels (document.txt) must not block a later real name bind.
    if _is_default_generated_upload_name(name or ""):
        return True
    try:
        return _name_fits_upload_bytes(name or "", raw, content_type) and _name_matches_sniffed_type(
            name or "", raw, content_type
        )
    except Exception:
        return False


def _consume_pending_name(domain: str, name: str) -> None:
    """Remove this exact name from the domain's pending queue (not just the oldest one)."""
    d = _pending_name_key(domain)
    want = (name or "").strip().lower()
    if not d or not want:
        return
    surface = _current_monitor_surface(domain)
    alias_keys = {_upload_surface_prefix(a, surface) for a in (upload_domain_aliases(domain) or [])}
    alias_keys.add(d)
    with _DOMAIN_PENDING_NAMES_LOCK:
        for key in list(_DOMAIN_PENDING_NAMES.keys()):
            if key not in alias_keys:
                continue
            qq = _DOMAIN_PENDING_NAMES.get(key) or []
            for i, v in enumerate(qq):
                if (v or "").strip().lower() == want:
                    qq.pop(i)
                    break
            if qq:
                _DOMAIN_PENDING_NAMES[key] = qq
            else:
                _DOMAIN_PENDING_NAMES.pop(key, None)


def _pick_fitting_pending_index(qq: list, raw: bytes = b"", content_type: str = "") -> int:
    """Index of the oldest pending name that fits these bytes (FIFO among fitting names).

    Parallel uploads finish out of order: a PNG body must not take "report.pdf" just
    because that name was queued first. 0 when there are no bytes; -1 when nothing fits.
    """
    if not qq:
        return -1
    if not raw:
        return 0
    # Exact byte size from create-file wins over queue order.
    for i, val in enumerate(qq):
        if _size_agrees(str(val or ""), raw) is True:
            return i
    for i, val in enumerate(qq):
        if _size_agrees(str(val or ""), raw) is False:
            continue  # create-file said this name is a different size — never these bytes
        try:
            if _name_fits_upload_bytes(str(val or ""), raw, content_type) and _name_matches_sniffed_type(
                str(val or ""), raw, content_type
            ):
                return i
        except Exception:
            continue
    # Nothing fits these bytes: take NO name. A wrong name (an xlsx or a text file
    # labeled "TNPSC_Signature.jpg") is worse than a placeholder bound later on Send.
    return -1


def _name_matches_sniffed_type(name: str, raw: bytes, content_type: str = "") -> bool:
    """True when the name's extension family agrees with the bytes' magic (or bytes are untyped)."""
    n = (name or "").strip().lower().rsplit("/", 1)[-1]
    ext = n.rsplit(".", 1)[-1] if "." in n else ""
    d = raw[:16] if raw else b""
    if d[:5] == b"%PDF-":
        fam = {"pdf"}
    elif d[:3] == bytes((0xFF, 0xD8, 0xFF)):
        fam = {"jpg", "jpeg", "jfif", "jpe", "jif", "pjpeg", "pjp"}
    elif d[:4] == bytes((0x89, 0x50, 0x4E, 0x47)):
        fam = {"png", "apng"}
    elif d.startswith((b"GIF87a", b"GIF89a")):
        fam = {"gif"}
    elif d[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        fam = {"webp"}
    elif d[:2] == b"PK":
        fam = {"docx", "xlsx", "pptx", "zip", "odt", "ods", "odp", "odg", "jar", "apk", "epub", "xlsm", "docm", "pptm", "xlsb", "dotx", "xltx", "potx", "ppsx", "vsdx", "kmz", "ipa", "whl", "nupkg", "3mf", "sketch", "key", "pages", "numbers", "crx", "xpi", "aar", "msix", "appx", "cbz", "xps", "oxps", "usdz", "idml", "ora", "fig"}
    elif d[:4] == bytes((0xD0, 0xCF, 0x11, 0xE0)):
        fam = {"doc", "xls", "ppt", "msg", "msi", "pub", "vsd", "dot", "xlt", "pot", "pps", "mpp", "wps", "et", "dps", "hwp"}
    else:
        # No magic: plain text (csv/env/code/...) or an unknown binary. Plain text must
        # not take an image / pdf / office / archive name.
        if ext in _BINARY_ONLY_EXTS and raw and not _looks_binary_blob(raw):
            return False
        return True
    return not ext or ext in fam


_BINARY_ONLY_EXTS = frozenset({
    "jpg", "jpeg", "jfif", "png", "gif", "webp", "bmp", "tif", "tiff", "heic", "heif", "avif", "ico",
    "pdf", "docx", "xlsx", "pptx", "doc", "xls", "ppt", "odt", "ods", "odp", "epub",
    "zip", "rar", "7z", "gz", "tgz", "bz2", "xz", "jar", "apk", "exe", "dll", "msi",
    "mp3", "wav", "flac", "ogg", "m4a", "aac", "mp4", "mov", "avi", "mkv", "webm",
})


def take_pending_upload_name_for_domain(domain: str, raw: bytes = b"", content_type: str = "") -> str:
    """Consume one pending real name for this domain (oldest one that fits the bytes).

    Skip names already shown on a cached file so File A's name cannot label File B.
    """
    raw_d = (domain or "").strip().lower()
    d = _pending_name_key(domain)
    if not d:
        return ""
    surface = _current_monitor_surface(domain)
    alias_keys = [_upload_surface_prefix(a, surface) for a in (upload_domain_aliases(domain) or [])]
    got = ""
    with _DOMAIN_PENDING_NAMES_LOCK:
        _purge_pending_names_locked()

        def _pop_from(key: str) -> str:
            qq = _DOMAIN_PENDING_NAMES.get(key) or []
            if not qq:
                return ""
            pick = _pick_fitting_pending_index(qq, raw, content_type)
            if pick < 0:
                return ""  # no queued name fits these bytes: leave the queue untouched
            val = qq.pop(pick)
            if not qq:
                _DOMAIN_PENDING_NAMES.pop(key, None)
            else:
                _DOMAIN_PENDING_NAMES[key] = qq
            return val

        while True:
            val = _pop_from(d)
            if not val:
                for key in alias_keys:
                    if key != d:
                        val = _pop_from(key)
                        if val:
                            break
            if not val:
                break
            if _is_real_user_upload_name(val):
                got = val
                break
    # Iterative fallback — avoid RecursionError if _upload_name_already_cached
    # keeps returning True for every pending name (max 10 attempts).
    _attempts = 0
    while got and _upload_name_already_cached(raw_d, got) and _attempts < 10:
        _attempts += 1
        with _DOMAIN_PENDING_NAMES_LOCK:
            _purge_pending_names_locked()
            _next_val = ""
            qq = _DOMAIN_PENDING_NAMES.get(d) or []
            if qq:
                _pick = _pick_fitting_pending_index(qq, raw, content_type)
                _next_val = qq.pop(_pick) if _pick >= 0 else ""
                if not qq:
                    _DOMAIN_PENDING_NAMES.pop(d, None)
                else:
                    _DOMAIN_PENDING_NAMES[d] = qq
        if not _next_val or not _is_real_user_upload_name(_next_val):
            got = ""
            break
        got = _next_val
    return got if _is_real_user_upload_name(got) and not _upload_name_already_cached(raw_d, got) else ""


def list_pending_upload_names_for_domain(domain: str) -> list[str]:
    """Copy of pending real names (do not consume) — used to label multi-file Sends."""
    d = _pending_name_key(domain)
    if not d:
        return []
    surface = _current_monitor_surface(domain)
    out: list[str] = []
    with _DOMAIN_PENDING_NAMES_LOCK:
        _purge_pending_names_locked()
        keys = [d]
        for alias in (upload_domain_aliases(domain) or []):
            key = _upload_surface_prefix(alias, surface)
            if key not in keys:
                keys.append(key)
        seen: set[str] = set()
        for key in keys:
            for n in _DOMAIN_PENDING_NAMES.get(key) or []:
                if n and _is_real_user_upload_name(n) and n.lower() not in seen:
                    seen.add(n.lower())
                    out.append(n)
    return out


def rename_recent_nameless_caches(domain: str, name: str, file_id: str = "") -> int:
    """Stamp a learned real name onto recent nameless cached uploads (any Target).

    ChatGPT/Gemini often cache bytes first (CDN PUT) and only later return
    {id, filename} on the create-file response. Without this, Prompt Logs stay
    'attachment' even after the real name is on the wire.
    """
    got = _sanitize_upload_filename(name or "")
    if not got or not _is_real_user_upload_name(got):
        return 0
    fid = (file_id or "").strip()
    aliases = upload_domain_aliases(domain) or [((domain or "").strip().lower())]
    aliases = [a for a in aliases if a]
    if not aliases:
        return 0
    changed = 0
    surface = _current_monitor_surface(domain)
    with _UPLOAD_FILE_CACHE_LOCK:
        _purge_upload_file_cache()
        candidates: list[dict] = []
        seen: set[str] = set()
        for alias in aliases:
            for entry in list(_UPLOAD_FILE_QUEUES.get(_upload_queue_key(alias, surface), [])):
                if not _entry_matches_surface(entry, surface):
                    continue
                uid = str(entry.get("cache_uid") or id(entry))
                if uid in seen:
                    continue
                seen.add(uid)
                candidates.append(entry)
            latest = _UPLOAD_FILE_CACHE.get(_upload_cache_key(alias, "latest", surface=surface))
            if latest and _entry_matches_surface(latest, surface):
                uid = str(latest.get("cache_uid") or id(latest))
                if uid not in seen:
                    seen.add(uid)
                    candidates.append(latest)
        # Prefer file_id match; else match by name; else oldest nameless real-byte cache; else latest without id.
        targets: list[dict] = []
        if fid:
            for e in candidates:
                efid = (e.get("file_id") or "").strip()
                if efid and (efid == fid or efid == fid[5:] or ("file-" + efid) == fid):
                    targets.append(e)
        if not targets and got:
            for e in candidates:
                efid = (e.get("file_id") or "").strip()
                efname = (e.get("file_name") or "").strip().lower()
                if not efid and efname and (efname == got.lower() or efname == got.rsplit(".", 1)[0].lower()):
                    targets.append(e)
                    break
        if not targets:
            nameless = [
                e for e in candidates
                if not _is_real_user_upload_name((e.get("file_name") or "").strip())
                and isinstance(e.get("raw_bytes"), (bytes, bytearray))
                and len(e.get("raw_bytes") or b"") >= 64
                and _size_agrees(got, bytes(e.get("raw_bytes") or b"")) is not False
            ]
            # Exact create-file size first, then oldest.
            nameless.sort(key=lambda e: (
                0 if _size_agrees(got, bytes(e.get("raw_bytes") or b"")) else 1,
                float(e.get("ts") or 0),
            ))
            if nameless:
                targets = [nameless[0]]
        if not targets and candidates and fid:
            # Last resort for bytes that still have no name of their own. A file that already has
            # a different real name IS a different file: renaming it made an older clean upload
            # pass as the new attachment.
            no_fid = [
                e for e in candidates
                if not (e.get("file_id") or "").strip()
                and (
                    _send_name_key(e.get("file_name") or "") == _send_name_key(got)
                    or (not _has_own_upload_name(e) and e.get("upload_reason") != "retained_safe_file")
                )
            ]
            no_fid.sort(key=lambda e: float(e.get("ts") or 0), reverse=True)
            if no_fid:
                targets = [no_fid[0]]
        already = {
            (e.get("file_name") or "").strip().lower()
            for e in candidates
            if _is_real_user_upload_name((e.get("file_name") or "").strip())
        }
        for entry in targets:
            cur = (entry.get("file_name") or "").strip()
            raw = entry.get("raw_bytes") or b""
            if not isinstance(raw, (bytes, bytearray)):
                raw = b""
            raw_b = bytes(raw)
            ct = entry.get("content_type") or ""
            uid = str(entry.get("cache_uid") or id(entry))
            if got.lower() in already:
                # Name already belongs to another file — only keep if this IS that file.
                same = cur.lower() == got.lower()
                if not same:
                    continue
            if not _name_fits_upload_bytes(got, raw_b, ct):
                continue
            if _size_agrees(got, raw_b) is False:
                continue
            if _upload_name_quality(cur, raw_b, ct) < _upload_name_quality(got, raw_b, ct):
                entry["file_name"] = _ensure_name_has_extension(got, raw_b, ct)
            if fid:
                entry["file_id"] = fid
                entry_surface = str(entry.get("monitor") or "").strip().lower() or surface
                for alias in aliases:
                    _UPLOAD_FILE_CACHE[_upload_cache_key(alias, "id", fid, surface=entry_surface)] = entry
                    if fid.startswith("file-"):
                        _UPLOAD_FILE_CACHE[_upload_cache_key(alias, "id", fid[5:], surface=entry_surface)] = entry
                    else:
                        _UPLOAD_FILE_CACHE[_upload_cache_key(alias, "id", f"file-{fid}", surface=entry_surface)] = entry
            if raw:
                remember_upload_name_by_bytes(bytes(raw), entry["file_name"])
            if fid:
                remember_upload_filename(fid, entry["file_name"])
            changed += 1
            already.add(entry["file_name"].lower())
            print(
                f"[Gateway Proxy] FILE NAME retro-bound | {domain} | "
                f"{cur or 'attachment'} -> {entry['file_name']}"
            )
    return changed


# Content hash → filename for nameless re-uploads.
_CONTENT_HASH_NAME_REGISTRY: dict[str, str] = {}
_CONTENT_HASH_NAME_LOCK = threading.Lock()
_CONTENT_HASH_NAME_MAX = 10_000


def _bytes_name_fingerprint(raw: bytes) -> str:
    """Full-content fingerprint (head/tail-only hashing merged different files)."""
    if not raw:
        return ""
    return f"{len(raw)}|{hashlib.blake2b(raw, digest_size=16).hexdigest()}"


def remember_upload_name_by_bytes(raw: bytes, name: str) -> None:
    got = _sanitize_upload_filename(name or "")
    if not got or not _is_real_user_upload_name(got):
        return
    if raw and not _name_fits_upload_bytes(got, raw or b"", ""):
        return
    key = _bytes_name_fingerprint(raw or b"")
    if not key:
        return
    with _CONTENT_HASH_NAME_LOCK:
        _CONTENT_HASH_NAME_REGISTRY[key] = got
        while len(_CONTENT_HASH_NAME_REGISTRY) > _CONTENT_HASH_NAME_MAX:
            _CONTENT_HASH_NAME_REGISTRY.pop(next(iter(_CONTENT_HASH_NAME_REGISTRY)), None)


def lookup_upload_name_by_bytes(raw: bytes) -> str:
    key = _bytes_name_fingerprint(raw or b"")
    if not key:
        return ""
    with _CONTENT_HASH_NAME_LOCK:
        got = _CONTENT_HASH_NAME_REGISTRY.get(key) or ""
    return got if _is_real_user_upload_name(got) else ""


def ingest_upload_filenames_from_body(raw_text: str, domain: str = "", queue_pending: bool = True) -> None:
    """Learn file_id→name pairs from any Target's JSON (request OR response).

    queue_pending=False (page loads, chat history, search, file library): only the
    file_id→name registry is updated. Those bodies list OLD attachments; queueing them
    as pending names stamped an old file's name on the next new upload.
    """
    if not raw_text or len(raw_text) < 8:
        return
    if not queue_pending:
        domain = ""  # every pending-queue / rename step below is gated on domain
    id_map = extract_file_id_name_map(raw_text)
    for fid, name in id_map.items():
        remember_upload_filename(fid, name)
        if domain:
            remember_pending_upload_name_for_domain(domain, name)
            try:
                rename_recent_nameless_caches(domain, name, fid)
            except Exception:
                pass
    # Standalone create-file payloads without an id
    for m in re.finditer(
        r'["\'](?:file_name|fileName|filename|original_name|originalName|original_filename|originalFilename)["\']\s*:\s*["\']([^"\']+)["\']',
        raw_text,
        re.I,
    ):
        got = _sanitize_upload_filename(m.group(1))
        if got and _is_real_user_upload_name(got) and domain:
            remember_upload_filename(f"__pending__:{got.lower()}", got)
            if domain:
                remember_pending_upload_name_for_domain(domain, got)
                # No file_id: do NOT stamp the oldest nameless cache — that
                # reused File A's name on File B. Handshake pending is enough.
    # Deep JSON walk — ChatGPT/Gemini nest {id, filename} under data/file/attachment.
    stripped = (raw_text or "").lstrip()
    if stripped[:1] in ("{", "["):
        try:
            data = json.loads(raw_text)
        except Exception:
            data = None
        if data is not None:
            for fid, name in _walk_json_file_id_names(data).items():
                remember_upload_filename(fid, name)
                if domain:
                    remember_pending_upload_name_for_domain(domain, name)
                    try:
                        rename_recent_nameless_caches(domain, name, fid)
                    except Exception:
                        pass


def _walk_json_file_id_names(obj, out: dict[str, str] | None = None, depth: int = 0) -> dict[str, str]:
    """Recursively collect id↔filename pairs from any vendor JSON shape."""
    if out is None:
        out = {}
    if depth > 12 or obj is None:
        return out
    if isinstance(obj, dict):
        fid = ""
        for k in (
            "file_id", "fileId", "file_uuid", "fileUuid", "attachment_id",
            "attachmentId", "docId", "doc_id", "document_id", "documentId",
            "document_url", "documentUrl", "file_url", "fileUrl",
            "upload_id", "uploadId", "blob_id", "blobId", "asset_id", "assetId",
            "media_id", "mediaId", "storage_id", "storageId", "source_id", "sourceId",
            "kb_id", "dataset_id", "id",
        ):
            v = obj.get(k)
            if isinstance(v, str) and len(v.strip()) >= 6:
                fid = v.strip()
                break
        name = ""
        name_q = 0
        name_field = ""
        for k in (
            "filename", "file_name", "fileName", "original_filename", "originalFilename",
            "original_name", "originalName",
            "document_name", "documentName", "doc_name", "docName",
            "file", "path",
        ):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                cand = _sanitize_upload_filename(v)
                if not cand or not _is_real_user_upload_name(cand):
                    continue
                q = _upload_name_quality(cand)
                if q > name_q:
                    name = cand
                    name_q = q
                    name_field = k
        if fid and name and _json_name_field_ok(name, name_field):
            prev = out.get(fid)
            if not prev or _upload_name_quality(name) > _upload_name_quality(prev):
                out[fid] = name
                if fid.startswith("file-"):
                    out[fid[5:]] = name
                else:
                    out["file-" + fid] = name
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _walk_json_file_id_names(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)):
                _walk_json_file_id_names(v, out, depth + 1)
    return out


def extract_file_id_name_map(raw_text: str) -> dict[str, str]:
    """Map ChatGPT/Claude file_id → real filename when both appear near each other."""
    out: dict[str, str] = {}
    if not raw_text:
        return out

    def _put(fid: str, name: str) -> None:
        fid = (fid or "").strip()
        name = _sanitize_upload_filename(name or "")
        if not fid or not name or not _is_real_user_upload_name(name):
            return
        # Skip opaque ChatGPT ids mistaken for names
        if fid.lower() in ("file", "id", "name", "type", "role", "user"):
            return
        # Prefer file-like names; reject bare product/chat labels even if they slipped through.
        if not _has_any_file_extension(name) and not re.search(r"[\d()]", name):
            return
        prev = out.get(fid)
        # First real filename for this id wins. A later .pdf must not replace
        # notes.txt just because ".pdf" scores higher (that swapped names).
        if prev and _has_any_file_extension(prev):
            return
        if prev and _upload_name_quality(prev) >= _upload_name_quality(name):
            return
        out[fid] = name
        if fid.startswith("file-"):
            out[fid[5:]] = name
        else:
            out["file-" + fid] = name

    # Wider window — id/name may be far apart in JSON.
    # Prefer explicit file_* keys; bare name/title only when value has an extension.
    for m in re.finditer(
        r'(?:file_id|fileId)\s*"?\s*:\s*"((?:file-)?[A-Za-z0-9_-]{6,})"[^}]{0,800}?'
        r'(?:file_name|fileName|filename|original_name|originalName|original_filename|originalFilename)\s*"?\s*:\s*"([^"]+)"',
        raw_text,
        re.I,
    ):
        _put(m.group(1), m.group(2))
    for m in re.finditer(
        r'(?:file_name|fileName|filename|original_name|originalName|original_filename|originalFilename)\s*"?\s*:\s*"([^"]+)"[^}]{0,800}?'
        r'(?:file_id|fileId)\s*"?\s*:\s*"((?:file-)?[A-Za-z0-9_-]{6,})"',
        raw_text,
        re.I,
    ):
        _put(m.group(2), m.group(1))
    for m in re.finditer(
        r'(?:file_id|fileId|id)\s*"?\s*:\s*"((?:file-)?[A-Za-z0-9_-]{6,})"[^}]{0,800}?'
        r'(?:name|title)\s*"?\s*:\s*"([^"]+\.[A-Za-z0-9]{1,8})"',
        raw_text,
        re.I,
    ):
        _put(m.group(1), m.group(2))
    for m in re.finditer(
        r'(?:name|title)\s*"?\s*:\s*"([^"]+\.[A-Za-z0-9]{1,8})"[^}]{0,800}?'
        r'(?:file_id|fileId|id)\s*"?\s*:\s*"((?:file-)?[A-Za-z0-9_-]{6,})"',
        raw_text,
        re.I,
    ):
        _put(m.group(2), m.group(1))
    # ChatGPT file-service:// / sediment:// pointers next to a filename
    for m in re.finditer(
        r'(?:file-service://file-|sediment://file-)([A-Za-z0-9_-]{6,})[^\n]{0,2500}?'
        r'(?:file_name|fileName|filename)\s*"?\s*:\s*"([^"]+)"',
        raw_text,
        re.I,
    ):
        _put("file-" + m.group(1), m.group(2))
        _put(m.group(1), m.group(2))
    for m in re.finditer(
        r'(?:file_name|fileName|filename)\s*"?\s*:\s*"([^"]+)"[^\n]{0,2500}?'
        r'(?:file-service://file-|sediment://file-)([A-Za-z0-9_-]{6,})',
        raw_text,
        re.I,
    ):
        _put("file-" + m.group(2), m.group(1))
        _put(m.group(2), m.group(1))
    # Structured JSON wins over regex (avoids grabbing nearby "name":"screenshot").
    stripped = (raw_text or "").lstrip()
    if stripped[:1] in "{[":
        try:
            data = json.loads(raw_text)
        except Exception:
            data = None
        if data is not None:
            for fid, name in _walk_json_file_id_names(data).items():
                _put(fid, name)
    return out


def _upload_content_fingerprint(entry: dict) -> str:
    """Stable-ish fingerprint so the same PDF cached as real name + document.pdf merges.

    Distinct ChatGPT file_ids must never collapse together — even when extract_pdf
    truncates similar headers — or multi-file Prompt Logs lose names (Mac/Claude style).
    """
    raw = entry.get("raw_bytes") or b""
    if not isinstance(raw, (bytes, bytearray)):
        raw = b""
    raw = bytes(raw)
    fid = (entry.get("file_id") or "").strip().lower()
    if not raw:
        return f"empty|{fid or id(entry)}"
    body_fp = entry.get("_body_fp")
    if not body_fp or not str(body_fp).startswith(f"{len(raw)}|"):
        body_fp = _bytes_name_fingerprint(raw)
        entry["_body_fp"] = body_fp
    if fid:
        return f"id|{fid}|{body_fp}"
    return body_fp


def _prefer_named_upload(a: dict, b: dict) -> dict:
    """Keep the entry with the more user-real filename and more complete bytes."""
    an = (a.get("file_name") or "").strip()
    bn = (b.get("file_name") or "").strip()
    a_real = _is_real_user_upload_name(an)
    b_real = _is_real_user_upload_name(bn)

    ar = a.get("raw_bytes") or b""
    br = b.get("raw_bytes") or b""
    ar_len = len(ar) if isinstance(ar, (bytes, bytearray)) else 0
    br_len = len(br) if isinstance(br, (bytes, bytearray)) else 0

    if a_real and not b_real:
        if br_len > ar_len:
            a["raw_bytes"] = br
            if b.get("content_type"):
                a["content_type"] = b.get("content_type")
        return a
    if b_real and not a_real:
        if ar_len > br_len:
            b["raw_bytes"] = ar
            if a.get("content_type"):
                b["content_type"] = a.get("content_type")
        return b

    # Both real or both placeholder: prefer the one with more bytes
    if br_len > ar_len:
        return b
    if ar_len > br_len:
        return a

    # Same bytes: prefer longer name, or newer timestamp
    if len(bn) > len(an):
        return b
    if len(an) > len(bn):
        return a
    if float(b.get("ts") or 0) > float(a.get("ts") or 0):
        return b
    return a


def _dedupe_cached_uploads_by_bytes(cached_list: list[dict]) -> list[dict]:
    """One row per distinct file — deduplicates across chunks, file_id aliases, and duplicate caches."""
    if not cached_list or len(cached_list) <= 1:
        return cached_list

    # Step 1: Group by non-empty file_id (normalizing "file-" prefix)
    id_groups: dict[str, list[dict]] = {}
    remaining: list[dict] = []
    for e in cached_list:
        fid = (e.get("file_id") or "").strip().lower()
        if fid and fid not in ("null", "none", "undefined"):
            norm_fid = fid if not fid.startswith("file-") else fid[5:]
            id_groups.setdefault(norm_fid, []).append(e)
        else:
            remaining.append(e)

    collapsed_from_id: list[dict] = []
    for fid, members in id_groups.items():
        best = members[0]
        for m in members[1:]:
            best = _prefer_named_upload(best, m)
        collapsed_from_id.append(best)

    all_candidates = collapsed_from_id + remaining
    if len(all_candidates) <= 1:
        return all_candidates

    # Step 2: Group by identical content bytes
    bytes_groups: dict[str, list[dict]] = {}
    no_bytes: list[dict] = []
    for e in all_candidates:
        raw = e.get("raw_bytes") or b""
        if isinstance(raw, (bytes, bytearray)) and len(raw) >= 16:
            fp = _bytes_name_fingerprint(bytes(raw))
            bytes_groups.setdefault(fp, []).append(e)
        else:
            no_bytes.append(e)

    collapsed_from_bytes: list[dict] = []
    for fp, members in bytes_groups.items():
        named: dict[str, dict] = {}
        unnamed: list[dict] = []
        for e in members:
            n = (e.get("file_name") or "").strip()
            if _is_real_user_upload_name(n):
                k = n.lower()
                named[k] = e if k not in named else _prefer_named_upload(named[k], e)
            else:
                unnamed.append(e)
        if named and (len(named) > 1 or unnamed):
            # Same bytes under several names: a name whose type cannot be these bytes
            # (text labeled "photo.jpg") is a stale/borrowed label, not a second file.
            _b = members[0].get("raw_bytes") or b""
            _b = bytes(_b) if isinstance(_b, (bytes, bytearray)) else b""
            fitting = {
                k: e for k, e in named.items()
                if _pending_name_fits(e.get("file_name") or "", _b, e.get("content_type") or "")
            }
            if fitting:
                named = fitting
            elif unnamed:
                named = {}  # every name is borrowed: keep the file's own (placeholder) row
        if named:
            collapsed_from_bytes.extend(named.values())
        else:
            best = unnamed[0]
            for e in unnamed[1:]:
                best = _prefer_named_upload(best, e)
            collapsed_from_bytes.append(best)

    final_candidates = collapsed_from_bytes + no_bytes
    if len(final_candidates) <= 1:
        return final_candidates

    # Step 3: Group by identical real filename uploaded within the same 90-second burst
    # (merges chunk 1 and chunk 2 with different byte lengths into the complete file)
    # Same name is NOT the same file: two uploads named "report.docx" with different
    # content are two files and each gets predicted + logged. Merge only a name-only
    # placeholder, or an upload chunk that is part of the other entry's bytes.
    def _rb(x: dict) -> bytes:
        r = x.get("raw_bytes") or b""
        return bytes(r) if isinstance(r, (bytes, bytearray)) else b""

    def _same_file(a: dict, b: dict) -> bool:
        ra, rb = _rb(a), _rb(b)
        # Empty / name-only rows belong to the sibling that already has bytes.
        if not ra or not rb:
            return True
        if ra == rb:
            return True
        # Tiny files are real attachments. Different bytes = different files.
        short, long_ = (ra, rb) if len(ra) <= len(rb) else (rb, ra)
        return long_.startswith(short) or long_.endswith(short)  # chunk of the same upload

    out: list[dict] = []
    name_groups: dict[str, list[dict]] = {}
    for e in final_candidates:
        n = (e.get("file_name") or "").strip()
        if _is_real_user_upload_name(n):
            group = name_groups.setdefault(n.lower(), [])
            for gi, prev in enumerate(group):
                if _same_file(prev, e):
                    group[gi] = _prefer_named_upload(prev, e)
                    break
            else:
                group.append(e)
        else:
            out.append(e)
    for group in name_groups.values():
        out.extend(group)
    out.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
    return out


# Sibling files from the SAME attach gesture (multi-select) land close together.
# Do NOT use the full 15m cache TTL for "same Send" — that re-attached old files.
_UPLOAD_BURST_WINDOW = 12.0          # 1-file / unknown: only the newest gesture
_UPLOAD_MULTI_BURST_WINDOW = 900.0   # large multi-select (100+ files) can take many minutes
# Max gap between successive uploads in one multi-select batch (slow large PDFs).
_UPLOAD_CONTIGUOUS_GAP = 120.0


def newest_contiguous_upload_burst(
    entries: list[dict],
    *,
    gap_s: float | None = None,
    max_files: int = 0,
) -> list[dict]:
    """Keep every file from the newest attach batch; never silent-drop siblings.

    Walk newest→oldest. Stop only when the gap to the previous file exceeds ``gap_s``
    (a prior unrelated attach). Span may be many minutes for 100–1000 file batches.
    """
    if not entries:
        return []
    gap = float(_UPLOAD_CONTIGUOUS_GAP if gap_s is None else gap_s)
    cap = int(max_files) if max_files and max_files > 0 else int(_UPLOAD_FILE_QUEUE_MAX or 5000)
    items = sorted(entries, key=lambda e: float(e.get("ts") or 0), reverse=True)
    burst = [items[0]]
    for e in items[1:]:
        if len(burst) >= max(1, cap):
            break
        prev = float(burst[-1].get("ts") or 0)
        ts = float(e.get("ts") or 0)
        if prev - ts > gap:
            break
        burst.append(e)
    return burst


def retain_cached_uploads_for_send(
    cached_list: list[dict],
    expected_n: int,
    raw_text: str = "",
) -> list[dict]:
    """Decide which cached uploads belong to THIS Send — never drop multi-batch siblings.

    Historical bug: ``expected_n <= 1`` forced ``[:1]``, so when Send JSON under-counted
    attachments, 99/100 files vanished from extract/rule/log.
    """
    if not cached_list:
        return []
    declared = 0
    try:
        body = raw_text or ""
        names = [
            n for n in extract_all_attachment_filenames_from_send(body)
            if _is_real_user_upload_name(n)
        ]
        ids = _extract_file_ids_from_chat(body)
        declared = max(len(names), len(ids), int(expected_n or 0))
    except Exception:
        declared = int(expected_n or 0)

    def _substantial(e: dict) -> bool:
        # A tiny file ("pin 613002", a 10-byte .txt) is a REAL attachment: judge it by its
        # bytes OR its real name, never by the old 32-byte floor (that dropped every small
        # sibling whenever one bigger file was in the same Send -> only 1/N files checked).
        return (
            len(e.get("raw_bytes") or b"") >= 32
            or _is_real_user_upload_name((e.get("file_name") or "").strip())
        )

    real = [e for e in cached_list if _substantial(e)]
    pool = real if real else list(cached_list)
    # The Send names MORE files than we have substantial rows -> top up with the newest
    # remaining non-empty small uploads instead of silently skipping them.
    if declared > len(pool):
        _rest = [
            e for e in cached_list
            if e not in pool and len(e.get("raw_bytes") or b"") >= 1
        ]
        _rest.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
        pool = list(pool) + _rest[: declared - len(pool)]

    ordered = sorted(
        pool,
        key=lambda x: (_substantial(x), float(x.get("ts") or 0)),
        reverse=True,
    )

    # Desktop apps (ChatGPT/Claude/Gemini/Copilot): sequential CDN PUTs often sit
    # 45–180s apart. Use MULTI window (same as _drop_stale), not the 45s single gap.
    _multi_gap = float(_UPLOAD_MULTI_BURST_WINDOW)

    if declared == 1:
        # Send JSON often under-counts multi-select (1 id/name while 4 files uploaded).
        # If the newest contiguous burst has several substantial files, keep the whole
        # burst so every sibling is extracted/predicted — never silent-drop to [:1].
        burst = newest_contiguous_upload_burst(
            ordered,
            gap_s=_multi_gap,
            max_files=int(_UPLOAD_FILE_QUEUE_MAX or 5000),
        )
        substantial_burst = [e for e in burst if _substantial(e)]
        if len(substantial_burst) > 1:
            return substantial_burst
        return ordered[:1]

    if declared > 1:
        # Prefer contiguous newest burst, then hard-cap to declared.
        burst = newest_contiguous_upload_burst(
            ordered, gap_s=_multi_gap, max_files=declared
        )
        # Send JSON often under-counts. Extra substantial siblings in this attach
        # burst stay in the batch — never burst[:declared] when more files arrived.
        full_burst = newest_contiguous_upload_burst(
            ordered,
            gap_s=_multi_gap,
            max_files=int(_UPLOAD_FILE_QUEUE_MAX or 5000),
        )
        substantial_burst = [e for e in full_burst if _substantial(e)]
        if len(substantial_burst) > declared:
            return substantial_burst
        if len(burst) >= declared:
            return burst[:declared] if len(substantial_burst) <= declared else substantial_burst
        # Under-bound burst (slow uploads / gaps): still keep up to declared from pool.
        return ordered[:declared] if len(ordered) >= declared else ordered

    # Unknown count: keep the full newest contiguous batch (100+ files OK).
    burst = newest_contiguous_upload_burst(pool, gap_s=_multi_gap)
    return burst if burst else pool[:1]


def _has_known_file_magic(data: bytes) -> bool:
    d = data[:16] if data else b""
    return bool(
        d[:5] == b"%PDF-" or d[:2] == b"PK" or d[:3] == b"\xff\xd8\xff"
        or d.startswith((b"\x89PNG", b"GIF8", b"RIFF", b"ID3", b"OggS", b"\x1f\x8b",
                         b"\xd0\xcf\x11\xe0", b"7z\xbc\xaf", b"Rar!", b"fLaC", b"BM",
                         b"II*\x00", b"MM\x00*"))
        or d[4:8] == b"ftyp" or d[:4] == b"\x1aE\xdf\xa3"
        or (len(d) >= 4 and d[:4] == b"Rar!")
    )


def _looks_binary_blob(data: bytes) -> bool:
    head = (data or b"")[:1024]
    if not head:
        return False
    if b"\x00" in head:
        return True
    bad = sum(1 for b in head if b < 9 or (13 < b < 32) or b > 126)
    return bad / len(head) > 0.30


def _upload_evidence(e: dict) -> int:
    """3 = real user name, 2 = known file magic, 1 = readable text file, 0 = opaque blob."""
    raw = e.get("raw_bytes") or b""
    raw = bytes(raw) if isinstance(raw, (bytes, bytearray)) else b""
    if _is_real_user_upload_name((e.get("file_name") or "").strip()):
        return 3
    if len(raw) >= 12 and _has_known_file_magic(raw):
        return 2
    if len(raw) >= 256 and not _looks_binary_blob(raw) and raw.lstrip()[:1] not in (b"{", b"[", b"<"):
        return 1
    return 0


def _rank_uploads(cached_list: list[dict], keep: int) -> list[dict]:
    """Strongest evidence first (then newest); return at most `keep`, in upload order."""
    ranked = sorted(
        cached_list,
        key=lambda e: (_upload_evidence(e), float(e.get("ts") or 0)),
        reverse=True,
    )[: max(1, keep)]
    return sorted(ranked, key=lambda e: float(e.get("ts") or 0))


def _drop_stale_and_partial_uploads(cached_list: list[dict]) -> list[dict]:
    """Keep only the newest upload burst; drop headerless binary continuation chunks.

    Without this every abandoned attach / chunk since the last Send was logged as its
    own 'attachment (k/22)' row on the next Send.

    Multi-file (ChatGPT desktop Azure PUTs, etc.): successive siblings often span
    tens of seconds — NEVER flatten to a 12s window (that kept only the last file).
    Use contiguous-gap burst so all files from one attach gesture survive.
    """
    if not cached_list or len(cached_list) <= 1:
        return cached_list
    items = sorted(cached_list, key=lambda e: float(e.get("ts") or 0))

    def _raw(e: dict) -> bytes:
        r = e.get("raw_bytes") or b""
        return bytes(r) if isinstance(r, (bytes, bytearray)) else b""

    def _substantial(e: dict) -> bool:
        return (
            len(_raw(e)) >= 32
            or _is_real_user_upload_name((e.get("file_name") or "").strip())
            or _has_known_file_magic(_raw(e))
        )

    substantial = [e for e in items if _substantial(e)]
    if len(substantial) >= 2:
        # Multi-select batch: keep newest contiguous siblings (gap-based), not 12s flat.
        # Gemini Ask desktop uploads files one-after-another (resumable complete → next
        # picker file); gaps often exceed 45s while a large PDF uploads.
        burst = newest_contiguous_upload_burst(
            substantial,
            max_files=int(_UPLOAD_FILE_QUEUE_MAX or 5000),
            gap_s=_UPLOAD_MULTI_BURST_WINDOW,
        )
        # Also keep non-substantial siblings that sit inside the same time span
        # (tiny text next to big PDFs in one attach).
        if burst:
            lo = min(float(e.get("ts") or 0) for e in burst)
            hi = max(float(e.get("ts") or 0) for e in burst)
            burst_uids = {id(e) for e in burst}
            for e in items:
                if id(e) in burst_uids:
                    continue
                ts = float(e.get("ts") or 0)
                if lo - 0.5 <= ts <= hi + 0.5 and len(_raw(e)) >= 1:
                    burst.append(e)
            burst = sorted(burst, key=lambda e: float(e.get("ts") or 0))
    else:
        newest = float(items[-1].get("ts") or 0)
        burst = [e for e in items if newest - float(e.get("ts") or 0) <= _UPLOAD_BURST_WINDOW]

    with_magic = [e for e in burst if _has_known_file_magic(_raw(e))]
    if with_magic:
        keep = [
            e for e in burst
            if _has_known_file_magic(_raw(e))
            or _is_real_user_upload_name((e.get("file_name") or "").strip())
            or not _looks_binary_blob(_raw(e))     # plain-text files have no magic
            or len(_raw(e)) >= 32                  # nameless image/office sibling
        ]
    else:
        keep = burst
    if len(keep) != len(cached_list):
        print(
            f"[Gateway Proxy] FILE CACHE trimmed {len(cached_list)} -> {len(keep)} "
            f"(stale/partial dropped) | dropped="
            + ", ".join(
                f"{(e.get('file_name') or 'attachment')}:{len(_raw(e))}B:{_raw(e)[:4]!r}"
                for e in items if e not in keep
            )[:600]
        )
    return keep


def _cache_text(entry: dict) -> str:
    raw = entry.get("raw_bytes") or b""
    if not isinstance(raw, (bytes, bytearray)):
        return ""
    return bytes(raw).decode("utf-8", errors="ignore").strip()


def _is_prompt_echo_upload(entry: dict, caption: str) -> bool:
    """True when this cache row is the typed prompt, not a file.

    A real PDF/image/office body is never an echo. A row whose text is exactly
    the caption, or only "File name: …", is the prompt being logged as a second attachment.
    """
    raw = entry.get("raw_bytes") or b""
    if isinstance(raw, (bytes, bytearray)) and _has_known_file_magic(bytes(raw)):
        return False
    text = _cache_text(entry)
    if not text:
        return False
    if text.lower().startswith("file name:") and len(text) < 400:
        return True
    cap = (caption or "").strip()
    return bool(cap) and text == cap


def _drop_prompt_echo_uploads(cached_list: list[dict], caption: str) -> list[dict]:
    """Keep every real file. Drop a sibling row that is only the typed prompt."""
    if len(cached_list) <= 1:
        return cached_list
    echoes = [e for e in cached_list if _is_prompt_echo_upload(e, caption)]
    if not echoes or len(echoes) == len(cached_list):
        return cached_list
    kept = [e for e in cached_list if e not in echoes]
    return kept or cached_list


def _trim_phantom_upload_caches(
    cached_list: list[dict],
    raw_text: str = "",
    caption: str = "",
) -> list[dict]:
    """Drop caption phantoms / duplicate caches on ANY Target Website."""
    if not cached_list:
        return cached_list

    cached_list = _dedupe_cached_uploads_by_bytes(cached_list)
    cached_list = _drop_stale_and_partial_uploads(cached_list)

    # A Send that references NO file (no name/id/attachment object anywhere in the decoded
    # body) must not swallow opaque background blobs as 'attachment' rows (typed 'helo'
    # -> 4 phantom rows). Real files still bind: they carry a name or a known file magic.
    try:
        _ref_names = [
            n for n in extract_all_attachment_filenames_from_send(raw_text or "")
            if _is_real_user_upload_name(n)
        ]
        _ref_count = max(len(_ref_names), _expected_send_attachment_count(raw_text or ""))
    except Exception:
        _ref_count = 0
    if _ref_count == 0:
        strong = [e for e in cached_list if _upload_evidence(e) >= 2]
        if len(strong) != len(cached_list):
            print(
                f"[Gateway Proxy] FILE CACHE phantom blobs ignored: {len(cached_list) - len(strong)} "
                "(no file reference in Send, no file magic/name)"
            )
        cached_list = strong
        if not cached_list:
            return []
    if len(cached_list) <= 1:
        return cached_list

    send_names = [
        n for n in extract_all_attachment_filenames_from_send(raw_text or "")
        if _is_real_user_upload_name(n)
    ]
    expected = 0
    try:
        expected = _expected_send_attachment_count(raw_text or "")
    except Exception:
        expected = len(send_names)
    if len(cached_list) <= 1:
        return cached_list

    realish = [e for e in cached_list if _is_real_user_upload_name((e.get("file_name") or "").strip())]
    fakeish = [e for e in cached_list if not _is_real_user_upload_name((e.get("file_name") or "").strip())]

    # Multi-file Send: never drop nameless siblings just because one row already
    # has a real name — that was causing only 1/N files to predict.
    if expected > 1 and len(cached_list) <= max(expected + 2, expected):
        keep = [
            e for e in cached_list
            if len(e.get("raw_bytes") or b"") >= 64
            or _is_real_user_upload_name((e.get("file_name") or "").strip())
        ]
        if keep:
            keep = _drop_prompt_echo_uploads(keep, caption or "")
            return _dedupe_cached_uploads_by_bytes(keep)

    # Drop tiny caption/metadata phantoms next to a real file. Keep unnamed
    # rows that still look like real documents (multi-file: 1 named + 2 nameless).
    if realish and fakeish:
        tiny_named = [e for e in realish if len(e.get("raw_bytes") or b"") < 256]
        solid_named = [e for e in realish if e not in tiny_named]
        keep_fake = [
            e for e in fakeish
            if len(e.get("raw_bytes") or b"") >= 32
        ]
        # Gemini StreamGenerate logs two rows: a tiny "File name: X" field plus the
        # real bytes labeled "attachment". Move the real name onto the file and drop
        # the name-only phantom so one Send is one file.
        if tiny_named and keep_fake and not solid_named:
            for i, e in enumerate(keep_fake):
                if i < len(tiny_named):
                    moved = (tiny_named[i].get("file_name") or "").strip()
                    if moved and not _is_real_user_upload_name((e.get("file_name") or "").strip()):
                        e["file_name"] = moved
            return _dedupe_cached_uploads_by_bytes(keep_fake)
        if keep_fake:
            keep_fake = [e for e in keep_fake if not _is_prompt_echo_upload(e, caption or "")]
            tiny_named = [e for e in tiny_named if not _is_prompt_echo_upload(e, caption or "")]
            return _dedupe_cached_uploads_by_bytes(solid_named + tiny_named + keep_fake)
        # The site often reports 1 file when several were uploaded. Keep the
        # other byte rows; do not leave only the named one.
        return _dedupe_cached_uploads_by_bytes(realish + fakeish)

    if send_names or expected > 1:
        target = max(len(send_names), expected, 1)
        uniq_real: list[dict] = []
        seen_fp: set[str] = set()
        for e in realish:
            # Same display name must not drop a different file (5 uploads → 4 rows).
            fp = _upload_content_fingerprint(e) or str(e.get("cache_uid") or id(e))
            if fp in seen_fp:
                continue
            seen_fp.add(fp)
            uniq_real.append(e)
        extra = [e for e in fakeish if len(e.get("raw_bytes") or b"") >= 32]
        if uniq_real:
            return _dedupe_cached_uploads_by_bytes(uniq_real + extra)
        # Nameless rows are still separate files. Do not cut them down to the
        # count the site put in the request.
        return _dedupe_cached_uploads_by_bytes(cached_list)

    if (caption or "").strip() and len(cached_list) > 1 and expected <= 1:
        # Only drop small items if they are fake/nameless placeholders (attachment/document),
        # NEVER drop items with real filenames (budget.pdf, notes.csv) or strong evidence!
        real_or_strong = [
            e for e in cached_list
            if _is_real_user_upload_name((e.get("file_name") or "").strip())
            or _upload_evidence(e) >= 2
            or len(e.get("raw_bytes") or b"") >= 256
        ]
        if real_or_strong:
            return _dedupe_cached_uploads_by_bytes(real_or_strong)
    return cached_list


def _bind_real_filenames_to_cached_uploads(cached_list: list[dict], raw_text: str) -> list[dict]:
    """Attach real names from Send body / registries onto cached uploads (any Target)."""
    if not cached_list:
        return cached_list
    id_map = extract_file_id_name_map(raw_text or "")
    send_names = _prefer_real_filenames(
        n for n in extract_all_attachment_filenames_from_send(raw_text or "")
        if _is_real_user_upload_name(n)
    )
    used_names: set[str] = set()
    # If File A's name was stolen onto File B, keep it on the first distinct-bytes
    # row and clear the duplicate so we can bind B's real name.
    seen_name_uid: dict[str, str] = {}
    for entry in cached_list:
        cur = (entry.get("file_name") or "").strip()
        if not _is_real_user_upload_name(cur) or _needs_real_upload_filename(cur):
            continue
        key = cur.lower()
        uid = str(entry.get("cache_uid") or id(entry))
        if key in seen_name_uid and seen_name_uid[key] != uid:
            # Two different files must keep their own names. Blanking the
            # second one let the next file's name get assigned here.
            continue
        seen_name_uid[key] = uid
        used_names.add(key)
    # Domain pending FIFO (do not peek the same latest name onto every row).
    pending_pool: list[str] = []
    try:
        domains = []
        for e in cached_list:
            d = (e.get("domain") or "").strip()
            if d and d not in domains:
                domains.append(d)
        for d in domains:
            for n in list_pending_upload_names_for_domain(d):
                if n and n.lower() not in {x.lower() for x in pending_pool}:
                    pending_pool.append(n)
    except Exception:
        pending_pool = []
    pending_i = 0

    for entry in cached_list:
        cur = (entry.get("file_name") or "").strip()
        fid = (entry.get("file_id") or "").strip()
        raw = entry.get("raw_bytes") or b""
        if not isinstance(raw, (bytes, bytearray)):
            raw = b""
        _id_in_send = bool(fid) and (
            fid in id_map
            or (fid.startswith("file-") and fid[5:] in id_map)
            or (not fid.startswith("file-") and ("file-" + fid) in id_map)
        )
        # The file_id -> name written in THIS Send beats the bytes-hash memory
        # (same content re-uploaded under a new name must take the new name).
        if _needs_real_upload_filename(cur) and raw and not _id_in_send:
            by_bytes = lookup_upload_name_by_bytes(bytes(raw))
            if by_bytes and by_bytes.lower() not in used_names:
                entry["file_name"] = by_bytes
                cur = by_bytes
        if (
            fid and fid in id_map and _is_real_user_upload_name(id_map[fid])
            and _needs_real_upload_filename(cur)
        ):
            incoming = id_map[fid]
            if _name_fits_upload_bytes(incoming, bytes(raw), entry.get("content_type") or "") and (
                _needs_real_upload_filename(cur)
                or _upload_name_quality(incoming, bytes(raw), entry.get("content_type") or "")
                > _upload_name_quality(cur, bytes(raw), entry.get("content_type") or "")
            ):
                entry["file_name"] = incoming
                cur = incoming
                if raw:
                    remember_upload_name_by_bytes(bytes(raw), incoming)
            used_names.add((entry.get("file_name") or cur).lower())
            continue
        if (
            fid.startswith("file-") and fid[5:] in id_map and _is_real_user_upload_name(id_map[fid[5:]])
            and _needs_real_upload_filename(cur)
        ):
            incoming = id_map[fid[5:]]
            if _name_fits_upload_bytes(incoming, bytes(raw), entry.get("content_type") or "") and (
                _needs_real_upload_filename(cur)
                or _upload_name_quality(incoming, bytes(raw), entry.get("content_type") or "")
                > _upload_name_quality(cur, bytes(raw), entry.get("content_type") or "")
            ):
                entry["file_name"] = incoming
                cur = incoming
                if raw:
                    remember_upload_name_by_bytes(bytes(raw), incoming)
            used_names.add((entry.get("file_name") or cur).lower())
            continue
        if fid and _needs_real_upload_filename(cur):
            remembered = lookup_upload_filename(fid)
            if remembered:
                entry["file_name"] = remembered
                cur = remembered
                if raw:
                    remember_upload_name_by_bytes(bytes(raw), remembered)
        if _needs_real_upload_filename(cur):
            # First unused pending name whose type fits THESE bytes (never an old /
            # mismatched name: an xlsx or .env must not become "photo.jpg").
            pending = next(
                (
                    n for n in pending_pool
                    if n.lower() not in used_names
                    and _pending_name_fits(n, bytes(raw), entry.get("content_type") or "")
                ),
                "",
            )
            if pending:
                pending_pool.remove(pending)
                entry["file_name"] = pending
                cur = pending
                if raw:
                    remember_upload_name_by_bytes(bytes(raw), pending)
                try:
                    _consume_pending_name(entry.get("domain") or "", pending)
                except Exception:
                    pass
        if _is_real_user_upload_name(cur) and not _needs_real_upload_filename(cur):
            used_names.add(cur.lower())
            if raw:
                remember_upload_name_by_bytes(bytes(raw), cur)

    unused = [n for n in send_names if n.lower() not in used_names]
    ui = 0
    for i, entry in enumerate(cached_list):
        cur = (entry.get("file_name") or "").strip()
        if _is_real_user_upload_name(cur) and not _needs_real_upload_filename(cur):
            continue
        if ui < len(unused):
            entry["file_name"] = unused[ui]
            raw = entry.get("raw_bytes") or b""
            if isinstance(raw, (bytes, bytearray)) and raw:
                remember_upload_name_by_bytes(bytes(raw), unused[ui])
            used_names.add(unused[ui].lower())
            ui += 1
            continue
        if _is_fake_upload_name(cur) or not cur:
            entry["file_name"] = cur
    return _dedupe_cached_uploads_by_bytes(cached_list)


def _display_label_for_upload(name: str, raw: bytes, content_type: str = "") -> str:
    """Human label for Prompt Logs — real name + ZIP member preview when useful."""
    label = (name or "").strip()
    kind = ""
    try:
        kind = _classify_upload_kind(raw or b"", content_type, label)
    except Exception:
        kind = ""
    if kind == "zip" or label.lower().endswith(".zip"):
        members = _list_zip_member_basenames(raw or b"")
        if members:
            preview = ", ".join(members[:4])
            more = f" +{len(members) - 4} more" if len(members) > 4 else ""
            return f"{label} [{len(members)} files: {preview}{more}]"
    return label


def is_confident_file_upload(
    *,
    fname: str,
    content_type: str,
    raw_bytes: bytes,
    raw_text: str,
    upload_reason: str = "",
    host: str = "",
    path: str = "",
) -> bool:
    """True only for a real user file pick/upload — not chat/telemetry noise.

    Used to CACHE bytes. Prompt Log + Block happen only later on chat Send.
    """
    name = (fname or "").strip()
    name_l = name.lower()
    ct = (content_type or "").lower()
    data = raw_bytes or b""
    reason = (upload_reason or "").lower()
    raw = raw_text or ""
    host_l = (host or "").lower()
    path_l = (path or "").lower().split("?", 1)[0]

    # Any file body on an upload URL is a file, whatever the extension or type.
    if detect_target(host_l)[0] and _path_looks_like_upload(path_l) and len(data) >= 32:
        return True

    # Signed cloud-blob / AI-CDN PUT is the user's file at ANY size (tiny .txt included).
    if reason.startswith("cloud blob storage upload") and len(data) >= 1:
        return True

    # Any host: JSON body that already carries extractable file/voice bytes.
    if data.lstrip()[:1] in (b"{", b"[") and len(data) >= 120:
        j_bytes, _, _ = _extract_bytes_from_json_upload(data, name)
        if j_bytes and len(j_bytes) >= 32:
            return True

    # Google resumable finalize/upload with bytes (tiny .txt attachments included)
    if "google resumable" in reason and len(data) >= 1:
        if any(x in reason for x in ("finalize", "upload", "append")):
            return True
        return False

    # Any extension counts: csv, py, zip, dwg, markdown, and the rest.
    if name and name_l not in _FAKE_UPLOAD_NAMES and "." in name and not _is_fake_upload_name(name):
        ext = name_l.rsplit(".", 1)[-1]
        if 1 <= len(ext) <= 12 and ext.replace("+", "").isalnum():
            return True

    # Magic bytes / known file shapes (strong evidence)
    if len(data) >= 64:
        if data[:5] == b"%PDF-" or b"%PDF-" in data[:4096]:
            return True
        if _looks_like_image(data, ct, name):
            return True
        if _looks_like_audio(data, ct, name):
            return True
        if data[:2] == b"PK" and len(data) >= 512:
            # OOXML / plain zip — CDN PUTs often omit zip CT and use opaque paths.
            if (
                "officedocument" in ct
                or "zip" in ct
                or "octet-stream" in ct
                or not ct
                or name_l.endswith((".zip", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".docm", ".xlsm", ".pptm"))
                or any(x in path_l for x in ("/upload", "/files", "/attachment", "/convert", "/blob", "/object"))
                or reason.startswith("cloud blob")
                or reason.startswith("binary/multipart")
            ):
                return True
        if data.startswith((b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b")) and len(data) >= 64:
            return True
        # Plain JSON document body on CDN / upload (not tiny handshake).
        if data.lstrip()[:1] in (b"{", b"[") and len(data) >= 64:
            if (
                "json" in ct
                or name_l.endswith((".json", ".jsonl", ".geojson", ".ndjson", ".har", ".ipynb"))
                or reason.startswith("cloud blob")
                or reason.startswith("binary/multipart")
                or _path_looks_like_upload(path_l)
            ):
                return True

    # Multipart with non-empty real filename=
    if ("content-disposition" in raw[:4096].lower() and ("filename=" in raw[:4096].lower() or "filename*=" in raw[:4096].lower())):
        m = re.search(r'content-disposition:[^\r\n]*?filename\*?=(?:UTF-8\'\')?["\']?([^"\';\r\n]+)["\']?', raw[:16000], re.I)
        if m:
            got = (m.group(1) or "").strip().strip('"\'')
            if got and _is_real_user_upload_name(got):
                return True

    # Binary content-type alone is NOT enough (media-sync noise).
    # Require upload path + meaningful size + binary type.
    uploadish = _path_looks_like_upload(path_l) or "/media/" in path_l
    if uploadish and len(data) >= 2048 and any(
        x in ct
        for x in (
            "octet-stream", "application/pdf", "image/", "audio/", "video/",
            "msword", "officedocument", "application/zip", "application/json",
            "text/", "application/xml", "application/gzip", "application/x-7z",
            "application/vnd.",
        )
    ):
        return True

    return False


def extract_filename_from_upload(flow: http.HTTPFlow, raw_text: str = "") -> str:
    """Extract uploaded file name from headers, JSON body, multipart body, or URL path."""
    raw_bytes = b""
    try:
        raw_bytes = flow.request.content or b""
    except Exception:
        raw_bytes = b""
    got = _filename_from_multipart_or_headers(raw_bytes, flow.request.headers, raw_text or "")
    if got:
        return got

    # Query / signed URL filename (ChatGPT file-service, Gemini fife)
    try:
        url_name = _filename_from_url(getattr(flow.request, "url", "") or flow.request.path or "")
        if url_name:
            return url_name
    except Exception:
        pass

    # Path parameter if it ends with a file extension
    path_clean = (flow.request.path or "").split("?", 1)[0]
    last_seg = path_clean.rsplit("/", 1)[-1]
    if "." in last_seg:
        name = _sanitize_upload_filename(urllib.parse.unquote(last_seg))
        if name and any(name.lower().endswith(ext) for ext in _UPLOAD_NAME_EXTS):
            return name

    return ""


def extract_pdf_bytes(raw: bytes) -> bytes | None:
    """Return PDF payload if present in raw upload body (direct or multipart)."""
    if not raw:
        return None
    if raw.startswith(b"%PDF-"):
        data = raw
    else:
        # A file that does not start with %PDF- can only be a PDF if it is:
        # 1) multipart form-data (starts with b"--") containing a PDF part, or
        # 2) explicit application/pdf content type in multipart headers.
        # Plain text / code files (like .py containing "%PDF-" string literals) must NOT be treated as PDFs.
        stripped = raw.lstrip()
        if not (stripped.startswith(b"--") or b"application/pdf" in raw[:2048].lower()):
            return None
        idx = raw.find(b"%PDF-", 0, 64 * 1024)
        if idx < 0:
            return None
        data = raw[idx:]
    eof = data.rfind(b"%%EOF