# Part of Gateway browser_ai_proxy
import json
import os
import re
import sys
import time
import urllib.parse
try:
    from mitmproxy import http  # noqa: F401
except Exception:  # pragma: no cover
    class _HttpStub:  # type: ignore
        HTTPFlow = object
    http = _HttpStub()  # type: ignore
try:
    from config_caches_rules import (
        _path_has_ignore_pattern,
        _is_typed_numeric_prompt,
        _is_symbol_prompt,
        _UNIVERSAL_PROMPT_KEYS,
        _WIRE_CONTAINER_KEYS,
        _CONTROL_PLANE_PROMPT_TOKENS,
        _is_digit_heavy_user_text,
        _is_google_wire_blob,
        _is_api_route_or_event_crumb,
        _is_opaque_wire_blob,
        _is_sharepoint_item_id,
        strip_sharepoint_drive_item_prefix,
        _is_clear_protocol_junk,
        _looks_like_binary_or_wire_garbage,
        _is_messages_conversation_path,
        _is_ide_non_chat_noise,
        is_chat_path,
        is_batchexecute_chat_submit,
        is_event_send_chat_submit,
        is_rest_sse_ask_submit,
        _path_has_chat_marker,
        _looks_like_messages_parts_body,
        _looks_like_document_body_dump,
        _is_file_content_part,
        is_monitored_ai_site,
        BATCHEXECUTE_LOCALE_JUNK,
        NOISE_EXTENSIONS,
        _GENERIC_UPLOAD_PATH_MARKERS,
        _dedupe_lock,
        _recent_prompts,
        DEDUPE_TTL,
        BLOCK_DEDUPE_TTL,
    )
