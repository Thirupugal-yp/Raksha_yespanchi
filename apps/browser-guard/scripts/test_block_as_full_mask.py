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
_desk_mask = getattr(ada, "GUARD_DESKTOP_BLOCK_MASK_SEND", False)
test("desktop tap mask-send flag off (hard Block + warning)", _desk_mask is False)
test("Mac Send overlay off", getattr(ada, "GUARD_MAC_SEND_LOCK_VISUAL", False) is False)
d = ax._ext_block_as_full_redact(dict(blk), "my pin 613002 ok", None, None, False)
test("extension keeps hard Block", d["action"] == "Blocked" and d["blocked"] is True and not d.get("block_masked"), str(d))
_desk_fn = getattr(ada, "_block_as_full_redact", None)
if callable(_desk_fn):
    d = _desk_fn(dict(blk), "my pin 613002 ok", None)
    test("desktop agent keeps hard Block", d["action"] == "Blocked" and not d.get("block_masked"), str(d))
else:
    test("desktop agent hard-Block helper absent (proxy owns mask)", True)
_mac_fn = getattr(ada, "_mac_block_mask_and_send", None)
for _kind in ("enter", "send-click"):
    test(
        f"macOS tap {_kind}: block-mask path refuses (caller hard-blocks)",
        (callable(_mac_fn) and _mac_fn("chatgpt.com", "my pin 613002", "Pin", _kind) is False) or not callable(_mac_fn),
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
# Gemini Ask / Copilot: NEVER block-as-AI-reply — same full mask + warning as other targets.
test("block_reply_domain disabled for gemini", ccr._block_reply_domain("gemini.google.com") is False)
test("block_reply_domain disabled for copilot", ccr._block_reply_domain("copilot.microsoft.com") is False)
gm = ccr._block_as_full_mask(dec, "my pin 613002 ok", "gemini.google.com")
test(
    "Gemini Ask: Block -> MASK not AI reply instruction",
    gm[0] is True and gm[2] == "Redacted" and gm[3] == "my pin XXXXXX ok"
    and ccr.is_block_masked_reply(gm[4]) and not ccr.is_block_reply(gm[4])
    and "Respond immediately" not in (gm[3] or "") and "Blocked by YP-Raksha Security Policy (Rule:" not in (gm[3] or ""),
    str(gm),
)
cp = ccr._block_as_full_mask(dec, "my pin 613002 ok", "copilot.microsoft.com")
test(
    "Copilot: Block -> MASK not AI reply instruction",
    cp[3] == "my pin XXXXXX ok" and ccr.is_block_masked_reply(cp[4]) and not ccr.is_block_reply(cp[4]),
    str(cp),
)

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
# Only Gemini/Copilot are built in; every other site is recognised because the admin added it as a Target.
ccr._apply_targets_from_data({"targets": [
    {"domain": _d, "platform_name": _d, "monitored": True}
    for _d in ("chatgpt.com", "claude.ai", "chat.mistral.ai", "perplexity.ai")]})
ccr._domains_fetched_at = time.time() + 1e9
for _u in ("chatgpt.com/c/6a1b2c3d-1111-2222-3333-444455556666", "https://chatgpt.com/c/abc",
           "gemini.google.com/app/f6cf5a69a04e1253?hl=en-IN", "copilot.cloud.microsoft/chat?f=1234",
           "https://claude.ai/chat/0a1b2c3d", "chat.mistral.ai/chat/abc", "https://www.perplexity.ai/search/xyz"):
    test(f"URL noise: {_u[:40]}", ccr._is_ai_chrome_url(_u) and not hp.looks_like_user_prompt(_u))
for _t in ("613002", "how are u", "see chatgpt.com/c/abc for details", "hi"):
    test(f"typed kept: {_t}", not ccr._is_ai_chrome_url(_t))
test("page_hook noise gate has URL + fragment rules", "Bare page URL / hostname path alone is navigation" in open(os.path.join(BG_DIR, "extension", "page_hook.js"), encoding="utf-8").read())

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
    test("locked extension file updated", "Bare page URL / hostname path alone is navigation" in _new)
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

print("\n== 6. Repeat send: the same prompt sent again ~1 s later is a NEW send (own Prompt Log row)")
_H = "chatgpt.com"
# Desktop keypad tap was removed (apps go through the MitM proxy); only run if still present.
if hasattr(ada, "_mac_just_sent"):
    ada._mac_just_sent[_H] = ("613002", time.monotonic())
    ada._mac_last_input_at.pop(_H, None)
    test("no typing since Send: leftover composer text is stale", ada._mac_recently_sent(_H, "613002") is True)
    ada._mac_note_input(_H)
    test("typed after Send: same text is a fresh prompt", ada._mac_recently_sent(_H, "613002") is False)
    ada._mac_just_sent[_H] = ("613002", time.monotonic())
    test("new Send re-arms the stale guard", ada._mac_recently_sent(_H, "613002") is True)
    ada._mac_just_sent.pop(_H, None)
    ada._mac_last_input_at.pop(_H, None)
# Proxy: a decision / eval record covers one send; later identical text is evaluated + logged again.
# (Desktop keypad Prompt-predict TTL was removed — MitM owns prompt UX.)
test("proxy decision cache gap at most 1 s", ccr.REPEAT_SEND_GAP <= 1.0, str(ccr.REPEAT_SEND_GAP))
_dec = (True, "", "Allowed", "hi", "")
ccr.remember_guard_decision("repeat.test", "hello repeat", _dec)
test("same-instant retry reuses the decision", ccr.get_remembered_guard_decision("repeat.test", "hello repeat") == _dec)
_key = ccr._prompt_decision_key("repeat.test", "hello repeat")
with ccr._dedupe_lock:
    ccr._recent_decisions[_key] = (time.time() - 1.2, _dec)
test("same prompt 1.2 s later is not reused", ccr.get_remembered_guard_decision("repeat.test", "hello repeat") is None)
_rec = {"time": time.time(), "host": "chatgpt.com", "eval_id": "t_repeat_1", "preview": "613002", "logged": True, "phase": "send"}
test("first request claims the eval record", ccr._text_eval_claim_ok(_rec) is True)
test("retry of the same send still matches", ccr._text_eval_claim_ok(_rec) is True)
ccr._TEXT_EVAL_CLAIMS[(round(float(_rec["time"]), 3), "chatgpt.com", "t_repeat_1")] = time.monotonic() - 1.0
test("same record 1 s later is NOT reused for a new send", ccr._text_eval_claim_ok(_rec) is False)
_rec2 = dict(_rec, time=time.time() + 1, eval_id="t_repeat_2")
test("the new send's own record is claimable", ccr._text_eval_claim_ok(_rec2) is True)
# Extension: only a same-instant double post is collapsed.
if hasattr(ada, "_store_typed"):  # legacy desktop typing tap (removed: proxy owns prompts)
    print("\n== 6b. Re-opened site / new page never inherits text typed on the previous page")
    ada._store_typed("chatgpt.com", "old text from before", False)
    ada._mac_browser_last_page.pop("t|b", None)
    ada._mac_browser_note_url("t|b", "https://chatgpt.com/c/aaa", "chatgpt.com")
    test("first sight of a page keeps the buffer", ada.typed_prompt("chatgpt.com") == "old text from before")
    ada._mac_browser_note_url("t|b", "https://chatgpt.com/c/aaa#frag", "chatgpt.com")
    test("same page (fragment only) keeps the buffer", ada.typed_prompt("chatgpt.com") == "old text from before")
    ada._mac_browser_note_url("t|b", "https://chatgpt.com/", "chatgpt.com")
    test("different page clears the old text", ada.typed_prompt("chatgpt.com") == "")
    ada._store_typed("claude.ai", "typed on claude", False)
    ada._mac_browser_note_url("t|b", "https://claude.ai/new", "claude.ai")
    test("switching site clears both hosts", ada.typed_prompt("claude.ai") == "" and ada.typed_prompt("chatgpt.com") == "")
    test("page-change shortcuts cover new tab / reload / new chat", {17, 15, 45} <= set(ada._MAC_PAGE_CHANGE_KEYS))
    print("\n== 6d. Browser Allowed: proxy logs it (Guard adds no 2nd row); Block/Redact still logged by Guard")
    _rec_calls: list = []
    _orig_rec = ax._record_extension_eval
    ax._record_extension_eval = lambda **kw: _rec_calls.append(kw)
    try:
        _rec_calls.clear()
        d = ada._check("chatgpt.com", "https://chatgpt.com/", "hello there", eval_only=True, monitor="browser", allowed_log=False)
        test("browser Allowed: Guard records nothing (proxy logs it)", d.get("action") == "Allowed" and not _rec_calls, str(d.get("action")))
        _rec_calls.clear()
        d = ada._check("chatgpt.com", "https://chatgpt.com/", "hello there", eval_only=True, monitor="browser")
        test("Allowed with allowed_log default still records (desktop app path)", d.get("action") == "Allowed" and len(_rec_calls) == 1)
        _rec_calls.clear()
        d = ada._check("chatgpt.com", "https://chatgpt.com/", "my pin 613002", eval_only=True, monitor="browser", allowed_log=False)
        test("browser Block/Redact still recorded by Guard", d.get("action") != "Allowed" and len(_rec_calls) == 1, str(d.get("action")))
    finally:
        ax._record_extension_eval = _orig_rec
test("proxy listen probe returns a bool and never raises", isinstance(ada._proxy_listening(), bool))

print("\n== 6e. Desktop typing predict removed (proxy owns prompt rows)")
_ada_src = open(os.path.join(BG_DIR, "agent", "agent_desktop_apps.py"), encoding="utf-8").read()
test(
    "no PROMPT PREDICT writes left in desktop agent",
    'write_prompt_log("PROMPT PREDICT"' not in _ada_src,
)
test(
    "no keypad _predict_typing path left",
    "def _predict_typing" not in _ada_src and "note_composer_key" not in _ada_src,
)

print("\n== 6c. Windows EXE: keypad prompt predict removed (proxy-only text prompts)")
test("note_composer_key removed", not hasattr(ada, "note_composer_key"))
test("_predict_typing removed", not hasattr(ada, "_predict_typing"))
test("legacy typed-buffer helpers fully removed (proxy-only text prompts)", not hasattr(ada, "clear_typed") and not hasattr(ada, "_store_typed"))
if hasattr(ada, "_store_typed"):  # legacy desktop typing tap (removed: proxy owns prompts)
    ada._store_typed("chatgpt.com", "old win text", False)
    ada.clear_typed("chatgpt.com")
    test("clear_typed empties buffer", ada.typed_prompt("chatgpt.com") == "")
    _o = (ada._foreground, ada._root_hwnd, ada._read_browser_tab_host)
    _pages = ["https://chatgpt.com/c/1"]
    def _fake_read(uia, hwnd, out=None):
        if out is not None:
            out["page"] = _pages[0]
        return "chatgpt.com"
    ada._foreground = lambda: ("chrome.exe", 7)
    ada._root_hwnd = lambda h: h
    ada._read_browser_tab_host = _fake_read
    try:
        ada._browser_tab_page.clear()
        ada._store_typed("chatgpt.com", "typed on tab one", False)
        ada._refresh_browser_tab(object())
        test("first tab poll keeps the buffer", ada.typed_prompt("chatgpt.com") == "typed on tab one")
        ada._refresh_browser_tab(object())
        test("same page keeps the buffer", ada.typed_prompt("chatgpt.com") == "typed on tab one")
        _pages[0] = "https://chatgpt.com/"
        ada._refresh_browser_tab(object())
        test("new page / chat clears the buffer", ada.typed_prompt("chatgpt.com") == "")
    finally:
        ada._foreground, ada._root_hwnd, ada._read_browser_tab_host = _o
        ada._browser_tab_page.clear()
        ada._browser_tab.clear()
    _src_ada = open(ada.__file__, encoding="utf-8").read()
    test(
        "stale-after-send guard still uses last-input stamp (Mac file/composer hygiene)",
        "_mac_last_input_at" in _src_ada and "_mac_recently_sent" in _src_ada,
    )
test("extension prompt cache window under 1 s", "now_ts - cached_ts < 0.3" in open(ax.__file__, encoding="utf-8").read())

print(f"\nFinal Test Summary: Passed={passed}, Failed={failed}")
print("ALL BLOCK-AS-FULL-MASK CHECKS PASSED!" if not failed else "SOME CHECKS FAILED")
sys.exit(1 if failed else 0)
