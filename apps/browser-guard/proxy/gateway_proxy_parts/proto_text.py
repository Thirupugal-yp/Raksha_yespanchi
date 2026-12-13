# --- Protobuf / Connect-RPC chat bodies (schema-less) ---------------------------------
# Claude desktop + claude.ai now send chat as binary protobuf:
#   POST /claudeai-rpc/anthropic.bard.api.v1alpha.ConversationService/PerformAction
#   Content-Type: application/proto  (or application/connect+proto, grpc-web+proto)
# The JSON-only proxy logged "Chat send NOT evaluated" and the prompt went through
# unchecked. These helpers read the human text out of any protobuf message without its
# schema, and rewrite it (Redact) by re-encoding the message with correct lengths.

PROTO_CONTENT_TYPES = (
    "application/proto",
    "application/x-protobuf",
    "application/protobuf",
    "application/connect+proto",
    "application/grpc",
    "application/grpc+proto",
    "application/grpc-web",
    "application/grpc-web+proto",
)

# RPC methods that only read state — never a user send.
# Claude.app fires ReadConversation / ReadAccountComposer / RecordAction constantly;
# those must NOT be treated as chat Sends (was logging "en-US" as a prompt).
_PROTO_READ_ONLY_PREFIXES = (
    "get", "list", "report", "stream", "watch", "search", "count", "batchget", "fetch",
    "read", "sync", "refresh", "heartbeat", "subscribe", "unsubscribe", "notify",
    "ack", "ping", "health", "record", "view", "open", "close", "poll", "status",
)


def proto_is_content_type(content_type: str) -> bool:
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    return ct in PROTO_CONTENT_TYPES


def proto_method_may_send(path: str) -> bool:
    """`/pkg.Service/PerformAction` → True; `GetX` / `ReadConversation` / `StreamTimeline` → False."""
    method = (path or "").split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1].lower()
    return bool(method) and not method.startswith(_PROTO_READ_ONLY_PREFIXES)


def _pb_varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = 0
    val = 0
    while True:
        if i >= len(buf) or shift > 63:
            raise ValueError("bad varint")
        b = buf[i]
        i += 1
        val |= (b & 0x7F) << shift
        if not b & 0x80:
            return val, i
        shift += 7


def _pb_put_varint(val: int) -> bytes:
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_text_or_none(chunk: bytes) -> str | None:
    """Printable UTF-8 text (what a person typed), else None."""
    if not chunk:
        return None
    try:
        s = chunk.decode("utf-8")
    except UnicodeDecodeError:
        return None
    bad = sum(1 for ch in s if (ord(ch) < 32 and ch not in "\n\r\t") or ord(ch) == 0x7F)
    if bad:
        return None
    return s


def _pb_parse(buf: bytes, depth: int = 0):
    """Parse a protobuf message into [(field_no, wire, value)] or None if not a message.

    value: int for varint/fixed, ('msg', children) / ('str', text) / ('bytes', raw) for LEN.
    """
    if depth > 24:
        return None
    fields = []
    i = 0
    n = len(buf)
    while i < n:
        try:
            key, i = _pb_varint(buf, i)
        except ValueError:
            return None
        field_no, wire = key >> 3, key & 7
        if field_no == 0:
            return None
        if wire == 0:
            try:
                v, i = _pb_varint(buf, i)
            except ValueError:
                return None
            fields.append((field_no, wire, v))
        elif wire == 1:
            if i + 8 > n:
                return None
            fields.append((field_no, wire, buf[i:i + 8]))
            i += 8
        elif wire == 5:
            if i + 4 > n:
                return None
            fields.append((field_no, wire, buf[i:i + 4]))
            i += 4
        elif wire == 2:
            try:
                ln, i = _pb_varint(buf, i)
            except ValueError:
                return None
            if ln < 0 or i + ln > n:
                return None
            chunk = buf[i:i + ln]
            i += ln
            text = _pb_text_or_none(chunk)
            # Nested messages start with a field key byte; fields 1-3 encode below 0x20
            # (\n, \t, \r...). Typed text starts with a printable character. So: printable
            # first byte → string; control first byte → try nested message first.
            if text is not None and chunk[0] >= 0x20 and _pb_text_looks_human(text):
                fields.append((field_no, wire, ("str", text)))
                continue
            sub = _pb_parse(chunk, depth + 1) if chunk else None
            if sub:
                fields.append((field_no, wire, ("msg", sub)))
            elif text is not None:
                fields.append((field_no, wire, ("str", text)))
            else:
                fields.append((field_no, wire, ("bytes", chunk)))
        else:
            return None  # groups / unknown wire types: not something we rewrite
    return fields


def _pb_text_looks_human(s: str) -> bool:
    t = s.strip()
    if not t:
        return False
    letters = sum(ch.isalnum() for ch in t)
    if letters == 0:
        return False
    # Any whitespace or non-ASCII letter → typed text, not an id/token.
    return any(ch.isspace() for ch in t) or any(ord(ch) > 127 for ch in t) or len(t) >= 2


_PB_ID_RE = None