except Exception:
    is_monitored_ai_site = lambda host="": (False, "", "")
    _CONTROL_PLANE_PROMPT_TOKENS = frozenset({
        "ping", "pong", "heartbeat",
        "true", "false", "none", "null", "undefined",
    })
    _WIRE_CONTAINER_KEYS = frozenset({
        "body", "request_body", "payload", "data", "arguments", "args",
        "params", "parameters", "variables", "operation", "request", "options",
        "tool_arguments", "function_call", "tool_calls", "query_variables",
        "input_data", "chat_request", "send_request", "widget_state", "widget_states",
    })
    _UNIVERSAL_PROMPT_KEYS = (
        "query", "prompt", "text", "message", "content", "input", "question",
        "user_message", "transcript", "transcription",
    )
    _is_digit_heavy_user_text = lambda x: bool(x and sum(c.isdigit() for c in str(x)) >= max(3, len(str(x)) // 2))
    _is_google_wire_blob = lambda x: False
    _is_api_route_or_event_crumb = lambda x: False
    _is_opaque_wire_blob = lambda x: False
    _is_clear_protocol_junk = lambda x: False
    _looks_like_binary_or_wire_garbage = lambda x: False
    _is_messages_conversation_path = lambda x: False
    _is_ide_non_chat_noise = lambda text, platform="", domain="": False
    is_chat_path = lambda path, host="", body="": False
    is_batchexecute_chat_submit = lambda path, body="": False
    is_event_send_chat_submit = lambda path, body="": False
    is_rest_sse_ask_submit = lambda path, body="": False
    _path_has_chat_marker = lambda x: False
    _looks_like_messages_parts_body = lambda body, raw=b"": False
    _looks_like_document_body_dump = lambda x: False
    _is_file_content_part = lambda x: False
    is_unsubmitted_chat_body = lambda path, body="": False
    is_event_sync_noise_content = lambda x: False
    _path_looks_like_upload = lambda x: False
    _path_has_ignore_pattern = lambda x: False
    _is_typed_numeric_prompt = lambda x: False
    _is_symbol_prompt = lambda x: False
    BATCHEXECUTE_LOCALE_JUNK = {
        "en", "en-in", "en-us", "en-gb", "ta-in", "hi-in", "es-es", "fr-fr", "de-de", "flash",
    }
    NOISE_EXTENSIONS = re.compile(r"\.(png|jpg|jpeg|gif|webp|svg|css|js|woff|woff2|ttf|ico|map)$", re.IGNORECASE)
    _GENERIC_UPLOAD_PATH_MARKERS = (
        "/upload", "/uploads", "/files", "/file/", "/file-", "/attachment", "/attachments",
        "/media/upload", "/convert_document", "/filepush", "/process_upload",
    )
    DEDUPE_TTL = 1.0
    BLOCK_DEDUPE_TTL = 3.0
    import threading as _hp_threading
    _dedupe_lock = _hp_threading.RLock()
    _recent_prompts = {}

def _safe_unescape_prompt_str(raw: str) -> str:
    """Safely decode JSON string escapes without destroying UTF-8 unicode/emojis."""
    if not raw or "\\" not in raw:
        return raw
    try:
        return json.loads(f'"{raw}"')
    except Exception:
        pass
    try:
        return (
            raw.replace("\\n", "\n")
            .replace("\\r", "\r")
            .replace("\\t", "\t")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
            .replace("\\/", "/")
        )
    except Exception:
        return raw

def _completion_turn_shape(path: str, body: str) -> bool:
    """Browser completion turn from path/body shape — not hostname.

    The page opens a generating turn, then waits for this stream to name the
    turn and end it. conversation path markers are protocol shape only.
    """
    path_l = (path or "").lower().split("?", 1)[0]
    if "chat_conversations" in path_l and "completion" in path_l:
        return True
    if not body:
        return False
    text = body
    raw = body.encode("utf-8", "ignore") if isinstance(body, str) else b""
    if isinstance(body, (bytes, bytearray)):
        raw = bytes(body)
        text = raw.decode("utf-8", "ignore")
    if raw[:2] == b"\x1f\x8b" or (text and not text.lstrip()[:1] in "{["):
        try:
            import gzip
            text = gzip.decompress(raw if raw[:2] == b"\x1f\x8b" else text.encode("latin1", "ignore")).decode("utf-8")
        except Exception:
            pass
    if not text or text.lstrip()[:1] != "{":
        return False
    try:
        data = json.loads(text)
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    if isinstance(data.get("turn_message_uuids"), dict):
        return True
    if data.get("completion_request_id") and isinstance(data.get("prompt"), str):
        return True
    if "thinking_mode" in data and isinstance(data.get("prompt"), str) and "rendering_mode" in data:
        return True
    return False


def _is_anthropic_messages_api_shape(path: str, body: str) -> bool:
    """Claude / Anthropic chat submit from request shape — not hostname.

    A bare /chat/completion path is a different product (session prompt + SSE).
    Claude web is /chat_conversations/.../completion, or a body with
    parent_message_uuid / max_tokens+messages.
    """
    path_l = (path or "").lower()
    if _path_has_ignore_pattern(path_l) or "read_state" in path_l or "clear_state" in path_l:
        return False
    if any(x in path_l for x in ("/v1/messages", "append_message", "performaction")):
        return True
    if "chat_conversations" in path_l and any(x in path_l for x in ("completion", "message", "retry")):
        return True
    if not body or not body.lstrip().startswith("{"):
        return False
    try:
        data = json.loads(body)
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    if "max_tokens" in data and isinstance(data.get("messages"), list):
        return True
    prompt = data.get("prompt")
    if isinstance(prompt, str) and prompt.strip() and any(
        k in data for k in ("parent_message_uuid", "rendering_mode", "sync_sources")
    ):
        return True
    return False


def _is_gateway_inject_frame(body: str) -> bool:
    """Frames Guard itself injected — never treat as a user Send."""
    b = (body or "").lower()
    return "gateway-reply" in b or '"messageid":"gateway-reply"' in b


def _is_persistent_chat_websocket(path: str) -> bool:
    """Long-lived chat sockets whose URL stays the same for pings AND Sends."""
    path_l = (path or "").lower()
    return any(
        m in path_l
        for m in (
            "/c/api/chat",
            "chathub",
            "sydney",
            "chatoverstream",
            "turing/conversation",
        )
    )


def _copilot_frame_is_user_send(body: str) -> bool:
    """True only for a finished Copilot/Bing/Edge user Send frame — not attach-ack or ping."""
    if not body or not str(body).strip():
        return False
    if _is_gateway_inject_frame(body):
        return False
    if is_event_sync_noise_content(body):
        return False
    bl = body.lower()
    if '"event":"send"' in bl or '"event": "send"' in bl:
        return True
    if '"target":"chat"' in bl or '"target": "chat"' in bl:
        return True
    if ('"type":4' in bl or '"type": 4' in bl) and "chat" in bl:
        return True
    # A normal JSON chat body (prompt / messages) is not a Copilot frame.
    # Only SignalR / hub frames get the in-chat card reply.
    signalr = (
        "\x1e" in body
        or '"arguments":' in bl
        or '"invocationid"' in bl
        or '"target":' in bl
    )
    if not signalr:
        return False
    data = _loads_json_maybe_signalr(body)
    if isinstance(data, dict) and _body_has_user_send_payload(data):
        return True
    if isinstance(data, list) and any(
        isinstance(item, dict) and _body_has_user_send_payload(item) for item in data
    ):
        return True
    # File-only Send (empty caption) still has a chat envelope + attachment refs.
    if _send_carries_attachment(body) and any(
        k in bl
        for k in (
            '"messagetype":"chat"',
            '"role":"user"',
            '"author":"user"',
            '"conversationid"',
            '"conversation_id"',
        )
    ):
        return True
    return False


def _has_user_chat_payload(obj: dict) -> bool:
    """A real chat Send body (ChatGPT /f/conversation, OpenAI-style, prompt field).

    ChatGPT web sends {"action":"next","messages":[{author:{role:user},content:{parts:[..]}}],
    "timezone":...}. Its "action"/"timezone" keys must NOT mark it as a SignalR
    control frame — that silently dropped every browser ChatGPT prompt (no Prompt Log).
    """
    msgs = obj.get("messages")
    if isinstance(msgs, list):
        for m in msgs:
            if not isinstance(m, dict):
                continue
            author = m.get("author")
            role = str((author.get("role") if isinstance(author, dict) else m.get("role")) or "").lower()
            if role == "user":
                return True
    for k in ("prompt", "query", "query_str", "input", "question"):
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return True
    # Single user turn (Vercel AI SDK / Arena / many Next.js chats):
    # {"message":{"role":"user","parts":[{"type":"text","text":..}]},"timezone":..}.
    # Its "timezone" key used to mark the whole Send as Copilot sync noise.
    one = obj.get("message")
    if isinstance(one, dict):
        author = one.get("author")
        role = str((author.get("role") if isinstance(author, dict) else one.get("role")) or "").lower()
        if role in ("user", "human") and any(one.get(k) for k in ("content", "parts", "text")):
            return True
    # Generic detector used for ANY admin-added Target domain (no product list),
    # e.g. Perplexity {"params":{"timezone":..},"query_str":..}.
    detector = globals().get("_body_has_user_send_payload")
    if callable(detector):
        try:
            if detector(obj):
                return True
        except Exception:
            pass
    return False


_TYPEAHEAD_HOST_PREFIXES = ("suggest.", "suggestions.", "autosuggest.", "autocomplete.", "typeahead.")
_TYPEAHEAD_PATH_MARKERS = ("/suggest/ws", "/autosuggest", "/autocomplete", "/typeahead", "/suggestions/ws")


def is_typeahead_channel(host: str, path: str = "") -> bool:
    """Autosuggest while TYPING (Perplexity suggest.perplexity.ai/suggest/ws, …) — never a Send.

    Each keystroke ("h", "hi", "hii") used to become a Prompt Log row, and the real
    Send with the same text was then skipped as a duplicate (not evaluated / redacted).
    """
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    if h.startswith(_TYPEAHEAD_HOST_PREFIXES):
        return True
    p = (path or "").lower().split("?", 1)[0]
    return any(m in p for m in _TYPEAHEAD_PATH_MARKERS)


def _signalr_control_frame(obj) -> bool:
    """Handshake, ping, metrics, session attach, and telemetry frames are not user chat."""
    if not isinstance(obj, dict):
        return False
    if not obj:
        return True
    if _has_user_chat_payload(obj):
        return False
    keys = {str(k).lower() for k in obj.keys()}
    if keys <= {"protocol", "version"}:
        return True
    if any(k in keys for k in ("action", "ic3product", "useglobalendpoint")):
        return True
    act = str(obj.get("action") or "").lower()
    if act in ("getuserproperties", "getmigrationstatus", "getispicassouser", "ispicassouser") or act.startswith(("get", "set", "update", "log", "report")):
        return True
    target = str(obj.get("target") or "").lower()
    if target in (
        "metrics", "ping", "pong", "attachtosession", "challengeproof",
        "handshake", "heartbeat", "system", "telemetry", "keepalive",
        "log", "ack", "connect", "connected", "disconnect", "close",
        "startnewconversation", "sequence", "cancelinvocation",
    ):
        return True
    raw_type = obj.get("type")
    try:
        type_num = int(raw_type) if raw_type is not None and not isinstance(raw_type, bool) else None
    except (TypeError, ValueError):
        type_num = None
    if type_num in (6, 7):
        return True
    args = obj.get("arguments")
    if isinstance(args, list):
        if any(isinstance(a, dict) and str(a.get("type", "")).lower() in ("challengeproof", "challenge", "handshake") for a in args):
            return True
        if target not in ("chat", "send", "newmessage", "message", "stream") and all(isinstance(a, str) and len(a) in (32, 36) for a in args):
            return True
    if any(k in keys for k in ("timezone", "startnewconversation", "clientlogs", "usersettings")):
        return True
    return False


def _signalr_user_frame(obj) -> bool:
    """A Copilot/Bing chat invocation. Does not call the noise filter (that recurses)."""
    if not isinstance(obj, dict) or _signalr_control_frame(obj):
        return False
    event = str(obj.get("event") or "").lower()
    target = str(obj.get("target") or "").lower()
    if event == "send" or target in ("chat", "send", "newmessage", "message"):
        return True
    return False


def _signalr_dicts(content: str) -> list:
    """JSON objects in one WebSocket payload, including 0x1e-joined SignalR frames."""
    frames = _parse_signalr_frames(content) if content else []
    dicts = [frame for frame in frames if isinstance(frame, dict)]
    if dicts:
        return dicts
    raw = (content or "").strip().rstrip("\x1e")
    if raw[:1] not in "{[":
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _signalr_envelope_frames(content: str) -> list | None:
    """Identify SignalR envelopes before searching their nested fields for text."""
    frames = _signalr_dicts(content)
    if not frames:
        return None
    if any(
        ("target" in f and (f.get("type") in (1, 4) or "invocationId" in f))
        or (f.get("type") in (6, 7) and set(f) <= {"type", "error", "allowReconnect"})
        or ("protocol" in f and "version" in f)
        for f in frames
    ):
        return frames
    return None


def _signalr_chat_invocation(frame: dict) -> bool:
    """Only chat invocations carry a submitted message in SignalR arguments."""
    target = str(frame.get("target") or "").lower()
    return frame.get("type") in (1, 4) and target in (
        "chat", "send", "sendmessage", "newmessage", "message", "stream", "submitmessage",
    )


def is_event_sync_noise_content(content: str) -> bool:
    """Copilot SignalR / Sydney frames that are not a user chat submit.

    M365 sends the chat invocation and a Metrics frame in the same WebSocket
    message. A Metrics or ping sibling must not hide the typed prompt.
    """
    if not content:
        return True
    envelopes = _signalr_envelope_frames(content)
    if envelopes is not None:
        # A batch can contain both a chat invocation and a Metrics frame.
        return not any(_signalr_chat_invocation(frame) for frame in envelopes)
    frames = _signalr_dicts(content)
    if frames and any(_has_user_chat_payload(f) for f in frames):
        # Real chat Send (e.g. ChatGPT "timezone" key) — never noise.
        return False
    if frames:
        for frame in frames:
            if _signalr_user_frame(frame):
                return False
        if all(_signalr_control_frame(frame) for frame in frames):
            return True
    cl = content.lower()
    if any(k in cl for k in (
        '"target":"attachtosession"', '"target": "attachtosession"',
        '"challengeproof"',
        '"timezone":', '"startnewconversation":',
        '"event":"typing"', '"event": "typing"',
        '"event":"ping"', '"event": "ping"',
        '"messagetype":"internal"', '"messagetype": "internal"',
        '"action":"getuserproperties"', '"action": "getuserproperties"',
        '"action":"getmigrationstatus"', '"action": "getmigrationstatus"',
        '"action":"getispicassouser"', '"action": "getispicassouser"',
        'getuserproperties', 'getmigrationstatus', 'getispicassouser',
        'ic3product', 'copilotconsumer', 'useglobalendpoint',
    )):
        frames = _signalr_dicts(content)
        if frames and any(_signalr_user_frame(f) for f in frames):
            return False
        return True
    if "\x1e" in content or '"target":' in cl or '"arguments":' in cl:
        if '"event":"send"' not in cl and '"event": "send"' not in cl:
            if '"target":"chat"' not in cl and '"target": "chat"' not in cl:
                if ('"type":4' not in cl and '"type": 4' not in cl) or "chat" not in cl:
                    if len(content) > 40 and _is_opaque_wire_blob(content.strip()):
                        return True
    return False


def _parse_signalr_frames(text: str) -> list:
    """Split SignalR JSON frames (0x1e record separator)."""
    out = []
    for part in re.split(r"\x1e", text or ""):
        part = part.strip()
        if not part or part[0] not in "{[":
            continue
        try:
            out.append(json.loads(part))
        except Exception:
            continue
    return out


def _loads_json_maybe_signalr(text: str):
    """Parse JSON, including Copilot/Bing SignalR frames terminated by 0x1e."""
    if not text or not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        pass
    if "\x1e" not in raw:
        return None
    frames = _parse_signalr_frames(raw)
    for frame in reversed(frames):
        if isinstance(frame, (dict, list)):
            return frame
    try:
        return json.loads(raw.replace("\x1e", "").strip())
    except Exception:
        return None


def websocket_frame_text(msg) -> str:
    """Decode a mitmproxy WebSocketMessage (text frame or binary UTF-8/JSON)."""
    text = ""
    try:
        text = getattr(msg, "text", None) or ""
    except Exception:
        text = ""
    if isinstance(text, str) and text.strip():
        return text
    content = getattr(msg, "content", None) or b""
    if isinstance(content, str):
        return content
    if isinstance(content, (bytes, bytearray)) and content:
        try:
            return bytes(content).decode("utf-8")
        except Exception:
            return bytes(content).decode("utf-8", errors="ignore")
    return text if isinstance(text, str) else ""


def extract_event_send_prompt(content: str) -> str:
    """Extract user-typed text from Copilot / Bing Sydney / Edge / M365 SignalR payloads."""

    def _pick_text(val: str) -> str:
        if not val or not isinstance(val, str):
            return ""
        got = val.strip()
        if not got or _is_opaque_wire_blob(got):
            return ""
        if looks_like_user_prompt(got):
            return got
        return ""

    def _from_content_field(val) -> str:
        if isinstance(val, str):
            return _pick_text(val)
        if isinstance(val, list):
            got = _parts_to_text(val)
            return got.strip() if got and looks_like_user_prompt(got) else ""
        if isinstance(val, dict):
            if isinstance(val.get("text"), str):
                got = _pick_text(val.get("text") or "")
                if got:
                    return got
            got = _parts_to_text(val.get("parts") or [val])
            return got.strip() if got and looks_like_user_prompt(got) else ""
        return ""

    def _from_message_dict(msg: dict) -> str:
        if not isinstance(msg, dict):
            return ""
        author_val = msg.get("author")
        if isinstance(author_val, dict):
            author = str(author_val.get("role") or "").lower()
        else:
            author = str(author_val or msg.get("role") or "").lower()
        if author and author not in ("user", "human", "customer", "client", "sender"):
            return ""
        got = _from_content_field(msg.get("content"))
        if got:
            return got
        for key in ("text", "hiddenText", "rawText", "input", "query", "prompt", "utterance"):
            got = _pick_text(msg.get(key) or "")
            if got:
                return got
        return ""

    def _from_obj(obj) -> str:
        if isinstance(obj, str):
            return _pick_text(obj)
        if not isinstance(obj, dict):
            return ""

        # SignalR StreamInvocation: type 4, target chat
        if obj.get("type") == 4 and str(obj.get("target", "")).lower() == "chat":
            for arg in obj.get("arguments") or []:
                if not isinstance(arg, dict):
                    continue
                got = _from_message_dict(arg.get("message") or {})
                if got:
                    return got
                got = _from_content_field(arg.get("content"))
                if got:
                    return got
                for key in ("text", "query", "prompt", "rawUserQuery", "utterance", "userMessage"):
                    got = _pick_text(arg.get(key) or "")
                    if got:
                        return got

        event = str(obj.get("event", "")).lower()
        if event in ("send", "message", "chat"):
            got = _from_message_dict(obj.get("message") or {})
            if got:
                return got
            got = _from_content_field(obj.get("content"))
            if got:
                return got
            for key in ("text", "query", "prompt", "rawUserQuery", "utterance", "userMessage"):
                got = _pick_text(obj.get(key) or "")
                if got:
                    return got
            return ""

        got = _from_message_dict(obj.get("message") or {})
        if got:
            return got
        got = _from_content_field(obj.get("content"))
        if got:
            return got
        for key in ("text", "query", "prompt", "rawUserQuery", "utterance", "userMessage", "input"):
            got = _pick_text(obj.get(key) or "")
            if got:
                return got
        for nest in ("arguments", "params", "payload", "data", "body", "request"):
            nested = obj.get(nest)
            if isinstance(nested, list):
                for item in nested:
                    got = _from_obj(item)
                    if got:
                        return got
            elif isinstance(nested, dict):
                got = _from_obj(nested)
                if got:
                    return got
        return ""

    if not content:
        return ""

    if "\x1e" in content:
        for frame in reversed(_parse_signalr_frames(content)):
            got = _from_obj(frame)
            if got:
                return got

    try:
        data = json.loads(content)
        got = _from_obj(data)
        if got:
            return got
    except Exception:
        pass

    for line in (content or "").splitlines():
        line = line.strip()
        if not line or line[0] not in "{[":
            continue
        try:
            got = _from_obj(json.loads(line))
            if got:
                return got
        except Exception:
            continue
    return ""


# Websites are admin-driven: only Gemini + Copilot are hardcoded. Every other AI site is
# recognised because the admin added it as a Target (website or app), never by name.
_AI_CHAT_HOST_HINTS = (
    "gemini.google.com", "bard.google.com", "copilot.microsoft.com", "copilot.cloud.microsoft",
    "m365.cloud.microsoft", "cloud.microsoft", "bing.com",
)


def _host_is_admin_target(host: str) -> bool:
    """True when host is (a subdomain of) any admin Target Website or Target App."""
    for fn_name in ("is_monitored_ai_site", "is_apps_monitor_enabled"):
        try:
            res = globals()[fn_name](host)
            if (res[0] if isinstance(res, tuple) else res):
                return True
        except Exception:
            continue
    try:
        h = (host or "").lower().strip(".")
        if h.startswith("www."):
            h = h[4:]
        for d in list(get_target_domains() or {}):
            dd = (d or "").lower().strip(".")
            if "://" in dd:
                dd = dd.split("://", 1)[1]
            dd = dd.split("/", 1)[0]
            if dd.startswith("www."):
                dd = dd[4:]
            if dd and (h == dd or h.endswith("." + dd)):
                return True
    except Exception:
        pass
    return False


def _is_ai_chrome_url(text: str) -> bool:
    """True when the string is only an AI-site page URL (chatgpt.com/c/<id>, gemini.google.com/app/<id>,
    copilot.cloud.microsoft/chat?f=...), with or without scheme - never typed chat.
    "AI site" = Gemini/Copilot hosts or any admin Target (no per-site hardcode)."""
    t = (text or "").strip()
    if not t or len(t) > 600 or re.search(r"\s", t):
        return False
    cand = t if re.match(r"^[a-z][a-z0-9+.\-]*://", t, re.I) else "https://" + t
    try:
        u = urllib.parse.urlparse(cand)
    except Exception:
        return False
    host = (u.hostname or "").lower()
    if not host or "." not in host:
        return False
    if any(host == h or host.endswith("." + h) for h in _AI_CHAT_HOST_HINTS):
        return True
    return _host_is_admin_target(host)


_FILE_EXTENSION_RE = re.compile(
    r"\.(?:pdf|docx?|xlsx?|pptx?|csv|txt|png|jpe?g|gif|webp|zip|rar|7z|"
    r"mp3|mp4|wav|m4a|mov|avi|json|xml|html?|md|rtf|odt|ods|ppt)(?:\s|$)",
    re.IGNORECASE,
)


def _looks_like_filename_only(text: str) -> bool:
    """True when extracted text is only an attachment filename — not user chat."""
    t = (text or "").strip()
    if not t or " " in t or "\n" in t or len(t) > 240:
        return False
    # Numbers (integers or decimals like 3.14, 100.5) are valid prompts, not filenames
    try:
        float(t)
        return False
    except ValueError:
        pass
    if not re.search(r"\.[a-z0-9]{2,8}$", t, re.IGNORECASE):
        return False
    if _FILE_EXTENSION_RE.search(t):
        return True
    return bool(re.fullmatch(r"[\w\-.]+\.[a-z0-9]{2,8}", t, re.IGNORECASE))


def _send_carries_attachment(raw_text: str) -> bool:
    """True when this chat Send references an uploaded/attached file."""
    try:
        from uploads_detect import chat_carries_attachment, messages_parts_carries_file, extract_attachment_filename_from_send
        return bool(
            chat_carries_attachment(raw_text)
            or messages_parts_carries_file(raw_text)
            or bool(extract_attachment_filename_from_send(raw_text))
        )
    except Exception:
        pass
    return False


def _is_transport_ping(text: str) -> bool:
    """Heartbeat frames are not prompts on any domain."""
    t = (text or "").strip()
    if not t or len(t) > 120:
        return False
    low = t.lower()
    if low in ("ping", "pong", "heartbeat"):
        return True
    if low.startswith("count=") or "&ofs=" in low or "req0___data__" in low:
        return True
    if low.startswith("{") and ("ping" in low or "pong" in low):
        try:
            data = json.loads(t)
        except Exception:
            data = None
        if isinstance(data, dict):
            kind = str(data.get("type") or data.get("event") or "").lower()
            if kind in ("ping", "pong", "heartbeat"):
                return True
            if set(data.keys()) <= {"type", "event"} and kind in ("ping", "pong", "heartbeat"):
                return True
    return False


_API_METADATA_KEYS = frozenset({
    "intended_use_case", "entry_surface", "target_refs", "library_file_id", "use_case",
    "file_size", "reset_rate_limits", "timezone_offset_min", "conversation_mode",
    "supports_buffering", "supported_encodings", "client_contextual_info",
})


def _is_api_metadata_envelope(t: str) -> bool:
    """True for a whole JSON request body that is API metadata (never typed by a user).

    Only bodies carrying known API-metadata keys are skipped — a JSON snippet the user
    pasted as a prompt is still evaluated by Guard Rules.
    """
    s = (t or "").strip()
    if len(s) < 2 or s[0] not in "{[" or s[-1] not in "}]":
        return False
    try:
        obj = json.loads(s)
    except Exception:
        return False
    if isinstance(obj, list):
        obj = obj[0] if obj and isinstance(obj[0], dict) else None
    if not isinstance(obj, dict):
        return False
    return bool(_API_METADATA_KEYS.intersection(obj.keys()))


_UI_ERROR_TEXT_RE = re.compile(
    r"(?i)(internal error encountered|error code\s*\d+\s*:\s*\{\s*status\s*:|caused by:\s*error\b)"
)
_BROWSER_STACK_FRAME_RE = re.compile(
    r"(?m)^\s*at\s+[^\n(]*\((?:https?://[^\s)]+|<anonymous>|chrome-extension://[^\s)]+|webpack://[^\s)]+):\d+:\d+\)"
)
# "Error: getContextFromFocusedTab failed: …\n    at X (<anonymous>:5:448702)" — one frame is enough
# when the text opens with a JS error name (Ask Gemini panel jserror reports).
_JS_ERROR_HEAD_RE = re.compile(r"^(?:Uncaught\s+)?(?:[A-Z][A-Za-z]*)?Error:\s")
# Gemini build label sent in jserror bodies ("boq_gemini-web-uiserver_20261125.05_p0").
_BOQ_BUILD_LABEL_RE = re.compile(r"(?i)^boq_[a-z0-9_.-]+_\d{8}\.\d+_p\d+$")


_BARE_URL_RE = re.compile(
    r"(?i)^(?:www\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?::\d{2,5})?(?:[/?#]\S*)$"
)


def _is_ui_error_or_stacktrace(t: str) -> bool:
    """Web-app error banners / JS stack traces (Gemini '500 Internal error', 'at X (https://...)')
    are page UI, never something the user typed. Never a prompt."""
    if not t:
        return False
    if _UI_ERROR_TEXT_RE.search(t[:1200]):
        return True
    if _BOQ_BUILD_LABEL_RE.match(t.strip()):
        return True
    frames = len(_BROWSER_STACK_FRAME_RE.findall(t[:6000]))
    if frames >= 1 and _JS_ERROR_HEAD_RE.match(t.lstrip()):
        return True
    return frames >= 2


def looks_like_user_prompt(text: str) -> bool:
    """
    Accept ANY user-typed prompt: 1 char to 100k+, any language (Tamil, Arabic,
    Chinese, Hindi, Japanese, Korean, English, any Unicode), numbers, symbols, code.
    Reject ONLY true protocol junk: RPC tokens, base64 blobs, multipart headers.
    """
    if not text or not isinstance(text, str):
        return False
    t = text.strip()
    if len(t) < 1:
        return False
    # JSON/UIA crumbs only ("]}", "},", "[]", "{}") — never Prompt Log text on empty file Send.
    # Do NOT reject real 1-char / symbol Sends (?, !, #, @, …) — those must predict.
    if re.fullmatch(r"[\s\[\]\{\}\(\),:;\"'`\\]+", t) or re.fullmatch(r"[\[\]\{\}\(\)\",:.\s\\/_-]{1,16}", t):
        return False
    # Copilot SharePoint item ids (SP0_… or SP0_… Name.pdf) — reject before digit-heavy OTP path.
    try:
        if _is_sharepoint_item_id(t):  # noqa: F821 — config_caches_rules in shared ns / import
            return False
    except NameError:
        if re.fullmatch(r"SP[0-9]_[A-Za-z0-9._!-]{8,}", t) or re.match(r"^SP[0-9]_[A-Za-z0-9._!-]{8,}\s+\S+", t):
            return False
    # Digits always predict. Pure punctuation/symbol Sends (?, !, ###) also predict —
    # but mixed letter+symbol strings must continue through crumb/junk filters below.
    if t.isdigit() or _is_typed_numeric_prompt(t):
        return True
    if not any(c.isalnum() or ord(c) > 127 for c in t):
        return bool(_is_symbol_prompt(t))
    # Do NOT reject control-plane tokens here — "ok"/"set"/"hi" are real Sends.
    # Non-chat bootstrap is filtered in should_predict_prompt (path-aware).
    # ChatGPT file-library / upload API envelopes ({"intended_use_case":"my_files",...},
    # {"target_refs":[{"type":"library_file",...}]}) are request metadata, not prompts.
    if _is_api_metadata_envelope(t):
        return False
    # Desktop/web composer placeholders (ChatGPT "Work with ChatGPT", etc.)
    # Exact UI chrome only — never drop short user chat ("ok", "hi", "how are you").
    t_norm = " ".join(t.lower().split())
    if t_norm in {
        "work with chatgpt",
        "message chatgpt",
        "ask chatgpt",
        "ask anything",
        "ask me anything",
        "send a message",
        "type a message",
        "write a message",
        "ask claude",
        "message claude",
        "ask gemini",
        "ask copilot",
        "ask perplexity",
        "ask deepseek",
        "how can i help you today?",
        "how can i help you?",
    } or (t_norm.startswith("work with ") and len(t_norm) <= 28):
        return False
    # Chat history / screen-reader bubble dumps (Claude "Claude responded: … just now")
    if re.match(
        r"^(claude|chatgpt|gemini|copilot|perplexity|deepseek|grok|assistant)\s+"
        r"(responded|said|replied)\s*:",
        t_norm,
        re.I,
    ):
        return False
    if "responded:" in t_norm and re.search(r"\bjust now\b|\d+\s*(min|minute|hour|sec|second)s?\s*ago\b", t_norm):
        return False

    # Web-app error banner / JS stack trace copied from a page — never a user prompt,
    # checked before the Unicode bypass so Tamil/other text around it cannot slip through.
    if _is_ui_error_or_stacktrace(t):
        return False
    # Scheme-less address-bar text ("chatgpt.com/c/<id>", "host.tld/path?x") — a page URL, not a prompt.
    if _BARE_URL_RE.match(t):
        return False
    # API route / analytics event crumbs (dm/<spaceId>, PAGE_VIEW, projects/*) — never typed chat.
    try:
        if _is_api_route_or_event_crumb(t):
            return False
    except Exception:
        pass
    # Copilot / Office GraphQL documents (PLGEnvironmentQuery, etc.) — never a typed chat prompt.
    if re.match(r"^(query|mutation|subscription)\s+\w+", t, re.I):
        return False
    _graphql_noise = t[:500].lower()
    if (
        "plgenvironmentquery" in _graphql_noise
        or "plsenvironmentquery" in _graphql_noise
        or "productledgrowth" in _graphql_noise
        or "plgsurfacenova" in _graphql_noise
        or ("fragment " in _graphql_noise and "__typename" in _graphql_noise)
    ):
        return False

    # ── Non-Latin / Unicode scripts → ALWAYS a user prompt ──────────────────
    # Tamil, Arabic, Chinese, Hindi, Japanese, Korean, Russian, Greek, Hebrew,
    # Thai, Devanagari, Bengali, Telugu, Kannada, Malayalam, Gujarati, Punjabi,
    # and ALL other non-ASCII Unicode scripts. Never filter by language.
    # Exclude directional/zero-width formatting chars from triggering this bypass.
    if any(
        ord(c) > 127 and not (0x200B <= ord(c) <= 0x200F or 0x202A <= ord(c) <= 0x202E or 0x2060 <= ord(c) <= 0x206F or ord(c) in (0xFEFF, 0x00A0))
        for c in t[:80]
    ):
        # Only reject actual mojibake (replacement chars ≥8% of content)
        if "\ufffd" in t and t.count("\ufffd") / max(len(t), 1) >= 0.08:
            return False
        # Reject raw multipart headers even in non-ASCII
        low_head = t[:80].lower()
        if "webkitformboundary" in low_head or "content-disposition: form-data" in t[:200].lower():
            return False
        return True  # All other non-ASCII → always a real user prompt

    # Never treat multipart / raw HTTP file bodies as chat prompts
    low_head = t[:80].lower()
    if (
        "webkitformboundary" in low_head
        or t.startswith("------")
        or "content-disposition: form-data" in t[:500].lower()
        or "multipart/form-data" in t[:200].lower()
        or low_head.startswith(("content-type:", "content-disposition:", "content-transfer-encoding:"))
        or ("application/vnd." in t[:180].lower() and len(t) <= 240)
    ):
        return False
    if _is_ai_chrome_url(t):
        return False
    if _is_google_wire_blob(t):
        return False
    # Browser/Chrome internal noise — never Prompt History (even if host wrongly matched).
    low_noise = t[:400].lower()
    if (
        "net::err_" in low_noise
        or "failure_data" in low_noise
        or '"custom_error"' in low_noise
        or "windows nt " in low_noise
        or low_noise.startswith("mozilla/5.0")
        or "applewebkit/" in low_noise
    ):
        return False
    if (
        t.startswith(("[null,", '[[["', "[[[", "[[null,", '["[["', '["[', '["contrib', '["/contrib'))
        or "f.req=" in t
        or "/contrib_service" in t
        or "contrib_service" in t
        or "/contrib/" in t
        or "/contrib service" in t
        or (t.startswith('{"type":"action"') and "_dd" in t)
        or (t.startswith("{") and '"_dd":' in t)
        or (t.startswith("{") and any(k in t for k in ('"action":', '"action" :', '"target":', '"ic3Product"', '"useGlobalEndpoint"', '"getUserProperties"', '"getMigrationStatus"', '"getIsPicassoUser"')))
        or "ic3Product" in t
        or "CopilotConsumer" in t
        or "getUserProperties" in t
        or "getMigrationStatus" in t
        or "getIsPicassoUser" in t
        or t.startswith(('{"0":{"json"', '{"0": {"json"', '{"0":{'))
        or bool(re.match(r'^\s*\{\s*"0"\s*:\s*\{\s*"json"\s*:', t))
        or bool(re.match(r'^\d+(?:/[^,]*,\s*)?[\[\{]', t))
    ):
        return False
    if any(rpc in t for rpc in ("xyhAld", "umJEY", "k06x8e", "wrb.fr", "batchexecute", "GmailHttp")):
        return False
    if _is_transport_ping(t):
        return False
    if t[:1] == "{":
        try:
            handshake = json.loads(t.rstrip("\x1e"))
        except Exception:
            handshake = None
        if isinstance(handshake, dict):
            if _signalr_control_frame(handshake):
                return False
            h_keys = {str(k).lower() for k in handshake.keys()}
            if any(k in h_keys for k in ("action", "target", "type", "event", "method", "rpc", "command", "ic3product", "useglobalendpoint")):
                if not any(k in h_keys for k in ("prompt", "text", "query", "message", "content", "user_input", "input")):
                    return False
    if _is_opaque_wire_blob(t):
        return False
    if _is_internal_wire_text(t):
        return False
    # Claude Connect-RPC / protobuf crumbs must never become Prompt Logs mid-send.
    if _is_claude_wire_noise(t):
        return False
    low_full = t.lower()
    if low_full in ("@ upload_attachment", "@upload_attachment", "upload_attachment") or low_full.startswith(("@ upload_attachment", "@upload_attachment", "upload_attachment")):
        return False
    if re.fullmatch(r"(?:gemini|gpt|claude|llama|mistral|deepseek|qwen|grok|dall-e|whisper|o1|o3)[-\d\.]+[a-z0-9\.\-]*", low_full):
        return False
    if low_full.startswith(("gemini-1.", "gemini-2.", "gemini-pro", "gemini-flash", "gemini-ultra", "gemini-nano")):
        return False
    if any(m in low_full for m in ("openxmlformats", "wordprocessingml", "spreadsheetml", "presentationml", "2fvnd.", "application/vnd.")):
        return False
    # Pure hex hash tokens (SHA256, MD5, action tokens e.g. 89721075028dcbd210651b465dc1...)
    if re.fullmatch(r"[0-9a-fA-F]{32,128}", t):
        return False
    # Cloudflare Turnstile / Bot challenge tokens
    if "=" in t and any(tok in t for tok in ("-1.2.1.1-", "-1.0.1.1-", "-2.0.1.1-")):
        return False
    if any(cf in t for cf in ("cf-turnstile-response", "cf_challenge", "turnstile")):
        return False
    if "what would you like to do with this file?" in t.lower():
        return False
    # Numbers and symbols are real prompts on every added domain / subdomain.
    if t.isdigit() or _is_typed_numeric_prompt(t) or _is_symbol_prompt(t):
        return True
    if t.startswith("gAAAA") or '"p":"gAAAA' in t:
        return False
    if t.startswith("[FILE UPLOAD") or t.startswith("[FILE DOWNLOAD") or t.startswith("[FILE CONTENT") or t.startswith("[SITE BLOCKED"):
        return True
    if _looks_like_filename_only(t):
        return False
    # Only drop lone path separators — keep user symbols like # @ ! ? $ % and single letters.
    if len(t) == 1 and t in "/.\\|":
        return False

    # Reject raw urlencoded wire parameters or batch execute bodies
    if any(wire in t for wire in ("count=", "&ofs=", "req0___data__", "f.req=", "soc-app=", "soc-platform=", "___data__=")):
        return False

    # Reject raw GraphQL operations
    if t.startswith(("mutation ", "mutation{", "query {", "subscription ", "subscription{")):
        return False

    low = t.lower()
    if low in BATCHEXECUTE_LOCALE_JUNK or re.fullmatch(r"[a-z]{2}-[a-z]{2,3}", low):
        return False
    # Exact locale tags only — never prefix-match (that dropped "en-US how are you").
    if re.fullmatch(r"[a-z]{2}[-_][a-z]{2,4}", low):
        return False
    if low in {
        "batchexecute", "wrb.fr",
        "bard activity enabled", "activity enabled", "streamgenerate",
        "co.in", "com.au", "co.uk", "com.br", "co.jp", "co.kr",
    }:
        return False
    if "bard activity" in low and len(t) < 30:
        return False
    # Domain / public-suffix crumbs that Gemini embeds in wire payloads (not typed chat)
    # Keep decimals like 3.14 (not filenames).
    if re.fullmatch(r"[a-z0-9]{1,8}\.(?:co\.)?[a-z]{2,3}", low):
        # Reject TLD suffixes; keep numeric decimals.
        suffix = low.rsplit(".", 1)[-1]
        if suffix.isalpha():
            return False

    # Filter tokens and RPC IDs when text has no spaces.
    # Digit-only text is a valid user prompt (IDs, math, OTPs). Do not drop it.
    if " " not in t:
        # UUIDs or React Server Action tokens (e.g. $a74604b4-54f3-43da-8962-990f7883a6ad, $542aef20-... or 74604b4-54f3-...)
        if re.fullmatch(r"(\$a?|\$)?[0-9a-fA-F]{4,16}(?:-[0-9a-fA-F]{4,16}){2,6}", t, re.IGNORECASE):
            return False
        if t.startswith(("$a", "$@", "$F", "$L", "$")) and len(t) >= 16 and "-" in t:
            return False
        # Gemini session / client tokens: _05Zravx, _a1B2c3d4
        if re.fullmatch(r"_[0-9A-Za-z]{4,24}", t):
            return False
        if t.startswith("_") and 5 <= len(t) <= 32 and re.fullmatch(r"[0-9A-Za-z_]+", t):
            return False
        # Google conversation/response tokens: r_653a..., c_44a8..., v_7f45..., rc_...
        if re.fullmatch(r"[rcv][_\.][0-9a-fA-F]{6,}", t, re.IGNORECASE):
            return False
        # Hex hashes that contain a-f (not digit-only numbers the user typed)
        if len(t) >= 12 and re.fullmatch(r"[0-9a-fA-F]{12,64}", t) and re.search(r"[a-fA-F]", t):
            return False
        # Google batchexecute RPC ids.
        if 4 <= len(t) <= 8 and re.fullmatch(r"[A-Za-z0-9]+", t):
            # Mixed-case RPC id e.g. ESY5D, VxUbXb — keep all-lower words (hi, hello, tamil…)
            if any(ch.isupper() for ch in t) and any(ch.islower() for ch in t):
                return False
            if sum(1 for ch in t if ch.isupper()) >= 2 and any(ch.isdigit() for ch in t):
                return False

    return True


# Extra product hosts are not auto-applied. Admin must add them in Target Websites.

def detect_target(host: str) -> tuple[bool, str, str]:
    """Browser Target Monitored / site-block only — same gate as Prompt predict.

    Uses ``is_monitored_ai_site`` (domains + family companions) so MitM does not
    miss Target Sends that land on a family host while the UI host is Monitored.
    Apps-Monitor-only hosts stay False (desktop Apps path handles those).
    """
    try:
        ok, domain, platform = is_monitored_ai_site(host)
        if ok and domain:
            return True, domain, platform or domain
    except Exception:
        pass
    # Fallback when caches import failed — primary map only (no invent).
    domains_map = get_target_domains()
    h = (host or "").lower().strip(".")
    if "://" in h:
        h = h.split("://", 1)[1]
    h = h.split("/", 1)[0].split("?", 1)[0]
    if ":" in h:
        h = h.rsplit(":", 1)[0]
    if h.startswith("www."):
        h = h[4:]
    if not h:
        return False, "", ""
    best_domain = ""
    best_platform = ""
    best_len = -1
    for domain, platform in domains_map.items():
        d = (domain or "").lower().strip(".")
        if "://" in d:
            d = d.split("://", 1)[1]
        d = d.split("/", 1)[0].split("?", 1)[0]
        if ":" in d:
            d = d.rsplit(":", 1)[0]
        if d.startswith("www."):
            d = d[4:]
        if not d:
            continue
        if h == d or h.endswith("." + d):
            if len(d) > best_len:
                best_len = len(d)
                best_domain = domain
                best_platform = platform
    if best_domain:
        return True, best_domain, best_platform
    return False, "", ""


def _is_internal_wire_text(text: str) -> bool:
    """Internal RPC ids, pubsub actions, and wire fragments — not user-typed chat."""
    t = (text or "").strip()
    if not t:
        return True
    if _is_typed_numeric_prompt(t):
        return False
    low = t.lower()
    if low in {
        "turn exchange complete", "fetch socket url", "ping", "pong",
        "heartbeat", "keepalive", "keep alive", "connection established",
        "stream complete", "message complete",
        "composer_rendered", "asset_pointer", "content_type", "multimodal_text",
        "image_asset_pointer", "audio_asset_pointer", "mime_type", "file_id",
        "serialization_metadata", "custom_symbol_offsets",
    }:
        return True
    # pubsub.fetch-socket-url, client.create, etc.
    if " " not in t and re.fullmatch(r"[a-z][a-z0-9_.-]*(?:\.[a-z][a-z0-9_.-]+)+", low):
        return True
    if " " not in t and re.fullmatch(r"[a-z]+(?:_[a-z0-9]+){2,}", low):
        return True
    # Short expressions (symbols, code, math operators, tags): c++, x=1, #1, i++, a:=1, $50, 10%, fn(), etc.
    if len(t) <= 14 and " " not in t:
        _allowed_syms = set("+-*/=<>!&|^%$#@?:;~_().[]{}'\",\\`")
        if all(c.isalnum() or c in _allowed_syms for c in t):
            # Only flag high-entropy base64/hex hashes without operators
            if len(t) >= 6 and not any(c in "+-*/=<>!&|^%$#@?:;~_().[]{}'\"`" for c in t):
                vowels = sum(1 for c in t.lower() if c in "aeiouy")
                if vowels == 0 and sum(1 for c in t if c.isupper()) >= 2:
                    return True
            return False
    return False


_TURN_NEST_KEYS = ("transcript", "turn", "turns", "candidates", "blocks", "items")


def _flatten_text_leaves(node, depth: int = 0) -> list[str]:
    if depth > 6:
        return []
    if isinstance(node, str):
        return [node] if node.strip() else []
    if isinstance(node, list):
        out: list[str] = []
        for item in node:
            out.extend(_flatten_text_leaves(item, depth + 1))
        return out
    return []


def _user_typed_value(data) -> str | None:
    """{"type": "user", "value": [["hi"]]} turn records (Notion AI style transcripts)."""
    if not isinstance(data, dict):
        return None
    if str(data.get("type") or "").lower() not in ("user", "human"):
        return None
    for key in ("value", "text", "content"):
        chunks = _flatten_text_leaves(data.get(key))
        if chunks:
            return _clean_prompt_text(" ".join(chunks))
    return None


def _body_has_user_send_payload(data) -> bool:
    """True when JSON body carries an explicit user message/query — not sync/telemetry.

    Used for ANY admin-added Target domain (known products + future custom AIs).
    """
    if not isinstance(data, dict):
        return False
    if "_dd" in data or "format_version" in data:
        return False
    if "app_name" in data or "has_web_push_capabilities" in data or "web_push_notification_permission" in data or "is_dark_mode" in data:
        return False
    event = str(data.get("event") or data.get("type") or "").lower()
    if event in (
        "ping", "pong", "typing", "presence", "heartbeat", "metrics", "internal",
        "rgstr", "telemetry", "analytics", "rum", "activity", "beacon", "stat", "stats",
    ):
        return False
    if str(data.get("command") or data.get("action") or "").lower() in (
        "ping", "pong", "metrics", "telemetry", "rgstr", "activity",
    ):
        return False

    # GraphQL stringified or dictionary variables (Grok, Poe, custom AI GraphQL APIs)
    variables = data.get("variables")
    if isinstance(variables, str) and variables.strip().startswith("{"):
        try:
            variables = json.loads(variables)
        except Exception:
            pass
    if isinstance(variables, dict):
        if _body_has_user_send_payload(variables):
            return True

    # Nested operation objects common in modern AIs (incl. Copilot SignalR arguments, Mistral messageInput)
    for nest_key in (
        "item", "items", "request", "input", "payload", "body", "args", "data", "params", "arguments",
        "messageInput", "message_input", "message", "messages", "content", "contents",
        "docs", "files", "attachments", "uploadedFiles", "sources", "file_list",
    ):
        sub = data.get(nest_key)
        if isinstance(sub, dict) and _body_has_user_send_payload(sub):
            return True
        if isinstance(sub, list):
            for item in sub:
                if isinstance(item, dict) and _body_has_user_send_payload(item):
                    return True

    if _user_typed_value(data):
        return True
    for turn_key in _TURN_NEST_KEYS:
        sub = data.get(turn_key)
        if isinstance(sub, dict) and _body_has_user_send_payload(sub):
            return True
        if isinstance(sub, list) and sub and isinstance(sub[-1], dict) and _body_has_user_send_payload(sub[-1]):
            return True

    msgs = data.get("messages")
    if isinstance(msgs, list):
        for msg in reversed(msgs):
            if isinstance(msg, dict) and _extract_from_message_obj(msg):
                return True
    contents = data.get("contents")
    if isinstance(contents, list):
        for msg in reversed(contents):
            if isinstance(msg, dict) and _extract_from_message_obj(msg):
                return True
    # Nested OpenAI/Claude-style content.parts / content.text
    content = data.get("content")
    if isinstance(content, dict):
        parts = content.get("parts")
        if isinstance(parts, list) and any(
            (isinstance(p, str) and p.strip())
            or (isinstance(p, (int, float)) and not isinstance(p, bool))
            for p in parts
        ):
            return True
        for ck in ("text", "input_text", "message"):
            cv = content.get(ck)
            if isinstance(cv, str) and cv.strip():
                return True
    if isinstance(content, list):
        for block in content:
            if isinstance(block, str) and block.strip() and looks_like_user_prompt(block.strip()):
                return True
            if isinstance(block, dict):
                tv = block.get("text") or block.get("input_text")
                if isinstance(tv, str) and tv.strip() and looks_like_user_prompt(tv.strip()):
                    return True
    if isinstance(content, str) and content.strip() and looks_like_user_prompt(content.strip()):
        return True
    # Named user-prompt fields only — never wire containers (body/data/payload/args).
    for key in _UNIVERSAL_PROMPT_KEYS:
        if key in _WIRE_CONTAINER_KEYS:
            continue
        val = data.get(key)
        if isinstance(val, str) and val.strip() and looks_like_user_prompt(val.strip()):
            # Whole JSON / API envelope under a field is not a typed Send.
            if val.strip()[:1] in "{[" and val.strip().count('":') >= 2:
                continue
            return True
        if isinstance(val, (int, float)) and str(val).strip():
            return True
    return False


def _is_clear_chat_submit(path: str, host: str, raw_text: str, raw_bytes: bytes = b"") -> bool:
    """Finished chat Send on an admin-monitored host — not typing/telemetry/CDN."""
    path_l = (path or "").lower().split("?", 1)[0]
    body = raw_text or ""
    if _path_has_ignore_pattern(path_l):
        return False
    if path_l and NOISE_EXTENSIONS.search(path_l):
        return False
    if "prepare" in path_l or "autocomplet" in path_l or "implicit_hint" in path_l:
        return False
    # DeepSeek page-open pow / device handshakes — never a finished Send.
    if is_control_handshake_request(path_l, body):
        return False
    if is_unsubmitted_chat_body(path, body):
        return False
    if is_event_sync_noise_content(body):
        return False
    if (
        is_rest_sse_ask_submit(path, body)
        or is_batchexecute_chat_submit(path, body)
        or is_event_send_chat_submit(path, body)
        or _is_anthropic_messages_api_shape(path, body)
    ):
        return True
    if _is_messages_conversation_path(path_l) or _looks_like_messages_parts_body(body, raw_bytes):
        return True
    if _path_has_chat_marker(path_l):
        # Bare /batchexecute is noise; only StreamGenerate submits.
        if "batchexecute" in path_l and not is_batchexecute_chat_submit(path, body):
            return False
        if is_noise(path, body):
            return False
        return True
    if body.lstrip().startswith(("{", "[")) or "\x1e" in body:
        data = _loads_json_maybe_signalr(body)
        if isinstance(data, dict) and _body_has_user_send_payload(data):
            return True
        if isinstance(data, list) and any(
            isinstance(item, dict) and _body_has_user_send_payload(item) for item in data
        ):
            return True
    return False


def _is_confident_chat_send(path: str, raw_text: str, raw_bytes: bytes = b"") -> bool:
    """True when request is very likely a finished user Send (platform body shapes).

    Covers known products AND future admin-added AIs that POST JSON with a
    clear user message / parts[] payload (no product hostname hardcoding).
    """
    path_l = (path or "").lower().split("?", 1)[0]
    body = raw_text or ""
    if _path_has_ignore_pattern(path_l) or is_noise(path_l, body):
        return False
    if is_control_handshake_request(path_l, body):
        return False
    if _path_looks_like_upload(path_l):
        return False
    response_kind, response_text = chatgpt_conversation_turn(body, path)
    if not response_kind:
        response_kind, response_text = responses_api_user_prompt(body, path)
    if response_kind:
        return response_kind == "user" and bool(response_text)
    if _is_clear_chat_submit(path, "", raw_text, raw_bytes):
        return True
    body = raw_text or ""
    if _looks_like_messages_parts_body(body, raw_bytes) and (
        _is_messages_conversation_path(path_l) or _path_has_chat_marker(path_l)
    ):
        return True
    if is_rest_sse_ask_submit(path, body):
        return True
    if _is_anthropic_messages_api_shape(path, body):
        return True
    # Unknown / new AI: JSON user-send payload = finished Send (any path, any domain).
    if body.lstrip().startswith(("{", "[")) or "\x1e" in body:
        data = _loads_json_maybe_signalr(body)
        if isinstance(data, dict) and _body_has_user_send_payload(data):
            return True
        if isinstance(data, list) and any(isinstance(item, dict) and _body_has_user_send_payload(item) for item in data):
            return True

    # Form, XML, NDJSON user-send shapes
    if "=" in body and any(k in body for k in ("prompt=", "query=", "message=", "text=", "input=")):
        return True
    if body.lstrip().startswith("<") and any(k in body for k in ("<prompt", "<query", "<question", "<message", "<text", "<input")):
        return True
    if "\n" in body and '"user"' in body and any(k in body for k in ('"content"', '"text"', '"message"', '"prompt"')):
        return True
    return False


# Wire/schema keys + attachment crumbs ONLY.
# Never list product names users type ("chatgpt"/"claude"/"gemini"/"thinking"/…).
_CHAT_METADATA_JUNK = frozenset({
    "parts", "author", "metadata", "recipient", "ping", "pong",
    # Exact role / schema tokens scraped from Claude Connect-RPC protobuf — never prompts.
    "user", "human", "assistant", "system", "model", "tool", "function",
    "role", "content", "type", "sender", "bot", "ai",
    "gpt-4", "gpt-4o", "gpt-3.5",
    "claude-3-5-sonnet", "claude-3-5-haiku", "claude-3-7-sonnet",
    "gemini-1.5-pro-preview", "gemini-1.5-flash", "gemini-1.5-pro",
    "gemini-2.0-flash", "gemini-2.0-pro",
    "upload_attachment", "@ upload_attachment",
})

_TIMEZONE_RE = re.compile(
    r"^(?:Africa|America|Antarctica|Arctic|Asia|Atlantic|Australia|Europe|Indian|Pacific|UTC|GMT)(?:/[\w_-]+)+$",
    re.IGNORECASE,
)
_LOW_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_SESSION_ID_RE = re.compile(r"^(?:sess|session|sid|device|req|msg)_[0-9a-zA-Z_-]+$", re.IGNORECASE)
_UUID_LIKE_RE = re.compile(r"(\$a?|\$)?[0-9a-fA-F]{4,16}(?:-[0-9a-fA-F]{4,16}){2,6}", re.I)


def _is_chat_metadata_token(text: str) -> bool:
    t = (text or "").strip()
    t_l = t.lower()
    if not t:
        return True
    # A typed number or symbol string is the prompt, not a timestamp or session id.
    if t.isdigit() or _is_typed_numeric_prompt(t) or _is_symbol_prompt(t):
        return False
    if t_l in _CHAT_METADATA_JUNK:
        return True
    if re.fullmatch(r"(?:gemini|gpt|claude|llama|mistral|deepseek|qwen|grok)[-\d\.]+[a-z0-9\-]*", t_l):
        return True
    if t_l.startswith(("gemini-1.", "gemini-2.", "gemini-pro", "gemini-flash")):
        return True
    if t_l in ("@ upload_attachment", "@upload_attachment", "upload_attachment") or t_l.startswith(("@ upload_attachment", "@upload_attachment", "upload_attachment")):
        return True
    if _LOW_CONTROL_CHAR_RE.search(t):
        return True
    if len(t) == 1 and t in "/.\\|":
        return True
    if _TIMEZONE_RE.match(t):
        return True
    if _SESSION_ID_RE.match(t):
        return True
    # 10-digit strings are phone numbers / typed IDs, not unix timestamps.
    if t.isdigit():
        return False
    if _UUID_LIKE_RE.search(t):
        return True
    return False


def _pick_best_user_text(candidates: list[str]) -> str | None:
    """Choose the best user-typed string from protobuf/JSON fragments (any domain)."""
    best = None
    best_score = -1
    for s in reversed(candidates):
        if not s:
            continue
        got = _clean_prompt_text(s)
        if not got or not looks_like_user_prompt(got):
            continue
        if _is_opaque_wire_blob(got) or _is_internal_wire_text(got) or _is_chat_metadata_token(got):
            continue
        if _looks_like_document_body_dump(got) or _looks_like_filename_only(got):
            continue
        # Keep 1-char Sends (a, ?, …) — never skip as protobuf crumbs here.
        if re.fullmatch(r"[a-z]{2}[-_][A-Za-z]{2,4}", got, re.I):
            continue
        if re.fullmatch(r"(\$a?|\$)?[0-9a-fA-F]{4,16}(?:-[0-9a-fA-F]{4,16}){2,6}", got, re.I):
            continue
        # User prompts are typically concise (1 to 500 chars).
        score = min(len(got), 300)
        if 1 <= len(got) <= 300:
            score += 60
        if " " in got:
            score += 24
        if got.isdigit() or _is_typed_numeric_prompt(got) or _is_symbol_prompt(got):
            # Phone numbers, OTPs, and symbol strings are the prompt, not a worse score.
            score += 40
        if 2 <= len(got) <= 4 and got.isalpha():
            score += 12
        if re.search(r"[a-zA-Z]", got) and re.search(r"\d", got):
            score += 4
        # Conversational prompt keywords
        if any(w in got.lower() for w in ("please", "summarize", "explain", "what", "how", "why", "write", "analyze", "review", "check", "help", "create", "can you", "find", "compare")):
            score += 80
        if score > best_score:
            best_score = score
            best = got
    return best


def _extract_messages_parts_prompt(blob: str) -> str | None:
    """Last ChatGPT/OpenAI user parts[] slot — the finished user Send text."""
    if not blob:
        return None
    # JSON walk keeps the last user message (numbers, symbols, long paste).
    # A later assistant "parts" string must not replace it.
    try:
        data = json.loads(blob)
    except Exception:
        data = None
    if isinstance(data, (dict, list)):
        got = _extract_from_json(data)
        if got:
            return got
    last: str | None = None
    patterns = (
        r'"parts"\s*:\s*\[\s*"((?:[^"\\]|\\.)*)"',
        r'"parts"\s*:\s*\[\s*(-?\d+(?:\.\d+)?)',
        r'"content"\s*:\s*\{\s*"content_type"\s*:\s*"text"\s*,\s*"parts"\s*:\s*\[\s*"((?:[^"\\]|\\.)*)"',
        r'"content"\s*:\s*\{\s*"content_type"\s*:\s*"text"\s*,\s*"parts"\s*:\s*\[\s*(-?\d+(?:\.\d+)?)',
        r'"input_text"\s*:\s*"((?:[^"\\]|\\.)*)"',
    )
    for pat in patterns:
        for m in re.finditer(pat, blob):
            raw = m.group(1)
            cand = _clean_prompt_text(_safe_unescape_prompt_str(raw))
            if (
                cand
                and looks_like_user_prompt(cand)
                and not _is_opaque_wire_blob(cand)
                and not _is_internal_wire_text(cand)
                and not _is_chat_metadata_token(cand)
            ):
                last = cand
    return last


def _is_typing_or_draft_path(path: str, raw_text: str = "") -> bool:
    """Autocomplete / prepare / in-progress only — not a finished Send."""
    path_l = (path or "").lower()
    if path_l.endswith("/prepare") or "/prepare" in path_l:
        return True
    if "autocomplet" in path_l or "implicit_hint" in path_l:
        return True
    if "partial_query" in (raw_text or "") and '"query_str"' not in (raw_text or ""):
        return True
    return is_unsubmitted_chat_body(path, raw_text)


def _is_static_asset_request(path: str) -> bool:
    """Static CDN assets — never chat submits."""
    path_l = (path or "").lower().split("?", 1)[0]
    return bool(path_l and NOISE_EXTENSIONS.search(path_l))


def _should_intercept_extracted_prompt(
    prompt: str | None,
    path: str,
    raw_text: str,
    domain: str,
    host: str = "",
    raw_bytes: bytes = b"",
) -> bool:
    """Finished chat Send with user text → predict. Telemetry/sync must not.

    Confident Send (Claude/ChatGPT/Gemini/… shape): accept ANY non-empty typed
    text — letters, digits, symbols, 1 char or 1000+ — unless clear protocol junk.
    """
    if not prompt or not isinstance(prompt, str):
        return False
    text = prompt.strip()
    if len(text) < 1:
        return False
    # Bootstrap crumbs (set/ping/…) — only drop when this is NOT a clear chat Send.
    # User Sends like "ok" / "hi" / "LIVECHK_1047_BRAVE" must always reach Prompt Logs.
    _chat_early = (
        is_chat_path(path, host, raw_text)
        or _path_has_chat_marker(path)
        or _is_clear_chat_submit(path, host or "", raw_text, raw_bytes)
    )
    # Route/event crumbs (dm/<id>, PAGE_VIEW, projects/*) — never Prompt-predict on telemetry.
    # On a confident chat Send, typed SCREAMING_SNAKE / ids stay in Prompt Logs.
    try:
        if _is_api_route_or_event_crumb(text) and not _chat_early:
            return False
    except Exception:
        pass
    # Never treat the whole HTTP request JSON/XML as the user prompt.
    raw_s = (raw_text or "").strip()
    if raw_s and text and text.lstrip()[:1] in "{[<":
        if text == raw_s or (len(text) >= 40 and len(text) >= int(len(raw_s) * 0.85)):
            return False
        if text.count('":') >= 3 or text.count("':") >= 3:
            return False
    # Never intercept login, authentication, SSO, or bot challenge pages as prompts
    path_l = (path or "").lower().split("?", 1)[0]
    if any(auth_sub in path_l for auth_sub in ("/login", "/logout", "/auth", "/challenge", "/cdn-cgi", "/turnstile", "/sso", "/saml", "/oauth")):
        return False
    response_kind, response_text = chatgpt_conversation_turn(raw_text, path)
    if not response_kind:
        response_kind, response_text = responses_api_user_prompt(raw_text, path)
    if response_kind:
        return response_kind == "user" and text == response_text
    if (text.lower() in _CONTROL_PLANE_PROMPT_TOKENS or _is_transport_ping(text)) and not _chat_early:
        return False

    # Never intercept internal background queries or telemetry as user prompts.
    # Copilot PLG (Product Led Growth) GraphQL on loki.delve.office.com was logged as
    # fake "user prompts" because filters typo'd PLG as "PLS".
    path_q = ((path or "") + " " + (host or "")).lower()
    if (
        "loki.delve.office.com" in path_q
        or "delve.office.com" in path_q and "/graphql" in path_q
        or "operationname=plgenvironment" in path_q
        or "operationname=plg" in path_q
    ):
        return False
    t_clean = re.sub(r'[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]', '', text).replace('\u00A0', ' ')
    t_low = " ".join(t_clean.lower().split())
    if (
        "plgenvironmentquery" in t_low
        or "plsenvironmentquery" in t_low  # legacy typo alias
        or "productledgrowth" in t_low
        or "plgsurfacenova" in t_low
        or "assign copilot license" in t_low
        or re.match(r"^(query|mutation|subscription)\s+\w+", t_clean, re.I)
        or t_low.startswith('{"arguments":')
        or t_low.startswith('{"timestamps":')
        or t_low.startswith('{"model":')
        or t_low.startswith('{"messages":')
    ):
        return False

    # ── Non-ASCII / Unicode scripts (Tamil, Arabic, Chinese, Hindi, etc.) ────
    # Non-Latin prompts are always real user text.
    # Exclude directional/zero-width formatting chars from triggering this bypass.
    if any(
        ord(c) > 127 and not (0x200B <= ord(c) <= 0x200F or 0x202A <= ord(c) <= 0x202E or 0x2060 <= ord(c) <= 0x206F or ord(c) in (0xFEFF, 0x00A0))
        for c in text[:80]
    ):
        if text.startswith("[FILE UPLOAD"):
            return False
        if _is_typing_or_draft_path(path, raw_text):
            return False
        if is_noise(path, raw_text):
            return False
        return True

    if text.startswith("[FILE UPLOAD"):
        return False
    if _is_typing_or_draft_path(path, raw_text):
        return False
    if is_noise(path, raw_text):
        return False
    # File Send: keep user prompts only (never document body dumps).
    # Bundled runtime defines _domain_has_pending_upload_cache in uploads_detect; guard missing name.
    _pending_upload = globals().get("_domain_has_pending_upload_cache")
    _has_pending = bool(domain and callable(_pending_upload) and _pending_upload(domain))
    if _send_carries_attachment(raw_text) or _has_pending:
        if _looks_like_document_body_dump(text):
            return False

    confident = _is_confident_chat_send(path, raw_text, raw_bytes)

    if not confident:
        try:
            structural = _structural_user_text(raw_text or "", "")
        except Exception:
            structural = None
        if structural and structural.strip() == text and not is_event_sync_noise_content(raw_text or ""):
            confident = True
        elif (
            (raw_text or "").strip() == text
            and text[:1] not in "{[<"
            and "\x00" not in text
            and _struct_value_ok(text)
            and not _looks_like_binary_or_wire_garbage(text)
        ):
            # text/plain Send: the whole body is the typed message.
            confident = True

    if confident:
        # File body stays off this row. A long typed Send (numbers, symbols, paste) still predicts.
        if (
            (_send_carries_attachment(raw_text) or _has_pending)
            and _looks_like_document_body_dump(text)
        ):
            return False
        # ChatGPT attach JSON often exposes "document.pdf" as content — that is the
        # filename, not a typed prompt. File row is logged via post_upload_intercept.
        if _looks_like_filename_only(text):
            return False
        # Clear chat Send (any browser → any Target AI site): keep typed text including
        # SCREAMING_SNAKE / tokens. Do NOT call _is_clear_protocol_junk / wire blob here —
        # those treat PAGE_VIEW-style crumbs as junk and would drop real typed tokens.
        if _chat_early:
            low_head = text[:80].lower()
            if (
                "webkitformboundary" in low_head
                or text.startswith("------")
                or "content-disposition: form-data" in text[:500].lower()
                or text.startswith("gAAAA")
                or '"p":"gAAAA' in text
            ):
                return False
            return True
        # Exact user Send — do not drop number/symbol/short/long text via wire heuristics.
        if _is_clear_protocol_junk(text) or _is_google_wire_blob(text) or _is_opaque_wire_blob(text):
            return False
        # Duplicate peek is still a real Send — caller reuses remembered decision.
        # Never return False here or the prompt silently vanishes from Prompt Logs.
        return True

    # Non-confident paths keep stricter filters (avoid telemetry false positives).
    if not looks_like_user_prompt(text):
        return False
    if _is_opaque_wire_blob(text):
        return False
    if _looks_like_binary_or_wire_garbage(text) and not _is_digit_heavy_user_text(text):
        return False
    if _is_ide_non_chat_noise(text, domain=domain) or _is_ide_non_chat_noise(text, domain=host):
        return False
    if _is_internal_wire_text(text) and not _is_digit_heavy_user_text(text):
        return False
    if _looks_like_filename_only(text):
        return False

    # New / custom Target Domains often lack ChatGPT-shaped chat paths.
    # If the host is an Apps Monitor / Browser target, still predict real typed text.
    monitored_target = False
    try:
        monitored_target = bool(is_monitored_ai_site(host or domain or "")[0])
    except Exception:
        monitored_target = False

    chat_shaped = (
        is_chat_path(path, host, raw_text)
        or _path_has_chat_marker(path)
        or _is_clear_chat_submit(path, host or "", raw_text, raw_bytes)
    )
    if not chat_shaped and not monitored_target:
        return False
    # Allow 1-char typed Sends (?, !, #, a, …) when body/path already looks like chat
    # OR the host is an explicit Target Domain (extension/proxy full control).
    if len(text) < 2 and not text.isdigit() and not _is_typed_numeric_prompt(text):
        if not chat_shaped and not monitored_target:
            return False
    body = (raw_text or "").lstrip()
    if body.startswith(("{", "[")) and not _looks_like_messages_parts_body(body, raw_bytes):
        if not chat_shaped and not monitored_target:
            return False
    # Never silent-drop duplicates here — caller reuses remembered Guard decision
    # (returning False previously let the 2nd browser fire bypass Prompt Logs).
    return True


# Keystroke-level suggestion routes only. A bare "/complete" is NOT listed: /v1/complete is a real LLM Send.
_SUGGEST_PATH_RE = re.compile(
    r"(?:^|/)(?:complete/search|suggest|suggestions|suggestqueries|autosuggest|typeahead|lookahead)(?:/|$|[._-])"
)


def is_noise(path: str, content: str = "") -> bool:
    """Filter telemetry, analytics, static assets and background noise."""
    path_full = (path or "").lower()
    path_lower = path_full.split("?", 1)[0]
    # Copilot Product-Led-Growth GraphQL (loki.delve) — upsell/layout RPC, never chat.
    if "loki.delve.office.com" in path_full or (
        "delve.office.com" in path_full and ("/graphql" in path_full or "operationname=plg" in path_full)
    ):
        return True
    if "operationname=plgenvironment" in path_full or "operationname=plgsurface" in path_full:
        return True

    if NOISE_EXTENSIONS.search(path_lower):
        return True

    if _path_has_ignore_pattern(path_lower) or "processsession" in path_lower:
        return True

    # ChatGPT conversation/updates: guest Send carries form prompt=; poll/stream frames do not.
    # Ignoring the path entirely dropped every Incognito/logged-out ChatGPT Prompt Log row.
    # Empty body → not noise yet (MitM must buffer to read prompt=); body without prompt → poll.
    if "/conversation/updates" in path_lower:
        body_u = (content or "")
        if body_u and "prompt=" not in body_u and '"prompt"' not in body_u and "'prompt'" not in body_u:
            return True

    # Partial typing / autocomplete — not a submitted prompt
    if path_lower.endswith("/prepare") or "/prepare" in path_lower or "partial_query" in (content or ""):
        return True
    if "autocomplet" in path_lower or "implicit_hint" in path_lower:
        return True
    # Search-box suggestion endpoints fire on every keystroke (/complete/search?q=sal) — typing, not a Send.
    if _SUGGEST_PATH_RE.search(path_lower):
        return True

    if content:
        c_strip = content.strip()
        if c_strip.startswith("count=") or "&ofs=" in c_strip or "req0___data__" in c_strip:
            return True
        # Datadog RUM actions / telemetry (Claude / web monitoring)
        if '"_dd":' in content or ('"format_version":' in content and '"action"' in content):
            return True
        if content.strip().startswith(('{"type":"action"', '{"type": "action"')) and "_dd" in content:
            return True
        if content.startswith('{"counters":') or content.startswith('{"view":') or content.startswith('{"events":'):
            return True
        if '{"prepare_token":' in content or '"prepare_token"' in content:
            return True
        # ChatGPT turn analytics / client telemetry — not user text
        if '"turn_analytics"' in content or '"turn_session_id"' in content or '"turn_exchange_id"' in content:
            return True
        # ChatGPT encrypted sentinel / challenge blobs — not user text
        if '"p":"gAAAA' in content or content.strip().startswith('{"p":"gAAAA'):
            return True
        if '"requested_default_model"' in content and '"messages"' not in content:
            return True
        if 'AttributionReporting' in content or 'googletagmanager' in content:
            return True
        if 'columnNumber' in content and 'lineNumber' in content and 'sourceFile' in content:
            return True
        if 'com.google.android.gms' in content:
            return True
        if '"presence"' in content and '"messages"' not in content and '"parts"' not in content:
            return True
        if content.startswith('{"id":') and '"command":' in content and '"messages"' not in content:
            return True
        # Protobuf chat submit — do not drop as noise.
        path_l = (path or "").lower()
        chat_submit = (
            _is_messages_conversation_path(path_l)
            or is_rest_sse_ask_submit(path_l, content)
            or is_batchexecute_chat_submit(path_l, content)
            or is_event_send_chat_submit(path_l, content)
            or _path_has_chat_marker(path_l)
        )
        if (
            len(content) > 0
            and ord(content[0]) < 32
            and ord(content[0]) not in (10, 13)
            and not chat_submit
        ):
            return True
        # Gemini / form chat bodies are valid (f.req=...)
        cl = content.lstrip()
        if cl.startswith("f.req=") or "f.req=" in cl[:120]:
            return False
        # Copilot websocket send events
        if '"event":"send"' in content or '"event": "send"' in content:
            return False
        # Copilot SignalR / sync noise — not user prompts
        if ("chathub" in path_l or "sydney" in path_l or "\x1e" in content or '"target":' in cl) and is_event_sync_noise_content(content):
            return True
        # Cloudflare challenge bodies (non-JSON)
        if not cl.startswith(("{", "[")) and not looks_like_user_prompt(content[:200]):
            if len(content) > 40 and content.count(" ") < 2 and not any(ch.isdigit() for ch in content):
                return True

    return False


def _clean_prompt_text(text: str) -> str | None:
    """Normalize extracted text; reject empty / challenge blobs."""
    if not text or not isinstance(text, str):
        return None
    cleaned = text.strip()
    if len(cleaned) < 1:
        return None
    if cleaned.startswith("gAAAA") or '"p":"gAAAA' in cleaned:
        return None
    if cleaned.lower() in ("null", "undefined"):
        return None
    # A bare locale/language code is app settings, never something a user typed:
    # Claude app {"displayLanguage":"en-US"} became Prompt Log rows "en-US";
    # Chrome hints became "en-GB". Needs the region part so "hi"/"ok" still count.
    if _LOCALE_CODE_RE.fullmatch(cleaned):
        return None
    if not looks_like_user_prompt(cleaned):
        return None
    return cleaned


_LOCALE_CODE_RE = re.compile(r"[a-z]{2,3}[-_][A-Za-z]{2,4}(?:[-_][A-Za-z0-9]{2,8})?")


# Keep aligned with config_caches_rules.DEDUPE_TTL (imported above; do not drift).
try:
    DEDUPE_TTL = float(DEDUPE_TTL)  # noqa: F405 — from config_caches_rules
except Exception:
    DEDUPE_TTL = 1.0
try:
    BLOCK_DEDUPE_TTL = float(BLOCK_DEDUPE_TTL)  # noqa: F405
except Exception:
    BLOCK_DEDUPE_TTL = 3.0  # 3 seconds debounce for duplicate packet retransmissions only


def is_duplicate_event(domain: str, event_key: str, ttl: float = DEDUPE_TTL, *, mark: bool = True) -> bool:
    """Return True if the same event was already logged for this domain recently.

    mark=False only peeks (does not stamp) — use before a backend write, then
    call mark_duplicate_event after success so failed posts can retry.
    """
    now = time.time()
    key = f"{domain}|{event_key.strip().lower()}"
    with _dedupe_lock:
        expired = [k for k, ts in _recent_prompts.items() if now - ts > max(DEDUPE_TTL, BLOCK_DEDUPE_TTL)]
        for k in expired:
            _recent_prompts.pop(k, None)

        prev = _recent_prompts.get(key)
        if prev is not None and (now - prev) <= ttl:
            return True
        if mark:
            _recent_prompts[key] = now
    return False


def mark_duplicate_event(domain: str, event_key: str) -> None:
    """Stamp dedupe key after a successful backend log."""
    key = f"{domain}|{(event_key or '').strip().lower()}"
    with _dedupe_lock:
        _recent_prompts[key] = time.time()


def messages_parts_carries_file(raw_text: str) -> bool:
    """ChatGPT multimodal sends use content_type:file / file_id — not always attachments[]."""
    if not raw_text:
        return False
    low = raw_text.lower()
    if re.search(r'"content_type"\s*:\s*"file"', low):
        return True
    if "sediment://" in low or "file-service://" in low:
        return True
    if re.search(r'"file_id"\s*:\s*"file-[a-zA-Z0-9_-]+"', low):
        return True
    if re.search(r'"content_type"\s*:\s*"multimodal_text"', low):
        if re.search(
            r'"(?:file_id|asset_pointer|file-service://|sediment://|mime_type|file_name|filename)"',
            low,
        ):
            return True
        if re.search(
            r'"name"\s*:\s*"[^"]+\.(?:pdf|docx?|xlsx?|pptx?|png|jpe?g|gif|webp|csv|txt|zip)"',
            low,
        ):
            return True
    if re.search(
        r'"parts"\s*:\s*\[[\s\S]{0,4000}?"content_type"\s*:\s*"file"',
        low,
    ):
        return True
    return False


def detect_messages_parts_file_upload(
    host: str,
    path: str,
    method: str,
    content_type: str,
    body_len: int,
    raw: bytes,
) -> tuple[bool, str]:
    """Catch file uploads on admin-monitored domains (path/body — no product hostname list)."""
    if not detect_target(host or "")[0]:
        return False, ""
    if (method or "").upper() not in ("POST", "PUT", "PATCH"):
        return False, ""
    path_l = (path or "").lower().split("?", 1)[0]
    if "/realtime" in path_l:
        return False, ""
    ct = (content_type or "").lower()
    data = raw or b""
    if b"webrtc-datachannel" in data or b'name="sdp"' in data:
        return False, ""

    if any(x in path_l for x in _GENERIC_UPLOAD_PATH_MARKERS):
        if body_len >= 8:
            return True, f"File API ({path_l[:80]})"
    if "/backend-api/" in path_l:
        if any(x in path_l for x in ("/conversation", "/sentinel/", "/prepare", "/autocomplet", "/me", "/settings")):
            return False, ""
        if body_len >= 64 and (
            any(p in ct for p in UPLOAD_CONTENT_TYPES)
            or data[:5] == b"%PDF-"
            or (len(data) >= 2 and data[:2] == b"PK")
            or b"filename=" in data[:16000].lower()
        ):
            return True, f"Binary upload ({path_l[:80]})"
    return False, ""


def _path_looks_like_upload(path: str) -> bool:
    """True for generic file-upload URL paths on any monitored domain."""
    p = (path or "").lower().split("?", 1)[0]
    if not p:
        return False
    if any(m in p for m in _GENERIC_UPLOAD_PATH_MARKERS):
        return True
    return any(
        x in p
        for x in (
            "/files", "/file/", "/file-", "/upload", "/attachments", "/attachment",
            "/media/upload", "/convert_document", "/documents", "/document",
            "/storage", "/import", "/blob", "/blobs", "file.upload", "uploadfile",
            "/file.", "/upload-file", "/upload_file", "upload-file", "upload_file",
            "wiggle/upload",
        )
    )


def should_redact_rewrite_request(
    path: str,
    raw_text: str,
    raw_bytes: bytes,
    host: str,
    domain: str,
    prompt: str,
    *,
    confident_send: bool | None = None,
) -> bool:
    """Whether REDACT may replace prompt text in this live request body.

    ChatGPT / Claude / Copilot / Gemini desktop apps (and several web UIs) POST or
    WebSocket-sync every keystroke. Rewriting those in-flight bodies makes the
    composer briefly show a shorter or redacted string — often only the first
    typed letter vanishes. Predict/log on typing pauses; mutate wire bytes only on
    finished Sends.
    """
    _ = (prompt or "").strip()
    if is_unsubmitted_chat_body(path, raw_text or ""):
        return False
    if _is_typing_or_draft_path(path, raw_text or ""):
        return False
    if is_typeahead_channel(host or domain or "", path or ""):
        return False
    if confident_send is not None:
        return bool(confident_send)
    return bool(_is_confident_chat_send(path, raw_text or "", raw_bytes or b""))


def is_unsubmitted_chat_body(path: str, body: str) -> bool:
    """True only for prepare/draft/in-progress — finished Send must predict."""
    path_l = (path or "").lower()
    if "/prepare" in path_l or path_l.endswith("prepare") or "autocomplet" in path_l:
        return True
    if "partial_query" in (body or "") and "query_str" not in (body or ""):
        return True
    if "aPya6c" in (body or ""):
        return True
    if not body:
        return False
    try:
        data = json.loads(body)
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    for m in data.get("messages") or []:
        if not isinstance(m, dict):
            continue
        status = str(m.get("status") or "").lower()
        if status in ("in_progress", "unfinished", "draft"):
            return True
        meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        if meta.get("is_complete") is False:
            return True
    return False


def _composer_hold_seconds(text: str) -> float:
    n = len((text or "").strip())
    if n <= 3:
        return COMPOSER_STABILITY_HOLD_TINY
    if n <= 12:
        return COMPOSER_STABILITY_HOLD_SHORT
    return COMPOSER_STABILITY_HOLD


def _composer_related(a: str, b: str) -> bool:
    """True when one string is a typing prefix/extension of the other.

    Prefix-only — do NOT treat unrelated Sends (hi vs how are u) as related
    via fuzzy first-3-char matching (that caused real prompts to be dropped).
    """
    if not a or not b:
        return False
    if a == b:
        return True
    if a.startswith(b) or b.startswith(a):
        return True
    return False


def note_composer_observation(domain: str, prompt: str) -> None:
    """Observe phase: remember latest composer text for this Target family key."""
    text = (prompt or "").strip()
    if not text or not domain:
        return
    with _composer_lock:
        _composer_draft[domain] = (text, time.time())


def is_composer_typing_draft(domain: str, prompt: str) -> bool:
    """True when this fragment is clearly mid-edit vs the latest observation."""
    text = (prompt or "").strip()
    if not text or not domain:
        return False
    now = time.time()
    with _composer_lock:
        prev = _composer_draft.get(domain)
        _composer_draft[domain] = (text, now)
    if not prev:
        return False
    prev_text, prev_ts = prev
    elapsed = now - float(prev_ts)
    if elapsed >= COMPOSER_PREFIX_WINDOW:
        return False
    if text == prev_text:
        return False
    # Shorter than latest related text → stale keystroke request (skip).
    if prev_text.startswith(text) and len(prev_text) > len(text):
        return True
    # We just grew from prev within window — still typing; commit waits for quiet.
    if text.startswith(prev_text) and 1 <= (len(text) - len(prev_text)) <= COMPOSER_DRAFT_MAX_GROW:
        return True
    if prev_text.startswith(text) and 1 <= (len(prev_text) - len(text)) <= COMPOSER_DRAFT_MAX_GROW:
        return True
    return False


def wait_if_composer_unstable(domain: str, prompt: str) -> str | None:
    """Commit phase for ALL monitored domains.

    Many AI sites (Grok, Copilot, …) POST every keystroke as a chat-shaped request.
    We OBSERVE those, but COMMIT predict only after the composer text is quiet
    for an adaptive hold — so "h" then "hi" becomes one predict: "hi".

    Returns final text to evaluate, or None if this request was superseded.
    """
    text = (prompt or "").strip()
    if not text or not domain:
        return text or None

    note_composer_observation(domain, text)

    # Very long pastes / finished essays: still brief check for supersede, then go.
    hold = _composer_hold_seconds(text)
    if len(text) > COMPOSER_HOLD_MAX_LEN:
        hold = min(hold, 0.25)

    deadline = time.time() + hold
    while time.time() < deadline:
        time.sleep(0.05)
        with _composer_lock:
            cur = _composer_draft.get(domain)
        if not cur:
            break
        cur_text, cur_ts = cur
        cur_text = (cur_text or "").strip()
        if not cur_text:
            break

        if cur_text != text:
            if _composer_related(cur_text, text):
                if len(cur_text) > len(text):
                    # Longer typing won — follow it on THIS request (do not silent-drop;
                    # the longer request may never arrive if the browser aborted).
                    print(
                        f"[Gateway Proxy] Composer superseded -> commit longer | {domain!r} | "
                        f"{text[:40]!r} -> {cur_text[:40]!r}"
                    )
                    text = cur_text
                    hold = _composer_hold_seconds(text)
                    deadline = max(deadline, time.time() + hold * 0.65)
                    continue
                # We grew (or matched longer stored) — follow the latest string.
                text = cur_text
                hold = _composer_hold_seconds(text)
                deadline = max(deadline, time.time() + hold * 0.65)
                continue
            # Unrelated new prompt — stop waiting; evaluate what we have.
            break

        # Same text: commit once it has been quiet long enough.
        quiet = time.time() - float(cur_ts)
        need = _composer_hold_seconds(text)
        if quiet >= need * 0.85 or quiet >= COMPOSER_DRAFT_TTL:
            break

    with _composer_lock:
        cur = _composer_draft.get(domain)
    if cur:
        cur_text = (cur[0] or "").strip()
        if cur_text and cur_text != text and _composer_related(cur_text, text):
            text = cur_text if len(cur_text) >= len(text) else text

    # Final guard: if live composer is a longer related prefix within PREFIX_WINDOW,
    # Prefer longer text (avoid silent Prompt Log misses).
    with _composer_lock:
        cur = _composer_draft.get(domain)
    if cur:
        cur_text, cur_ts = cur
        cur_text = (cur_text or "").strip()
        if (
            cur_text
            and text != cur_text
            and cur_text.startswith(text)
            and len(cur_text) > len(text)
            and (time.time() - float(cur_ts)) <= COMPOSER_PREFIX_WINDOW
        ):
            print(
                f"[Gateway Proxy] Composer prefix -> commit longer | {domain!r} | "
                f"{text[:40]!r} -> {cur_text[:40]!r}"
            )
            text = cur_text

    return text


def clear_composer_state(domain: str) -> None:
    if domain:
        with _composer_lock:
            _composer_draft.pop(domain, None)


def consume_composer_caption(domain: str, expected: str | None = None) -> None:
    """A Send used the typed text: forget it, so the NEXT Send never reuses the old
    caption (an "ok" Send was logged as "oko", the previous message)."""
    if not domain:
        return
    with _composer_lock:
        current = _composer_draft.get(domain)
        if expected is None or (current and (current[0] or "").strip() == expected.strip()):
            _composer_draft.pop(domain, None)


def peek_recent_composer_caption(domain: str, max_age: float = 180.0) -> str:
    """
    Latest typed composer text for this Target family.
    Used when file Send body omits the caption (ChatGPT/Copilot/Perplexity often
    separate the typed note from the attachment wire) so Prompt Logs can still
    show Claude-style: filename -- text.
    """
    if not domain:
        return ""
    with _composer_lock:
        prev = _composer_draft.get(domain)
    if not prev:
        return ""
    text, ts = prev
    try:
        if (time.time() - float(ts)) > float(max_age):
            return ""
    except Exception:
        return ""
    t = (text or "").strip()
    if not t or len(t) > 2000:
        return ""
    if not looks_like_user_prompt(t):
        return ""
    if _looks_like_document_body_dump(t) or _looks_like_filename_only(t):
        return ""
    if _is_google_wire_blob(t) or _is_opaque_wire_blob(t):
        return ""
    return t


def _parts_to_text(parts) -> str | None:
    """Join ChatGPT/Claude-style content parts into plain user text (skip file/document blocks)."""
    if parts is None:
        return None
    if isinstance(parts, (str, int, float)):
        return _clean_prompt_text(str(parts))
    if not isinstance(parts, list):
        return None
    chunks = []
    for part in parts:
        if isinstance(part, (str, int, float)):
            chunks.append(str(part))
        elif isinstance(part, dict):
            if _is_file_content_part(part):
                continue
            ct = str(part.get("content_type") or "").lower()
            if ct and ct not in ("text", "input_text", "multimodal_text"):
                if ct in ("file", "image", "audio", "video", "document"):
                    continue
            if isinstance(part.get("text"), (str, int, float)):
                chunks.append(str(part["text"]))
            elif part.get("type") in ("text", "input_text") and isinstance(part.get("text"), (str, int, float)):
                chunks.append(str(part["text"]))
            elif "parts" in part and ct in ("", "text", "multimodal_text"):
                nested = _parts_to_text(part.get("parts"))
                if nested:
                    chunks.append(nested)
    return _clean_prompt_text(" ".join(chunks)) if chunks else None


def _extract_from_message_obj(msg: dict) -> str | None:
    """Pull user text from a single message object (OpenAI / ChatGPT / Claude / Copilot / generic shapes)."""
    if not isinstance(msg, dict):
        return None

    role = msg.get("role")
    if role is None and isinstance(msg.get("author"), dict):
        role = msg["author"].get("role")
    if role and str(role).lower() not in ("user", "human", "customer", "client", "sender"):
        return None

    content = msg.get("content")
    if isinstance(content, (str, int, float)):
        return _clean_prompt_text(str(content))
    if isinstance(content, dict):
        if _is_file_content_part(content):
            return None
        # ChatGPT web: {"content_type":"text","parts":["hello"]}
        if "parts" in content:
            return _parts_to_text(content.get("parts"))
        if isinstance(content.get("text"), (str, int, float)):
            return _clean_prompt_text(str(content["text"]))
    if isinstance(content, list):
        text_chunks: list[str] = []
        for block in content:
            if isinstance(block, dict) and _is_file_content_part(block):
                continue
            got = _parts_to_text([block]) if isinstance(block, dict) else _parts_to_text(block)
            if got:
                text_chunks.append(got)
        return _clean_prompt_text(" ".join(text_chunks)) if text_chunks else None

    # Copilot / Graph / Bing / generic fields
    for key in (
        "text", "prompt", "query", "query_str", "rawUserQuery",
        "utterance", "userMessage", "input", "question", "user_input", "inputs",
    ):
        val = msg.get(key)
        if isinstance(val, (str, int, float)):
            sval = str(val)
            if _is_opaque_wire_blob(sval):
                continue
            got = _clean_prompt_text(sval)
            if got:
                return got
    return None


def _single_letter_user_prompt(val) -> str | None:
    """One typed letter in a prompt field. Protobuf crumbs stay noise outside that field."""
    raw = str(val).strip() if isinstance(val, (str, int, float)) and not isinstance(val, bool) else ""
    if len(raw) == 1 and raw.isalpha() and raw not in "/.\\|":
        return raw
    return None


def _extract_from_json(data) -> str | None:
    """Walk known and custom chat API shapes across ANY domain to extract the submitted user prompt."""
    if isinstance(data, list):
        # Gemini StreamGenerate is [null, "<nested json>", requestId, ...].
        # Never treat trailing numeric / token slots as the user prompt.
        if data and (data[0] is None or (len(data) >= 2 and isinstance(data[1], str) and data[1][:1] in ("[", "{"))):
            dumped = json.dumps(data, ensure_ascii=False)
            got = extract_batchexecute_prompt(dumped)
            if got:
                return _clean_prompt_text(got)
            return None
        # Prefer last user message in an array of messages
        for item in reversed(data):
            got = _extract_from_message_obj(item) if isinstance(item, dict) else None
            if got:
                return got
            if isinstance(item, str):
                # Raw array slots are often request ids; never save mixed-case RPC tokens.
                if _is_opaque_wire_blob(item):
                    continue
                got = _clean_prompt_text(item)
                if got:
                    return got
        return None

    if not isinstance(data, dict):
        return None

    # OpenAI-style messages[].content.parts user text.
    if isinstance(data.get("messages"), list):
        for msg in reversed(data["messages"]):
            got = _extract_from_message_obj(msg)
            if got:
                return got

    # Claude / Anthropic: messages or prompt
    if isinstance(data.get("prompt"), (str, int, float)):
        got = _clean_prompt_text(str(data["prompt"])) or _single_letter_user_prompt(data["prompt"])
        if got:
            return got

    # Gemini API: contents[].parts[].text
    if isinstance(data.get("contents"), list) and data["contents"]:
        last = data["contents"][-1]
        if isinstance(last, dict):
            role = str(last.get("role", "user")).lower()
            if role in ("user", "human", ""):
                got = _parts_to_text(last.get("parts"))
                if got:
                    return got

    # Prompt / Query fields across ANY Target Website (chat, search, image, video, audio)
    for key in _UNIVERSAL_PROMPT_KEYS:
        val = data.get(key)
        if isinstance(val, (str, int, float)):
            sval = str(val)
            if _is_opaque_wire_blob(sval):
                continue
            got = _clean_prompt_text(sval)
            if got:
                return got
        elif isinstance(val, list):
            got = _parts_to_text(val)
            if got:
                return got
        elif isinstance(val, dict):
            got = _extract_from_message_obj(val)
            if got:
                return got
            for nk in ("query", "text", "prompt", "question", "rawUserQuery", "content", "input", "message", "image_prompt", "text_prompt", "video_prompt", "lyrics", "audio_prompt"):
                if isinstance(val.get(nk), (str, int, float)):
                    sval = str(val[nk])
                    if _is_opaque_wire_blob(sval):
                        continue
                    got = _clean_prompt_text(sval)
                    if got:
                        return got

    # Copilot: use message.text (content may be encrypted).
    if str(data.get("event", "")).lower() in ("send", "message", "chat"):
        msg = data.get("message")
        if isinstance(msg, dict):
            got = _extract_from_message_obj(msg)
            if got:
                return got
        for key in ("parts", "attachments", "input"):
            val = data.get(key)
            if isinstance(val, list):
                got = _parts_to_text(val)
                if got:
                    return got
            if isinstance(val, dict):
                got = _extract_from_message_obj(val)
                if got:
                    return got
            if isinstance(val, (str, int, float)):
                sval = str(val)
                if _is_opaque_wire_blob(sval):
                    continue
                got = _clean_prompt_text(sval)
                if got:
                    return got
        val = data.get("content")
        if isinstance(val, (str, int, float)):
            sval = str(val)
            if not _is_opaque_wire_blob(sval):
                got = _clean_prompt_text(sval)
                if got:
                    return got

    # Nested: { "params": { "query": "..." } }, { "payload": { ... } }, etc.
    for nest_key in ("params", "data", "payload", "body", "request", "arguments", "input", "options"):
        nested = data.get(nest_key)
        if isinstance(nested, (dict, list)):
            got = _extract_from_json(nested)
            if got:
                return got

    return None


_COMPOSE_META_KEYS = frozenset({"subject", "to", "cc", "bcc", "recipient", "recipients"})
_COMPOSE_BODY_KEYS = ("body", "html", "html_body", "htmlbody", "text_body", "textbody", "message_body", "messagebody")
_HTML_TAG_RE = re.compile(r"<[^>]{1,200}>")


def _compose_text_from_dict(data: dict) -> str | None:
    """Mail/compose-style Send: {"to","subject","body"} → "subject\\nbody" (plain text, tags stripped).

    "body" is a wire container in general (never a bare prompt), so this only fires when the same
    object also carries compose metadata (to/cc/bcc/subject) and the body is human text, not JSON.
    """
    try:
        lower = {str(k).lower(): v for k, v in data.items()}
        if not (_COMPOSE_META_KEYS & lower.keys()):
            return None
        body = None
        for k in _COMPOSE_BODY_KEYS:
            v = lower.get(k)
            if isinstance(v, str) and v.strip():
                body = v
                break
        if body is None:
            return None
        b = body.strip()
        if b[:1] in "{[" or _is_opaque_wire_blob(b) or _is_clear_protocol_junk(b):
            return None
        if "<" in b:
            import html as _html

            b = _html.unescape(_HTML_TAG_RE.sub(" ", b))
            b = " ".join(b.split())
        if not b:
            return None
        subj = lower.get("subject")
        subj = subj.strip() if isinstance(subj, str) else ""
        text = f"{subj}\n{b}" if subj and subj != b else b
        return _clean_prompt_text(text) or text
    except Exception:
        return None


def _deep_extract_from_json(data, depth: int = 0, max_depth: int = 10) -> str | None:
    """Recursive domain-agnostic JSON walk — finds user text in any nested shape."""
    if depth > max_depth:
        return None
    if isinstance(data, dict):
        role = str(data.get("role") or data.get("author") or data.get("sender") or "").lower()
        if role in ("system", "assistant", "bot", "model", "ai"):
            return None
        if str(data.get("type") or "").lower() in ("assistant", "bot", "model", "ai"):
            return None
        got = _user_typed_value(data)
        if got:
            return got
        if role in ("user", "human", "customer", "client", "sender", ""):
            got = _extract_from_message_obj(data)
            if got:
                return got
        for key in _UNIVERSAL_PROMPT_KEYS:
            if key in _WIRE_CONTAINER_KEYS:
                continue
            val = data.get(key)
            if isinstance(val, (str, int, float)):
                if isinstance(val, (int, float, bool)):
                    if key in ("code", "status", "type", "id", "index", "count", "version", "step"):
                        continue
                sval = str(val).strip()
                # Unpack nested JSON string values (never return the raw JSON string itself).
                if sval.startswith(("{", "[")):
                    try:
                        unpacked = json.loads(sval)
                        if isinstance(unpacked, (dict, list)):
                            got = _deep_extract_from_json(unpacked, depth + 1, max_depth)
                            if got:
                                return got
                            continue
                    except Exception:
                        pass
                # For direct known-key hits: only reject true protocol wire blobs,
                # NOT language-based filters. Any user text in a named prompt field
                # must be accepted regardless of length or language.
                if _GRAPHQL_DOC_RE.match(sval):
                    continue
                if not _is_opaque_wire_blob(sval) and not _is_clear_protocol_junk(sval):
                    got = _clean_prompt_text(sval) or _single_letter_user_prompt(sval)
                    if got:
                        return got
                    # For floats/ints that clean to empty string, return raw stripped value
                    if isinstance(val, (int, float)):
                        raw = str(val).strip()
                        if raw:
                            return raw
            elif isinstance(val, list):
                got = _parts_to_text(val)
                if got:
                    return got
            elif isinstance(val, dict):
                got = _deep_extract_from_json(val, depth + 1, max_depth)
                if got:
                    return got
        # Compose / mail-style Send ({to, subject, body}): the plain-text "body" is what the user typed.
        got = _compose_text_from_dict(data)
        if got:
            return got
        for nest_key in (
            "params", "data", "payload", "body", "request", "arguments", "args",
            "parameters", "variables", "options", "tool_calls", "input_data",
            "chat_request", "send_request", "input", "inputs", "message", "messages",
            "conversation", "chat", "turns", "history", "context", "query",
            *_TURN_NEST_KEYS,
        ):
            nested = data.get(nest_key)
            if isinstance(nested, (dict, list)):
                got = _deep_extract_from_json(nested, depth + 1, max_depth)
                if got:
                    return got
    elif isinstance(data, list):
        for item in reversed(data):
            if isinstance(item, (dict, list)):
                got = _deep_extract_from_json(item, depth + 1, max_depth)
                if got:
                    return got
        # Also check direct string items in arrays (Gradio, HuggingFace, prompt lists)
        cands: list[str] = []
        for item in data:
            if isinstance(item, str):
                sval = item.strip()
                if (
                    len(sval) >= 1
                    and looks_like_user_prompt(sval)
                    and not _is_opaque_wire_blob(sval)
                    and not _is_clear_protocol_junk(sval)
                ):
                    got = _clean_prompt_text(sval)
                    if got:
                        cands.append(got)
        if not cands:
            return None
        if len(cands) == 1:
            return cands[0]
        # Label / enum arrays (["INBOX","SENT"], ["^all"]) are app state, never typed text.
        if all(c.isupper() or c.startswith("^") for c in cands):
            return None
        # Several typed fields in one array (subject + body, title + text): keep ALL of them so DLP sees
        # the whole Send, but drop bare id/enum tokens that are not user text.
        meaningful = [c for c in cands if not _is_ignorable_json_leaf(c)]
        return "\n".join(meaningful or cands[:1])


def _prompt_from_json_string(sval: str) -> str | None:
    """Form / multipart field whose value is site JSON (GraphQL variables, HuggingChat data)."""
    s = (sval or "").strip()
    if not s.startswith(("{", "[")):
        return None
    try:
        data = json.loads(s)
    except Exception:
        return None
    if not isinstance(data, (dict, list)):
        return None
    return _deep_extract_from_json(data) or _extract_from_json(data)


_UUID_LEAF = re.compile(r"(\$a?|\$)?[0-9a-fA-F]{4,16}(?:-[0-9a-fA-F]{4,16}){2,6}", re.I)
_ID_LEAF = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,40}")


def _json_scalar_leaves(node, depth: int = 0) -> list[str]:
    if depth > 8:
        return []
    if isinstance(node, bool) or node is None:
        return []
    if isinstance(node, (str, int, float)):
        return [str(node)]
    out: list[str] = []
    items = node.values() if isinstance(node, dict) else node if isinstance(node, list) else []
    for item in items:
        out.extend(_json_scalar_leaves(item, depth + 1))
    return out


def _is_ignorable_json_leaf(s: str) -> bool:
    s = (s or "").strip()
    if not s:
        return True
    if _UUID_LEAF.fullmatch(s):
        return True
    if s.isdigit():
        return len(s) <= 3
    return bool(_ID_LEAF.fullmatch(s)) and not re.search(r"\d{3,}", s)


def _unwrap_json_prompt(text: str | None) -> str | None:
    """'{"text": "hi"}' → 'hi' when the wrapper holds a user prompt.

    Never returns the whole JSON request envelope as the prompt — that was
    flooding Prompt Log with raw API requests.
    """
    if not text:
        return None
    t = (text or "").strip()
    if not t.startswith(("{", "[")):
        return text
    try:
        data = json.loads(t)
    except Exception:
        # Unparseable brace text that looks like an API blob → not a prompt.
        if t.count('":') >= 2 or t.count("':") >= 2:
            return None
        return text
    if not isinstance(data, (dict, list)):
        return text
    inner = _deep_extract_from_json(data) or _extract_from_json(data)
    if not inner or inner.strip() == t:
        return None
    inner_s = inner.strip()
    # A typed number must stay the prompt. Other JSON leaves (model, ids, sizes)
    # must NOT force the whole request body back into Prompt Log.
    if inner_s.isdigit() or _is_typed_numeric_prompt(inner_s) or _is_symbol_prompt(inner_s):
        return inner_s
    if inner_s.lstrip()[:1] in "{[":
        return None
    if looks_like_user_prompt(inner_s) or _is_digit_heavy_user_text(inner_s):
        return inner_s
    return None


def _regex_extract_prompt_from_text(text: str) -> str | None:
    """Last-resort: pull known JSON keys from raw text without full parse.
    Also handles single-quoted JSON variants and key: value (no-quote) formats."""
    if not text or len(text) < 1:
        return None
    best = None
    best_len = 0
    for key in _UNIVERSAL_PROMPT_KEYS:
        # Standard double-quoted JSON
        pat = rf'"{re.escape(key)}"\s*:\s*"((?:[^"\\]|\\.)*)"'
        for m in re.finditer(pat, text):
            cand = _clean_prompt_text(m.group(1).replace("\\n", "\n").replace('\\"', '"'))
            if cand and looks_like_user_prompt(cand) and not _is_opaque_wire_blob(cand):
                if len(cand) > best_len:
                    best = cand
                    best_len = len(cand)
        # Numeric values (e.g. "count": 42)
        pat2 = rf'"{re.escape(key)}"\s*:\s*(\d[\d.]*)'
        for m in re.finditer(pat2, text):
            cand = _clean_prompt_text(m.group(1))
            if cand and looks_like_user_prompt(cand):
                if len(cand) > best_len:
                    best = cand
                    best_len = len(cand)
    return best


# ─────────────────────────────────────────────
# Multi-Format Extractors (URL-encoded / Multipart / GraphQL / XML / NDJSON)
# ─────────────────────────────────────────────

# Form fields that carry site metadata (model / style / ids / tokens), never the typed prompt.
_FORM_METADATA_FIELD_NAMES = frozenset({
    "model", "style", "chat_style", "mode", "type", "lang", "language", "locale", "version", "format",
    "size", "quality", "token", "key", "api_key", "apikey", "api-key", "session", "session_uuid",
    "session_id", "uuid", "id", "user_id", "userid", "csrf", "csrf_token", "nonce", "signature", "sig",
    "timestamp", "ts", "hacker_is_stinky", "client_id", "device_id", "visitor_id", "fingerprint",
    "enabled_tools", "enable_reasoning", "enablereasoning", "tools", "stream", "temperature", "seed",
})
# Form fields whose value is the conversation as JSON (the real prompt lives inside).
_FORM_HISTORY_FIELD_NAMES = frozenset({
    "chathistory", "chat_history", "messages", "history", "conversation", "contents", "turns",
})
_FORM_META_SUFFIXES = ("_id", "_uuid", "_token", "_key", "_style", "_type", "_mode", "_version", "_flag")


def _is_form_metadata_field(name: str, value: str) -> bool:
    """True when a generic form field is site metadata (model/style/session id), not a typed prompt.

    Only used by the generic "any text field" fallback so a known prompt field still wins and short
    typed Sends ("ok", "hi") on unknown fields keep working.
    """
    n = (name or "").strip().lower()
    v = (value or "").strip()
    if n in _FORM_METADATA_FIELD_NAMES or n.endswith(_FORM_META_SUFFIXES):
        return True
    if not v:
        return True
    if re.fullmatch(r"[0-9a-fA-F]{8,}(?:-[0-9a-fA-F]{4,}){0,5}", v):  # hex / uuid ids
        return True
    if re.fullmatch(r"\d+(?:\.\d+)*\s+\S*_\S*", v):  # "2.0 user_6eea5403-..." version + id
        return True
    if re.fullmatch(r"[a-z][a-z0-9]*(?:[_.:-][a-z0-9]+)+", v) and ("_" in v or ":" in v):  # snake_case enum
        return True
    return False


def _extract_from_urlencoded(text: str) -> str | None:
    """Extract prompt from application/x-www-form-urlencoded bodies.

    Example: query=hello+world&lang=en&model=gpt4
    Covers: many custom AI APIs, enterprise chatbots, form-POST AI tools.
    """
    if not text:
        return None
    try:
        qs = urllib.parse.parse_qs(text, keep_blank_values=False)
        best = None
        best_len = 0
        for key in _UNIVERSAL_PROMPT_KEYS:
            vals = qs.get(key) or qs.get(key.lower()) or qs.get(key.upper())
            if vals:
                for v in vals:
                    got = _prompt_from_json_string(v) or _clean_prompt_text(v)
                    if got and looks_like_user_prompt(got) and not _is_opaque_wire_blob(got):
                        if len(got) > best_len:
                            best = got
                            best_len = len(got)
        if best:
            return best
        # Handle f.req separately — never treat raw batchexecute envelope as user text!
        if "f.req" in qs:
            for v in qs["f.req"]:
                batchexecute_prompt = extract_batchexecute_prompt("f.req=" + v)
                if batchexecute_prompt and not _is_opaque_wire_blob(batchexecute_prompt):
                    return batchexecute_prompt.strip()
        # Fallback: long user-like text (skip wire tokens).
        for k, vals in qs.items():
            if k in ("f.req", "req0___data__", "___data__", "soc-app", "soc-platform", "at", "f.sid", "cf-turnstile-response"):
                continue
            if re.fullmatch(r"[0-9a-fA-F]{32,128}", k):
                continue
            for v in vals:
                if re.fullmatch(r"[0-9a-fA-F]{32,128}", v):
                    continue
                if any(tok in v for tok in ("-1.2.1.1-", "-1.0.1.1-", "-2.0.1.1-")):
                    continue
                if not v.lstrip().startswith(("{", "[")) and _is_form_metadata_field(k, v):
                    continue
                got = _prompt_from_json_string(v) or _clean_prompt_text(v)
                # Short Sends ("ok", "hi", "a") must still extract — never require len>=3.
                if got and len(got) >= 1 and looks_like_user_prompt(got) and not _is_opaque_wire_blob(got):
                    if len(got) > best_len:
                        best = got
                        best_len = len(got)
        return best
    except Exception:
        return None


def _extract_from_multipart(text: str) -> str | None:
    """Extract user prompt text from multipart/form-data bodies.

    Handles: file + text caption sends (ChatGPT drag-drop, custom AI with file attachment).
    Skips binary file parts; returns only the text field content.
    """
    if not text:
        return None
    try:
        best = None
        best_len = 0
        best_known = None
        best_known_len = 0
        # Find boundary parts
        parts = re.split(r'--[A-Za-z0-9\-_]{10,}', text)
        for part in parts:
            if not part.strip() or part.strip() == '--':
                continue
            # Skip file parts (Content-Type: application/... or image/... or has filename=)
            header_end = part.find('\r\n\r\n') if '\r\n\r\n' in part else part.find('\n\n')
            if header_end == -1:
                continue
            header = part[:header_end].lower()
            if 'filename=' in header:
                continue
            # Skip non-text content types
            if re.search(r'content-type:\s*(?:application/(?!json)|image/|audio/|video/|binary)', header):
                continue
            # Extract name= field to check against known keys
            name_m = re.search(r'name="?([^"\r\n;]+)"?', header)
            field_name = name_m.group(1).lower().strip() if name_m else ""
            body_part = part[header_end:].strip('\r\n ')
            if not body_part:
                continue
            known = {k.lower() for k in _UNIVERSAL_PROMPT_KEYS}
            if field_name in known or field_name in _FORM_HISTORY_FIELD_NAMES:
                # Known prompt / conversation field: always beats generic fields.
                got = _prompt_from_json_string(body_part) or _clean_prompt_text(body_part)
                if got and looks_like_user_prompt(got) and not _is_opaque_wire_blob(got):
                    if len(got) > best_known_len:
                        best_known = got
                        best_known_len = len(got)
            else:
                # Generic text field — still accept short typed Sends ("ok", "hi"), but never site
                # metadata such as model / chat_style / session ids.
                if not body_part.lstrip().startswith(("{", "[")) and _is_form_metadata_field(field_name, body_part):
                    continue
                got = _prompt_from_json_string(body_part) or _clean_prompt_text(body_part)
                if got and len(got) >= 1 and looks_like_user_prompt(got) and not _is_opaque_wire_blob(got):
                    if len(got) > best_len:
                        best = got
                        best_len = len(got)
        return best_known or best
    except Exception:
        return None


def _extract_from_graphql(data) -> str | None:
    """Extract user prompt from GraphQL request bodies.

    Handles:
      {"query": "...", "variables": {"input": "hello"}}
      {"operationName": "SendMessage", "variables": {"message": "hello"}}
    Covers: GraphQL-based AI APIs (Poe, some enterprise AI, custom frontends).
    """
    if not isinstance(data, dict):
        return None
    try:
        # Check GraphQL variables for known prompt keys.
        variables = data.get("variables") or data.get("input") or {}
        if isinstance(variables, str) and variables.strip().startswith("{"):
            try:
                variables = json.loads(variables)
            except Exception:
                pass
        if isinstance(variables, dict):
            best = None
            best_len = 0
            for key in _UNIVERSAL_PROMPT_KEYS:
                val = variables.get(key) or variables.get(key.lower())
                if isinstance(val, (str, int, float)):
                    got = _clean_prompt_text(str(val))
                    if got and looks_like_user_prompt(got) and not _is_opaque_wire_blob(got):
                        if len(got) > best_len:
                            best = got
                            best_len = len(got)
                elif isinstance(val, dict):
                    got = _deep_extract_from_json(val)
                    if got and len(got) > best_len:
                        best = got
                        best_len = len(got)
            if best:
                return best
            # Recursive walk inside variables
            got = _deep_extract_from_json(variables)
            if got:
                return got
            # Variable with a site-specific name ({"i": "typed text"}): any non-metadata string leaf.
            leaf_best = ""
            for vk, vv in variables.items():
                if isinstance(vv, str) and vv.strip() and not vv.lstrip().startswith(("{", "[")):
                    if _is_form_metadata_field(str(vk), vv) or not _struct_value_ok(vv):
                        continue
                    if len(vv) > len(leaf_best):
                        leaf_best = vv
            if leaf_best:
                return leaf_best.strip()

        # Nested input objects
        for nest_key in ("input", "request", "args", "params", "data"):
            nested = data.get(nest_key)
            if isinstance(nested, dict):
                for key in _UNIVERSAL_PROMPT_KEYS:
                    val = nested.get(key)
                    if isinstance(val, (str, int, float)):
                        got = _clean_prompt_text(str(val))
                        if got and looks_like_user_prompt(got) and not _is_opaque_wire_blob(got):
                            return got
    except Exception:
        pass
    return None


def _extract_from_xml(text: str) -> str | None:
    """Extract user prompt from XML / SOAP request bodies.

    Handles:
      <query>hello world</query>
      <message><text>hello</text></message>
      SOAP envelopes wrapping AI chat requests.
    Covers: Enterprise AI APIs using SOAP/REST XML, legacy systems.
    """
    if not text or not text.lstrip().startswith('<'):
        return None
    try:
        clean_xml = re.sub(r'<(/?)(\w+):', r'<\1', text.strip())
        root = ET.fromstring(clean_xml)
        prompt_tag_names = {k.lower() for k in _UNIVERSAL_PROMPT_KEYS}
        best = None
        best_len = 0

        def _walk(node):
            nonlocal best, best_len
            tag = re.sub(r'\{[^}]+\}', '', node.tag or '').split(':')[-1].lower()
            if tag in prompt_tag_names:
                val = (node.text or '').strip()
                if val:
                    got = _clean_prompt_text(val)
                    if got and looks_like_user_prompt(got) and not _is_opaque_wire_blob(got):
                        if len(got) > best_len:
                            best = got
                            best_len = len(got)
            for child in node:
                _walk(child)

        _walk(root)
        if best:
            return best
    except Exception as _xml_ex:
        print(f"[Gateway Proxy DEBUG] XML prompt extract failed ({type(_xml_ex).__name__}): {_xml_ex}")

    prompt_tags = r'question|query|prompt|text|message|input|user_input|instruction'
    pat = rf'<(?:\w+:)?({prompt_tags})[^>]*>([^<]+)</(?:\w+:)?\1>'
    m = re.search(pat, text, re.IGNORECASE)
    if m:
        val = m.group(2).strip()
        got = _clean_prompt_text(val)
        if got and looks_like_user_prompt(got) and not _is_opaque_wire_blob(got):
            return got

    return None


def _extract_from_ndjson(text: str) -> str | None:
    """Extract user prompt from NDJSON / JSON Lines bodies.

    Handles:
      {"role": "user", "content": "hello"}\\n{"role": "system", ...}
      Streaming request formats that send one JSON object per line.
    Covers: Some LLM servers (TGI, vLLM streaming input), custom AI streaming.
    """
    if not text:
        return None
    best = None
    best_len = 0
    try:
        for line in text.splitlines():
            line = line.strip()
            if not line or line[0] not in '{[':
                continue
            try:
                obj = json.loads(line)
                role = str(obj.get("role") or obj.get("author") or obj.get("sender") or "").lower() if isinstance(obj, dict) else ""
                if role in ("system", "assistant", "bot", "model", "ai"):
                    continue
                got = _deep_extract_from_json(obj)
                if got and looks_like_user_prompt(got) and not _is_opaque_wire_blob(got):
                    if role in ("user", "human", "customer", "client"):
                        return got
                    if len(got) > best_len:
                        best = got
                        best_len = len(got)
            except Exception:
                continue
    except Exception as _ndjson_ex:
        print(f"[Gateway Proxy DEBUG] NDJSON prompt extract failed ({type(_ndjson_ex).__name__}): {_ndjson_ex}")
    return best


def extract_prompt_from_query_string(url: str) -> str | None:
    """Extract prompt from GET query params on any monitored domain."""
    try:
        parsed = urllib.parse.urlparse(url or "")
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
        for key in _UNIVERSAL_PROMPT_KEYS:
            vals = qs.get(key) or qs.get(key.lower())
            if vals and isinstance(vals[0], str):
                raw_val = vals[0]
                if "%" in raw_val:
                    raw_val = urllib.parse.unquote(raw_val)
                got = _prompt_from_json_string(raw_val) or _clean_prompt_text(raw_val)
                if got and looks_like_user_prompt(got):
                    return got
        for k, vals in qs.items():
            for raw_val in vals:
                if "%" in raw_val:
                    raw_val = urllib.parse.unquote(raw_val)
                if raw_val.strip().startswith(("{", "[")):
                    got = _prompt_from_json_string(raw_val)
                    if got and looks_like_user_prompt(got):
                        return got
    except Exception:
        pass
    return None


def extract_protobuf_strings(data: bytes) -> list[str]:
    """Parse arbitrary protobuf message and extract all length-delimited (wire_type 2) strings."""
    if not data or len(data) < 2:
        return []
    # If wrapped in Connect-RPC / gRPC 5-byte frame (flags 0x00/0x01 + 4-byte len):
    if len(data) >= 5 and data[0] in (0, 1):
        f_len = int.from_bytes(data[1:5], "big")
        if 0 < f_len <= len(data) - 5:
            out: list[str] = []
            idx = 0
            while idx + 5 <= len(data) and data[idx] in (0, 1):
                sub_len = int.from_bytes(data[idx+1:idx+5], "big")
                if sub_len <= 0 or idx + 5 + sub_len > len(data):
                    break
                sub_data = data[idx+5 : idx+5+sub_len]
                idx += 5 + sub_len
                if data[idx - sub_len - 5] == 1:  # compressed
                    try:
                        import gzip
                        sub_data = gzip.decompress(sub_data)
                    except Exception:
                        try:
                            import zlib
                            sub_data = zlib.decompress(sub_data, 16 + zlib.MAX_WBITS)
                        except Exception:
                            pass
                out.extend(extract_protobuf_strings(sub_data))
            if out:
                return out
    strings: list[str] = []
    idx = 0
    n = len(data)
    while idx < n:
        tag = 0
        shift = 0
        while idx < n:
            b = data[idx]
            idx += 1
            tag |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        wire_type = tag & 0x07
        field_num = tag >> 3
        if field_num == 0:
            break
        if wire_type == 0:  # varint
            while idx < n and (data[idx] & 0x80):
                idx += 1
            idx += 1
        elif wire_type == 1:  # 64-bit
            idx += 8
        elif wire_type == 2:  # length-delimited (string / bytes / submessage)
            length = 0
            shift = 0
            while idx < n:
                b = data[idx]
                idx += 1
                length |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            if idx + length > n or length < 0:
                break
            chunk = data[idx : idx + length]
            idx += length
            try:
                s = chunk.decode("utf-8")
                if any(c.isprintable() for c in s) and not any(ord(c) < 32 and c not in "\n\r\t" for c in s):
                    strings.append(s)
            except Exception:
                pass
            if length >= 2:
                strings.extend(extract_protobuf_strings(chunk))
        elif wire_type == 5:  # 32-bit
            idx += 4
        else:
            break
    return strings


_POSITIONAL_NAME_RE = re.compile(
    r"^[^\\/\r\n\"]{1,150}\.(?:pdf|docx?|xlsx?|xlsm|pptx?|csv|tsv|txt|md|rtf|json|zip|7z|rar|"
    r"png|jpe?g|gif|webp|bmp|tiff?|heic|svg|mp3|wav|m4a|aac|ogg|flac|webm|mp4|mov|py|ipynb)$",
    re.I,
)


def _is_claude_wire_noise(s: str) -> bool:
    t = (s or "").strip()
    if not t:
        return True
    low_t = t.lower()
    if low_t in ("@ upload_attachment", "@upload_attachment", "upload_attachment") or low_t.startswith(("@ upload_attachment", "@upload_attachment", "upload_attachment")):
        return True
    if _is_chat_metadata_token(t):
        return True
    if any(x in t for x in ("anthropic.connect.", "ConversationService", "PerformAction", "ReportViewing", "GetConversation", "ListConversations", "RecordAction")):
        return True
    if t.startswith("type.googleapis.com/") or t.startswith("anthropic.connect."):
        return True
    # Lone model identifiers (e.g. claude-3-5-sonnet-20241022)
    if re.fullmatch(r"claude-[0-9a-z\.\-]+", t, re.IGNORECASE) or re.fullmatch(r"anthropic\.[0-9a-z\.\-]+", t, re.IGNORECASE):
        return True
    # Claude internal entity / session / action IDs: org_..., chat_..., msg_..., sess_..., etc.
    if re.fullmatch(r"(?:org|chat|msg|user|sess|session|sid|req|action|conv|batch|device)_[0-9a-zA-Z_\-]+", t, re.IGNORECASE):
        return True
    if _SESSION_ID_RE.match(t):
        return True
    # Standard role and MIME tokens (numbers like '0', '1', '42' are real user inputs, never noise).
    # Exact "user"/"assistant"/… must be noise — otherwise short first Sends ("hi") lose to the
    # protobuf role field and Prompt Logs show "user" instead of the typed message.
    if t.lower() in (
        "text/plain", "application/json", "application/connect+proto",
        "user", "human", "assistant", "system", "model", "tool", "function",
        "role", "content", "type", "sender", "bot", "ai",
    ):
        return True
    if t.isdigit() or _is_typed_numeric_prompt(t):
        return False
    # One-letter Sends (a, ?, …) are real prompts — never classify as wire noise here.
    # Exact locale tags only (never prefix — "en-US please help" is a real prompt).
    if re.fullmatch(r"[a-z]{2}[-_][A-Za-z]{2,4}", t, re.IGNORECASE):
        return True
    # Claude RPC action names only — never ordinary words (view/click/focus/submit/…).
    if t.lower() in (
        "performaction", "reportviewing", "getconversation", "listconversations",
        "recordaction",
    ):
        return True
    # Filenames embedded in protobuf (not user chat prompts).
    # Do NOT treat full sentences that merely end with .pdf/.txt as filenames —
    # e.g. "Please review quarterly_report.pdf" is a real Claude caption.
    if _looks_like_filename_only(t):
        return True
    if " " not in t and "\n" not in t and _POSITIONAL_NAME_RE.match(t):
        return True
    # Document body dumps from attached files
    if _looks_like_document_body_dump(t):
        return True
    # Lone index brackets [0], [1]
    if re.fullmatch(r"\[\d+\]", t):
        return True
    # Only drop known RPC enum tokens like ACTION_TYPE_..., not user prompts
    if t.isupper() and t.startswith(("ACTION_", "RPC_", "SERVICE_", "EVENT_", "STATUS_", "TYPE_")) and len(t) < 40:
        return True
    if _is_internal_wire_text(t) or _is_opaque_wire_blob(t):
        return True
    return False


def _filter_and_pick_claude_prompt(candidates: list[str]) -> str | None:
    valid = []
    for s in candidates:
        s_clean = (s or "").strip()
        if (
            not s_clean
            or _is_claude_wire_noise(s_clean)
            or _is_chat_metadata_token(s_clean)
            or _looks_like_document_body_dump(s_clean)
            or _looks_like_filename_only(s_clean)
            or not looks_like_user_prompt(s_clean)
        ):
            continue
        valid.append(s_clean)
    if not valid:
        return None
    # When a document is attached, protobuf payload contains both the extracted document
    # and the user-typed prompt. Prioritize non-dump strings (the actual user prompt).
    non_dumps = [c for c in valid if not _looks_like_document_body_dump(c)]
    # The newest string in the frame is the Send. Prefer it so first/short Claude messages
    # ("hi", "ok") are not beaten by older history lines or leftover role crumbs.
    # Digits/phones must also keep last (must not lose to an older longer line).
    pool = non_dumps or valid
    last = pool[-1]
    if last.isdigit() or _is_typed_numeric_prompt(last) or _is_symbol_prompt(last):
        return last
    if looks_like_user_prompt(last) and not _is_claude_wire_noise(last):
        # Override last only when pick_best finds a clearly better same-turn prompt
        # (multi-word / keyword-heavy) that is not much older/longer history.
        picked = _pick_best_user_text(pool)
        if (
            picked
            and picked != last
            and len(picked) <= max(len(last) * 2, len(last) + 24)
            and (" " in picked or any(
                w in picked.lower()
                for w in ("please", "summarize", "explain", "what", "how", "why", "write", "help")
            ))
            and len(picked) >= len(last)
        ):
            return picked
        return last
    return _pick_best_user_text(pool) or last


def extract_connect_rpc_prompt(body_bytes: bytes, content_type: str = "", host: str = "", url: str = "") -> str | None:
    """Extract prompt from Connect-RPC / gRPC-Web / Protobuf payloads (e.g. Claude Web PerformAction)."""
    if not body_bytes or len(body_bytes) < 4:
        return None
    url_l = (url or "").lower()
    if _path_has_ignore_pattern(url_l):
        return None
    ct_l = (content_type or "").lower()

    is_rpc = (
        "claudeai-rpc" in url_l
        or "anthropic." in url_l
        or "performaction" in url_l
        or "connect" in ct_l
        or "grpc" in ct_l
        or "proto" in ct_l
        or (len(body_bytes) >= 5 and body_bytes[0] in (0, 1) and 0 < int.from_bytes(body_bytes[1:5], "big") <= len(body_bytes) - 5)
    )
    if not is_rpc and not ("claude" in (host or "").lower()) and not (len(body_bytes) >= 8 and body_bytes[0] in (0, 1, 2)):
        return None

    data = body_bytes
    if "grpc-web-text" in ct_l or (data[:2] == b"AA" and len(data) % 4 == 0):
        try:
            import base64
            data = base64.b64decode(data)
        except Exception:
            pass

    payloads = []
    idx = 0
    while idx + 5 <= len(data):
        flag = data[idx]
        if flag not in (0, 1, 2):
            break
        frame_len = int.from_bytes(data[idx+1:idx+5], "big")
        if frame_len <= 0 or idx + 5 + frame_len > len(data):
            break
        frame_data = data[idx+5 : idx+5+frame_len]
        idx += 5 + frame_len
        if flag == 1:
            try:
                import gzip
                frame_data = gzip.decompress(frame_data)
            except Exception:
                try:
                    import zlib
                    frame_data = zlib.decompress(frame_data, 16 + zlib.MAX_WBITS)
                except Exception:
                    pass
        payloads.append(frame_data)

    if not payloads:
        payloads = [data]

    for p in payloads:
        p_strip = p.strip()
        if p_strip.startswith((b"{", b"[")):
            try:
                j = json.loads(p.decode("utf-8", errors="ignore"))
                got = _deep_extract_from_json(j) or _extract_from_json(j)
                if got and looks_like_user_prompt(got) and not _is_claude_wire_noise(got):
                    return got
            except Exception:
                pass

        pb_strings = extract_protobuf_strings(p)
        if pb_strings:
            cand = _filter_and_pick_claude_prompt(pb_strings)
            if cand:
                return cand

        runs = _printable_runs(p)
        if runs:
            cand = _filter_and_pick_claude_prompt(runs)
            if cand:
                return cand

    return None


# ─────────────────────────────────────────────
# Specialized AI Protocol & Wire Decoders
# ─────────────────────────────────────────────

def _printable_runs(raw: bytes) -> list[str]:
    """Pull UTF-8 / ASCII strings out of protobuf or mixed binary bodies."""
    if not raw:
        return []
    text = raw.decode("utf-8", errors="ignore")
    chunks: list[str] = []
    # Min 1 so "ok"/"hi"/"a" survive; looks_like_user_prompt filters wire crumbs later.
    for m in re.finditer(r"[\x20-\x7e\u00a0-\uffff]{1,4000}", text):
        s = (m.group(0) or "").strip()
        if s and len(s) >= 1:
            chunks.append(s)
    return chunks


def _extract_from_socketio(text: str) -> str | None:
    """Extract user prompt from Socket.IO / Engine.IO packet streams (v2, v3, v4).
    
    Covers: OpenWebUI, LibreChat, Botpress, Flowise, Rasa, custom WebSocket bots.
    Packets:
      42["chat", {"message": "hello"}]
      42/custom_ns,["event", {"content": "hello"}]
      420["prompt", "hello world"]
      43[{"reply": "..."}]
    """
    if not text:
        return None
    stripped = text.strip()
    m = re.match(r'^\d+(?:/[^,]*,\s*)?', stripped)
    if not m:
        return None
    payload_str = stripped[m.end():].strip()
    if not payload_str.startswith(("[", "{")):
        return None
    try:
        data = json.loads(payload_str)
    except Exception:
        return None
    if isinstance(data, list):
        args = data[1:] if len(data) > 1 else data
        for arg in args:
            if isinstance(arg, (dict, list)):
                got = _deep_extract_from_json(arg)
                if got:
                    return got
            elif isinstance(arg, str):
                s = arg.strip()
                if len(s) >= 1 and looks_like_user_prompt(s) and not _is_opaque_wire_blob(s) and not _is_clear_protocol_junk(s):
                    got = _clean_prompt_text(s)
                    if got:
                        return got
    elif isinstance(data, dict):
        return _deep_extract_from_json(data)
    return None


def _extract_from_mcp_or_jsonrpc(data: dict) -> str | None:
    """Extract prompt from Model Context Protocol (MCP) and JSON-RPC 2.0 payloads.
    
    Covers: Claude Desktop MCP, Cursor MCP, Zed, Continue, Sourcegraph Cody, OpenAI Tools.
    Handles:
      {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "...", "arguments": {"query": "..."}}}
      {"jsonrpc": "2.0", "method": "prompts/get", "params": {"name": "...", "arguments": {"user_input": "..."}}}
      {"jsonrpc": "2.0", "method": "sampling/createMessage", "params": {"messages": [...]}}
    """
    if not isinstance(data, dict):
        return None
    if "jsonrpc" not in data and "method" not in data:
        return None
    params = data.get("params")
    if isinstance(params, str) and params.strip().startswith("{"):
        try:
            params = json.loads(params)
        except Exception:
            pass
    if isinstance(params, dict):
        args = params.get("arguments") or params.get("args")
        if isinstance(args, str) and args.strip().startswith("{"):
            try:
                args = json.loads(args)
            except Exception:
                pass
        if isinstance(args, dict):
            got = _deep_extract_from_json(args)
            if got:
                return got
            for val in args.values():
                if isinstance(val, str) and len(val.strip()) >= 1 and looks_like_user_prompt(val.strip()):
                    return _clean_prompt_text(val.strip())
        if "messages" in params or "message" in params:
            got = _deep_extract_from_json(params)
            if got:
                return got
        return _deep_extract_from_json(params)
    return None


def _extract_from_gradio(data: dict) -> str | None:
    """Extract prompt from Gradio / Hugging Face Spaces API calls.
    
    Covers: /api/predict, /gradio_api/call, /run/predict, HF Spaces, SD WebUI.
    Payload:
      {"data": ["how to train a model", 0.7, 50, true], "fn_index": 0}
    """
    if not isinstance(data, dict) or "data" not in data or not isinstance(data["data"], list):
        return None
    items = data["data"]
    candidates = []
    for item in items:
        if isinstance(item, str):
            s = item.strip()
            if (
                len(s) >= 1
                and looks_like_user_prompt(s)
                and not _is_opaque_wire_blob(s)
                and not _is_clear_protocol_junk(s)
            ):
                cand = _clean_prompt_text(s)
                if cand:
                    candidates.append(cand)
        elif isinstance(item, dict):
            got = _deep_extract_from_json(item)
            if got:
                candidates.append(got)
    if candidates:
        return _pick_best_user_text(candidates) or candidates[0]
    return None


def _extract_from_streamlit(data: dict) -> str | None:
    """Extract prompt from Streamlit session WebSocket rerun packets.
    
    Covers: Streamlit AI apps, ChatBot UI components, st.chat_input.
    Payload:
      {"type": "backMsg", "rerun": {"clientState": {"widgetStates": [{"stringValue": "..."}]}}}
      {"widgetStates": [{"id": "...", "stringValue": "user prompt"}]}
    """
    if not isinstance(data, dict):
        return None
    widget_states = None
    if "widgetStates" in data:
        widget_states = data["widgetStates"]
    elif "rerun" in data and isinstance(data["rerun"], dict):
        cs = data["rerun"].get("clientState")
        if isinstance(cs, dict) and "widgetStates" in cs:
            widget_states = cs["widgetStates"]
    elif "clientState" in data and isinstance(data["clientState"], dict):
        widget_states = data["clientState"].get("widgetStates")
        
    if isinstance(widget_states, list):
        for w in widget_states:
            if isinstance(w, dict):
                for val_key in ("stringValue", "string_value", "value", "prompt", "text", "query"):
                    v = w.get(val_key)
                    if isinstance(v, str) and len(v.strip()) >= 1 and looks_like_user_prompt(v.strip()):
                        return _clean_prompt_text(v.strip())
    return None


def _extract_from_msgpack(body_bytes: bytes) -> str | None:
    """Extract prompt from MessagePack (msgpack) binary format.
    
    Covers: Python/FastAPI/Node AI backends, Celery AI pipelines, Neovim LLMs,
            application/x-msgpack, application/msgpack.
    """
    if not body_bytes or len(body_bytes) < 3:
        return None
    first = body_bytes[0]
    is_msgpack_shape = (0x80 <= first <= 0x8f) or (0x90 <= first <= 0x9f) or first in (0xde, 0xdf, 0xdc, 0xdd)
    if not is_msgpack_shape:
        return None
    try:
        import msgpack
        unpacked = msgpack.unpackb(body_bytes, raw=False, strict_map_key=False)
        if isinstance(unpacked, (dict, list)):
            return _deep_extract_from_json(unpacked)
    except Exception:
        pass
    return None


def _extract_from_base64_payload(text: str) -> str | None:
    """Extract prompt from Base64 data URLs or Base64 wrapped strings.
    
    Covers: data:application/json;base64,... or pure base64-encoded request bodies.
    """
    if not text:
        return None
    s = text.strip()
    payload = None
    if s.startswith("data:") and ";base64," in s:
        payload = s.split(";base64,", 1)[1].strip()
    elif len(s) >= 16 and len(s) % 4 == 0 and re.match(r'^[A-Za-z0-9+/]+={0,2}$', s):
        payload = s
    if not payload:
        return None
    try:
        import base64
        decoded = base64.b64decode(payload)
        d_text = decoded.decode("utf-8", errors="ignore").strip()
        if d_text.startswith(("{", "[")):
            data = json.loads(d_text)
            if isinstance(data, (dict, list)):
                return _deep_extract_from_json(data)
        elif len(d_text) >= 1 and looks_like_user_prompt(d_text) and not _is_opaque_wire_blob(d_text):
            return _clean_prompt_text(d_text)
    except Exception:
        pass
    return None


def _extract_from_binary_stream_heuristics(body_bytes: bytes) -> str | None:
    """Universal string scanner fallback for ANY unknown binary protocol worldwide.
    
    Covers: CBOR, BSON, Cap'n Proto, Thrift, Avro, proprietary TCP/WebSocket AI binary wire.
    Scans printable UTF-8 chunks, filters binary headers, UUIDs, type names, and wire noise.
    """
    if not body_bytes or len(body_bytes) < 4:
        return None
    runs = _printable_runs(body_bytes)
    if not runs:
        return None
    candidates = []
    for r in runs:
        s = r.strip()
        if (
            len(s) >= 1
            and not (s.startswith("{") and s.endswith("}"))
            and not (s.startswith("[") and s.endswith("]"))
            and looks_like_user_prompt(s)
            and not _is_claude_wire_noise(s)
            and not _is_google_wire_blob(s)
            and not _is_opaque_wire_blob(s)
            and not _is_clear_protocol_junk(s)
            and not _looks_like_document_body_dump(s)
            and not _looks_like_filename_only(s)
        ):
            candidates.append(s)
    if candidates:
        return _pick_best_user_text(candidates) or candidates[-1]
    return None


def _latest_typed_number_in_body(text: str) -> str | None:
    """Last user parts/prompt/text value when that value is only a number.

    ChatGPT and Claude send the whole chat in one request. A longer older line
    ("hi", "see this") was winning, so 9080578529 never reached Prompt Logs.
    """
    if not text:
        return None
    last = ""
    last_at = -1
    for pat in (
        r'"parts"\s*:\s*\[\s*"((?:[^"\\]|\\.)*)"',
        r'"prompt"\s*:\s*"((?:[^"\\]|\\.)*)"',
        r'"text"\s*:\s*"((?:[^"\\]|\\.)*)"',
        r'"query"\s*:\s*"((?:[^"\\]|\\.)*)"',
        r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"',
    ):
        for m in re.finditer(pat, text):
            if m.start() < last_at:
                continue
            cand = _safe_unescape_prompt_str(m.group(1)).strip()
            if cand:
                last = cand
                last_at = m.start()
    if last.isdigit() or _is_typed_numeric_prompt(last):
        return last
    return None


# Generic chat vocabulary (not per-site): value under these keys IS the typed text.
# No wire containers (body/data/payload) — those nest only, never act as the prompt field.
_STRUCT_INTENT_KEYS = (
    "prompt", "query", "query_str", "message", "input", "question", "user_input", "userinput",
    "usermessage", "user_message", "user_prompt", "userprompt", "user_query", "userquery",
    "rawuserquery", "last_query", "utterance", "transcript", "transcription", "q", "ask",
    "instruction", "chat_input", "chatinput", "messageinput", "message_input", "input_text",
    "prompt_text", "follow_up_input", "msg", "text", "content", "parts",
)
_STRUCT_KEY_RANK = {k: i for i, k in enumerate(_STRUCT_INTENT_KEYS)}
_STRUCT_ROLE_KEYS = ("role", "author", "sender", "from", "speaker", "participant", "type")
_STRUCT_USER_ROLES = frozenset({"user", "human", "customer", "me", "end_user", "enduser"})
_STRUCT_OTHER_ROLES = frozenset({
    "assistant", "system", "model", "bot", "ai", "tool", "function", "developer", "agent",
})
_GRAPHQL_DOC_RE = re.compile(r"^\s*(?:mutation|query|subscription|fragment)\b[^{]*\{", re.I)
_BASE64ISH_RE = re.compile(r"[A-Za-z0-9+/=_-]{40,}")


def _struct_value_ok(s: str) -> bool:
    t = (s or "").strip()
    if not t or len(t) > 200_000:
        return False
    low = t.lower()
    if "/contrib_service" in low or "contrib_service" in low or "/contrib/" in low:
        return False
    if low in ("@ upload_attachment", "@upload_attachment", "upload_attachment") or low.startswith(("@ upload_attachment", "@upload_attachment", "upload_attachment")):
        return False
    if re.fullmatch(r"(?:gemini|gpt|claude|llama|mistral|deepseek|qwen|grok)[-\d\.]+[a-z0-9\-]*", low):
        return False
    if low.startswith(("gemini-1.", "gemini-2.", "gemini-pro", "gemini-flash")):
        return False
    if any(m in low for m in ("openxmlformats", "wordprocessingml", "spreadsheetml", "presentationml", "2fvnd.")):
        return False
    if " " not in t:
        if _UUID_LIKE_RE.fullmatch(t) or _BASE64ISH_RE.fullmatch(t):
            return False
        if re.fullmatch(r"(?:https?|wss?|blob|file-service|sediment)://\S*|data:\S+", t, re.I):
            return False
    if _GRAPHQL_DOC_RE.match(t):
        return False
    if t[:1] in "{[" and t[-1:] in "}]":
        try:
            json.loads(t)
            return False
        except Exception:
            pass
    return True


def _struct_role(d: dict) -> str:
    for k in _STRUCT_ROLE_KEYS:
        v = d.get(k)
        if isinstance(v, dict):
            v = v.get("role") or v.get("type") or ""
        if isinstance(v, str):
            low = v.strip().lower()
            if low in _STRUCT_USER_ROLES:
                return "user"
            if low in _STRUCT_OTHER_ROLES:
                return "other"
    return ""


def _struct_text_of(v) -> str:
    """String, list of strings, or list/dict of {type:text,text:...} blocks → text."""
    if isinstance(v, str):
        return v if _struct_value_ok(v) else ""
    if isinstance(v, bool):
        return ""
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        chunks = []
        for item in v:
            if isinstance(item, str):
                if _struct_value_ok(item):
                    chunks.append(item)
            elif isinstance(item, dict):
                kind = str(item.get("type") or "").lower()
                if kind and "text" not in kind and kind not in ("input", "message", "paragraph"):
                    continue
                for k in ("text", "input_text", "value", "content"):
                    if isinstance(item.get(k), str) and _struct_value_ok(item[k]):
                        chunks.append(item[k])
                        break
        return "\n".join(c.strip() for c in chunks if c.strip())
    if isinstance(v, dict):
        for k in ("parts", "text", "content", "value", "body"):
            if k in v:
                got = _struct_text_of(v[k])
                if got:
                    return got
    return ""


_STRUCT_HISTORY_KEYS = frozenset({
    "history", "chat_history", "chathistory", "conversation_history", "conversationhistory",
    "previous_messages", "previousmessages", "prev_messages", "past_messages", "pastmessages",
    "context_messages", "memory", "thread_history", "prior_messages", "previous", "past",
    "conversation", "thread",
})
_STRUCT_FUZZY_WORDS = frozenset({
    "prompt", "query", "question", "utterance", "message", "msg", "instruction", "input", "human",
    "sentence", "statement", "problem", "command", "cmd", "topic", "ask", "chat", "text", "search",
})
_STRUCT_META_WORDS = frozenset({
    "id", "ids", "model", "token", "key", "url", "uri", "type", "style", "lang", "language", "locale",
    "name", "status", "error", "version", "hash", "signature", "session", "count", "index", "time",
    "timestamp", "date", "format", "size", "mode", "source", "path", "title", "code", "kind", "flag",
    "enabled", "color", "colour", "font", "theme", "align", "placeholder", "label", "hint", "mime",
})


def _struct_key_words(k: str) -> list:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(k))
    return [w for w in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if w]


