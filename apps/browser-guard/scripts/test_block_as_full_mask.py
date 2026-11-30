"""Block -> full-mask Redact policy (agent, proxy, Gemini, upload-name noise filters).

REDACT keeps the previous partial mask. A text BLOCK is sent with every BLOCK-rule value fully
masked (613002 -> XXXXXX) + a "Blocked" warning; Prompt Log keeps the original (Blocked).
Hard blocks stay for files / site / corporate and for text that cannot be fully masked.
"""
from __future__ import annotations

import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(BG_DIR, "agent"))
sys.path.insert(0, os.path.join(BG_DIR, "proxy", "gateway_proxy_parts"))

import agent_extension as ax
import config_caches_rules as ccr
import helpers_prompts as hp
import uploads_detect as ud
import responses_addon as ra

passed = failed = 0


def test(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        print(f"  [PASS] {name}")
        passed += 1
    else:
        print(f"  [FAIL] {name} | {detail}")
        failed += 1


RULES = [
    {"name": "Pin", "pattern": r"(?<!\d)\d{6}(?!\d)", "action": "BLOCK"},
    {"name": "PAN", "pattern": r"\b[A-Z]{5}[0-9]{4}[A-Z]\b", "action": "BLOCK"},
    {"name": "Mobile number", "pattern": r"(?<!\d)[6-9]\d{9}(?!\d)", "action": "REDACT"},
]

print("\n== 1. Agent: full_mask_block_text (BLOCK full, REDACT previous method)")
ax.dynamic_rules = lambda: list(RULES)
m, still = ax.full_mask_block_text("my pin 613002 ok")
test("PIN fully masked", m == "my pin XXXXXX ok" and not still, m)
m, still = ax.full_mask_block_text("pin 613002 and 123456 and 998877")
test("three back-to-back PINs masked", m == "pin XXXXXX and XXXXXX and XXXXXX", m)
m, still = ax.full_mask_block_text("pan ABCDE1234F here")
test("PAN letters and digits hidden", m == "pan XXXXXXXXXX here", m)
m, still = ax.full_mask_block_text("call 9897878866 pin 613002")
test("REDACT value keeps previous partial mask", m == "call 98978XXXXX pin XXXXXX", m)
m, still = ax.full_mask_block_text("hello world")
test("clean text untouched", m == "hello world" and not still)

print("\n== 2a. Guard policy: tap Enter/click is a hard Block; the proxy masks the wire fallback")
blk = {"blocked": True, "action": "Blocked", "rule": "Pin", "message": "x", "redacted_prompt": ""}
import agent_desktop_apps as ada
test("extension mask-send flag off (hard Block)", ax.BLOCK_TEXT_MASK_SEND is False)
test("proxy mask-send flag ON (wire fallback masks + answer returns)", ccr.BLOCK_TEXT_MASK_SEND is True)
test("desktop tap mask-send flag off (hard Block + warning)", ada.GUARD_DESKTOP_BLOCK_MASK_SEND is False)
test("Mac Send overlay off", ada.GUARD_MAC_SEND_LOCK_VISUAL is False)
d = ax._ext_block_as_full_redact(dict(blk), "my pin 613002 ok", None, None, False)
test("extension keeps hard Block", d["action"] == "Blocked" and d["blocked"] is True and not d.get("block_masked"), str(d))
d = ada._block_as_full_redact(dict(blk), "my pin 613002 ok", None)
test("desktop agent keeps hard Block", d["action"] == "Blocked" and not d.get("block_masked"), str(d))
for _kind in ("enter", "send-click"):
    test(
        f"macOS tap {_kind}: block-mask path refuses (caller hard-blocks)",
        ada._mac_block_mask_and_send("chatgpt.com", "my pin 613002", "Pin", _kind) is False,
    )

# Extension mask-and-send (opt-in flag) keeps working when re-enabled; proxy stays ON.
ax.BLOCK_TEXT_MASK_SEND = True
ccr.BLOCK_TEXT_MASK_SEND = True

print("\n== 2. Agent: /extension/check conversion (legacy flag on)")
d = ax._ext_block_as_full_redact(dict(blk), "my pin 613002 ok", None, None, False)
test(
    "text Block -> Redacted + block_masked",
    d["action"] == "Redacted" and d["blocked"] is False and d.get("block_masked") is True
    and d["redacted_prompt"] == "my pin XXXXXX ok",
    str(d),
)
test("files keep hard Block", ax._ext_block_as_full_redact(dict(blk), "x 613002", [{"name": "a.txt"}], None, False)["action"] == "Blocked")
test("site block stays Blocked", ax._ext_block_as_full_redact(dict(blk, rule="Site Blocked"), "x 613002", None, None, False)["action"] == "Blocked")
test("corporate block stays Blocked", ax._ext_block_as_full_redact(dict(blk, rule="Corporate AI Account Enforcement"), "x 613002", None, None, False)["action"] == "Blocked")
test("is_blocked log post is untouched", ax._ext_block_as_full_redact(dict(blk), "x 613002", None, None, True)["action"] == "Blocked")
test("unmaskable text fails closed", ax._ext_block_as_full_redact(dict(blk), "no digits here", None, None, False)["action"] == "Blocked")

print("\n== 3. Proxy: _block_as_full_mask (generic path for every Target domain)")
ccr.get_guard_rules = lambda force_network=False: [
    dict(r, regex=re.compile(r["pattern"])) for r in RULES
]
ccr._cached_rule_catalog = {
    r["name"]: {"name": r["name"], "rule_type": "regex", "action": r["action"].upper(), "pattern": r["pattern"]}
    for r in RULES
}
dec = (False, "Pin", "Blocked", "x", "Blocked msg")
out = ccr._block_as_full_mask(dec, "my pin 613002 ok")
test("Blocked -> Redacted masked", out[0] is True and out[2] == "Redacted" and out[3] == "my pin XXXXXX ok", str(out))
test("block-masked marker in reply", ccr.is_block_masked_reply(out[4]))
test("length preserved (protobuf rewrite safe)", len(out[3]) == len("my pin 613002 ok"))
out = ccr._block_as_full_mask(dec, "pan ABCDE1234F and call 9897878866")
test("PAN full, Redact-rule value partial", out[3] == "pan XXXXXXXXXX and call 98978XXXXX", out[3])
test("Block Upload stays hard", ccr._block_as_full_mask((False, "Block Upload", "Blocked", "x", ""), "a 613002")[0] is False)
test("site rule stays hard", ccr._block_as_full_mask((False, "Site Blocked", "Blocked", "x", ""), "a 613002")[0] is False)
test("Allowed decision untouched", ccr._block_as_full_mask((True, "", "Allowed", "x", ""), "a 613002")[2] == "Allowed")
test("Redact decision untouched", ccr._block_as_full_mask((True, "Mobile", "Redacted", "m", ""), "a 613002")[2] == "Redacted")

print("\n== 4. Proxy: Gemini popup / notify for masked block")
shown = []
ra._show_desktop_notification = lambda t, m, host="": shown.append(t)
# Extension OFF: Guard popups are allowed.
ra._browser_popup_suppressed = lambda host: False
ra._gemini_popup((True, "Pin", "Redacted", "m", ccr.BLOCK_MASK_NOTICE, ""), "p", ask_panel=False)
test("Gemini web: masked Block shows Blocked popup (extension off)", shown and "Blocked" in shown[-1], str(shown))
shown.clear()
ra._gemini_popup((True, "Mobile number", "Redacted", "m", "", ""), "p", ask_panel=False)
test("Gemini web: plain Redact stays silent", not shown)
ra._gemini_popup((False, "Pin", "Blocked", "p", "blocked", ""), "p")
test("Hard Block still notifies (extension off)", shown and "Blocked" in shown[-1])
# Extension ON: the in-page warning is the only warning, no Guard popup.
shown.clear()
ra._browser_popup_suppressed = lambda host: True
ra._gemini_popup((False, "Pin", "Blocked", "p", "blocked", ""), "p")
ra._gemini_popup((True, "Pin", "Redacted", "m", ccr.BLOCK_MASK_NOTICE, ""), "p", ask_panel=False)
test("Extension on: no Guard popup for Gemini Block", not shown, str(shown))

print("\n== 5. Proxy: Gemini page-asset names are not uploads (log noise)")
for junk in (
    "2Fget_app_qrcode_desktop_v3_1636471d50b52cbc2db74.png",
    "2Fen_badge_web_generic_3943bbffa169559934849.png",
    "2FEN_UK_carousel_panel_3_67e1a5a13b288978ac487.png",
    "2Fapollo_launch_qr_code_9cfd6d7a0efb8fb8e817d.png",
):
    test(f"asset name rejected: {junk[:28]}", not ud._is_real_user_upload_name(junk))
for real in ("Gateway Product (1)", "report.pdf", "2FA_backup_codes.png", "salary_2026.xlsx"):
    test(f"real name kept: {real}", ud._is_real_user_upload_name(real))

print("\n== 6. Proxy: Chrome built-in AI page text is not a prompt")
test(
    "chromemodelexecution Execute is background traffic",
    hp.is_browser_background_request("chromemodelexecution-pa.googleapis.com", "/v1:Execute", "application/x-protobuf"),
)
test("gemini.google.com chat is NOT background", not hp.is_browser_background_request("gemini.google.com", "/_/BardChatUi/data/batchexecute", "application/x-www-form-urlencoded"))

print("\n== 7. Extension JS wiring")
src = open(os.path.join(BG_DIR, "extension", "page_hook.js"), encoding="utf-8").read()
test("client text Block is deferred and masked", "textBlockRules.push(r)" in src and "_bmFullMaskValue" in src)
test("client mask-send flag off by default (hard Block)", "var _BM_TEXT_MASK_SEND = false;" in src and "if (_BM_TEXT_MASK_SEND && matchedFiles.length === 0" in src)
test("Prompt Log action Blocked for block_masked", src.count("_bmLogAction(") >= 8)
test("masked Block shows red Block bubble, not Redact", src.count("_bmBubbleKind(") >= 6 and "Only the masked message was sent" not in src)
test("masked Block uses the rule's own block message", "message: firstTextBlock.message ||" in src)
test("AI page open: old drafts purged + restored composer text wiped", "purgeOnAiPageOpen(); " in src and "function purgeOnAiPageOpen()" in src and "clearComposerEmpty();" in src)
cs = open(os.path.join(BG_DIR, "extension", "content.js"), encoding="utf-8").read()
test("content.js forwards block_masked", "block_masked: Boolean(msg.block_masked)" in cs)

print("\n== 8. One Send = one Blocked Prompt Log row (agent eval + page echo)")
import json
import agent_http

_posts: list = []
agent_http._http_json = lambda method, url, payload=None, **kw: (_posts.append(payload) or (200, {"status": "success"}))
ax._http_json = agent_http._http_json if hasattr(ax, "_http_json") else None
_R = [{"name": "Pin", "pattern": r"(?<!\d)\d{6}(?!\d)", "action": "BLOCK", "warning_message": "Pin blocked"}]
ax.dynamic_rules = lambda: list(_R)
ax._rules_cache = (time.time(), list(_R))
ax.monitored_hosts = lambda: ["chatgpt.com"]
ax.blocked_hosts = lambda: []
r1 = ax.check_prompt("chatgpt.com", "https://chatgpt.com/", "my pin 613002 ok", eval_id="t_e1")
test(
    "agent check returns masked Redacted (block_masked)",
    r1.get("action") == "Redacted" and r1.get("block_masked") is True and r1.get("redacted_prompt") == "my pin XXXXXX ok",
    str(r1),
)
time.sleep(0.5)
r2 = ax.check_prompt("chatgpt.com", "https://chatgpt.com/", "my pin 613002 ok", is_blocked=True, rule="Pin", eval_id="t_e2")
time.sleep(0.8)
rows = [p for p in _posts if p and "613002" in json.dumps(p)]
test("exactly one backend row with the original text", len(rows) == 1, f"rows={len(rows)}")
test("page echo is deduped, still reports Blocked", r2.get("action") == "Blocked" and r2.get("deduped") is True)

print("\n== 9. Proxy: masked re-send after extension Block must pass (Gemini 'thinking' hang)")
_blk_rec = {"host": "gemini.google.com", "preview": "XXXXXX", "files": [], "time": time.time(),
            "is_blocked": True, "action": "Blocked", "rule": "Pin", "message": "pin"}
_local_ok = (True, "", "Allowed", "XXXXXX", "")
test("masked send of Blocked record passes", ccr._blocked_eval_is_masked_send("XXXXXX", _blk_rec, _local_ok))
test("raw violating text still blocked", not ccr._blocked_eval_is_masked_send("613002", _blk_rec, _local_ok))
test("local rule still blocking -> stays blocked", not ccr._blocked_eval_is_masked_send("XXXXXX", _blk_rec, (False, "Pin", "Blocked", "x", "")))
test("file record stays blocked", not ccr._blocked_eval_is_masked_send("XXXXXX", dict(_blk_rec, files=["a.pdf"]), _local_ok))

print("\n== 10. Gemini settings-RPC fragment is not a prompt (invite_friends noise rows)")
_blob = 'invite_friends","45654979":true,"45620031":false,"613002","x":1'
test("settings blob is wire junk", ccr._is_google_wire_blob(_blob))
test("numeric-key flag map is wire junk", ccr._is_google_wire_blob('foo bar "45654979":true'))
for _t in ("613002", "how are u", "hi", "my pin 613002 ok", '{"a": 1, "b": "613002"}', 'say "hello", please'):
    test(f"real text kept: {_t[:24]}", not ccr._is_google_wire_blob(_t))

print("\n== 11. AI-site page URLs are never prompts (ChatGPT / Gemini / Copilot / Claude ...)")
for _u in ("chatgpt.com/c/6a1b2c3d-1111-2222-3333-444455556666", "https://chatgpt.com/c/abc",
           "gemini.google.com/app/f6cf5a69a04e1253?hl=en-IN", "copilot.cloud.microsoft/chat?f=1234",
           "https://claude.ai/chat/0a1b2c3d", "chat.mistral.ai/chat/abc", "https://www.perplexity.ai/search/xyz"):
    test(f"URL noise: {_u[:40]}", ccr._is_ai_chrome_url(_u) and not hp.looks_like_user_prompt(_u))
for _t in ("613002", "how are u", "see chatgpt.com/c/abc for details", "hi"):
    test(f"typed kept: {_t}", not ccr._is_ai_chrome_url(_t))
test("page_hook noise gate has URL + fragment rules", "AI-site page URL alone" in open(os.path.join(BG_DIR, "extension", "page_hook.js"), encoding="utf-8").read())

print("\n== 12. Extension folder: locked copy is rewritten and re-locked (update lands, tamper lock kept)")
import subprocess as _sp, tempfile as _tf
_tmp = os.path.join(_tf.mkdtemp(), "guard_extension")
os.makedirs(_tmp)
_old = os.path.join(_tmp, "page_hook.js")
open(_old, "w").write("OLD")
_sp.run(["chflags", "-R", "uchg", _tmp])
_prev_dir = os.environ.get("GATEWAY_GUARD_UNPACKED_DIR")
os.environ["GATEWAY_GUARD_UNPACKED_DIR"] = _tmp
_prev_src = ax.extension_source_dir
ax.extension_source_dir = lambda: os.path.join(BG_DIR, "extension")
try:
    ax._write_unpacked("http://127.0.0.1:18195")
    _new = open(_old, encoding="utf-8").read()
    test("locked extension file updated", "AI-site page URL alone" in _new)
    _flags = _sp.run(["ls", "-lO", _tmp], capture_output=True, text=True).stdout
    test("folder re-locked after rewrite", "uchg" in _flags)
finally:
    ax.extension_source_dir = _prev_src
    if _prev_dir is None:
        os.environ.pop("GATEWAY_GUARD_UNPACKED_DIR", None)
    _sp.run(["chflags", "-R", "nouchg", _tmp])

print("\n== 13. Gemini WebChannel: Block -> mask rewrite never falls back to an empty 403 ('thinking' hang)")
import base64 as _b64, urllib.parse as _up
ra.get_guard_rules = lambda: [{"name": "Pin", "regex": re.compile(r"(?<!\d)\d{6}(?!\d)"), "action": "BLOCK"}]
def _ld(f, b):
    return ra._pb_encode_varint((f << 3) | 2) + ra._pb_encode_varint(len(b)) + b
def _gm_body(*typed, ctx=None):
    parts = []
    for i, t in enumerate(typed):
        inner = _ld(2, _ld(9, _ld(1, t.encode())))
        if ctx:
            inner += _ld(5, ctx.encode())
        parts.append((f"req{i}___data__", _b64.b64encode(inner).decode()))
    return _up.urlencode(parts)
def _gm_raws(body):
    return [_b64.b64decode(v) for k, v in _up.parse_qsl(body) if k.endswith("___data__")]
_b = _gm_body("my pin 613002\n")
_p, _ = ra._gemini_webchannel_parts(_b)
_nb = ra._gemini_rewrite_prompt(_b, _p, "my pin XXXXXX")
test("typed text with trailing newline is rewritten", _nb is not None and b"my pin XXXXXX\n" in _gm_raws(_nb)[0])
_nb = ra._gemini_rewrite_prompt(_gm_body("pin 613002", "pin 613002"), "pin 613002", "pin XXXXXX")
test("every req*___data__ field masked", _nb is not None and all(b"613002" not in r for r in _gm_raws(_nb)))
_b = _gm_body("hello there", ctx="earlier turn pin 613002 here")
_pairs = ra._gm_mask_context(ra._gemini_webchannel_parts(_b)[1])
test("context BLOCK value is maskable", _pairs == [("earlier turn pin 613002 here", "earlier turn pin XXXXXX here")], str(_pairs))
_nb = ra._gemini_rewrite_strings(_b, _pairs or [])
test("context masked in-flight", _nb is not None and b"613002" not in _gm_raws(_nb)[0])
test("missing string stays fail-closed", ra._gemini_rewrite_strings(_b, [("absent 613002", "x")]) is None)

print(f"\nFinal Test Summary: Passed={passed}, Failed={failed}")
print("ALL BLOCK-AS-FULL-MASK CHECKS PASSED!" if not failed else "SOME CHECKS FAILED")
sys.exit(1 if failed else 0)