def _pb_is_identifier(s: str) -> bool:
    """UUIDs, hex ids, enum/model names, URLs, timestamps, locales — not a prompt."""
    import re as _re

    global _PB_ID_RE
    if _PB_ID_RE is None:
        _PB_ID_RE = [
            _re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"),
            _re.compile(r"^[0-9a-fA-F]{16,}$"),
            _re.compile(r"^[a-z]+_[0-9A-Za-z]{10,}$", _re.I),  # cse_01Ur..., msg_01...
            # Locale / model / dotted ids — CASE INSENSITIVE (en-US used to leak as a "prompt").
            _re.compile(r"^[a-z0-9]+(?:[-_.][a-z0-9]+)+$", _re.I),
            _re.compile(r"^[A-Z][A-Z0-9_]{2,}$"),  # ENUM_VALUE
            _re.compile(r"^(?:https?|wss?)://\S+$", _re.I),
            _re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}"),
            _re.compile(r"^[A-Za-z]+/[A-Za-z_]+(?:/[A-Za-z_]+)?$"),  # Asia/Kolkata
            _re.compile(r"^[A-Za-z0-9+/=_-]{24,}$"),  # base64 / tokens
            _re.compile(r"^[a-z]{2}[-_][A-Za-z]{2,4}$"),  # en-US, en_GB, zh-Hans
        ]
    t = s.strip()
    # Exact role / schema tokens in Claude Connect-RPC bodies — never typed prompts.
    if t.lower() in (
        "user", "human", "assistant", "system", "model", "tool", "function",
        "role", "content", "type", "sender", "bot", "ai",
        "text/plain", "application/json", "application/connect+proto",
    ):
        return True
    return any(r.match(t) for r in _PB_ID_RE)


def _pb_walk_strings(fields, out: list) -> None:
    for fno, wire, val in fields:
        if wire != 2:
            continue
        kind, payload = val
        if kind == "msg":
            _pb_walk_strings(payload, out)
        elif kind == "str":
            out.append(payload)


def _pb_serialize(fields) -> bytes:
    out = bytearray()
    for fno, wire, val in fields:
        out += _pb_put_varint((fno << 3) | wire)
        if wire == 0:
            out += _pb_put_varint(val)
        elif wire in (1, 5):
            out += val
        else:
            kind, payload = val
            if kind == "msg":
                data = _pb_serialize(payload)
            elif kind == "str":
                data = payload.encode("utf-8")
            else:
                data = payload
            out += _pb_put_varint(len(data))
            out += data
    return bytes(out)


def _pb_map_strings(fields, fn):
    new = []
    for fno, wire, val in fields:
        if wire == 2:
            kind, payload = val
            if kind == "msg":
                val = ("msg", _pb_map_strings(payload, fn))
            elif kind == "str":
                val = ("str", fn(payload))
        new.append((fno, wire, val))
    return new


def _connect_frames(body: bytes):
    """Connect / gRPC-web envelope: [flags:1][len:4 BE][message]... → list or None."""
    frames = []
    i = 0
    n = len(body)
    while i < n:
        if i + 5 > n:
            return None
        flags = body[i]
        ln = int.from_bytes(body[i + 1:i + 5], "big")
        if i + 5 + ln > n:
            return None
        frames.append((flags, body[i + 5:i + 5 + ln]))
        i += 5 + ln
    return frames


def proto_decode_body(body: bytes, content_type: str):
    """→ list of ('frame' flags or None, parsed_fields) or None when not decodable."""
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    enveloped = ct.startswith("application/connect+") or ct.startswith("application/grpc")
    if enveloped:
        frames = _connect_frames(body)
        if frames is None:
            return None
        out = []
        for flags, msg in frames:
            if flags & 0x01:
                return None  # compressed frame — cannot read safely
            parsed = _pb_parse(msg) if msg else []
            if parsed is None:
                return None
            out.append((flags, parsed))
        return out
    parsed = _pb_parse(body) if body else []
    if parsed is None:
        return None
    return [(None, parsed)]


def proto_encode_body(decoded) -> bytes:
    out = bytearray()
    for flags, fields in decoded:
        msg = _pb_serialize(fields)
        if flags is None:
            out += msg
        else:
            out += bytes([flags]) + len(msg).to_bytes(4, "big") + msg
    return bytes(out)


def proto_user_texts(decoded) -> list[str]:
    """Human-typed strings in the body (ids, enums, urls, tokens dropped), longest first."""
    found: list[str] = []
    for _flags, fields in decoded:
        _pb_walk_strings(fields, found)
    seen = set()
    texts = []
    for s in found:
        t = s.strip()
        if not t or t in seen or _pb_is_identifier(t):
            continue
        seen.add(t)
        texts.append(t)
    texts.sort(key=lambda x: (not any(c.isspace() for c in x), -len(x)))
    return texts


def proto_rewrite_texts(decoded, fn):
    """Apply fn(text)->text to every string field; returns new decoded structure."""
    return [(flags, _pb_map_strings(fields, fn)) for flags, fields in decoded]