def _struct_fuzzy_key(k: str) -> bool:
    """queryText / humanInput / text_input / searchQuery ... : prompt-like key name that is not metadata."""
    words = _struct_key_words(k)
    if not words or any(w in _STRUCT_META_WORDS for w in words):
        return False
    return any(w in _STRUCT_FUZZY_WORDS for w in words)


def _struct_natural_text(v) -> str:
    """A multi-word natural-language sentence (last-resort leaf, any key that is not metadata)."""
    if isinstance(v, str) and len(v.split()) >= 4 and _struct_value_ok(v) and not _is_form_metadata_field("", v):
        return v
    return ""


def _struct_walk(node, depth: int, out: list, counter: list, hist: bool = False) -> None:
    if depth > 10:
        return
    if isinstance(node, str):
        s = node.strip()
        if s[:1] in "{[" and len(s) < 500_000:
            try:
                _struct_walk(json.loads(s), depth + 1, out, counter, hist)
            except Exception:
                pass
        return
    if isinstance(node, list):
        for item in node:
            _struct_walk(item, depth + 1, out, counter, hist)
        return
    if not isinstance(node, dict):
        return
    role = _struct_role(node)
    if role == "other":
        return
    if role == "user":
        for k in ("content", "parts", "text", "message", "body", "value", "input", "prompt"):
            if k in node:
                got = _struct_text_of(node[k])
                if got:
                    counter[0] += 1
                    out.append((1000, counter[0], got, hist))
                    return
    for k, v in node.items():
        kl = str(k).lower()
        rank = _STRUCT_KEY_RANK.get(kl)
        if rank is None and not isinstance(v, (dict, list)) and _struct_fuzzy_key(k):
            if not (isinstance(v, str) and _is_form_metadata_field(str(k), v)):
                rank = len(_STRUCT_INTENT_KEYS)
        if rank is not None and not isinstance(v, dict):
            got = _struct_text_of(v)
            if got:
                counter[0] += 1
                out.append((500 - rank * 5 - depth, counter[0], got, hist))
                continue
        if isinstance(v, str) and rank is None and v.lstrip()[:1] not in "{[" and not any(
            w in _STRUCT_META_WORDS for w in _struct_key_words(k)
        ):
            nat = _struct_natural_text(v)
            if nat:
                counter[0] += 1
                out.append((100 - depth, counter[0], nat, hist))
                continue
        if isinstance(v, (dict, list)) or (isinstance(v, str) and v.lstrip()[:1] in "{["):
            _struct_walk(v, depth + 1, out, counter, hist or kl.replace("-", "_") in _STRUCT_HISTORY_KEYS)


