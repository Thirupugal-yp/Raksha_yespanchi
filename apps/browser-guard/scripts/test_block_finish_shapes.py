#!/usr/bin/env python3
"""Blocked chat turns finish with the end event of that request shape.

A new domain with the same body/path shape gets the same finished turn.
No hostname is required for the finish decision.

Run: .venv-guard/bin/python scripts/test_block_finish_shapes.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

BG = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="guard-finish-")
os.environ["HOME"] = TMP
os.environ["APPDATA"] = TMP
os.environ["LOCALAPPDATA"] = TMP
os.environ["GATEWAY_GUARD_NO_POPUP"] = "1"
if not os.environ.get("GATEWAY_GUARD_CODE_DIR"):
    shutil.copytree(
        BG / "proxy" / "gateway_proxy_parts",
        Path(TMP) / "src" / "gateway_proxy_parts",
        ignore=shutil.ignore_patterns("*.enc", "__pycache__"),
    )
    os.environ["GATEWAY_GUARD_CODE_DIR"] = str(Path(TMP) / "src")

sys.path.insert(0, str(BG / "agent"))
_spec = importlib.util.spec_from_file_location("browser_ai_proxy", str(BG / "proxy" / "browser_ai_proxy.py"))
ra = importlib.util.module_from_spec(_spec)
sys.modules["browser_ai_proxy"] = ra
_spec.loader.exec_module(ra)
from mitmproxy.test import tflow, tutils  # noqa: E402

failed = 0


def check(name, ok, detail=""):
    global failed
    failed += 0 if ok else 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{'' if ok else ' | ' + str(detail)[:400]}")


def flow(host, path, body, accept="text/event-stream"):
    raw = body if isinstance(body, (bytes, bytearray)) else json.dumps(body).encode()
    f = tflow.tflow(
        req=tutils.treq(
            method=b"POST",
            scheme=b"https",
            host=host,
            port=443,
            authority=host.encode(),
            path=path.encode(),
            content=raw,
        )
    )
    f.request.headers["host"] = host
    f.request.headers["content-type"] = "application/json"
    f.request.headers["accept"] = accept
    f.request.headers["origin"] = f"https://{host}"
    return f


def blocked(host, path, body, accept="text/event-stream", reply="Pin blocked"):
    f = flow(host, path, body, accept)
    ra.make_blocked_response(f, "Pin", host, reply_text=reply, desktop_finish=True)
    resp = f.response
    text = (resp.content or b"").decode("utf-8", "replace") if resp is not None else ""
    return resp, text


HOST = "brand-new-chat.example"
ASSISTANT = "11111111-1111-4111-8111-111111111111"
HUMAN = "22222222-2222-4222-8222-222222222222"
COMPLETION_BODY = {
    "prompt": "read this file",
    "timezone": "UTC",
    "locale": "en-US",
    "model": "turn-model",
    "effort": "medium",
    "thinking_mode": "auto",
    "turn_message_uuids": {"human_message_uuid": HUMAN, "assistant_message_uuid": ASSISTANT},
    "attachments": [],
    "files": [],
    "sync_sources": [],
    "completion_request_id": "33333333-3333-4333-8333-333333333333",
    "rendering_mode": "messages",
}

print("== completion turn on a new domain")
resp, text = blocked(
    HOST,
    "/api/organizations/org/chat_conversations/conv/completion",
    COMPLETION_BODY,
)
check("completion response exists", resp is not None)
check("conversation_ready", "event: conversation_ready" in text, text[:240])
check("assistant uuid from the request", ASSISTANT in text and '"uuid"' in text, text[:400])
check("empty thinking label stays off", '"type":"thinking"' not in text.replace(" ", "") and '"type": "thinking"' not in text, text[:500])
check("block text once", text.count("Pin blocked") == 1, text.count("Pin blocked"))
check("message_delta end_turn", "end_turn" in text)
check("message_limit", "message_limit" in text)
check("message_stop last event", text.rstrip().endswith('{"type": "message_stop"}') or text.rstrip().endswith('{"type":"message_stop"}'), text[-180:])
check("CRLF framing", "\r\n" in text)
check("stream closed", resp is not None and resp.headers.get("content-length") == str(len(resp.content or b"")) and (resp.headers.get("connection") or "").lower() == "close")
check("not treated as ChatGPT conversation", "finished_successfully" not in text)

print("== messages API shape")
resp, text = blocked(HOST, "/v1/messages", {"model": "m", "max_tokens": 16, "messages": [{"role": "user", "content": "hi"}]}, reply="Messages pin blocked")
check("messages API ends on message_stop", "message_stop" in text and "Messages pin blocked" in text, text[-200:])
check("messages API text once", text.count("Messages pin blocked") == 1)

print("== ChatGPT conversation shape")
resp, text = blocked(
    HOST,
    "/backend-api/f/conversation",
    {"action": "next", "messages": [{"id": "m1", "author": {"role": "user"}, "content": {"content_type": "text", "parts": ["hi"]}}]},
    reply="Conversation pin blocked",
)
check("conversation finished", "finished_successfully" in text and "data: [DONE]" in text and "Conversation pin blocked" in text, text[-240:])
check("conversation finished event carries the text", '"status": "finished_successfully"' in text or '"status":"finished_successfully"' in text)

print("== DeepSeek completion shape")
resp, text = blocked(HOST, "/api/v0/chat/completion", {"prompt": "hi", "parent_message_id": 4, "chat_session_id": "s1", "thinking_enabled": True}, reply="Deepseek pin blocked")
check("deepseek FINISHED and close", "FINISHED" in text and "event: close" in text and "Deepseek pin blocked" in text, text[-240:])

print("== Gemini StreamGenerate shape")
resp, text = blocked(
    HOST,
    "/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate",
    "f.req=" + json.dumps([[["StreamGenerate", "[]", None, "generic"]]]),
    accept="*/*",
    reply="Gemini pin blocked",
)
check("gemini reply finished", resp is not None and "Gemini pin blocked" in text and "wrb.fr" in text, text[:240])

print("== event-send chat shape")
resp, text = blocked(HOST, "/c/api/chat", {"event": "send", "message": "hi"}, reply="Event pin blocked")
check("event-send ends", "finish_reason" in text and "stop" in text and "data: [DONE]" in text and "Event pin blocked" in text, text[-240:])

print("== Responses API shape")
resp, text = blocked(HOST, "/v1/responses", {"model": "m", "stream": True, "input": [{"role": "user", "content": "hi"}]}, reply="Responses pin blocked")
check("responses completed", "response.completed" in text and "Responses pin blocked" in text, text[-240:])

print("== generic completion on a new domain")
resp, text = blocked(HOST, "/api/chat/completions", {"model": "m", "stream": True, "messages": [{"role": "user", "content": "hi"}]}, reply="Generic pin blocked")
check("generic SSE stops", "finish_reason" in text and "stop" in text and "data: [DONE]" in text and "Generic pin blocked" in text, text[-240:])
check("generic stream closed", resp is not None and (resp.headers.get("connection") or "").lower() == "close")

print("== duplicate completion turn stays silent and still ends")
resp, text = blocked(
    HOST,
    "/api/organizations/org/chat_conversations/conv/completion",
    COMPLETION_BODY,
)
check("duplicate has no second bubble", "Pin blocked" not in text, text[-200:])
check("duplicate still stops the turn", "message_stop" in text and "conversation_ready" in text, text[-200:])

print("== shape helper ignores hostname")
check(
    "new host completion path is a completion turn",
    ra._completion_turn_shape("/chat_conversations/abc/completion", json.dumps(COMPLETION_BODY)),
)
check(
    "deepseek singular completion is not a messages turn",
    not ra._is_anthropic_messages_api_shape("/api/v0/chat/completion", json.dumps({"prompt": "hi", "chat_session_id": "s"})),
)

src = (BG / "proxy" / "gateway_proxy_parts" / "responses_inject.py").read_text(encoding="utf-8")
check("finish helper has no site hostname", "claude.ai" not in src.split("def _anthropic_block_sse", 1)[1].split("def _anthropic_block_stream", 1)[0])

shutil.rmtree(TMP, ignore_errors=True)
print("FAILED" if failed else "ALL PASS", failed)
sys.exit(1 if failed else 0)
