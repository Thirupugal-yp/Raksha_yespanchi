#!/usr/bin/env python3
"""Live gate: HTTP request envelopes must NOT predict; real prompts/files/voice must."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = ROOT / "proxy" / "gateway_proxy_parts"
if (PARTS / "gateway_proxy_parts").is_dir():
    PARTS = PARTS / "gateway_proxy_parts"
sys.path.insert(0, str(PARTS))

import helpers_prompts as hp  # noqa: E402

# Bundle merges parts into one namespace; standalone needs light stubs.
for _name, _stub in (
    ("_domain_has_pending_upload_cache", lambda _d: False),
    ("_send_carries_attachment", lambda _t: False),
    ("_looks_like_filename_only", lambda _t: False),
    ("_is_ide_non_chat_noise", lambda _t, domain="": False),
):
    if not hasattr(hp, _name):
        setattr(hp, _name, _stub)

extract_prompt_universal = hp.extract_prompt_universal
_should_intercept_extracted_prompt = hp._should_intercept_extracted_prompt
_unwrap_json_prompt = hp._unwrap_json_prompt
_body_has_user_send_payload = hp._body_has_user_send_payload

PASS = 0
FAIL = 0


def _ok(name: str, detail: str = "") -> None:
    global PASS
    PASS += 1
    print(f"  PASS  {name}" + (f" — {detail}" if detail else ""))


def _fail(name: str, detail: str = "") -> None:
    global FAIL
    FAIL += 1
    print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    print("=== request-vs-prompt predict gate ===")

    # 1) Wire container / API envelope must not become prompt
    wire = json.dumps({"body": json.dumps({"model": "gpt", "x": 1}), "status": 200}).encode()
    p = extract_prompt_universal(wire, "application/json", host="chatgpt.com", url="https://chatgpt.com/backend-api/me")
    if not p:
        _ok("wire body/data not extracted as prompt")
    else:
        _fail("wire body/data not extracted as prompt", repr(p)[:120])

    junk = json.dumps({"model": "x", "temperature": 0.7, "foo": "bar"})
    u = _unwrap_json_prompt(junk)
    if u is None:
        _ok("unwrap rejects whole API JSON")
    else:
        _fail("unwrap rejects whole API JSON", repr(u)[:120])

    if not _body_has_user_send_payload({"body": '{"a":1}', "status": 1, "payload": "x"}):
        _ok("body_has ignores wire containers")
    else:
        _fail("body_has ignores wire containers")

    # 2) Real chat prompt must extract + intercept
    ok_body = json.dumps({"messages": [{"role": "user", "content": "hello world test"}]})
    p2 = extract_prompt_universal(
        ok_body.encode(), "application/json",
        host="chatgpt.com", url="https://chatgpt.com/backend-api/conversation",
    )
    if p2 and "hello world" in (p2 or ""):
        _ok("real messages[] prompt extracted", repr(p2)[:80])
    else:
        _fail("real messages[] prompt extracted", repr(p2))

    if _body_has_user_send_payload(json.loads(ok_body)):
        _ok("body_has detects messages[] send")
    else:
        _fail("body_has detects messages[] send")

    raw = json.dumps({
        "model": "gpt-4",
        "messages": [{"role": "user", "content": "secret pan"}],
        "temperature": 0.2,
    })
    if not _should_intercept_extracted_prompt(
        raw, "/backend-api/conversation", raw, "chatgpt.com",
        host="chatgpt.com", raw_bytes=raw.encode(),
    ):
        _ok("whole request JSON not intercepted")
    else:
        _fail("whole request JSON not intercepted")

    if _should_intercept_extracted_prompt(
        "secret pan", "/backend-api/conversation", raw, "chatgpt.com",
        host="chatgpt.com", raw_bytes=raw.encode(),
    ):
        _ok("typed field intercepted on chat path")
    else:
        _fail("typed field intercepted on chat path")

    # 3) Voice transcript field
    voice = json.dumps({"transcript": "please summarize my meeting notes"})
    pv = extract_prompt_universal(
        voice.encode(), "application/json",
        host="chatgpt.com", url="https://chatgpt.com/backend-api/conversation",
    )
    if pv and "meeting" in (pv or ""):
        _ok("voice transcript extracted", repr(pv)[:80])
    else:
        _fail("voice transcript extracted", repr(pv))

    # 4) Nested prompt under payload (must find inner prompt, not payload string)
    nested = json.dumps({"payload": {"prompt": "nested user ask about payroll"}})
    pn = extract_prompt_universal(
        nested.encode(), "application/json",
        host="chatgpt.com", url="https://chatgpt.com/backend-api/conversation",
    )
    if pn and "payroll" in (pn or "") and not str(pn).strip().startswith("{"):
        _ok("nested payload.prompt extracted", repr(pn)[:80])
    else:
        _fail("nested payload.prompt extracted", repr(pn))

    # 5) unwrap tiny wrapper
    u2 = _unwrap_json_prompt('{"prompt":"hi there"}')
    if u2 and "hi there" in u2:
        _ok("unwrap small prompt wrapper", repr(u2))
    else:
        _fail("unwrap small prompt wrapper", repr(u2))

    print(f"\nResult: {PASS} pass, {FAIL} fail")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