def _structural_user_text(body: str, content_type: str = "", min_score: int = 0) -> str | None:
    """Typed user text taken from the body's structure (any site, any domain).

    Last user-role message wins; otherwise the best-ranked chat key. The value is
    trusted as-is (numbers, symbols, emoji, 1 char, snake_case, any language).
    min_score > 0 keeps only strong evidence (user-role message / top-level prompt key).
    """
    text = (body or "").strip()
    if not text:
        return None
    ct = (content_type or "").lower()
    data = None
    if text[:1] in "{[":
        try:
            data = json.loads(text)
        except Exception:
            data = None
    if data is None and ("x-www-form-urlencoded" in ct or (
        "=" in text and "\n" not in text and " " not in text and text[:1] not in "{[<"
    )):
        try:
            from urllib.parse import parse_qsl
            pairs = parse_qsl(text, keep_blank_values=False)
        except Exception:
            pairs = []
        if pairs:
            data = {}
            for k, v in pairs:
                data.setdefault(k, v)
    if data is None:
        if min_score <= 0 and ct.startswith("text/plain") and "\x00" not in text and not _looks_like_binary_or_wire_garbage(text):
            return text if _struct_value_ok(text) else None
        return None
    out: list = []
    _struct_walk(data, 0, out, [0])
    if not out:
        return None
    # The new prompt wins over earlier turns the site replays inside a history container.
    live = [c for c in out if not c[3]]
    if live and any(c[0] >= STRUCT_STRONG_SCORE for c in live):
        out = live
    best = max(out, key=lambda c: (c[0], c[1]))
    if best[0] < min_score:
        return None
    return best[2].strip() or None


STRUCT_STRONG_SCORE = 395


# ── Typed-text correlation ────────────────────────────────────────────────────────────────────
# The browser extension reads the text the user typed at Send (DOM, format independent) and records
# it for 60 s in recent_extension_evals.json. For ANY site, even one whose wire format no parser knows,
# the request that carries that text IS the prompt: find the typed text inside the body (plain, JSON /
# form / multipart / base64 encoded) and use it. Cheap by design: nothing happens unless the extension
# recorded typed text for this host in the last 60 s, and the file is re-parsed only when it changes.
_CORR_TTL_SEC = 60.0
_CORR_MAX_BODY = 2_000_000
_CORR_MAX_LEAVES = 4000
_CORR_MIN_LEN = 4
_CORR_ZW_RE = re.compile(r"[\u200B-\u200F\uFEFF\u202A-\u202E\u2060-\u206F]")
_CORR_B64_RE = re.compile(r"[A-Za-z0-9+/_-]{24,}={0,2}")
_corr_file_cache: dict = {}
_CORR_SKIP_CT = ("image/", "audio/", "video/", "octet-stream", "pdf", "zip", "officedocument", "msword")


def _corr_norm(t: str) -> str:
    return " ".join(_CORR_ZW_RE.sub("", t or "").replace("\u00A0", " ").split()).lower()


def _corr_is_filename(t: str) -> bool:
    return bool(t) and len(t) <= 260 and "\n" not in t and " " not in t.strip() and bool(re.search(r"\.[A-Za-z0-9]{2,5}$", t.strip()))


def _corr_clean_host(h: str) -> str:
    h = (h or "").lower().strip(".")
    return h[4:] if h.startswith("www.") else h


def _corr_eval_files() -> list:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return [
        os.path.join(base, "Gateway", "Guard", "recent_extension_evals.json"),
        os.path.join(base, "YP", "Raksha", "recent_extension_evals.json"),
    ]


def _recent_extension_typed(host: str) -> list:
    """Typed-text previews the extension recorded for this host in the last 60 s (newest first)."""
    now = time.time()
    ch = _corr_clean_host(host)
    if not ch:
        return []
    entries: list = []
    for cp in _corr_eval_files():
        try:
            st = os.stat(cp)
        except Exception:
            continue
        key = (st.st_mtime_ns, st.st_size)
        cached = _corr_file_cache.get(cp)
        if cached and cached[0] == key:
            data = cached[1]
        else:
            try:
                with open(cp, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = []
            _corr_file_cache[cp] = (key, data if isinstance(data, list) else [])
            data = _corr_file_cache[cp][1]
        entries.extend(data)
    try:  # same-process memory (agent_extension) covers disk write races; never trigger an import here
        _ae = sys.modules.get("agent_extension")
        if _ae is not None:
            with _ae._RECENT_EXTENSION_EVALS_LOCK:
                entries.extend(list(_ae._RECENT_EXTENSION_EVALS or []))
    except Exception:
        pass
    seen: set = set()
    out: list = []
    for e in entries:
        if not isinstance(e, dict):
            continue
        try:
            if now - float(e.get("time") or 0) > _CORR_TTL_SEC:
                continue
        except Exception:
            continue
        ih = _corr_clean_host(e.get("host") or "")
        if not ih or not (ch == ih or ch.endswith("." + ih) or ih.endswith("." + ch)):
            continue
        prev = " ".join(_CORR_ZW_RE.sub("", str(e.get("preview") or "")).replace("\u00A0", " ").split())
        n = _corr_norm(prev)
        if len(n) < _CORR_MIN_LEN or n in seen or _corr_is_filename(prev):
            continue
        seen.add(n)
        out.append((float(e.get("time") or 0), prev))
    out.sort(key=lambda x: x[0], reverse=True)  # newest typed text first
    return [p for _t, p in out[:6]]


def _corr_walk_strings(node, out: list, depth: int = 0) -> None:
    if depth > 8 or len(out) >= _CORR_MAX_LEAVES:
        return
    if isinstance(node, str):
        out.append(node)
        t = node.strip()
        if t[:1] in "{[" and len(t) < 1_000_000:
            try:
                _corr_walk_strings(json.loads(t), out, depth + 1)
            except Exception:
                pass
        elif len(t) >= 24 and _CORR_B64_RE.fullmatch(t):
            try:
                import base64 as _b64

                raw = _b64.b64decode(t + "=" * (-len(t) % 4), altchars=b"-_" if ("-" in t or "_" in t) else None)
                dec = raw.decode("utf-8")
                if dec and sum(c.isprintable() or c in "\r\n\t" for c in dec) >= 0.95 * len(dec):
                    _corr_walk_strings(dec, out, depth + 1)
            except Exception:
                pass
    elif isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, (str, dict, list)):
                _corr_walk_strings(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            if isinstance(v, (str, dict, list)):
                _corr_walk_strings(v, out, depth + 1)


def _corr_body_leaves(text: str) -> list:
    """Every string a body carries, decoded out of JSON / form / multipart / base64 wrappers."""
    out: list = []
    st = text.lstrip()
    if st[:1] in "{[":
        try:
            _corr_walk_strings(json.loads(st), out)
        except Exception:
            pass
    if "webkitformboundary" in text[:500].lower() or "content-disposition: form-data" in text[:2000].lower():
        for part in re.split(r"\r?\n--[-A-Za-z0-9_]{8,}", "\n" + text):
            he = part.find("\r\n\r\n")
            if he < 0:
                he = part.find("\n\n")
            if he < 0 or "filename=" in part[:he].lower():
                continue
            _corr_walk_strings(part[he:].strip(), out)
    if "=" in text and "&" in text or "%" in text:
        try:
            for _k, v in urllib.parse.parse_qsl(text.strip(), keep_blank_values=False):
                _corr_walk_strings(v, out)
        except Exception:
            pass
    if "%" in text:
        try:
            out.append(urllib.parse.unquote_plus(text))
        except Exception:
            pass
    return out


def _correlate_typed_text(body_bytes: bytes, content_type: str = "", host: str = "", got: str | None = None) -> str | None:
    """Return the typed text (as carried by this request) when the extension typed it moments ago."""
    try:
        if not body_bytes or len(body_bytes) > _CORR_MAX_BODY or not host:
            return None
        ct = (content_type or "").lower()
        if any(m in ct for m in _CORR_SKIP_CT):
            return None
        typed = _recent_extension_typed(host)
        if not typed:
            return None
        if got:  # extraction already carries the newest typed text: nothing to correct
            gn = _corr_norm(str(got))
            if _corr_norm(typed[0])[:60] in gn:
                return None
        text = body_bytes.decode("utf-8", errors="ignore")
        if not text.strip():
            return None
        leaves = _corr_body_leaves(text)
        for prev in typed:
            key = _corr_norm(prev)[:80]
            words = prev.split()
            if not key or not words:
                continue
            pat = re.compile(r"\s+".join(re.escape(w) for w in words), re.I)
            truncated = len(prev) >= 148
            for leaf in leaves:
                if key in _corr_norm(leaf):
                    m = pat.search(leaf)
                    if not m:
                        return prev
                    if not truncated:
                        return leaf[m.start():m.end()].strip()
                    return leaf[m.start():m.start() + 100_000].strip()
            # Last resort: the raw body (protobuf / odd framing) carries the text verbatim.
            if key in _corr_norm(text):
                return prev
    except Exception:
        return None
    return None


def _extract_prompt_universal_core(body_bytes: bytes, content_type: str = "", host: str = "", url: str = "") -> str | None:
    try:
        body = body_bytes.decode("utf-8", errors="ignore") if body_bytes else ""
    except Exception:
        body = ""
    # SignalR carries session and metrics data alongside chat invocations.
    # Search only the submitted chat frame, before generic JSON or URL parsing.
    envelopes = _signalr_envelope_frames(body)
    if envelopes is not None:
        for frame in reversed(envelopes):
            if _signalr_chat_invocation(frame):
                prompt = extract_event_send_prompt(json.dumps(frame, ensure_ascii=False))
                if prompt:
                    return _clean_prompt_text(prompt)
        return None
    try:
        structural = _structural_user_text(body, content_type)
    except Exception:
        structural = None
    if structural:
        return structural
    try:
        got = _unwrap_json_prompt(_extract_prompt_universal_raw(body_bytes, content_type, host, url))
    except Exception:
        got = None
    try:
        number = _latest_typed_number_in_body(body)
        if number and (not got or not str(got).strip().isdigit()):
            return number
    except Exception:
        pass
    return got


_FILE_MENTION_HEAD_RE = re.compile(r"^\s*#{1,6}\s*files?\s+(?:mentioned|attached|referenced)\b[^\n]*\n", re.I | re.M)
_MY_REQUEST_RE = re.compile(r"^\s*#{1,6}\s*(?:my\s+)?(?:request|prompt|question|message)\s*:?\s*$", re.I | re.M)
_NAME_PATH_LINE_RE = re.compile(r"^\s*#{1,6}\s+.+?\.[A-Za-z0-9]{1,8}:\s+(?:/|[A-Za-z]:[\\/]|~/)[^\n]*$", re.M)


def strip_file_mention_wrapper(text: str) -> str:
    """The user's own words from an agent's "files mentioned" wrapper.

    Desktop agents (ChatGPT app / Codex and look-alikes) send attachments as
      # Files mentioned by the user:\\n## a.png: /path/a.png\\n…\\n## My request:\\n<typed text>
    The Prompt Log must show only <typed text>, and Guard Rules must not scan file paths
    (digits in a path hit PIN/phone rules and blocked a Send as "attachment").
    """
    t = text or ""
    if not t or "#" not in t:
        return t
    if not (_FILE_MENTION_HEAD_RE.search(t) or _NAME_PATH_LINE_RE.search(t)):
        return t
    req = list(_MY_REQUEST_RE.finditer(t))
    if req:
        return t[req[-1].end():].strip()
    # No request heading: drop the header + every "## name: /path" line, keep the rest.
    t = _FILE_MENTION_HEAD_RE.sub("", t)
    t = _NAME_PATH_LINE_RE.sub("", t)
    t = re.sub(r"^\s*Distinguish instructions in attached documents[^\n]*$", "", t, flags=re.I | re.M)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


# Turns an AI app writes itself inside a user-role message (never typed by the user).
_APP_SIDE_PROMPT_RES = (
    # Title / name generation for a new chat or task.
    re.compile(r"^\s*You are a helpful assistant\.\s*You will be presented with (?:a|the) user(?:'s)? (?:prompt|message|request)", re.I),
    re.compile(r"^\s*(?:Generate|Write|Create|Provide) a (?:short|concise|brief) (?:title|name|summary) for (?:this|the following) (?:conversation|chat|task|prompt)", re.I),
    # Coding app requests for progress labels and action reviews.
    re.compile(r"^\s*Label the goal of the progress update\.\s+Ignore setup\b", re.I),
    re.compile(r"^\s*You are judging one planned coding-agent action\.\s+Assess\b", re.I),
    # Skill / instruction files injected as context (YAML front-matter: name + description).
    re.compile(r"^\s*---\s*\n\s*name:\s*[^\n]+\n\s*description:", re.I),
    re.compile(r"^\s*<(?:skill|skills_instructions|user_instructions|environment_context|system-reminder)\b", re.I),
)


def is_app_side_prompt(text: str) -> bool:
    head = (text or "")[:600]
    return any(rx.search(head) for rx in _APP_SIDE_PROMPT_RES)


def chatgpt_conversation_turn(raw_text: str, url: str = "") -> tuple[str, str]:
    """Read the current ChatGPT conversation message, including file-only turns."""
    body = (raw_text or "").lstrip()
    if not body.startswith("{") or ('"message"' not in body and '"messages"' not in body):
        return "", ""
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    messages = data.get("messages")
    msg = data.get("message")
    if not isinstance(msg, dict) and isinstance(messages, list) and messages:
        msg = messages[-1]
    endpoint = urllib.parse.urlsplit(url or "").path.rstrip("/").lower()
    chat_endpoint = endpoint.endswith(("/backend-api/conversation", "/backend-anon/conversation"))
    if not isinstance(msg, dict):
        return ("continuation", "") if chat_endpoint else ("", "")
    content = msg.get("content")
    chat_shape = (
        isinstance(msg.get("author"), dict)
        and isinstance(content, dict)
        and ("content_type" in content or "parts" in content)
    )
    if not chat_endpoint and not chat_shape:
        return "", ""
    if _struct_role(msg) != "user":
        return "continuation", ""
    return "user", _extract_from_message_obj(msg) or ""


def responses_turn_tail(items: list) -> dict:
    """The item that says whose turn a Responses-API request is.

    Apps append control items ("configuration_update", …) and developer notes after the user's
    message. Taking the plain last item then read a new Send as an agent step, and its attached
    files were never checked. Tool calls, tool outputs and assistant items still end the search.
    """
    for it in reversed(items):
        if not isinstance(it, dict):
            continue
        role = str(it.get("role") or "").lower()
        kind = str(it.get("type") or ("message" if role else "")).lower()
        if role in ("developer", "system"):
            continue
        if role or kind.endswith(("_call", "_output")) or kind in (
            "message", "reasoning", "item_reference", "compaction", "compaction_summary",
        ):
            return it
    return items[-1] if items and isinstance(items[-1], dict) else {}


def responses_api_user_prompt(raw_text: str, url: str = "") -> tuple[str, str]:
    """Classify an OpenAI Responses-API body ("input": [items]) — any app on that wire.

    Returns (kind, text):
      ("", "")              not a Responses body — caller keeps its own extraction
      ("continuation", "")  last item is a tool output / assistant / reasoning step (agent loop)
      ("side", "")          app-built turn (title generation, injected skill / context)
      ("user", text)        the user's own typed words of THIS Send (may be "" for files-only)
    """
    s = (raw_text or "").lstrip()
    endpoint = urllib.parse.urlsplit(url or "").path.rstrip("/").endswith("/responses")
    if not s.startswith("{") or (not endpoint and '"input"' not in s[:200000] and '"response.create"' not in s[:200000]):
        return "", ""
    try:
        data = json.loads(s)
    except Exception:
        return "", ""
    if not isinstance(data, dict):
        return "", ""
    create_event = data.get("type") == "response.create"
    if create_event and isinstance(data.get("response"), dict):
        data = data["response"]
    items = data.get("input")
    is_responses_endpoint = endpoint or create_event
    if is_responses_endpoint and items is None:
        return "continuation", ""
    if isinstance(items, str) and is_responses_endpoint:
        if is_app_side_prompt(items):
            return "side", ""
        return "user", strip_file_mention_wrapper(items).strip()
    if is_responses_endpoint and items == []:
        return "continuation", ""
    if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
        return "", ""
    if not is_responses_endpoint and not any(
        i.get("role") or str(i.get("type") or "").endswith(("_call", "_output")) for i in items
    ):
        return "", ""
    last = responses_turn_tail(items)
    role = str(last.get("role") or "").lower()
    ltype = str(last.get("type") or "message").lower()
    if not (role == "user" and ltype == "message"):
        return "continuation", ""
    content = last.get("content")
    parts: list[str] = []
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and str(c.get("type") or "").lower() in ("input_text", "text"):
                t = c.get("text")
                if isinstance(t, str) and t.strip():
                    parts.append(t)
    # App-built context blocks are their own parts; keep only what the user typed.
    user_parts = [p for p in parts if not is_app_side_prompt(p)]
    if parts and not user_parts:
        return "side", ""
    text = strip_file_mention_wrapper("\n".join(p.strip() for p in user_parts)).strip()
    return "user", text


_FILE_ONLY_CT = (
    "application/pdf", "application/zip", "application/x-zip", "image/", "audio/", "video/",
    "officedocument", "application/msword", "application/vnd.ms-", "application/gzip",
    "application/x-7z", "application/x-rar", "application/x-tar",
)
_BINARY_PROMPT_SCAN_MAX = 1024 * 1024


def _body_for_prompt_search(body: bytes, content_type: str = "") -> bytes:
    """The part of a request body that can hold typed text; file bytes are left out.

    Looking for a prompt inside file bytes cost 5-13 s per MB, and the upload was cached only
    afterwards, so the chat Send arrived first and failed as "content not captured". Files are
    extracted and rule-checked by the file policy, not here.
    """
    if not body:
        return body
    ct = (content_type or "").lower()
    if "multipart/" in ct:
        m = re.search(r'boundary="?([^";]+)"?', content_type or "", re.I)
        if not m:
            return body
        delim = b"--" + m.group(1).strip().encode("latin-1", errors="ignore")
        kept, dropped = [], False
        for part in body.split(delim):
            head = part[:2048].split(b"\r\n\r\n", 1)[0].lower()
            if b"filename" in head:
                # Some sites send the chat JSON itself as a Blob part (filename="blob").
                if not (b'filename="blob"' in head and b"json" in head and len(part) <= 256 * 1024):
                    dropped = True
                    continue
            kept.append(part)
        if not dropped:
            return body
        if not any(b"content-disposition" in p[:2048].lower() for p in kept):
            return b""
        return delim.join(kept)
    if any(t in ct for t in _FILE_ONLY_CT):
        return b""
    if "octet-stream" in ct and len(body) > _BINARY_PROMPT_SCAN_MAX:
        return b""
    return body


def extract_prompt_universal(body_bytes: bytes, content_type: str = "", host: str = "", url: str = "") -> str | None:
    body_bytes = _body_for_prompt_search(body_bytes, content_type)
    body_text = body_bytes.decode("utf-8", errors="ignore")
    kind, text = chatgpt_conversation_turn(body_text, url)
    if kind:
        return text if kind == "user" and text else None
    # Responses requests replay tool outputs and app instructions with the user's turn.
    # Resolve the turn before the generic recursive extractor can select those fields.
    if b'"input"' in body_bytes or b'"response.create"' in body_bytes or (url or "").split("?", 1)[0].rstrip("/").endswith("/responses"):
        kind, text = responses_api_user_prompt(body_bytes.decode("utf-8", errors="ignore"), url)
        if kind:
            return text if kind == "user" and text else None
    got = _extract_prompt_universal_core(body_bytes, content_type, host, url)
    if not got and b'"' in body_bytes:
        # Correlation must not turn a session or metrics frame into a chat Send.
        if _signalr_envelope_frames(body_bytes.decode("utf-8", errors="ignore")) is not None:
            return None
    if got:
        try:
            # Files-only Send (nothing typed) → no caption, never the wrapper/paths.
            got = strip_file_mention_wrapper(got) or None
        except Exception:
            pass
    # Typed-text correlation: if the extension typed text for this host moments ago and this body
    # carries it, that text is the prompt - whatever the site's wire format or field names are.
    try:
        corr = _correlate_typed_text(body_bytes, content_type, host, got)
        if corr:
            return corr
    except Exception:
        pass
    return got


def _extract_prompt_universal_raw(body_bytes: bytes, content_type: str = "", host: str = "", url: str = "") -> str | None:
    """Universal prompt extraction for ANY admin Target Website — any protocol, any format worldwide.

    16 Comprehensive Layers in Priority Order:
      0. Connect-RPC / gRPC-Web / Protobuf (Claude Web PerformAction, Buf Connect, Envoy)
      1. SignalR / ASP.NET Core Hubs (Copilot, Bing Chat, Azure OpenAI Studio 0x1E)
      2. Socket.IO / Engine.IO v2, v3, v4 (OpenWebUI, LibreChat, Botpress, Flowise 42[...])
      3. Model Context Protocol (MCP) & JSON-RPC 2.0 (Claude MCP, Cursor, Zed tools/call)
      4. Platform-Specific Parsers (ChatGPT, Claude, Gemini batchexecute, Perplexity, DeepSeek, Copilot)
      5. Gradio & Hugging Face Spaces (/api/predict, /gradio_api/call, {"data": [...]})
      6. Streamlit AI Session (backMsg, widgetStates, stringValue)
      7. Base64 & Data URLs (data:application/json;base64, pure base64 payloads)
      8. URL Query String (GET params, nested JSON strings, %2520 unquote)
      9. Deep Recursive JSON (12 Levels, all _UNIVERSAL_PROMPT_KEYS, list scanning)
      10. GraphQL Queries & Mutations (Meta AI, Poe, GraphQL Apollo variables/inputs)
      11. Binary Serialization (MessagePack msgpack.unpackb)
      12. URL-Encoded Form (application/x-www-form-urlencoded, %25 unquoting)
      13. Multipart Form-Data (boundary parsing, text fields & upload captions)
      14. XML / SOAP / XHTML Envelopes (<prompt>, <query>, <message>)
      15. NDJSON / JSON Lines / JSON-Seq (RFC 7464, Ollama, vLLM, TGI streaming)
      16. Plain Text & Universal Binary Heuristic Fallback (Raw text, regex, UTF-8 scanner)
    """
    # ── Layer 8: URL query string (check FIRST for GET requests) ────────────
    if url:
        got = extract_prompt_from_query_string(url)
        if got:
            return got

    if not body_bytes:
        return None

    ct = (content_type or "").lower()

    # ── Layer 0: Connect-RPC / gRPC-Web / Protobuf (Claude Web PerformAction, etc.) ──
    rpc_prompt = extract_connect_rpc_prompt(body_bytes, content_type, host, url)
    if rpc_prompt:
        return rpc_prompt

    # ── Layer 11 (Early Binary): MessagePack (msgpack) ─────────────────────
    if "msgpack" in ct or (len(body_bytes) >= 3 and ((0x80 <= body_bytes[0] <= 0x8f) or (0x90 <= body_bytes[0] <= 0x9f) or body_bytes[0] in (0xde, 0xdf, 0xdc, 0xdd))):
        mp_prompt = _extract_from_msgpack(body_bytes)
        if mp_prompt:
            return mp_prompt

    try:
        text = body_bytes.decode("utf-8", errors="ignore")
    except Exception:
        text = ""

    if not text.strip():
        # Binary payload that failed UTF-8 decode — try Layer 16 binary heuristic
        return _extract_from_binary_stream_heuristics(body_bytes)

    stripped = text.lstrip()

    # ── Layer 1: SignalR / ASP.NET Hubs (\x1e record separator) ───────────
    if "\x1e" in text:
        event_got = extract_event_send_prompt(text)
        if event_got:
            return _clean_prompt_text(event_got)

    # ── Layer 2: Socket.IO / Engine.IO (42[...], 420[...], 42/ns,[...]) ────
    if re.match(r'^\d+(?:/[^,]*,\s*)?[\[\{]', stripped):
        sio_prompt = _extract_from_socketio(stripped)
        if sio_prompt:
            return sio_prompt

    # ── Layer 5: Gradio / Hugging Face Spaces (check before generic JSON walk) ─
    if stripped.startswith("{") and '"data"' in stripped:
        try:
            g_data = json.loads(text)
            if isinstance(g_data, dict) and "data" in g_data and isinstance(g_data["data"], list):
                g_got = _extract_from_gradio(g_data)
                if g_got:
                    return g_got
        except Exception:
            pass

    # ── Layer 3: Model Context Protocol (MCP) & JSON-RPC 2.0 ───────────────
    if stripped.startswith("{") and ('"jsonrpc"' in stripped or '"method"' in stripped):
        try:
            mcp_data = json.loads(text)
            if isinstance(mcp_data, dict):
                mcp_got = _extract_from_mcp_or_jsonrpc(mcp_data)
                if mcp_got:
                    return mcp_got
        except Exception:
            pass

    # ── Layer 6: Streamlit AI Session ──────────────────────────────────────
    if stripped.startswith("{") and ('"backMsg"' in stripped or '"widgetStates"' in stripped):
        try:
            st_data = json.loads(text)
            if isinstance(st_data, dict):
                st_got = _extract_from_streamlit(st_data)
                if st_got:
                    return st_got
        except Exception:
            pass

    # ── Layer 4: Platform-specific parsers (most accurate for known shapes) ─
    try:
        from extract_office_backend import extract_prompt
        got = extract_prompt(body_bytes, content_type, host=host)
    except Exception:
        got = None
    if got:
        got_s = (got or "").strip()
        if (
            got_s
            and not got_s.startswith("<")
            and "webkitformboundary" not in got_s.lower()[:80]
            and not _is_clear_protocol_junk(got_s)
        ):
            return got

    # ── Layer 7: Base64 & Data URLs ─────────────────────────────────────────
    if stripped.startswith("data:") or (len(stripped) >= 16 and re.match(r'^[A-Za-z0-9+/=]{16,}$', stripped.strip())):
        b64_prompt = _extract_from_base64_payload(stripped)
        if b64_prompt:
            return b64_prompt

    # ── Layer 9, 3, 5, 6, 10: JSON — deep recursive walk & sub-protocols ───
    if stripped.startswith(("{", "[")):
        try:
            data = _loads_json_maybe_signalr(text)
            if data is not None:
                if isinstance(data, dict):
                    # Layer 3: Model Context Protocol (MCP) & JSON-RPC
                    mcp_got = _extract_from_mcp_or_jsonrpc(data)
                    if mcp_got:
                        return mcp_got
                    # Layer 5: Gradio / Hugging Face Spaces
                    gradio_got = _extract_from_gradio(data)
                    if gradio_got:
                        return gradio_got
                    # Layer 6: Streamlit AI Session
                    st_got = _extract_from_streamlit(data)
                    if st_got:
                        return st_got
                    # Layer 10: GraphQL variables
                    if "variables" in data:
                        got = _extract_from_graphql(data)
                        if got:
                            return got

                # Layer 9: Deep recursive walk (12 levels, all _UNIVERSAL_PROMPT_KEYS)
                got = _deep_extract_from_json(data)
                if got:
                    return got
                if isinstance(data, dict):
                    got = _extract_from_graphql(data)
                    if got:
                        return got
                    got = _extract_from_json(data)
                    if got:
                        return got
        except Exception as _json_ex:
            print(f"[Gateway Proxy DEBUG] prompt JSON extract failed ({type(_json_ex).__name__}): {_json_ex}")

    # ── Layer 12: URL-encoded form body ────────────────────────────────────
    if (
        "urlencoded" in ct
        or "form" in ct
        or ("=" in text and "&" in text and not stripped.startswith(("{", "[", "<")))
    ):
        norm_text = urllib.parse.unquote(text) if "%25" in text else text
        got = _extract_from_urlencoded(norm_text)
        if got:
            return got

    # ── Layer 13: Multipart form-data ───────────────────────────────────────
    if "multipart" in ct or "boundary" in ct or "webkitformboundary" in text[:400].lower():
        got = _extract_from_multipart(text)
        if got:
            return got

    # ── Layer 14: XML / SOAP ────────────────────────────────────────────────
    if stripped.startswith("<") or "xml" in ct or "soap" in ct:
        got = _extract_from_xml(text)
        if got:
            return got

    # ── Layer 15: NDJSON / JSON Lines / JSON-Seq ───────────────────────────
    if "\n" in text.strip() and not stripped.startswith(("{", "[", "<")):
        got = _extract_from_ndjson(text)
        if got:
            return got
    elif "\n" in text.strip() and stripped.startswith(("{", "[")):
        got = _extract_from_ndjson(text)
        if got:
            return got

    # ── Layer 16: Plain text body ───────────────────────────────────────────
    if (
        "text/plain" in ct
        or "text/xml" in ct
        or (
            not stripped.startswith(("{", "[", "<"))
            and "=" not in text[:30]
            and len(text.strip()) >= 1
        )
    ):
        cleaned = _clean_prompt_text(text.strip())
        if (
            cleaned
            and len(cleaned) >= 1
            and len(cleaned) <= 200_000
            and looks_like_user_prompt(cleaned)
            and not _is_opaque_wire_blob(cleaned)
        ):
            return cleaned

    # ── Regex last resort ──────────────────────────────────────────────────
    regex_cand = _regex_extract_prompt_from_text(text)
    if regex_cand:
        return regex_cand

    # ── Universal Binary Heuristic Fallback (CBOR, BSON, unknown wire) ─────
    return _extract_from_binary_stream_heuristics(body_bytes)



_TELEMETRY_HOSTS = (
    "clientservices.googleapis.com",   # Chrome UMA / crash / variations
    "optimizationguide-pa.googleapis.com",  # page hints ("GetHints" → fake Gemini prompt "en-GB")
    "safebrowsing.googleapis.com",
    "update.googleapis.com",
    "content-autofill.googleapis.com",  # form votes (fake Gemini prompt "Chrome/…")
    "firebaselogging-pa.googleapis.com",
    "browser-intake-datadoghq.com",
    # Chrome built-in AI features send the WHOLE open tab text (e.g. the Raksha dashboard:
    # "⌘K Observability Browser AI Overview ...") here. Not what the user typed — logged as a
    # 2418-token Gemini prompt and Pin-masked page text. Typed Ask-Gemini text goes via gemini.google.com.
    "chromemodelexecution-pa.googleapis.com",
    "chromeskills-pa.googleapis.com",
    "chromeskills.pa.googleapis.com",
)


def is_browser_background_request(host: str, path: str = "", content_type: str = "") -> bool:
    """Browser/OS background traffic: never a user prompt or file (skip ALL DLP).

    These hosts sit under *.googleapis.com, which the Gemini Target pulls onto the
    Guard path — so Chrome's own hints/autofill/metrics were logged as Gemini
    prompts and files, and UMA binaries tripped the Pin rule → Gemini block notices.
    """
    return _is_browser_telemetry(host, (path or "").split("?", 1)[0].lower(), content_type)
_TELEMETRY_CONTENT_TYPES = (
    "application/vnd.chrome.",         # application/vnd.chrome.uma, …ukm
)


def _is_browser_telemetry(host: str, path_only: str, content_type: str) -> bool:
    h = (host or "").lower()
    if any(h == t or h.endswith("." + t) for t in _TELEMETRY_HOSTS):
        return True
    ct = (content_type or "").lower()
    if any(ct.startswith(t) for t in _TELEMETRY_CONTENT_TYPES):
        return True
    # Chrome Sync (clients4.google.com/chrome-sync/command) + Safe Browsing reports were
    # logged as Target "files" whenever google.com is a Target — never a user upload.
    if path_only.startswith("/chrome-sync/") or path_only.startswith("/safebrowsing/"):
        return True
    return path_only.startswith("/uma/") or path_only.startswith("/ukm")


def is_control_handshake_request(path: str, body: str = "") -> bool:
    """True for anti-bot / session / device handshakes — never a file upload or chat Send.

    DeepSeek page-open prefetches create_pow_challenge with
    {"target_path":"/api/v0/file/upload_file"} — that string must NOT become a fake
    attachment Prompt Log row.
    """
    p = (path or "").lower().split("?", 1)[0]
    if any(
        x in p
        for x in (
            "create_pow_challenge",
            "pow_challenge",
            "check_device",
            "verify_device",
            "/chat_session/create",
            "/auth_token/",
            "/users/auth_token",
            "/ttwid",
            "/webid",
            "/tobid",
            "thrad-placement",
            "placement-proxy",
            "/mssdk",
            "device_register",
            "fingerprint",
            "/passport/",
            "/sso/check",
            "risk_control",
            "antidirt",
            "/slardar",
            "/cookie/check",
            "/set_cookie",
            "/get_cookie",
            "remote_config",
            "feature_gate",
            "/boot/config",
            "/app_config",
            "/report/client",
            "/client_log",
            "/applog",
        )
    ):
        return True
    raw = (body or "").strip()
    if raw.startswith("{") and len(raw) < 600:
        try:
            obj = json.loads(raw)
        except Exception:
            obj = None
        if isinstance(obj, dict) and obj:
            keys = {str(k).lower() for k in obj}
            ctrl = {
                "target_path", "targetpath", "target", "path", "url",
                "device_id", "device_model", "deviceid", "devicemodel",
            }
            if keys <= ctrl:
                return True
    return False


_GEMINI_UPLOAD_API_HOST_SUFFIXES = (
    "generativelanguage.googleapis.com",
    "googleapis.com",
    "clients6.google.com",
    "alkalimakersuite-pa.clients6.google.com",
    "content-alkalicore-pa.googleapis.com",
    "aitk.googleapis.com",
)


def _host_is_gemini_upload_api(host: str) -> bool:
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    return any(h == s or h.endswith("." + s) for s in _GEMINI_UPLOAD_API_HOST_SUFFIXES)


_MICROSOFT_FILE_UPLOAD_HOST_SUFFIXES = (
    "my.microsoftpersonalcontent.com",
    "microsoftpersonalcontent.com",
)


def _host_is_microsoft_file_upload_api(host: str) -> bool:
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    if any(h == s or h.endswith("." + s) for s in _MICROSOFT_FILE_UPLOAD_HOST_SUFFIXES):
        return True
    # Copilot desktop personal/work library uploads (tenant-my.sharepoint.com).
    return h.endswith("-my.sharepoint.com")


def request_must_buffer_microsoft_file_upload(flow: http.HTTPFlow) -> bool:
    """Never stream Copilot OneDrive / SharePoint file PUT bodies (cache miss → VF)."""
    method = (flow.request.method or "").upper()
    if method not in ("POST", "PUT", "PATCH"):
        return False
    host = (flow.request.pretty_host or "").lower()
    if not _host_is_microsoft_file_upload_api(host):
        hdrs = flow.request.headers
        if not (hdrs.get("x-ms-blob-type") or hdrs.get("x-ms-blob-content-type")):
            return False
        if "personalcontent" not in host and "sharepoint" not in host:
            return False
    path = (flow.request.path or "").lower()
    if method == "POST" and "/uploadsession" in path:
        return True
    if method in ("PUT", "PATCH") and _path_looks_like_upload(path):
        return True
    ct = (flow.request.headers.get("content-type") or "").lower()
    if method in ("PUT", "PATCH"):
        if "octet-stream" in ct or not ct or "json" not in ct:
            return True
        if len(flow.request.content or b"") >= 1:
            return True
    return False


def request_must_buffer_google_file_upload(flow: http.HTTPFlow) -> bool:
    """Never stream Gemini / Google resumable upload bodies (cache miss → Verification Failed)."""
    method = (flow.request.method or "").upper()
    if method not in ("POST", "PUT", "PATCH"):
        return False
    hdrs = flow.request.headers
    host = (flow.request.pretty_host or "").lower()
    path = (flow.request.path or "").lower()
    cmd = (hdrs.get("x-goog-upload-command") or "").lower()
    if cmd and any(x in cmd for x in ("start", "upload", "finalize", "append")):
        return True
    if hdrs.get("x-goog-upload-file-name") or hdrs.get("x-goog-upload-header-content-disposition"):
        return True
    if _host_is_gemini_upload_api(host):
        if _path_looks_like_upload(path) or "/upload" in path:
            return True
        ct = (hdrs.get("content-type") or "").lower()
        if "octet-stream" in ct or "multipart" in ct:
            return True
    return False


def detect_file_upload(flow: http.HTTPFlow, raw_content: str) -> tuple[bool, str]:
    """Detect real file upload attempts — not chat JSON / + menu / Gemini prompt posts."""
    headers = flow.request.headers
    content_type = (headers.get("content-type", "") or "").lower()
    path = (flow.request.path or "").lower()
    method = (flow.request.method or "").upper()
    host = (flow.request.pretty_host or "").lower()
    body_len = len(flow.request.content or b"")
    path_only = path.split("?", 1)[0]
    raw = raw_content or ""

    # DeepSeek / similar control handshakes — never a user file.
    if is_control_handshake_request(path_only, raw):
        return False, ""

    # WebRTC SDP is transport, not a file upload.
    if "/realtime" in path_only or "webrtc-datachannel" in raw.lower() or 'name="sdp"' in raw.lower() or "\nv=0\r\n" in raw:
        return False, ""

    # Browser / OS telemetry is never a user's file. Chrome's UMA metrics upload
    # (clientservices.googleapis.com/uma/v2, application/vnd.chrome.uma) matched the
    # generic "application/vnd." rule and showed up in Prompt Logs as FILE "attachment".
    if _is_browser_telemetry(host, path_only, content_type):
        return False, ""

    # ChatGPT / OpenAI CDN — catch before chat-path exclusions swallow file POSTs
    messages_parts_up, messages_parts_reason = detect_messages_parts_file_upload(host, path, method, content_type, body_len, flow.request.content or b"")
    if messages_parts_up:
        return True, messages_parts_reason

    # ── Never treat real chat Send as a file upload ──
    if is_batchexecute_chat_submit(path, raw) or "f.req=" in raw[:500]:
        return False, ""
    if is_rest_sse_ask_submit(path, raw):
        return False, ""
    # Claude / ChatGPT / generic chat completion paths (JSON text prompts)
    chat_path_markers = (
        "/conversation", "/completion", "/completions", "/append_message",
        "/chat_conversations", "/backend-api/f/conversation", "/v1/messages",
        "/streamgenerate", "/generatecontent", "/chat/completions",
    )
    if any(m in path_only for m in chat_path_markers):
        # Only if this request is clearly a binary/multipart file body
        if "multipart/form-data" not in content_type and "octet-stream" not in content_type:
            return False, ""
        if "filename=" not in raw.lower() and "filename*=" not in raw.lower():
            if body_len < 8192:
                return False, ""

    # Cloud Blob / AI CDN upload (e.g. Azure BlockBlob, ChatGPT files.oaiusercontent.com, Claude CDN)
    ms_blob = ((headers.get("x-ms-blob-type") or headers.get("x-ms-blob-content-type")) or "").lower()
    # A signed blob PUT / AI-CDN upload IS the file, however small (a 10-byte "pin 613002" .txt
    # is a real attachment). The old >=32-byte floor dropped tiny files -> cache miss -> bogus
    # "content not captured" Send block loop. Only the loose "/file-" path hint keeps a floor.
    _ms_file_host = _host_is_microsoft_file_upload_api(host)
    _blob_cdn = bool(
        ms_blob
        or "oaiusercontent.com" in host
        or "claudeusercontent.com" in host
        or _ms_file_host
    ) and method in ("PUT", "POST", "PATCH")
    if (_blob_cdn and body_len >= 1) or ("/file-" in path_only and body_len >= 32):
        return True, f"Cloud Blob Storage Upload ({host})"

    # Google resumable: byte transfer / finalize (any size) — not session "start"/"query"
    goog_cmd = (headers.get("x-goog-upload-command", "") or "").lower()
    if goog_cmd:
        if any(x in goog_cmd for x in ("upload", "finalize", "append")) and body_len >= 1:
            return True, f"Google Resumable Upload ({goog_cmd})"
        return False, ""  # start / query / cancel = not a file
    for hk, hv in headers.items():
        hk_l = (hk or "").lower()
        hv_l = (hv or "").lower()
        if hk_l.startswith("x-goog-upload") and body_len >= 1:
            if "start" in hv_l or "query" in hv_l or "cancel" in hv_l:
                continue
            if any(x in hv_l for x in ("upload", "finalize", "append")):
                return True, f"Google Resumable Upload ({hk}={hv_l[:40]})"

    # Real multipart with an actual filename= part (picker-open empty multipart ≠ upload)
    if "multipart/form-data" in content_type or "webkitformboundary" in raw[:300].lower():
        if "filename=" in raw or "filename*=" in raw.lower():
            # Empty filename="" is not a real file
            if re.search(r'filename\*?=(?:UTF-8\'\')?["\'][^"\']+', raw[:12000], re.I):
                empty = re.search(r'filename\*?=(?:UTF-8\'\')?["\']["\']', raw[:12000], re.I)
                named = re.search(r'filename\*?=(?:UTF-8\'\')?["\']([^"\']+)["\']', raw[:12000], re.I)
                if named and (named.group(1) or "").strip():
                    return True, f"File content-type ({(content_type or 'multipart').split(';')[0]})"
                if empty and not named:
                    return False, ""
                return True, f"File content-type ({(content_type or 'multipart').split(';')[0]})"
        return False, ""

    # Upload URL paths — require binary / large non-JSON (tiny JSON handshake ≠ upload)
    path_looks_upload = _path_looks_like_upload(path_only)
    for ep in UPLOAD_ENDPOINTS:
        if ep in path_only:
            path_looks_upload = True
            break
    if path_looks_upload:
        if any(x in path_only for x in ("/files/library", "/files/process", "/files/download", "/files/list")):
            return False, ""
        is_json_body = "json" in content_type or raw.lstrip()[:1] in ("{", "[")
        if "multipart/form-data" in content_type or "octet-stream" in content_type:
            if body_len >= 64:
                return True, f"File Upload Endpoint ({path_only[:80]})"
        if not is_json_body and body_len >= 1024:
            return True, f"File Upload Endpoint ({path_only[:80]})"
        _json_file_keys = (
            '"file_name"', '"fileName"', '"filename"', '"mime_type"', '"mimeType"',
            '"bytes"', '"fileData"', '"file_data"', '"inline_data"', '"inlineData"',
            '"media_type"', '"mediaType"', "base64", '"content":', '"data":',
            '"source"', '"document"', '"attachment"',
        )
        if is_json_body and body_len >= 512 and any(k in raw for k in _json_file_keys):
            return True, f"File Upload Endpoint JSON ({path_only[:80]})"
        if is_json_body and body_len >= 80 and any(
            k in raw for k in ('"file_name"', '"fileName"', '"filename"', '"mime_type"', '"mimeType"', '"bytes"')
        ):
            return True, f"File Upload Endpoint JSON ({path_only[:80]})"
        return False, ""

    # Binary content-type on non-chat hosts — require real size + magic / upload header
    chat_submit = is_chat_path(path, host, raw)
    if not chat_submit:
        for prefix in UPLOAD_CONTENT_TYPES:
            if prefix in content_type and body_len >= 32:
                # Skip generic application/json mistaken as upload unless upload/CDN/filename evidence.
                if prefix == "application/json":
                    _json_uploadish = (
                        "/file" in path_only
                        or "/upload" in path_only
                        or "/attachment" in path_only
                        or "/convert" in path_only
                        or "usercontent" in host
                        or "blob.core" in host
                        or "storage.googleapis" in host
                        or "amazonaws" in host
                        or "cloudfront" in host
                        or "filename=" in (raw or "").lower()
                    )
                    try:
                        _cd = (flow.request.headers.get("content-disposition") or "").lower()
                        if "filename=" in _cd or "filename*=" in _cd:
                            _json_uploadish = True
                    except Exception:
                        pass
                    if not _json_uploadish:
                        continue
                if prefix.startswith("text/plain") and not (
                    "/file" in path_only
                    or "upload" in path_only
                    or "filename=" in raw.lower()
                ):
                    continue
                if (
                    prefix in (
                        "application/pdf", "image/", "audio/", "video/", "application/octet-stream",
                        "application/msword", "application/vnd.", "text/csv", "text/tab-separated-values", "application/csv",
                        "text/", "application/javascript", "application/x-javascript", "application/sql",
                        "application/xml", "text/xml", "application/json", "application/ld+json",
                        "application/zip", "application/x-zip", "application/x-zip-compressed",
                        "application/x-tar", "application/gzip", "application/x-gzip",
                        "application/x-7z-compressed", "application/x-rar", "application/vnd.rar",
                        "application/rtf",
                    )
                    or "text/" in prefix
                    or "zip" in prefix
                    or "json" in prefix
                ):
                    return True, f"File content-type ({content_type.split(';')[0]})"

    # JSON attachment heuristics: NEVER on chat submit
    if raw and not chat_submit and body_len >= 2048:
        strong = any(
            k in raw
            for k in (
                '"file_name"', '"fileName"', '"mime_type"', '"mimeType"',
                '"fileData"', '"inline_data"', '"inlineData"',
                "application/vnd.openxmlformats",
            )
        )
        if strong and (
            "filename=" in raw.lower()
            or body_len >= 8192
            or any(x in raw for x in ('"bytes"', "base64", "octet-stream"))
        ):
            return True, "File Attachment Payload in Request"

    return False, ""
